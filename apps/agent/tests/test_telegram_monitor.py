"""The background watcher of the Telegram session on this PC. Telegram is simulated; time is a
number the test moves. A failure here must never reach the process the panel starts and stops."""

from __future__ import annotations

from pathlib import Path

import pytest

from promo_agent import telegram_store
from promo_agent.telegram_monitor import TelegramMonitor
from promo_agent.telegram_port import Chat, QrOutcome, TelegramBusy, TelegramUnreachable
from promo_agent.telegram_store import TelegramAccount

ACCOUNT = TelegramAccount(1234567, "0123456789abcdef0123456789abcdef", "1BVts-synthetic-one")
OTHER = TelegramAccount(1234567, "0123456789abcdef0123456789abcdef", "1BVts-synthetic-two")
OFFERS = Chat("-1001000000001", "Ofertas", "channel", False)
HOUSE = Chat("-1001000000002", "Casa de testes", "supergroup", True)


class FakePort:
    def __init__(self, account: TelegramAccount) -> None:
        self.account = account
        self.authorized = True
        self.error: Exception | None = None
        self.list_error: Exception | None = None
        self.chats = [OFFERS, HOUSE]
        self.checks = 0
        self.lists = 0
        self.closed = False

    def check(self) -> bool:
        self.checks += 1
        if self.error is not None:
            raise self.error
        return self.authorized

    def list_chats(self) -> list[Chat]:
        self.lists += 1
        if self.list_error is not None:
            raise self.list_error
        return list(self.chats)

    def close(self) -> None:
        self.closed = True

    # Login half of the interface: never used by the monitor.
    def qr_start(self) -> str:
        raise AssertionError("the monitor never logs in")

    def qr_wait(self, seconds: float) -> QrOutcome:
        raise AssertionError("the monitor never logs in")

    def qr_refresh(self) -> str:
        raise AssertionError("the monitor never logs in")

    def submit_password(self, password: str) -> str:  # type: ignore[override]
        raise AssertionError("the monitor never logs in")

    def session(self) -> str:
        raise AssertionError("the monitor never exports the session")

    def log_out(self) -> None:
        raise AssertionError("the monitor never logs out")


class Harness:
    def __init__(self, tmp_path: Path) -> None:
        self.state_dir = tmp_path
        self.now = 1000.0
        self.ports: list[FakePort] = []
        self.logs: list[str] = []
        #: Given to the next port that is opened: the new account's list is slow to come.
        self.next_list_error: Exception | None = None
        self.monitor = TelegramMonitor(
            tmp_path,
            self.connect,
            log=self.logs.append,
            clock=lambda: self.now,
            interval=30.0,
            chats_every=600.0,
        )

    def connect(self, account: TelegramAccount) -> FakePort:
        port = FakePort(account)
        port.list_error, self.next_list_error = self.next_list_error, None
        self.ports.append(port)
        return port

    @property
    def port(self) -> FakePort:
        return self.ports[-1]

    def cycle(self, advance: float = 30.0) -> None:
        self.now += advance
        self.monitor.cycle()


@pytest.fixture
def h(tmp_path: Path) -> Harness:
    return Harness(tmp_path)


def test_without_a_stored_session_telegram_is_disconnected_from_the_start(h: Harness) -> None:
    assert h.monitor.state == "disconnected"  # known at once, before any cycle

    h.cycle()

    assert h.monitor.state == "disconnected"
    assert h.ports == [] and h.monitor.pending() is None


def test_with_a_stored_session_the_state_is_unknown_until_telegram_answers(
    h: Harness,
) -> None:
    telegram_store.save(h.state_dir, ACCOUNT)
    fresh = TelegramMonitor(h.state_dir, h.connect, log=h.logs.append, clock=lambda: 0.0)

    assert fresh.state is None  # not reported: better silent than wrong


def test_an_accepted_session_is_connected_and_its_channels_are_read_once(h: Harness) -> None:
    telegram_store.save(h.state_dir, ACCOUNT)

    h.cycle()

    assert h.monitor.state == "connected"
    reading = h.monitor.pending()
    assert reading is not None and reading.chats == [OFFERS, HOUSE]
    h.monitor.delivered(reading)
    assert h.monitor.pending() is None
    h.cycle()
    h.cycle()
    assert (h.port.checks, h.port.lists) == (3, 1)  # state is checked, channels are not re-read


def test_the_session_string_is_given_to_telegram_and_nowhere_else(h: Harness) -> None:
    telegram_store.save(h.state_dir, ACCOUNT)

    h.cycle()

    assert h.port.account == ACCOUNT
    assert ACCOUNT.session not in " ".join(h.logs) and ACCOUNT.api_hash not in " ".join(h.logs)


