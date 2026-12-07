"""What leaves the PC and what stays in it: the token is sent only to the paired API, never in
clear over a network, and is never stored readable."""

from __future__ import annotations

from pathlib import Path

import pytest

from promo_agent.client import (
    ApiClient,
    BadPairingCode,
    NotPaired,
    RateLimited,
    Unreachable,
    api_origin,
)
from promo_agent.credentials import Pairing, forget, load, save
from promo_agent.telegram_port import Chat
from tests.conftest import TOKEN, WORKSPACE_ID, FakeApi


@pytest.mark.parametrize(
    "url",
    [
        "https://promo.example.test",
        "https://promo.example.test/",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
    ],
)
def test_https_or_this_pc_only(url: str) -> None:
    assert api_origin(url) == url.rstrip("/")


@pytest.mark.parametrize(
    "url",
    [
        "http://promo.example.test",
        "ftp://promo.example.test",
        "https://user:secret@promo.example.test",
        "https://promo.example.test/v1",
        "https://promo.example.test?x=1",
        "promo.example.test",
        "",
    ],
)
def test_other_addresses_are_refused(url: str) -> None:
    with pytest.raises(ValueError):
        api_origin(url)


def test_pairing_returns_the_token(api: FakeApi) -> None:
    token, workspace_id = ApiClient(api.url).pair("ABCD-EFGH-JKMN")

    assert (token, workspace_id) == (TOKEN, WORKSPACE_ID)
    assert api.pairings == [{"code": "ABCD-EFGH-JKMN"}]


def test_a_wrong_code_is_said_to_be_wrong(api: FakeApi) -> None:
    with pytest.raises(BadPairingCode):
        ApiClient(api.url).pair("ZZZZ-ZZZZ-ZZZZ")


def test_the_report_of_an_agent_without_telegram_carries_only_the_process_state(
    api: FakeApi,
) -> None:
    api.command = {"id": 4, "action": "start"}

    reply = ApiClient(api.url, TOKEN).sync("stopped")

    assert reply.command is not None and (reply.command.id, reply.command.action) == (4, "start")
    assert api.reports == [
        {
            "process_state": "stopped",
            "completed_command_id": None,
            "last_event": None,
            "closing": False,
        }
    ]


def test_anything_but_start_and_stop_is_ignored(api: FakeApi) -> None:
    api.command = {"id": 4, "action": "run", "program": "calc.exe"}

    assert ApiClient(api.url, TOKEN).sync("stopped").command is None


def test_a_revoked_token_is_not_the_same_as_no_network(api: FakeApi) -> None:
    with pytest.raises(NotPaired):
        ApiClient(api.url, "pbagent_old").sync("stopped")
    api.status = 503
    with pytest.raises(Unreachable):
        ApiClient(api.url, TOKEN).sync("stopped")
    with pytest.raises(Unreachable):
        ApiClient("http://127.0.0.1:1", TOKEN, timeout=1).sync("stopped")


