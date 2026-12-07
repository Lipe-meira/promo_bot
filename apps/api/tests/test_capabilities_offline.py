"""What the dashboard is told about the workspace, without a database: the shipped capabilities and
how the Telegram line of the status follows the paired agent. The wiring through the real route
and PostgreSQL is in `test_telegram_chats_postgres.py`.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest

from promo_api.capabilities import telegram_component, workspace_capabilities, workspace_status
from promo_api.schemas import AgentStatusOut

WORKSPACE = UUID("00000000-0000-4000-8000-000000000001")
SEEN = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def agent(**fields: Any) -> AgentStatusOut:
    base: dict[str, Any] = {
        "workspace_id": WORKSPACE,
        "paired": True,
        "connected": True,
        "process_state": "stopped",
        "telegram_state": "connected",
        "pending_action": None,
        "last_seen_at": SEEN,
        "last_event": None,
    }
    return AgentStatusOut.model_validate({**base, **fields})


def test_what_shipped_with_the_local_agent_is_listed_as_available() -> None:
    listed = {item.key: item for item in workspace_capabilities(WORKSPACE).capabilities}

    assert listed["telegram_connection"].available is True
    assert listed["channel_selection"].available is True
    # Available, but the title keeps the limits in sight.
    assert "somente leitura" in listed["telegram_connection"].title
    assert "não verificada" in listed["channel_selection"].title
    for key in ("relay_automation", "promotion_history", "automatic_publishing"):
        assert listed[key].available is False
        assert listed[key].reason_code and listed[key].reason


def test_without_a_paired_agent_telegram_is_not_connected_and_nothing_was_heard() -> None:
    line = telegram_component(
        agent(paired=False, connected=False, telegram_state="unknown", last_seen_at=None)
    )

    assert (line.state, line.last_heartbeat_at) == ("not_connected", None)


@pytest.mark.parametrize("last_said", ["connected", "disconnected", "unreachable"])
def test_a_silent_agent_makes_telegram_unknown_whatever_it_last_said(last_said: str) -> None:
    # The route builds the agent status from the database; a silent agent is never "connected",
    # and its Telegram state is already `unknown` there. Even if it were not, silence wins.
    line = telegram_component(agent(connected=False, telegram_state=last_said))

    assert line.state == "unknown"
    assert line.last_heartbeat_at is None  # an old report says nothing about now


@pytest.mark.parametrize(
    ("reported", "shown"),
    [("connected", "connected"), ("disconnected", "not_connected"), ("unreachable", "unknown")],
)
def test_an_online_agent_decides_the_telegram_line_and_dates_it(reported: str, shown: str) -> None:
    line = telegram_component(agent(telegram_state=reported))

    assert (line.state, line.last_heartbeat_at) == (shown, SEEN)


def test_a_connected_account_is_not_presented_as_a_running_bot() -> None:
    status = workspace_status(WORKSPACE, agent())

    assert status.telegram.state == "connected"
    assert "ainda não usa" in status.telegram.reason
    assert status.operational is False
    assert status.worker.state == "not_provisioned"