def test_a_panel_request_reads_the_channels_again_at_once(h: Harness) -> None:
    telegram_store.save(h.state_dir, ACCOUNT)
    h.cycle()
    h.monitor.delivered(h.monitor.pending())  # type: ignore[arg-type]
    h.port.chats = [HOUSE]

    h.monitor.request_refresh()
    h.cycle(advance=1.0)

    reading = h.monitor.pending()
    assert reading is not None and reading.chats == [HOUSE]


def test_the_channels_are_also_read_again_after_a_long_time(h: Harness) -> None:
    telegram_store.save(h.state_dir, ACCOUNT)
    h.cycle()
    h.monitor.delivered(h.monitor.pending())  # type: ignore[arg-type]

    h.cycle(advance=599.0)
    assert h.port.lists == 1
    h.cycle(advance=2.0)

    assert h.port.lists == 2 and h.monitor.pending() is not None


def test_a_reading_not_yet_delivered_is_replaced_by_a_newer_one_not_duplicated(h: Harness) -> None:
    telegram_store.save(h.state_dir, ACCOUNT)
    h.cycle()
    first = h.monitor.pending()
    h.port.chats = [OFFERS]
    h.monitor.request_refresh()

    h.cycle(advance=1.0)

    second = h.monitor.pending()
    assert second is not None and second is not first and second.chats == [OFFERS]
    h.monitor.delivered(first)  # type: ignore[arg-type]  # delivering the old one keeps the new
    assert h.monitor.pending() is second


def test_a_session_that_telegram_no_longer_accepts_is_disconnected_and_forgets_the_channels(
    h: Harness,
) -> None:
    telegram_store.save(h.state_dir, ACCOUNT)
    h.cycle()
    h.port.authorized = False

    h.cycle()

    assert h.monitor.state == "disconnected"
    assert h.monitor.pending() is None
    assert h.port.closed
    assert any("login" in line for line in h.logs)  # tells the owner what to do


def test_a_revoked_session_is_not_tried_again_until_the_file_changes(h: Harness) -> None:
    telegram_store.save(h.state_dir, ACCOUNT)
    h.cycle()
    h.port.authorized = False
    h.cycle()
    ports = len(h.ports)

    h.cycle()
    h.cycle()
    assert len(h.ports) == ports and h.monitor.state == "disconnected"

    telegram_store.save(h.state_dir, OTHER)  # a new login on this PC
    h.cycle()
    assert len(h.ports) == ports + 1 and h.monitor.state == "connected"


def test_telegram_out_of_reach_is_unreachable_not_disconnected_and_recovers(h: Harness) -> None:
    telegram_store.save(h.state_dir, ACCOUNT)
    h.cycle()
    h.monitor.delivered(h.monitor.pending())  # type: ignore[arg-type]
    h.port.error = TelegramUnreachable()

    h.cycle()
    assert h.monitor.state == "unreachable"
    assert h.monitor.pending() is None

    h.port.error = None
    h.cycle()
    # Back: the server dropped the names when told "unreachable", so they are sent again.
    assert h.monitor.state == "connected" and h.monitor.pending() is not None


def test_failing_to_list_does_not_drop_the_connection_and_waits_before_trying_again(
    h: Harness,
) -> None:
    telegram_store.save(h.state_dir, ACCOUNT)
    h.cycle()
    h.monitor.delivered(h.monitor.pending())  # type: ignore[arg-type]
    h.monitor.request_refresh()
    h.port.list_error = TelegramBusy(120)

    h.cycle(advance=1.0)
    assert h.monitor.state == "connected" and h.monitor.pending() is None
    lists = h.port.lists
    h.cycle(advance=30.0)
    assert h.port.lists == lists  # Telegram asked for 120 s: not before

    h.port.list_error = None
    h.cycle(advance=100.0)
    assert h.port.lists == lists + 1 and h.monitor.pending() is not None


def test_a_failure_of_telegram_while_listing_is_reported_as_unreachable(h: Harness) -> None:
    telegram_store.save(h.state_dir, ACCOUNT)
    h.cycle()
    h.monitor.delivered(h.monitor.pending())  # type: ignore[arg-type]
    h.monitor.request_refresh()
    h.port.list_error = TelegramUnreachable()

    h.cycle(advance=1.0)

    assert h.monitor.state == "unreachable"


def test_an_unexpected_error_never_kills_the_watcher_and_is_logged_without_details(
    h: Harness,
) -> None:
    telegram_store.save(h.state_dir, ACCOUNT)
    h.cycle()
    h.port.error = RuntimeError(f"boom {ACCOUNT.session}")

    h.cycle()  # must not raise

    assert h.monitor.state == "unreachable"
    assert ACCOUNT.session not in " ".join(h.logs)
    assert any("RuntimeError" in line for line in h.logs)


def test_a_new_login_while_the_agent_runs_is_picked_up_and_the_old_port_closed(h: Harness) -> None:
    telegram_store.save(h.state_dir, ACCOUNT)
    h.cycle()
    old = h.port

    telegram_store.save(h.state_dir, OTHER)
    h.cycle()

    assert old.closed and h.port is not old and h.port.account == OTHER
    assert h.monitor.pending() is not None  # the new account's channels, not the old ones


