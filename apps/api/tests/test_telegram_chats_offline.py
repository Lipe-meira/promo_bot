"""The list of channels the paired PC reports: contract, validation and body bound, with no
database. What needs rows (isolation, replacement, states) is in `test_telegram_chats_postgres.py`.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from promo_api.limits import MAX_BODY_BYTES
from promo_api.schemas import MAX_AVAILABLE_CHATS, AgentSync, AvailableChatsIn

CHAT = {"chat_id": "-1001000000001", "title": "Ofertas", "kind": "channel", "private": False}


def parse(*chats: dict[str, Any]) -> AvailableChatsIn:
    return AvailableChatsIn.model_validate({"chats": list(chats)})


def test_a_well_formed_report_is_accepted() -> None:
    report = parse(
        CHAT, {**CHAT, "chat_id": "-1001000000002", "kind": "supergroup", "private": True}
    )

    assert [chat.chat_id for chat in report.chats] == ["-1001000000001", "-1001000000002"]
    assert report.chats[1].private is True


@pytest.mark.parametrize(
    "bad",
    [
        {"chat_id": "123456"},  # a user or a basic group
        {"chat_id": "-12345"},  # a basic group: not the shape the registry accepts
        {"chat_id": "@canal"},
        {"chat_id": "-1000000000001"},
        {"title": ""},
        {"title": "   "},
        {"title": "x" * 65},
        {"kind": "user"},
        {"kind": "group"},
        {"private": "false"},
        {"private": None},
        {"extra": "field"},
    ],
)
def test_a_malformed_chat_is_refused(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        parse({**CHAT, **bad})


def test_titles_lose_control_characters_and_odd_spacing_but_keep_emoji() -> None:
    chat = parse({**CHAT, "title": "  Promo\u202e\n  Tech\x00 👨‍💻  "}).chats[0]

    # No bidi override, no control character, whitespace collapsed; the joiner of an emoji stays.
    assert chat.title == "Promo Tech 👨‍💻"


def test_a_title_that_is_only_control_characters_is_refused() -> None:
    with pytest.raises(ValidationError):
        parse({**CHAT, "title": "\x00\u202e\n"})


def test_the_number_of_chats_is_bounded() -> None:
    many = [{**CHAT, "chat_id": f"-100{1_000_000_000 + n}"} for n in range(MAX_AVAILABLE_CHATS)]
    assert len(parse(*many).chats) == MAX_AVAILABLE_CHATS
    with pytest.raises(ValidationError):
        parse(*many, {**CHAT, "chat_id": "-1009999999999"})


def test_the_same_chat_twice_is_refused() -> None:
    with pytest.raises(ValidationError):
        parse(CHAT, {**CHAT, "title": "Outro nome"})


def test_the_report_of_the_agent_accepts_the_telegram_state_and_nothing_else_new() -> None:
    assert AgentSync.model_validate({"process_state": "stopped"}).telegram_state is None
    for state in ("connected", "disconnected", "unreachable"):
        assert (
            AgentSync.model_validate(
                {"process_state": "stopped", "telegram_state": state}
            ).telegram_state
            == state
        )
    for bad in ("unknown", "CONNECTED", "", 1):
        with pytest.raises(ValidationError):
            AgentSync.model_validate({"process_state": "stopped", "telegram_state": bad})
    with pytest.raises(ValidationError):
        AgentSync.model_validate({"process_state": "stopped", "session": "x"})


def test_the_report_may_say_that_the_names_held_are_stale_and_only_with_a_real_boolean() -> None:
    assert AgentSync.model_validate({"process_state": "stopped"}).chats_stale is False
    assert (
        AgentSync.model_validate({"process_state": "stopped", "chats_stale": True}).chats_stale
        is True
    )
    for bad in ("yes", "true", 1, 0, [True], None):
        with pytest.raises(ValidationError):
            AgentSync.model_validate({"process_state": "stopped", "chats_stale": bad})


# --- the route of the agent: its own token, a bound larger than the usual one ----------------

PATH = "/v1/agent/telegram-chats"
BIG = {
    "chats": [
        {**CHAT, "title": "a" * 64, "chat_id": f"-100{1_000_000_000 + n}"} for n in range(160)
    ]
}


async def test_the_agent_route_refuses_anything_but_an_agent_token(
    offline_client: httpx.AsyncClient,
) -> None:
    for headers in ({}, {"Authorization": "Bearer not-an-agent-token"}):
        response = await offline_client.put(PATH, json={"chats": []}, headers=headers)

        assert response.status_code == 401
        assert response.json()["error"]["code"] == "AGENT_TOKEN_INVALID"


async def test_a_realistic_list_is_over_the_usual_bound_but_under_the_one_of_this_route(
    offline_client: httpx.AsyncClient,
) -> None:
    import json

    body = json.dumps(BIG).encode()
    assert MAX_BODY_BYTES < len(body)

    # Not "too large": it gets as far as the token check (no database is reached).
    response = await offline_client.put(
        PATH, content=body, headers={"Content-Type": "application/json"}
    )

    assert response.status_code == 401


async def test_the_route_still_has_a_bound_and_the_others_keep_the_usual_one(
    offline_client: httpx.AsyncClient,
) -> None:
    huge = b'{"chats":[],"padding":"' + b"a" * (300 * 1024) + b'"}'

    refused = await offline_client.put(
        PATH, content=huge, headers={"Content-Type": "application/json"}
    )
    other = await offline_client.post(
        "/v1/agent/sync",
        content=b'{"process_state":"stopped","padding":"' + b"a" * (MAX_BODY_BYTES + 1) + b'"}',
        headers={"Content-Type": "application/json"},
    )

    assert refused.status_code == 413
    assert other.status_code == 413
