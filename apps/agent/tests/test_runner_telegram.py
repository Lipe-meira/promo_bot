"""How the loop treats the Telegram connection: it reports what the watcher concluded and delivers
the channel list, but never lets any of it get between the panel and the process."""

from __future__ import annotations

import pytest

from promo_agent.client import Command, NotPaired, RateLimited, SyncReply, Unreachable
from promo_agent.runner import Runner
from promo_agent.telegram_monitor import Reading
from promo_agent.telegram_port import Chat
from tests.test_runner import FakeSupervisor

CHATS = [Chat("-1001000000001", "Ofertas", "channel", False)]


class TelegramClient:
    def __init__(self) -> None:
        self.reports: list[tuple[str, str | None]] = []
        self.stale: list[bool] = []
        self.command: Command | None = None
        self.refresh = False
        self.sent: list[list[Chat]] = []
        self.answers: list[str | Exception] = []
        self.order: list[str] = []

    def sync(
        self,
        state: str,
        completed_command_id: int | None = None,
        last_event: str | None = None,
        closing: bool = False,
        telegram_state: str | None = None,
        chats_stale: bool = False,
    ) -> SyncReply:
        self.order.append("sync")
        self.reports.append((state, telegram_state))
        self.stale.append(chats_stale)
        return SyncReply(self.command, 3.0, self.refresh)

    def put_chats(self, chats: list[Chat]) -> str:
        self.order.append("put")
        self.sent.append(chats)
        answer = self.answers.pop(0) if self.answers else "stored"
        if isinstance(answer, Exception):
            raise answer
        return answer


class FakeMonitor:
    def __init__(self) -> None:
        self.state: str | None = "connected"
        self.reading: Reading | None = None
        self.refreshes = 0
        self.chats_stale = False
        self.outcomes: list[bool] = []  # `stored` of each delivery

    def pending(self) -> Reading | None:
        return self.reading

    def delivered(self, reading: Reading, *, stored: bool = True) -> None:
        self.outcomes.append(stored)
        if self.reading is reading:
            self.reading = None
            self.chats_stale = self.chats_stale and not stored

    def request_refresh(self) -> None:
        self.refreshes += 1


@pytest.fixture
def client() -> TelegramClient:
    return TelegramClient()


@pytest.fixture
def monitor() -> FakeMonitor:
    return FakeMonitor()


@pytest.fixture
def logs() -> list[str]:
    return []


@pytest.fixture
def runner(
    client: TelegramClient, monitor: FakeMonitor, logs: list[str]
) -> tuple[Runner, FakeSupervisor]:
    supervisor = FakeSupervisor()
    return Runner(client, supervisor, log=logs.append, telegram=monitor), supervisor


def test_every_report_says_how_telegram_is(
    runner: tuple[Runner, FakeSupervisor], client: TelegramClient, monitor: FakeMonitor
) -> None:
    loop, _ = runner
    loop.step()
    monitor.state = "unreachable"
    loop.step()
    monitor.state = None  # the watcher has not concluded yet: nothing is claimed
    loop.step()

    assert client.reports == [
        ("stopped", "connected"),
        ("stopped", "unreachable"),
        ("stopped", None),
    ]


def test_a_reading_is_delivered_after_the_report_and_only_once(
    runner: tuple[Runner, FakeSupervisor], client: TelegramClient, monitor: FakeMonitor
) -> None:
    loop, _ = runner
    monitor.reading = Reading(CHATS)

    loop.step()
    loop.step()

    assert client.sent == [CHATS]
    assert client.order == ["sync", "put", "sync"]  # the state is told before the list


def test_nothing_is_delivered_while_telegram_is_not_connected(
    runner: tuple[Runner, FakeSupervisor], client: TelegramClient, monitor: FakeMonitor
) -> None:
    loop, _ = runner
    monitor.reading = Reading(CHATS)
    monitor.state = "unreachable"

    loop.step()

    assert client.sent == []


def test_a_list_the_api_is_not_yet_ready_for_is_kept_and_sent_again(
    runner: tuple[Runner, FakeSupervisor], client: TelegramClient, monitor: FakeMonitor
) -> None:
    loop, _ = runner
    monitor.reading = Reading(CHATS)
    client.answers = ["not_connected", "stored"]

    loop.step()
    assert monitor.reading is not None
    loop.step()

    assert len(client.sent) == 2 and monitor.reading is None


