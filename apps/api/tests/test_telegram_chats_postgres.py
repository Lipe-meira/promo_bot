"""Channels the connected Telegram account can read: the list reported by the paired PC, the three
states the panel tells apart, the refresh request and the isolation between workspaces. Against an
ephemeral PostgreSQL built by the real migrations; the "PC" is plain HTTP calls with synthetic
data, nothing talks to Telegram.

Run explicitly: `pytest -m postgres` with `PROMO_API_TEST_DATABASE_URL`.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.conftest import TokenFactory
from tests.test_api_postgres import ALICE, BOB, auth, create_workspace, invite
from tests.test_local_agent_postgres import execute, new_code, pair, sync

pytestmark = pytest.mark.postgres

OFFERS = {"chat_id": "-1001000000001", "title": "Ofertas Tech", "kind": "channel", "private": False}
HOUSE = {
    "chat_id": "-1001000000002",
    "title": "casa de testes",
    "kind": "supergroup",
    "private": True,
}
ALPHA = {"chat_id": "-1001000000003", "title": "Alfa", "kind": "channel", "private": True}


class Owner:
    """A signed-in owner, his workspace and (once paired) the agent on his PC."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        engine: AsyncEngine,
        headers: dict[str, str],
        workspace_id: str,
    ) -> None:
        self.client = client
        self.engine = engine
        self.headers = headers
        self.workspace_id = workspace_id
        self.agent: dict[str, str] = {}

    @property
    def chats_url(self) -> str:
        return f"/v1/workspaces/{self.workspace_id}/telegram-chats"

    @property
    def agent_url(self) -> str:
        return f"/v1/workspaces/{self.workspace_id}/agent"

    async def pair(self) -> None:
        self.agent = await pair(
            self.client, await new_code(self.client, self.agent_url, self.headers)
        )

    async def report(
        self, telegram_state: str | None = "connected", **extra: Any
    ) -> dict[str, Any]:
        body = {} if telegram_state is None else {"telegram_state": telegram_state}
        return await sync(self.client, self.agent, **body, **extra)

    async def push(self, *chats: dict[str, Any]) -> httpx.Response:
        return await self.client.put(
            "/v1/agent/telegram-chats", json={"chats": list(chats)}, headers=self.agent
        )

    async def view(self) -> dict[str, Any]:
        response = await self.client.get(self.chats_url, headers=self.headers)
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        return body

    async def refresh(self) -> httpx.Response:
        return await self.client.post(f"{self.chats_url}/refresh", headers=self.headers)

    async def agent_view(self) -> dict[str, Any]:
        response = await self.client.get(self.agent_url, headers=self.headers)
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        return body

    async def connected(self, *chats: dict[str, Any]) -> None:
        await self.pair()
        await self.report("connected")
        if chats:
            assert (await self.push(*chats)).status_code == 200


async def owner(
    client: httpx.AsyncClient,
    engine: AsyncEngine,
    make_token: TokenFactory,
    who: tuple[str, str] = ALICE,
) -> Owner:
    await invite(engine, who[1])
    headers = auth(make_token, who)
    workspace = await create_workspace(client, headers, name=f"Loja de {who[0]}")
    return Owner(client, engine, headers, workspace["id"])


async def rows(engine: AsyncEngine, query: str) -> list[Any]:
    async with engine.connect() as connection:
        return list((await connection.execute(text(query))).all())


# --- the three states, and the two before an agent can speak ---------------------------------


