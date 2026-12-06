"""Control-plane tables (PostgreSQL only). The bot's SQLite runtime schema is unrelated."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

NAMING = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


def _timestamp(*, nullable: bool = False) -> Mapped[datetime]:
    return mapped_column(
        DateTime(timezone=True),
        nullable=nullable,
        server_default=None if nullable else func.now(),
    )


class User(Base):
    """Local identity: one row per admitted Clerk user."""

    __tablename__ = "users"
    __table_args__ = (CheckConstraint("email = lower(email)", name="email_lowercase"),)

    id: Mapped[UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid4)
    clerk_user_id: Mapped[str] = mapped_column(String(255), unique=True)
    email: Mapped[str] = mapped_column(String(320), unique=True)
    created_at: Mapped[datetime] = _timestamp()
    disabled_at: Mapped[datetime | None] = _timestamp(nullable=True)


class Invitation(Base):
    """Private admission: only an invited, verified e-mail may become a local user."""

    __tablename__ = "invitations"
    __table_args__ = (CheckConstraint("email = lower(email)", name="email_lowercase"),)

    id: Mapped[UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid4)
    email: Mapped[str] = mapped_column(String(320), unique=True)
    created_at: Mapped[datetime] = _timestamp()
    revoked_at: Mapped[datetime | None] = _timestamp(nullable=True)
    accepted_at: Mapped[datetime | None] = _timestamp(nullable=True)
    accepted_by_user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )


class Workspace(Base):
    __tablename__ = "workspaces"
    __table_args__ = (
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("char_length(name) BETWEEN 2 AND 60", name="name_length"),
        # Private MVP: one workspace per owner. Also what makes repeated creation safe.
        UniqueConstraint("owner_user_id"),
    )

    id: Mapped[UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid4)
    owner_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    name: Mapped[str] = mapped_column(String(60))
    timezone: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer, server_default="1")
    created_at: Mapped[datetime] = _timestamp()
    updated_at: Mapped[datetime] = _timestamp()


class WorkspaceMembership(Base):
    """The authorization record: a user may touch a workspace only through a membership."""

    __tablename__ = "workspace_memberships"
    __table_args__ = (
        CheckConstraint("role IN ('owner')", name="role_known"),
        Index("ix_workspace_memberships_user_id", "user_id"),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = _timestamp()


# Telegram chat ids are stored as registered by hand; saving one does not prove that the bot can
# reach the chat. Same shape the bot itself accepts (src/promo_bot/config/schema.py), bounded.
CHAT_ID_SQL_PATTERN = "^-100[1-9][0-9]{0,14}$"


class TelegramSourceChannel(Base):
    """A source channel registered by a workspace. Unique per workspace, never across them."""

    __tablename__ = "telegram_source_channels"
    __table_args__ = (CheckConstraint(f"chat_id ~ '{CHAT_ID_SQL_PATTERN}'", name="chat_id_format"),)

    workspace_id: Mapped[UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True
    )
    chat_id: Mapped[str] = mapped_column(String(19), primary_key=True)
    created_at: Mapped[datetime] = _timestamp()


class TelegramDestination(Base):
    """The one test destination of a workspace; replaced in place when it is changed."""

    __tablename__ = "telegram_destinations"
    __table_args__ = (CheckConstraint(f"chat_id ~ '{CHAT_ID_SQL_PATTERN}'", name="chat_id_format"),)

    workspace_id: Mapped[UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True
    )
    chat_id: Mapped[str] = mapped_column(String(19))
    created_at: Mapped[datetime] = _timestamp()
    updated_at: Mapped[datetime] = _timestamp()


class Agent(Base):
    """The one local agent paired to a workspace. Only the hash of its token is kept.

    `process_state` is what the agent last reported; it describes the present only while
    `last_seen_at` is recent. At most one command is pending at a time, which is what makes
    repeated clicks harmless.
    """

    __tablename__ = "agents"
    __table_args__ = (
        CheckConstraint("process_state IN ('stopped', 'running')", name="process_state_known"),
        CheckConstraint("last_event IN ('start_failed', 'exited')", name="last_event_known"),
        CheckConstraint("command_action IN ('start', 'stop')", name="command_action_known"),
        CheckConstraint(
            "telegram_state IN ('connected', 'disconnected', 'unreachable')",
            name="telegram_state_known",
        ),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    paired_at: Mapped[datetime] = _timestamp()
    last_seen_at: Mapped[datetime | None] = _timestamp(nullable=True)
    process_state: Mapped[str] = mapped_column(String(10), server_default="stopped")
    last_event: Mapped[str | None] = mapped_column(String(20), nullable=True)
    command_id: Mapped[int] = mapped_column(BigInteger, server_default="0")
    command_action: Mapped[str | None] = mapped_column(String(5), nullable=True)
    command_issued_at: Mapped[datetime | None] = _timestamp(nullable=True)
    # What the agent last said about the Telegram session on the PC (NULL: never said). It is the
    # agent's word only: nothing here ever holds a session, a code or a password.
    telegram_state: Mapped[str | None] = mapped_column(String(12), nullable=True)
    # The owner asked for a new reading of the channel list; cleared when the list arrives.
    chats_refresh_requested_at: Mapped[datetime | None] = _timestamp(nullable=True)
    chats_refreshed_at: Mapped[datetime | None] = _timestamp(nullable=True)


class TelegramAvailableChat(Base):
    """A channel or supergroup the account on the PC could read at the last reading. Names are
    for display only; having one here says nothing about the right to publish. Rows exist only
    while the agent says Telegram is connected, and go with the agent."""

    __tablename__ = "telegram_available_chats"
    __table_args__ = (
        CheckConstraint(f"chat_id ~ '{CHAT_ID_SQL_PATTERN}'", name="chat_id_format"),
        CheckConstraint("kind IN ('channel', 'supergroup')", name="kind_known"),
    )

    workspace_id: Mapped[UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True
    )
    chat_id: Mapped[str] = mapped_column(String(19), primary_key=True)
    title: Mapped[str] = mapped_column(String(256))
    kind: Mapped[str] = mapped_column(String(10))
    private: Mapped[bool] = mapped_column(Boolean)


class AgentPairingCode(Base):
    """A short-lived, single-use code shown to the signed-in owner; only its hash is kept."""

    __tablename__ = "agent_pairing_codes"

    workspace_id: Mapped[UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True
    )
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _timestamp()