def test_a_list_the_api_refuses_as_invalid_is_dropped_and_said_once(
    runner: tuple[Runner, FakeSupervisor],
    client: TelegramClient,
    monitor: FakeMonitor,
    logs: list[str],
) -> None:
    loop, _ = runner
    monitor.reading = Reading(CHATS)
    client.answers = ["invalid"]

    loop.step()
    loop.step()

    assert len(client.sent) == 1 and monitor.reading is None
    assert sum("recusou" in line for line in logs) == 1
    assert monitor.outcomes == [False]  # refused is not stored: the old names stay out


def test_every_report_says_whether_the_names_on_the_server_may_be_of_another_account(
    runner: tuple[Runner, FakeSupervisor], client: TelegramClient, monitor: FakeMonitor
) -> None:
    loop, _ = runner
    monitor.chats_stale = True  # the account changed and its list has not arrived
    loop.step()
    loop.step()
    monitor.reading = Reading(CHATS)
    loop.step()  # told stale, then the list goes: in this order, never the other way round
    loop.step()

    assert client.stale == [True, True, True, False]
    assert client.order == ["sync", "sync", "sync", "put", "sync"]
    assert monitor.outcomes == [True]


def test_the_panels_request_for_a_new_reading_reaches_the_watcher(
    runner: tuple[Runner, FakeSupervisor], client: TelegramClient, monitor: FakeMonitor
) -> None:
    loop, _ = runner
    loop.step()
    assert monitor.refreshes == 0

    client.refresh = True
    loop.step()

    assert monitor.refreshes == 1


def test_a_failed_delivery_never_delays_a_command_of_the_same_exchange(
    runner: tuple[Runner, FakeSupervisor], client: TelegramClient, monitor: FakeMonitor
) -> None:
    loop, supervisor = runner
    client.command = Command(5, "start")
    monitor.reading = Reading(CHATS)
    client.answers = [Unreachable("synthetic")]

    loop.step()  # must not raise

    assert supervisor.starts == 1 and monitor.reading is not None


def test_a_command_is_served_before_the_list_even_when_the_delivery_ends_the_step(
    runner: tuple[Runner, FakeSupervisor], client: TelegramClient, monitor: FakeMonitor
) -> None:
    loop, supervisor = runner
    client.command = Command(6, "start")
    monitor.reading = Reading(CHATS)
    client.answers = [RateLimited(20)]

    with pytest.raises(RateLimited):
        loop.step()

    assert supervisor.starts == 1  # the click of the panel did not wait for the channel list
    assert client.order == ["sync", "put"]


def test_a_revoked_pairing_or_a_limit_during_delivery_is_still_seen_by_the_loop(
    runner: tuple[Runner, FakeSupervisor], client: TelegramClient, monitor: FakeMonitor
) -> None:
    loop, _ = runner
    monitor.reading = Reading(CHATS)
    client.answers = [NotPaired()]
    with pytest.raises(NotPaired):
        loop.step()

    client.answers = [RateLimited(20)]
    with pytest.raises(RateLimited):
        loop.step()


def test_telegram_in_any_state_does_not_change_what_a_stop_does(
    runner: tuple[Runner, FakeSupervisor], client: TelegramClient, monitor: FakeMonitor
) -> None:
    loop, supervisor = runner
    for state in ("connected", "disconnected", "unreachable", None):
        monitor.state = state
        supervisor.state = "running"
        client.command = Command(100 + len(client.reports), "stop")

        loop.step()

        assert supervisor.state == "stopped"


def test_without_a_watcher_the_report_has_no_telegram_field_at_all() -> None:
    seen: list[dict[str, object]] = []

    class Plain:
        def sync(self, state: str, *args: object, **kwargs: object) -> SyncReply:
            seen.append(dict(kwargs))
            return SyncReply(None, 3.0)

    Runner(Plain(), FakeSupervisor(), log=lambda _: None).step()  # type: ignore[arg-type]

    assert seen == [{}]
