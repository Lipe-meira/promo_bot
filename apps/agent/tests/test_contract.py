"""The agent and the API are separate programs: this keeps them agreeing on the contract that
the API publishes (`apps/api/openapi.json`)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from promo_agent.client import ACTIONS, CHATS_PATH, PAIR_PATH, SYNC_PATH, ApiClient, report_body

CONTRACT = Path(__file__).resolve().parents[2] / "api" / "openapi.json"


def document() -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(CONTRACT.read_text(encoding="utf-8"))
    return loaded


def test_the_routes_the_agent_calls_exist() -> None:
    paths = document()["paths"]

    assert "post" in paths[PAIR_PATH]
    assert "post" in paths[SYNC_PATH]
    assert "put" in paths[CHATS_PATH]


def test_the_report_matches_the_schema_and_the_actions_are_the_same() -> None:
    schemas = document()["components"]["schemas"]

    # The full report is exactly the schema; without Telegram it is the same minus its fields.
    schema = set(schemas["AgentSync"]["properties"])
    assert set(report_body("stopped", None, None, False, "connected", True)) == schema
    assert set(report_body("stopped", None, None, False)) == schema - {
        "telegram_state",
        "chats_stale",
    }
    assert schemas["AgentCommandOut"]["properties"]["action"]["enum"] == list(ACTIONS)


def test_the_telegram_states_and_the_channel_fields_are_the_same_on_both_sides() -> None:
    schemas = document()["components"]["schemas"]
    states = schemas["AgentSync"]["properties"]["telegram_state"]["anyOf"][0]["enum"]

    assert states == ["connected", "disconnected", "unreachable"]
    assert set(schemas["AvailableChatIn"]["properties"]) == {"chat_id", "title", "kind", "private"}
    assert schemas["AvailableChatIn"]["properties"]["kind"]["enum"] == ["channel", "supergroup"]
    assert "refresh_chats" in schemas["AgentSyncOut"]["properties"]


def test_what_the_agent_sends_for_a_list_has_only_the_fields_the_api_accepts() -> None:
    import inspect

    source = inspect.getsource(ApiClient.put_chats)
    schemas = document()["components"]["schemas"]

    for field in schemas["AvailableChatIn"]["properties"]:
        assert f'"{field}"' in source
    assert set(schemas["AvailableChatsIn"]["properties"]) == {"chats"}