@pytest.mark.parametrize(
    "answer",
    [
        b"this is not HTTP\r\n\r\n",
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n40\r\n{",
    ],
    ids=["not-http", "cut-in-the-middle"],
)
def test_a_broken_answer_is_no_answer(api: FakeApi, answer: bytes) -> None:
    api.raw_answer = answer

    with pytest.raises(Unreachable):
        ApiClient(api.url, TOKEN).sync("stopped")


def test_a_redirect_is_not_followed_with_the_token(api: FakeApi, other_api: FakeApi) -> None:
    api.redirect_to = other_api.url

    with pytest.raises(Unreachable):
        ApiClient(api.url, TOKEN).sync("stopped")

    assert other_api.authorizations == []


def test_the_token_is_stored_encrypted_for_this_windows_user(tmp_path: Path) -> None:
    pairing = Pairing("https://promo.example.test", WORKSPACE_ID, TOKEN)

    save(tmp_path, pairing)
    written = b"".join(path.read_bytes() for path in tmp_path.rglob("*") if path.is_file())

    assert TOKEN.encode() not in written
    assert load(tmp_path) == pairing
    assert TOKEN not in repr(pairing)
    forget(tmp_path)
    assert load(tmp_path) is None
    forget(tmp_path)


# --- the Telegram connection: what is said, what is listed, what never leaves ----------------

CHATS = [
    Chat("-1001000000001", "Ofertas", "channel", False),
    Chat("-1001000000002", "Casa", "supergroup", True),
]


@pytest.mark.parametrize("state", ["connected", "disconnected", "unreachable"])
def test_the_report_can_say_how_telegram_is_and_nothing_more(api: FakeApi, state: str) -> None:
    ApiClient(api.url, TOKEN).sync("running", telegram_state=state)

    assert api.reports == [
        {
            "process_state": "running",
            "completed_command_id": None,
            "last_event": None,
            "closing": False,
            "telegram_state": state,
        }
    ]


def test_the_report_says_the_names_held_by_the_api_are_stale_only_when_they_are(
    api: FakeApi,
) -> None:
    client = ApiClient(api.url, TOKEN)

    client.sync("running", telegram_state="connected", chats_stale=True)
    client.sync("running", telegram_state="connected", chats_stale=False)
    client.sync("running", telegram_state="connected")

    assert [r.get("chats_stale", "absent") for r in api.reports] == [True, "absent", "absent"]


def test_the_reply_says_whether_the_owner_asked_for_a_new_reading(api: FakeApi) -> None:
    client = ApiClient(api.url, TOKEN)
    assert client.sync("stopped").refresh_chats is False

    api.refresh_chats = True

    assert client.sync("stopped").refresh_chats is True


def test_an_old_api_that_does_not_know_the_field_means_no_request(api: FakeApi) -> None:
    api.refresh_chats = False  # absent or false: the same to the agent
    assert ApiClient(api.url, TOKEN).sync("stopped").refresh_chats is False
    for odd in ("yes", 1, "true", [True]):  # only a JSON true is a request
        api.refresh_chats = odd
        assert ApiClient(api.url, TOKEN).sync("stopped").refresh_chats is False, odd


def test_a_list_is_sent_with_ids_names_kinds_and_privacy_only(api: FakeApi) -> None:
    outcome = ApiClient(api.url, TOKEN).put_chats(CHATS)

    assert outcome == "stored"
    assert api.chat_lists == [
        {
            "chats": [
                {
                    "chat_id": "-1001000000001",
                    "title": "Ofertas",
                    "kind": "channel",
                    "private": False,
                },
                {
                    "chat_id": "-1001000000002",
                    "title": "Casa",
                    "kind": "supergroup",
                    "private": True,
                },
            ]
        }
    ]
    assert api.authorizations == [f"Bearer {TOKEN}"]


def test_names_with_accents_and_emoji_travel_as_utf8(api: FakeApi) -> None:
    ApiClient(api.url, TOKEN).put_chats([Chat("-1001000000003", "Promoção 🔥", "channel", False)])

    assert api.chat_lists[0]["chats"][0]["title"] == "Promoção 🔥"


@pytest.mark.parametrize(
    ("status", "outcome"), [(409, "not_connected"), (422, "invalid")], ids=["409", "422"]
)
def test_a_refused_list_is_told_apart_from_a_failure(
    api: FakeApi, status: int, outcome: str
) -> None:
    api.chats_answer = (status, {"error": {"code": "X", "message": "x"}})

    assert ApiClient(api.url, TOKEN).put_chats(CHATS) == outcome


def test_a_list_failure_or_revocation_is_reported_like_any_other_call(api: FakeApi) -> None:
    with pytest.raises(NotPaired):
        ApiClient(api.url, "pbagent_old").put_chats(CHATS)
    api.chats_answer = (503, {})
    with pytest.raises(Unreachable):
        ApiClient(api.url, TOKEN).put_chats(CHATS)
    api.status = 429
    with pytest.raises(RateLimited):
        ApiClient(api.url, TOKEN).put_chats(CHATS)


def test_a_redirect_of_the_list_is_not_followed_with_the_token(
    api: FakeApi, other_api: FakeApi
) -> None:
    api.redirect_to = other_api.url

    with pytest.raises(Unreachable):
        ApiClient(api.url, TOKEN).put_chats(CHATS)

    assert other_api.authorizations == [] and other_api.raw_bodies == []
