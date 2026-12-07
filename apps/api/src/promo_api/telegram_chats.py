"""The channels the Telegram account on the owner's PC can read, listed by name.

Only the paired agent writes this list, with its own token, and only into its own workspace: the
token is the whole address, so there is no workspace id to forge. The owner reads it through the
usual membership check. Nothing here talks to Telegram, holds a session, or says anything about
the right to publish: choosing a name from the list is the same registration as typing its id.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import delete, func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from promo_api.db.models import Agent, TelegramAvailableChat, Workspace, WorkspaceMembership
from promo_api.errors import ApiError
from promo_api.local_agent import (
    OFFLINE_AFTER,
    REFRESH_TTL,
    TOKEN_PREFIX,
    digest,
    invalid_agent_token,
)
from promo_api.schemas import (
    MAX_AVAILABLE_CHATS,
    AvailableChatOut,
    AvailableChatsIn,
    AvailableChatsOut,
    AvailableChatsStoredOut,
)


async def _authorize(
    session: AsyncSession, user_id: UUID, workspace_id: UUID, *, lock: bool
) -> None:
    query = (
        select(Workspace.id)
        .join(WorkspaceMembership, WorkspaceMembership.workspace_id == Workspace.id)
        .where(Workspace.id == workspace_id, WorkspaceMembership.user_id == user_id)
    )
    if lock:
        query = query.with_for_update(of=Workspace)
    if await session.scalar(query) is None:
        await session.rollback()
        # Also returned for another user's workspace: existence is never revealed.
        raise ApiError(404, "WORKSPACE_NOT_FOUND", "Workspace not found.")


async def _view(session: AsyncSession, workspace_id: UUID) -> AvailableChatsOut:
    # One statement: the agent's state and the names come from the same snapshot, so the panel
    # can never be told "connected" together with names deleted by a disconnection.
    connected = func.coalesce(Agent.last_seen_at > func.now() - OFFLINE_AFTER, False)
    pending = func.coalesce(Agent.chats_refresh_requested_at > func.now() - REFRESH_TTL, False)
    rows = (
        await session.execute(
            select(
                Agent.telegram_state,
                Agent.chats_refreshed_at,
                connected,
                pending,
                TelegramAvailableChat.chat_id,
                TelegramAvailableChat.title,
                TelegramAvailableChat.kind,
                TelegramAvailableChat.private,
            )
            .select_from(Agent)
            .outerjoin(
                TelegramAvailableChat, TelegramAvailableChat.workspace_id == Agent.workspace_id
            )
            .where(Agent.workspace_id == workspace_id)
            .order_by(
                func.lower(TelegramAvailableChat.title),
                TelegramAvailableChat.title,
                TelegramAvailableChat.chat_id,
            )
        )
    ).all()
    base = {"workspace_id": workspace_id, "max_chats": MAX_AVAILABLE_CHATS}
    if not rows:
        return AvailableChatsOut.model_validate(
            {
                **base,
                "connection": "agent_not_paired",
                "chats": [],
                "refreshed_at": None,
                "refresh_pending": False,
                "publish_permission": "not_verified",
            }
        )
    state, refreshed_at, online, refresh_pending = rows[0][:4]
    # A silent agent vouches for nothing, and one that never reported Telegram (an older agent)
    # is not connected to it as far as anyone can tell.
    connection = "agent_offline" if not online else (state or "disconnected")
    listed = connection == "connected"
    return AvailableChatsOut.model_validate(
        {
            **base,
            "connection": connection,
            "chats": [
                AvailableChatOut(chat_id=row[4], title=row[5], kind=row[6], private=row[7])
                for row in rows
                if listed and row[4] is not None
            ],
            "refreshed_at": refreshed_at if listed else None,
            "refresh_pending": bool(refresh_pending and listed),
            "publish_permission": "not_verified",
        }
    )


async def get_for_user(
    session: AsyncSession, user_id: UUID, workspace_id: UUID
) -> AvailableChatsOut:
    await _authorize(session, user_id, workspace_id, lock=False)
    return await _view(session, workspace_id)


async def request_refresh(
    session: AsyncSession, user_id: UUID, workspace_id: UUID
) -> AvailableChatsOut:
    """Ask the agent for a new reading. Refused while nobody can answer it, so the request is
    never left waiting for a PC that is off or a Telegram that is not connected."""

    await _authorize(session, user_id, workspace_id, lock=True)
    row = (
        await session.execute(
            select(
                Agent,
                func.coalesce(Agent.last_seen_at > func.now() - OFFLINE_AFTER, False),
                func.coalesce(Agent.chats_refresh_requested_at > func.now() - REFRESH_TTL, False),
            )
            .where(Agent.workspace_id == workspace_id)
            .with_for_update(of=Agent)
        )
    ).one_or_none()
    if row is None:
        await session.rollback()
        raise ApiError(409, "AGENT_NOT_PAIRED", "No agent is paired to this workspace.")
    agent, online, pending = row
    if not online:
        await session.rollback()
        raise ApiError(409, "AGENT_OFFLINE", "The agent is not connected.")
    if agent.telegram_state != "connected":
        await session.rollback()
        raise ApiError(409, "TELEGRAM_NOT_CONNECTED", "Telegram is not connected on the PC.")
    if not pending:  # a second click does not push the deadline further
        agent.chats_refresh_requested_at = func.now()
    await session.commit()
    return await _view(session, workspace_id)


async def replace_for_agent(
    session: AsyncSession, token: str, report: AvailableChatsIn
) -> AvailableChatsStoredOut:
    """The agent's reading replaces the whole list. Refused unless the agent has said that
    Telegram is connected, so names never outlive the account that could read them."""

    if not token.startswith(TOKEN_PREFIX):
        raise invalid_agent_token()
    agent = await session.scalar(
        select(Agent).where(Agent.token_hash == digest(token)).with_for_update()
    )
    if agent is None:
        await session.rollback()
        raise invalid_agent_token()
    if agent.telegram_state != "connected":
        await session.rollback()
        raise ApiError(409, "TELEGRAM_NOT_CONNECTED", "Telegram is not connected on the PC.")
    await session.execute(
        delete(TelegramAvailableChat).where(
            TelegramAvailableChat.workspace_id == agent.workspace_id
        )
    )
    if report.chats:
        await session.execute(
            insert(TelegramAvailableChat),
            [
                {
                    "workspace_id": agent.workspace_id,
                    "chat_id": chat.chat_id,
                    "title": chat.title,
                    "kind": chat.kind,
                    "private": chat.private,
                }
                for chat in report.chats
            ],
        )
    agent.chats_refreshed_at = func.now()
    agent.chats_refresh_requested_at = None
    await session.commit()
    return AvailableChatsStoredOut(stored=len(report.chats))
