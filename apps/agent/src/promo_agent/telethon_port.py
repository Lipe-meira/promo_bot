"""Telegram through Telethon, with the account of the owner, from this PC.

The interface is synchronous (`telegram_port`); each port owns a private event loop and must be
used from one thread at a time. Reading is all it does with an existing session: it lists the
channels and supergroups of the account and never sends, joins, leaves or changes anything.

The session is its own: the agent logs in as a separate device of the same account (it shows up in
the phone's list of active sessions as "Promo Bot (agente local)") and never shares a session
string with the bot, since the same one used from two places is invalidated by Telegram.
"""

from __future__ import annotations

import asyncio
import datetime
import re
import unicodedata
from collections.abc import Awaitable
from typing import Any, Literal, TypeVar

from telethon import TelegramClient, errors, utils
from telethon.sessions import StringSession
from telethon.tl import types

from promo_agent.telegram_port import (
    Chat,
    PasswordOutcome,
    QrOutcome,
    TelegramBusy,
    TelegramUnreachable,
)

T = TypeVar("T")

MAX_CHATS = 500
#: Dialogs looked at, not channels kept: most accounts have far more chats than channels.
MAX_DIALOGS = 2000
MAX_TITLE = 64
_CHAT_ID = re.compile(r"-100[1-9][0-9]{0,14}")
_BIDI = frozenset(chr(code) for code in (*range(0x202A, 0x202F), *range(0x2066, 0x206A)))
_DROPPED = {"Cc", "Cs", "Co", "Cn"}
_DEVICE = "Promo Bot (agente local)"
_UNAUTHORIZED = (errors.UnauthorizedError, errors.AuthKeyDuplicatedError)


def clean_title(raw: str) -> str:
    """Display text: NFC, no control, private-use or direction-overriding characters, whitespace
    collapsed, at most 64 characters. The API applies the same rules and refuses anything else."""

    kept = "".join(
        " " if char.isspace() else char
        for char in unicodedata.normalize("NFC", raw)
        if char not in _BIDI and (char.isspace() or unicodedata.category(char) not in _DROPPED)
    )
    return " ".join(kept.split())[:MAX_TITLE].strip() or "(sem nome)"


def build_client(
    session: str, api_id: int, api_hash: str, *, receive_updates: bool
) -> TelegramClient:
    """A client that is built, not connected. Updates are needed only while logging in (the QR
    is accepted through an update); for watching, nothing is received."""

    return TelegramClient(
        StringSession(session or None),
        api_id,
        api_hash,
        receive_updates=receive_updates,
        connection_retries=1,
        request_retries=1,
        timeout=15,
        # A flood wait is reported to the caller instead of sleeping on the watcher's thread.
        flood_sleep_threshold=0,
        device_model=_DEVICE,
    )


def _is_private(entity: types.Channel) -> bool:
    if entity.username:
        return False
    return not any(getattr(name, "active", False) for name in entity.usernames or [])


def _to_chat(entity: Any) -> Chat | None:
    if not isinstance(entity, types.Channel) or entity.left:
        return None
    kind: Literal["channel", "supergroup"]
    if entity.broadcast:
        kind = "channel"
    elif entity.megagroup or entity.gigagroup:
        kind = "supergroup"
    else:
        return None
    chat_id = str(utils.get_peer_id(entity))
    if not _CHAT_ID.fullmatch(chat_id):
        return None
    return Chat(chat_id, clean_title(entity.title or ""), kind, _is_private(entity))


class TelethonPort:
    def __init__(self, client: Any) -> None:
        self._client = client
        self._loop = asyncio.new_event_loop()
        self._qr: Any = None
        self._closed = False

    @classmethod
    def for_account(
        cls, api_id: int, api_hash: str, session: str = "", *, receive_updates: bool
    ) -> TelethonPort:
        return cls(build_client(session, api_id, api_hash, receive_updates=receive_updates))

    # --- plumbing -------------------------------------------------------------------------------

    def _run(self, work: Awaitable[T], *, handled: tuple[type[BaseException], ...] = ()) -> T:
        """Run `work` to the end. What the caller says it `handled` is passed through untouched;
        any other failure of the network, of Telegram or of the request becomes
        `TelegramUnreachable` (a flood wait, `TelegramBusy`)."""

        try:
            return self._loop.run_until_complete(work)
        except handled:
            raise
        except errors.FloodWaitError as flood:
            raise TelegramBusy(float(flood.seconds)) from None
        except (OSError, TimeoutError, errors.RPCError):
            # A failure of the network, of Telegram or of the request: it says nothing about
            # whether the session is still valid.
            raise TelegramUnreachable() from None

    async def _connected(self) -> None:
        if not self._client.is_connected():
            await self._client.connect()

    # --- an existing session ---------------------------------------------------------------------

    def check(self) -> bool:
        async def ask() -> bool:
            await self._connected()
            # A real request each time: `is_user_authorized` keeps its first "yes" for good.
            await self._client.get_me()
            return True

        try:
            return self._run(ask(), handled=_UNAUTHORIZED)
        except _UNAUTHORIZED:
            return False

    def list_chats(self) -> list[Chat]:
        async def read() -> list[Chat]:
            await self._connected()
            chats: list[Chat] = []
            async for dialog in self._client.iter_dialogs(limit=MAX_DIALOGS):
                chat = _to_chat(dialog.entity)
                if chat is not None:
                    chats.append(chat)
                    if len(chats) >= MAX_CHATS:
                        break
            return chats

        return self._run(read())

    # --- logging in ------------------------------------------------------------------------------

    def qr_start(self) -> str:
        async def start() -> Any:
            await self._connected()
            return await self._client.qr_login()

        self._qr = self._run(start())
        return str(self._qr.url)

    def qr_wait(self, seconds: float) -> QrOutcome:
        try:
            self._run(
                self._qr.wait(seconds), handled=(TimeoutError, errors.SessionPasswordNeededError)
            )
            return "authorized"
        except TimeoutError:
            # `asyncio.TimeoutError` is `TimeoutError`: the phone did not answer within `seconds`.
            expired = datetime.datetime.now(tz=datetime.UTC) >= self._qr.expires
            return "expired" if expired else "waiting"
        except errors.SessionPasswordNeededError:
            return "password_needed"

    def qr_refresh(self) -> str:
        self._run(self._qr.recreate())
        return str(self._qr.url)

    def submit_password(self, password: str) -> PasswordOutcome:
        try:
            self._run(
                self._client.sign_in(password=password), handled=(errors.PasswordHashInvalidError,)
            )
        except errors.PasswordHashInvalidError:
            return "wrong"
        return "ok"

    def session(self) -> str:
        return str(self._client.session.save())

    def log_out(self) -> None:
        async def leave() -> None:
            await self._connected()
            await self._client.log_out()

        self._run(leave())

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._loop.run_until_complete(self._client.disconnect())
        except Exception:  # closing is best effort
            pass
        finally:
            self._loop.close()
