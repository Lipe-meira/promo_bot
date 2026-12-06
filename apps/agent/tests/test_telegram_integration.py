"""The pieces together, with the process the panel really starts and stops (the harmless
demonstration process) and a simulated Telegram: the loopback API, the real loop, the real
supervisor and Job Object, the real session file (DPAPI) and the real watcher.

The question these answer is the one the owner cares about: whatever Telegram does, the buttons of
the panel keep doing what they say, and nothing secret reaches the API.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from promo_agent import telegram_store
from promo_agent.client import ApiClient
from promo_agent.runner import Runner
from promo_agent.supervisor import Supervisor
from promo_agent.telegram_monitor import TelegramMonitor
from promo_agent.telegram_port import Chat, TelegramUnreachable
from promo_agent.telegram_store import TelegramAccount
from tests.conftest import TOKEN, FakeApi
from tests.winprocess import alive, wait_until

SESSION = "1BVts-synthetic-session-never-real-INTEGRATION"
API_HASH = "fedcba9876543210fedcba9876543210"
PASSWORD = "synthetic-integration-password"
ACCOUNT = TelegramAccount(7654321, API_HASH, SESSION)
CHATS = [
    Chat("-1001000000001", "Ofertas Tech", "channel", False),
    Chat("-1001000000002", "Casa de testes", "supergroup", True),
]


class SimulatedTelegram:
    def __init__(self) -> None:
        self.authorized = True
        self.unreachable = False
        self.chats = list(CHATS)
        self.listings = 0

    def check(self) -> bool:
        if self.unreachable:
            raise TelegramUnreachable()
        return self.authorized

    def list_chats(self) -> list[Chat]:
        self.listings += 1
        return list(self.chats)

    def close(self) -> None:
        pass


class Rig:
    def __init__(self, api: FakeApi, state_dir: Path) -> None:
        self.api = api
        self.state_dir = state_dir
        self.telegram = SimulatedTelegram()
        self.supervisor = Supervisor()
        self.monitor = TelegramMonitor(
            state_dir,
            lambda account: self.telegram,  # type: ignore[arg-type,return-value]
            log=lambda _: None,
            clock=lambda: self.now,
            interval=30.0,
        )
        self.now = 0.0
        self.runner = Runner(
            ApiClient(api.url, TOKEN), self.supervisor, log=lambda _: None, telegram=self.monitor
        )
        self.pids: set[int] = set()

    def exchange(self, advance: float = 30.0) -> None:
        """One look at Telegram and one exchange with the API, as the two threads would do."""

        self.now += advance
        self.monitor.cycle()
        self.runner.step()

    def command(self, number: int, action: str) -> None:
        self.api.command = {"id": number, "action": action}
        self.runner.step()

    def last_report(self) -> dict[str, object]:
        return self.api.reports[-1]

    def start_demo(self, number: int) -> None:
        self.command(number, "start")
        assert wait_until(lambda: self.supervisor.state == "running")
        self.pids = set(self.supervisor.pids())
        assert self.pids and all(alive(pid) for pid in self.pids)

    def stop_demo(self, number: int) -> None:
        self.command(number, "stop")
        assert wait_until(lambda: self.supervisor.state == "stopped")
        assert wait_until(lambda: not any(alive(pid) for pid in self.pids))


@pytest.fixture
def rig(api: FakeApi, tmp_path: Path) -> Iterator[Rig]:
    rig = Rig(api, tmp_path)
    yield rig
    rig.supervisor.stop()


def test_without_a_session_the_panel_is_told_disconnected_and_the_demo_still_works(
    rig: Rig,
) -> None:
    rig.exchange()
    assert rig.last_report()["telegram_state"] == "disconnected"

    rig.start_demo(1)
    rig.exchange()
    assert (rig.last_report()["process_state"], rig.last_report()["telegram_state"]) == (
        "running",
        "disconnected",
    )
    rig.stop_demo(2)

    assert rig.api.chat_lists == []  # nothing to list without an account


def test_after_the_login_on_this_pc_the_state_and_the_channels_reach_the_api(rig: Rig) -> None:
    rig.exchange()
    telegram_store.save(rig.state_dir, ACCOUNT)  # what `promo-agent telegram login` leaves

    rig.exchange()

    assert rig.last_report()["telegram_state"] in {"disconnected", "connected"}
    rig.exchange()
    assert rig.last_report()["telegram_state"] == "connected"
    assert rig.api.chat_lists == [
        {
            "chats": [
                {
                    "chat_id": "-1001000000001",
                    "title": "Ofertas Tech",
                    "kind": "channel",
                    "private": False,
                },
                {
                    "chat_id": "-1001000000002",
                    "title": "Casa de testes",
                    "kind": "supergroup",
                    "private": True,
                },
            ]
        }
    ]


def test_the_demo_process_is_untouched_when_telegram_is_revoked_or_unreachable(rig: Rig) -> None:
    telegram_store.save(rig.state_dir, ACCOUNT)
    rig.exchange()
    rig.start_demo(1)

    rig.telegram.unreachable = True
    rig.exchange()
    assert rig.last_report()["telegram_state"] == "unreachable"
    assert rig.supervisor.state == "running" and all(alive(pid) for pid in rig.pids)

    rig.telegram.unreachable = False
    rig.telegram.authorized = False  # revoked from the phone
    rig.exchange()
    assert rig.last_report()["telegram_state"] == "disconnected"
    assert rig.supervisor.state == "running" and all(alive(pid) for pid in rig.pids)

    rig.stop_demo(2)  # the stop button still works with Telegram gone


def test_a_start_and_a_stop_are_not_delayed_by_a_list_on_its_way(rig: Rig) -> None:
    telegram_store.save(rig.state_dir, ACCOUNT)
    rig.api.chats_answer = (409, {"error": {"code": "TELEGRAM_NOT_CONNECTED", "message": "x"}})

    rig.monitor.cycle()
    rig.command(1, "start")  # the list is refused (409) in the same step: the start is not
    assert wait_until(lambda: rig.supervisor.state == "running")
    rig.pids = set(rig.supervisor.pids())
    rig.stop_demo(2)

    assert rig.api.chat_lists  # it was tried, and kept for later


def test_the_refresh_asked_in_the_panel_reads_the_channels_again(rig: Rig) -> None:
    telegram_store.save(rig.state_dir, ACCOUNT)
    rig.exchange()
    rig.exchange()
    assert len(rig.api.chat_lists) == 1

    rig.telegram.chats = [CHATS[1]]
    rig.api.refresh_chats = True
    rig.exchange(advance=1.0)  # the reply carries the request
    rig.api.refresh_chats = False
    rig.exchange(advance=1.0)  # the watcher reads again, the loop delivers

    assert len(rig.api.chat_lists) == 2
    assert [c["chat_id"] for c in rig.api.chat_lists[1]["chats"]] == ["-1001000000002"]


def test_no_secret_of_the_account_ever_reaches_the_api(rig: Rig) -> None:
    telegram_store.save(rig.state_dir, ACCOUNT)
    for _ in range(3):
        rig.exchange()
    rig.start_demo(1)
    rig.telegram.authorized = False
    rig.exchange()
    rig.stop_demo(2)

    sent = b"\n".join(rig.api.raw_bodies).decode("utf-8")
    for secret in (SESSION, API_HASH, PASSWORD, str(ACCOUNT.api_id)):
        assert secret not in sent
    assert all(authorization == f"Bearer {TOKEN}" for authorization in rig.api.authorizations)