async def test_without_an_agent_the_panel_is_told_so_and_no_publish_permission_is_claimed(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    alice = await owner(client, engine, make_token)

    body = await alice.view()

    assert body == {
        "workspace_id": alice.workspace_id,
        "connection": "agent_not_paired",
        "chats": [],
        "refreshed_at": None,
        "refresh_pending": False,
        "max_chats": 500,
        "publish_permission": "not_verified",
    }


async def test_a_silent_agent_is_offline_whatever_it_last_said_about_telegram(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    alice = await owner(client, engine, make_token)
    await alice.connected(OFFERS)
    await execute(engine, "UPDATE agents SET last_seen_at = now() - interval '1 minute'")

    chats = await alice.view()
    agent = await alice.agent_view()

    assert chats["connection"] == "agent_offline"
    assert chats["chats"] == []  # an old list is not offered while nobody can vouch for it
    assert (agent["connected"], agent["telegram_state"]) == (False, "unknown")


@pytest.mark.parametrize("state", ["connected", "disconnected", "unreachable"])
async def test_what_the_online_agent_reports_about_telegram_is_what_the_panel_shows(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory, state: str
) -> None:
    alice = await owner(client, engine, make_token)
    await alice.pair()
    await alice.report(state)

    assert (await alice.view())["connection"] == state
    assert (await alice.agent_view())["telegram_state"] == state


async def test_an_agent_that_never_reports_telegram_is_shown_as_not_connected_to_it(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    alice = await owner(client, engine, make_token)
    await alice.pair()
    await alice.report(None)  # an agent from before this feature

    assert (await alice.view())["connection"] == "disconnected"
    assert (await alice.agent_view())["telegram_state"] == "disconnected"


async def test_an_old_agent_report_without_the_field_leaves_the_known_state_alone(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    alice = await owner(client, engine, make_token)
    await alice.connected(OFFERS)

    await alice.report(None)

    assert (await alice.view())["connection"] == "connected"
    assert len((await alice.view())["chats"]) == 1


# --- the list --------------------------------------------------------------------------------


async def test_the_list_is_ordered_by_name_ignoring_case_and_says_what_each_chat_is(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    alice = await owner(client, engine, make_token)
    await alice.connected(OFFERS, HOUSE, ALPHA)

    body = await alice.view()

    assert [chat["title"] for chat in body["chats"]] == ["Alfa", "casa de testes", "Ofertas Tech"]
    assert body["chats"][1] == {
        "chat_id": HOUSE["chat_id"],
        "title": "casa de testes",
        "kind": "supergroup",
        "private": True,
    }
    assert body["connection"] == "connected"
    assert body["refreshed_at"] is not None


async def test_a_new_report_replaces_the_whole_list(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    alice = await owner(client, engine, make_token)
    await alice.connected(OFFERS, HOUSE)

    response = await alice.push(HOUSE, ALPHA)

    assert (response.status_code, response.json()) == (200, {"stored": 2})
    assert [c["chat_id"] for c in (await alice.view())["chats"]] == [
        ALPHA["chat_id"],
        HOUSE["chat_id"],
    ]


async def test_an_empty_report_empties_the_list_and_still_counts_as_a_reading(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    alice = await owner(client, engine, make_token)
    await alice.connected(OFFERS)

    assert (await alice.push()).json() == {"stored": 0}

    body = await alice.view()
    assert body["chats"] == [] and body["refreshed_at"] is not None


@pytest.mark.parametrize("state", [None, "disconnected", "unreachable"])
async def test_a_list_is_refused_unless_the_agent_said_that_telegram_is_connected(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory, state: str | None
) -> None:
    alice = await owner(client, engine, make_token)
    await alice.pair()
    if state is not None:
        await alice.report(state)

    response = await alice.push(OFFERS)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "TELEGRAM_NOT_CONNECTED"
    assert await rows(engine, "SELECT 1 FROM telegram_available_chats") == []


async def test_telling_the_api_that_telegram_is_gone_deletes_the_names_it_kept(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    alice = await owner(client, engine, make_token)
    await alice.connected(OFFERS, HOUSE)

    await alice.report("disconnected")
    await alice.report("connected")  # coming back does not bring them back

    assert await rows(engine, "SELECT 1 FROM telegram_available_chats") == []
    body = await alice.view()
    assert (body["connection"], body["chats"], body["refreshed_at"]) == ("connected", [], None)


async def test_a_telegram_that_cannot_be_reached_also_drops_the_names(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    alice = await owner(client, engine, make_token)
    await alice.connected(OFFERS)

    await alice.report("unreachable")

    assert await rows(engine, "SELECT 1 FROM telegram_available_chats") == []


async def test_an_agent_that_says_the_names_are_stale_drops_them_and_stays_connected(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    # The account on the PC was changed while the agent ran, and the new account's list is slow
    # to come: Telegram stays connected, but the previous account's channels must be gone.
    alice = await owner(client, engine, make_token)
    await alice.connected(OFFERS, HOUSE)
    assert len((await alice.view())["chats"]) == 2

    await alice.report("connected", chats_stale=True)

    assert await rows(engine, "SELECT 1 FROM telegram_available_chats") == []
    body = await alice.view()
    assert (body["connection"], body["chats"], body["refreshed_at"]) == ("connected", [], None)
    assert (await alice.agent_view())["telegram_state"] == "connected"

    # The new account's list, when it arrives, is what the panel lists.
    await alice.report("connected", chats_stale=True)  # still waiting: nothing comes back
    assert (await alice.view())["chats"] == []
    assert (await alice.push(ALPHA)).status_code == 200
    await alice.report("connected")
    body = await alice.view()
    assert [chat["chat_id"] for chat in body["chats"]] == [ALPHA["chat_id"]]
    assert body["refreshed_at"] is not None


async def test_a_report_that_does_not_say_stale_keeps_the_list(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    alice = await owner(client, engine, make_token)
    await alice.connected(OFFERS)

    await alice.report("connected")
    await alice.report("connected", chats_stale=False)

    assert [chat["chat_id"] for chat in (await alice.view())["chats"]] == [OFFERS["chat_id"]]


async def test_stale_names_are_dropped_even_from_a_report_that_says_nothing_about_telegram(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    alice = await owner(client, engine, make_token)
    await alice.connected(OFFERS)

    await alice.report(None, chats_stale=True)

    assert await rows(engine, "SELECT 1 FROM telegram_available_chats") == []
    assert (await alice.agent_view())["telegram_state"] == "connected"  # state left as it was


async def test_a_refresh_asked_before_the_account_changed_is_answered_by_the_new_accounts_list(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    alice = await owner(client, engine, make_token)
    await alice.connected(OFFERS)
    assert (await alice.refresh()).status_code == 200

    reply = await alice.report("connected", chats_stale=True)

    assert reply["refresh_chats"] is True  # the click is still served, by the new account
    assert (await alice.view())["refresh_pending"] is True
    await alice.push(HOUSE)
    assert (await alice.report("connected"))["refresh_chats"] is False


async def test_one_workspaces_stale_report_leaves_the_names_of_another_untouched(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    alice = await owner(client, engine, make_token, ALICE)
    bob = await owner(client, engine, make_token, BOB)
    await alice.connected(OFFERS)
    await bob.connected(ALPHA)

    await alice.report("connected", chats_stale=True)

    assert (await alice.view())["chats"] == []
    assert [c["chat_id"] for c in (await bob.view())["chats"]] == [ALPHA["chat_id"]]


async def test_the_list_comes_back_by_itself_when_the_agent_returns_after_a_silence(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    alice = await owner(client, engine, make_token)
    await alice.connected(OFFERS)
    await execute(engine, "UPDATE agents SET last_seen_at = now() - interval '1 minute'")
    assert (await alice.view())["chats"] == []

    await alice.report("connected")

    assert len((await alice.view())["chats"]) == 1


async def test_pairing_another_pc_or_removing_the_agent_forgets_the_names(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    alice = await owner(client, engine, make_token)
    await alice.connected(OFFERS)

    await alice.pair()  # another PC, possibly another Telegram account
    assert await rows(engine, "SELECT 1 FROM telegram_available_chats") == []
    assert (await alice.agent_view())["telegram_state"] == "unknown"

    await alice.report("connected")
    await alice.push(HOUSE)
    removed = await client.delete(alice.agent_url, headers=alice.headers)
    assert removed.status_code == 200
    assert await rows(engine, "SELECT 1 FROM telegram_available_chats") == []


async def test_a_removed_agent_can_no_longer_report_a_list(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    alice = await owner(client, engine, make_token)
    await alice.connected()
    await client.delete(alice.agent_url, headers=alice.headers)

    response = await alice.push(OFFERS)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "AGENT_TOKEN_INVALID"


async def test_the_database_itself_refuses_a_chat_of_an_unknown_kind_or_a_user_id(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    alice = await owner(client, engine, make_token)
    for chat_id, kind in (("-1001000000009", "user"), ("12345", "channel")):
        with pytest.raises(IntegrityError):
            await execute(
                engine,
                "INSERT INTO telegram_available_chats (workspace_id, chat_id, title, kind, private)"
                f" VALUES ('{alice.workspace_id}', '{chat_id}', 'x', '{kind}', false)",
            )


async def test_a_malformed_list_is_a_validation_error_and_keeps_the_previous_one(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    alice = await owner(client, engine, make_token)
    await alice.connected(OFFERS)

    response = await alice.push({**HOUSE, "chat_id": "@canal"})

    assert response.status_code == 422
    assert [c["chat_id"] for c in (await alice.view())["chats"]] == [OFFERS["chat_id"]]


# --- asking for a new reading ----------------------------------------------------------------


async def test_a_refresh_request_reaches_the_agent_once_and_ends_when_it_reports_the_list(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    alice = await owner(client, engine, make_token)
    await alice.connected(OFFERS)
    assert (await alice.report())["refresh_chats"] is False

    requested = await alice.refresh()

    assert requested.status_code == 200
    assert requested.json()["refresh_pending"] is True
    assert (await alice.refresh()).status_code == 200  # a second click adds nothing
    assert (await alice.report())["refresh_chats"] is True
    assert (await alice.report())["refresh_chats"] is True  # until the list arrives
    await alice.push(OFFERS, HOUSE)
    assert (await alice.report())["refresh_chats"] is False
    assert (await alice.view())["refresh_pending"] is False


async def test_a_refresh_request_expires_instead_of_firing_long_after_the_click(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    alice = await owner(client, engine, make_token)
    await alice.connected(OFFERS)
    await alice.refresh()
    await execute(
        engine, "UPDATE agents SET chats_refresh_requested_at = now() - interval '10 minutes'"
    )

    assert (await alice.report())["refresh_chats"] is False
    assert (await alice.view())["refresh_pending"] is False


@pytest.mark.parametrize(
    ("setup", "code"),
    [
        ("none", "AGENT_NOT_PAIRED"),
        ("silent", "AGENT_OFFLINE"),
        ("disconnected", "TELEGRAM_NOT_CONNECTED"),
    ],
)
async def test_a_refresh_is_refused_while_nobody_can_answer_it(
    client: httpx.AsyncClient,
    engine: AsyncEngine,
    make_token: TokenFactory,
    setup: str,
    code: str,
) -> None:
    alice = await owner(client, engine, make_token)
    if setup != "none":
        await alice.pair()
        await alice.report("connected" if setup == "silent" else "disconnected")
    if setup == "silent":
        await execute(engine, "UPDATE agents SET last_seen_at = now() - interval '1 minute'")

    response = await alice.refresh()

    assert response.status_code == 409
    assert response.json()["error"]["code"] == code
    assert (
        await rows(engine, "SELECT 1 FROM agents WHERE chats_refresh_requested_at IS NOT NULL")
        == []
    )


async def test_a_refresh_is_dropped_if_telegram_goes_away_before_it_is_served(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    alice = await owner(client, engine, make_token)
    await alice.connected(OFFERS)
    await alice.refresh()

    answer = await alice.report("disconnected")

    assert answer["refresh_chats"] is False
    await alice.report("connected")
    assert (await alice.report())["refresh_chats"] is False


async def test_an_agent_saying_goodbye_is_not_handed_a_refresh_to_serve(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    alice = await owner(client, engine, make_token)
    await alice.connected(OFFERS)
    await alice.refresh()

    goodbye = await alice.report(closing=True)

    assert goodbye["refresh_chats"] is False


# --- isolation between workspaces ------------------------------------------------------------


async def test_one_owner_never_sees_or_asks_about_the_channels_of_another(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    alice = await owner(client, engine, make_token, ALICE)
    bob = await owner(client, engine, make_token, BOB)
    await alice.connected(OFFERS, HOUSE)

    peeking = await client.get(alice.chats_url, headers=bob.headers)
    poking = await client.post(f"{alice.chats_url}/refresh", headers=bob.headers)

    for refused in (peeking, poking):
        assert refused.status_code == 404
        assert refused.json()["error"]["code"] == "WORKSPACE_NOT_FOUND"
        assert OFFERS["title"] not in refused.text
    own = await bob.view()
    assert (own["connection"], own["chats"]) == ("agent_not_paired", [])
    assert len((await alice.view())["chats"]) == 2


async def test_an_agent_only_ever_writes_to_its_own_workspace(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    alice = await owner(client, engine, make_token, ALICE)
    bob = await owner(client, engine, make_token, BOB)
    await alice.connected(OFFERS, HOUSE)
    await bob.connected(ALPHA)

    # The same id may exist in both: the key is the workspace and the chat together.
    assert (await bob.push(OFFERS)).status_code == 200

    assert [c["title"] for c in (await alice.view())["chats"]] == ["casa de testes", "Ofertas Tech"]
    assert [c["chat_id"] for c in (await bob.view())["chats"]] == [OFFERS["chat_id"]]
    owners = await rows(
        engine,
        "SELECT workspace_id::text, count(*) FROM telegram_available_chats GROUP BY 1 ORDER BY 2",
    )
    assert {(w, n) for w, n in owners} == {(alice.workspace_id, 2), (bob.workspace_id, 1)}


async def test_a_refresh_asked_by_one_owner_is_never_handed_to_another_owners_agent(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    alice = await owner(client, engine, make_token, ALICE)
    bob = await owner(client, engine, make_token, BOB)
    await alice.connected(OFFERS)
    await bob.connected(ALPHA)

    await alice.refresh()

    assert (await bob.report())["refresh_chats"] is False
    assert (await alice.report())["refresh_chats"] is True
    assert (await bob.view())["refresh_pending"] is False


async def test_a_disconnected_telegram_of_one_workspace_leaves_the_other_untouched(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    alice = await owner(client, engine, make_token, ALICE)
    bob = await owner(client, engine, make_token, BOB)
    await alice.connected(OFFERS)
    await bob.connected(ALPHA)

    await alice.report("disconnected")

    assert (await alice.view())["chats"] == []
    assert [c["chat_id"] for c in (await bob.view())["chats"]] == [ALPHA["chat_id"]]


async def test_the_token_of_one_agent_cannot_replace_the_list_of_another_workspace(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    alice = await owner(client, engine, make_token, ALICE)
    bob = await owner(client, engine, make_token, BOB)
    await alice.connected(OFFERS)
    await bob.connected()

    # There is nowhere to say "for another workspace": the token alone decides. Extra fields,
    # such as a workspace id, are refused rather than ignored.
    response = await client.put(
        "/v1/agent/telegram-chats",
        json={"chats": [], "workspace_id": alice.workspace_id},
        headers=bob.agent,
    )

    assert response.status_code == 422
    assert len((await alice.view())["chats"]) == 1


# --- the manual registry keeps working, with or without the list -----------------------------


async def test_the_manual_registry_does_not_depend_on_the_list_or_on_telegram(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    alice = await owner(client, engine, make_token)
    base = f"/v1/workspaces/{alice.workspace_id}/telegram-channels"

    typed = await client.post(
        f"{base}/sources", json={"chat_id": "-1001000000777"}, headers=alice.headers
    )
    await alice.connected(OFFERS)
    picked = await client.post(
        f"{base}/sources", json={"chat_id": OFFERS["chat_id"]}, headers=alice.headers
    )
    destination = await client.put(
        f"{base}/destination", json={"chat_id": HOUSE["chat_id"]}, headers=alice.headers
    )

    assert (typed.status_code, picked.status_code, destination.status_code) == (201, 201, 200)
    body = destination.json()
    assert body["access_status"] == "not_verified"
    assert [s["chat_id"] for s in body["sources"]] == ["-1001000000777", OFFERS["chat_id"]]


# --- the workspace status tells the same story as the agent card -----------------------------


async def status_of(who: Owner) -> dict[str, Any]:
    response = await who.client.get(
        f"/v1/workspaces/{who.workspace_id}/status", headers=who.headers
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def test_the_status_says_telegram_is_not_connected_while_no_agent_is_paired(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    alice = await owner(client, engine, make_token)

    telegram = (await status_of(alice))["telegram"]

    assert telegram["state"] == "not_connected"
    assert telegram["last_heartbeat_at"] is None
    assert "agente" in telegram["reason"]


@pytest.mark.parametrize(
    ("reported", "shown"),
    [("connected", "connected"), ("disconnected", "not_connected"), ("unreachable", "unknown")],
)
async def test_the_status_follows_what_the_online_agent_reports_about_telegram(
    client: httpx.AsyncClient,
    engine: AsyncEngine,
    make_token: TokenFactory,
    reported: str,
    shown: str,
) -> None:
    alice = await owner(client, engine, make_token)
    await alice.pair()
    await alice.report(reported)

    body = await status_of(alice)
    agent = await alice.agent_view()

    assert body["telegram"]["state"] == shown
    assert body["telegram"]["last_heartbeat_at"] == agent["last_seen_at"] is not None
    assert body["operational"] is False  # a connected account does not mean a running bot


async def test_the_status_never_calls_a_silent_agents_telegram_connected_or_disconnected(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    alice = await owner(client, engine, make_token)
    await alice.connected(OFFERS)
    await execute(engine, "UPDATE agents SET last_seen_at = now() - interval '1 minute'")

    telegram = (await status_of(alice))["telegram"]

    assert telegram["state"] == "unknown"
    assert telegram["last_heartbeat_at"] is None


async def test_one_owners_agent_never_shows_up_in_the_status_of_another(
    client: httpx.AsyncClient, engine: AsyncEngine, make_token: TokenFactory
) -> None:
    alice = await owner(client, engine, make_token)
    bob = await owner(client, engine, make_token, BOB)
    await alice.connected(OFFERS)

    assert (await status_of(alice))["telegram"]["state"] == "connected"
    assert (await status_of(bob))["telegram"]["state"] == "not_connected"
    outsider = await client.get(f"/v1/workspaces/{alice.workspace_id}/status", headers=bob.headers)
    assert outsider.status_code == 404
