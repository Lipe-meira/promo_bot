"""Telegram connection state reported by the agent, and the channels its account can read.

Revision ID: 0004
Revises: 0003
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | None = None
depends_on: str | None = None

_UUID = postgresql.UUID(as_uuid=True)
_TIMESTAMP = sa.DateTime(timezone=True)
_CHAT_ID = "chat_id ~ '^-100[1-9][0-9]{0,14}$'"


def upgrade() -> None:
    op.add_column("agents", sa.Column("telegram_state", sa.String(12), nullable=True))
    op.add_column("agents", sa.Column("chats_refresh_requested_at", _TIMESTAMP, nullable=True))
    op.add_column("agents", sa.Column("chats_refreshed_at", _TIMESTAMP, nullable=True))
    op.create_check_constraint(
        "ck_agents_telegram_state_known",
        "agents",
        "telegram_state IN ('connected', 'disconnected', 'unreachable')",
    )
    op.create_table(
        "telegram_available_chats",
        sa.Column("workspace_id", _UUID, nullable=False),
        sa.Column("chat_id", sa.String(19), nullable=False),
        sa.Column("title", sa.String(256), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("private", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("workspace_id", "chat_id", name="pk_telegram_available_chats"),
        sa.CheckConstraint(_CHAT_ID, name="ck_telegram_available_chats_chat_id_format"),
        sa.CheckConstraint(
            "kind IN ('channel', 'supergroup')", name="ck_telegram_available_chats_kind_known"
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_telegram_available_chats_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
    )


def downgrade() -> None:
    op.drop_table("telegram_available_chats")
    op.drop_constraint("ck_agents_telegram_state_known", "agents", type_="check")
    op.drop_column("agents", "chats_refreshed_at")
    op.drop_column("agents", "chats_refresh_requested_at")
    op.drop_column("agents", "telegram_state")