def test_logging_out_removes_the_session_and_the_state_follows(h: Harness) -> None:
    telegram_store.save(h.state_dir, ACCOUNT)
    h.cycle()
    telegram_store.forget(h.state_dir)

    h.cycle()

    assert h.monitor.state == "disconnected" and h.port.closed
    assert h.monitor.pending() is None


def test_a_session_file_this_user_cannot_open_is_disconnected_with_an_explanation(
    h: Harness,
) -> None:
    (h.state_dir / "telegram.session").write_bytes(b"not for this user")
    h.monitor = TelegramMonitor(h.state_dir, h.connect, log=h.logs.append, clock=lambda: h.now)

    h.cycle()

    assert h.monitor.state == "disconnected"
    assert any("login" in line for line in h.logs)


def test_state_changes_are_logged_once_each_not_every_cycle(h: Harness) -> None:
    telegram_store.save(h.state_dir, ACCOUNT)

    for _ in range(5):
        h.cycle()

    assert sum("conectado" in line.lower() for line in h.logs) == 1


def test_stopping_closes_the_connection(h: Harness) -> None:
    telegram_store.save(h.state_dir, ACCOUNT)
    h.cycle()

    h.monitor.stop()

    assert h.port.closed


# --- the list the API holds must never outlive the account that read it ---------------------------


def test_until_a_list_is_delivered_the_api_may_be_holding_one_of_an_earlier_account(
    h: Harness,
) -> None:
    # An agent that has just started: the account may have been changed while it was stopped.
    assert h.monitor.chats_stale is True

    telegram_store.save(h.state_dir, ACCOUNT)
    h.cycle()
    reading = h.monitor.pending()
    assert reading is not None
    assert h.monitor.chats_stale is True  # read, but not yet in the API

    h.monitor.delivered(reading)

    assert h.monitor.chats_stale is False


def test_a_new_account_marks_the_old_list_stale_at_once_even_if_the_new_one_is_slow(
    h: Harness,
) -> None:
    telegram_store.save(h.state_dir, ACCOUNT)
    h.cycle()
    h.monitor.delivered(h.monitor.pending())  # type: ignore[arg-type]
    assert h.monitor.chats_stale is False

    telegram_store.save(h.state_dir, OTHER)
    h.next_list_error = TelegramBusy(300)  # the new account authenticates, listing must wait
    h.cycle()

    assert h.monitor.state == "connected"  # the account is fine: it is not reported as lost
    assert h.monitor.pending() is None
    assert h.monitor.chats_stale is True
    h.cycle(advance=60.0)  # still waiting: it stays marked, it does not flicker back
    assert h.monitor.pending() is None and h.monitor.chats_stale is True

    h.port.list_error = None
    h.cycle(advance=300.0)
    reading = h.monitor.pending()
    assert reading is not None and h.monitor.chats_stale is True  # read is not delivered
    h.monitor.delivered(reading)
    assert h.monitor.chats_stale is False


def test_a_delivery_for_the_old_account_that_ends_after_the_switch_clears_nothing(
    h: Harness,
) -> None:
    telegram_store.save(h.state_dir, ACCOUNT)
    h.cycle()
    in_flight = h.monitor.pending()  # the loop took it and is sending it to the API
    assert in_flight is not None

    telegram_store.save(h.state_dir, OTHER)
    h.next_list_error = TelegramBusy(300)
    h.cycle()
    h.monitor.delivered(in_flight)  # the request of the old account ends only now

    assert h.monitor.chats_stale is True


def test_a_list_the_api_refused_does_not_count_as_stored(h: Harness) -> None:
    telegram_store.save(h.state_dir, ACCOUNT)
    h.cycle()
    reading = h.monitor.pending()
    assert reading is not None

    h.monitor.delivered(reading, stored=False)

    assert h.monitor.pending() is None  # not sent again: the same list would be refused again
    assert h.monitor.chats_stale is True


def test_losing_the_connection_marks_the_list_stale_because_the_api_drops_it(h: Harness) -> None:
    telegram_store.save(h.state_dir, ACCOUNT)
    h.cycle()
    h.monitor.delivered(h.monitor.pending())  # type: ignore[arg-type]

    h.port.error = TelegramUnreachable()
    h.cycle()

    assert h.monitor.state == "unreachable" and h.monitor.chats_stale is True


def test_a_failed_reading_of_the_same_account_keeps_its_list_valid(h: Harness) -> None:
    telegram_store.save(h.state_dir, ACCOUNT)
    h.cycle()
    h.monitor.delivered(h.monitor.pending())  # type: ignore[arg-type]

    h.port.list_error = TelegramBusy(30)
    h.cycle(advance=600.0)  # the periodic reading is due and Telegram asks to wait

    assert h.monitor.chats_stale is False  # same account: the list on the server is still right
