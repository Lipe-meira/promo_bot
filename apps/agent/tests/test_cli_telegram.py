"""`promo-agent telegram login | logout | status` and what `run` does with the Telegram session,
driven through `main` with a simulated Telegram. No network, no real account."""

from __future__ import annotations

import getpass
from pathlib import Path
from typing import ClassVar

import pytest

from promo_agent import cli, telegram_store
from promo_agent.instance import single_instance
from promo_agent.telegram_port import Chat, PasswordOutcome, QrOutcome, TelegramUnreachable
from promo_agent.telegram_store import TelegramAccount

API_HASH = "0123456789abcdef0123456789abcdef"
SESSION = "1BVts-synthetic-session-never-real-QQQQ"
PASSWORD = "synthetic-two-step-password"
ACCOUNT = TelegramAccount(1234567, API_HASH, SESSION)


class FakePort:
    created: ClassVar[list[FakePort]] = []

    def __init__(self, api_id: int, api_hash: str, session: str, receive_updates: bool) -> None:
        self.args = (api_id, api_hash, session)
        self.receive_updates = receive_updates
        self.script: list[QrOutcome] = ["password_needed"]
        self.active = True
        self.logged_out = False
        self.logout_error: Exception | None = None
        self.closed = False
        FakePort.created.append(self)

    def qr_start(self) -> str:
        return "tg://login?token=synthetic-cli"

    def qr_wait(self, seconds: float) -> QrOutcome:
        return self.script.pop(0)

    def qr_refresh(self) -> str:
        return "tg://login?token=synthetic-cli-2"

    def submit_password(self, password: str) -> PasswordOutcome:
        return "ok" if password == PASSWORD else "wrong"

    def session(self) -> str:
        return SESSION

    def check(self) -> bool:
        return self.active

    def list_chats(self) -> list[Chat]:
        return []

    def log_out(self) -> None:
        if self.logout_error is not None:
            raise self.logout_error
        self.logged_out = True

    def close(self) -> None:
        self.closed = True


def factory(api_id: int, api_hash: str, session: str = "", *, receive_updates: bool) -> FakePort:
    return FakePort(api_id, api_hash, session, receive_updates)


@pytest.fixture(autouse=True)
def reset() -> None:
    FakePort.created = []


def main(tmp_path: Path, *args: str) -> int:
    return cli.main(["--state-dir", str(tmp_path), "telegram", *args], port=factory)


def type_in(monkeypatch: pytest.MonkeyPatch, answers: list[str], secrets: list[str]) -> None:
    monkeypatch.setattr("builtins.input", lambda prompt="": answers.pop(0))
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": secrets.pop(0))


# --- status -----------------------------------------------------------------------------------


def test_status_without_a_session_says_how_to_connect(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(tmp_path, "status") == 0

    out = capsys.readouterr().out
    assert "Nenhuma sessão" in out and "promo-agent telegram login" in out
    assert FakePort.created == []  # status never touches Telegram


def test_status_with_a_session_says_so_and_prints_nothing_secret(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    telegram_store.save(tmp_path, ACCOUNT)

    assert main(tmp_path, "status") == 0

    out = capsys.readouterr().out
    assert "guardada neste PC" in out
    assert SESSION not in out and API_HASH not in out and "1234567" not in out
    assert FakePort.created == []


def test_status_reports_a_session_this_user_cannot_open(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "telegram.session").write_bytes(b"not for this user")

    assert main(tmp_path, "status") == 0

    assert "não pode ser aberta" in capsys.readouterr().out


# --- login ------------------------------------------------------------------------------------


def test_login_draws_the_qr_asks_the_password_here_and_stores_the_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    type_in(monkeypatch, ["1234567"], [API_HASH, PASSWORD])

    code = main(tmp_path, "login")

    out = capsys.readouterr()
    assert code == 0
    assert telegram_store.load(tmp_path) == ACCOUNT
    assert "\x1b[30;47m" in out.out  # the QR was drawn on this screen
    for secret in (SESSION, PASSWORD, API_HASH):
        assert secret not in out.out + out.err
    login_port = FakePort.created[0]
    assert login_port.receive_updates is True  # the QR is accepted through an update
    assert login_port.closed


def test_login_works_while_the_agent_runs_but_not_twice_at_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    type_in(monkeypatch, ["1234567"], [API_HASH, PASSWORD])

    with single_instance(tmp_path):  # `promo-agent run` holds this lock
        assert main(tmp_path, "login") == 0
    with single_instance(tmp_path, "telegram.lock"):  # another login or logout is under way
        assert main(tmp_path, "login") == 1
    assert "outro login ou logout" in capsys.readouterr().out


# --- logout -----------------------------------------------------------------------------------


def test_logout_without_a_session_changes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(tmp_path, "logout") == 0

    assert "Nenhuma sessão" in capsys.readouterr().out
    assert FakePort.created == []


def test_logout_ends_the_session_at_telegram_and_removes_it_from_this_pc(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    telegram_store.save(tmp_path, ACCOUNT)

    assert main(tmp_path, "logout") == 0

    assert FakePort.created[0].logged_out and FakePort.created[0].closed
    assert FakePort.created[0].args == (1234567, API_HASH, SESSION)
    assert telegram_store.load(tmp_path) is None
    assert SESSION not in capsys.readouterr().out


def test_logout_without_network_still_removes_the_local_session_and_warns(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    telegram_store.save(tmp_path, ACCOUNT)

    class Offline(FakePort):
        def check(self) -> bool:
            raise TelegramUnreachable()

    code = cli.main(
        ["--state-dir", str(tmp_path), "telegram", "logout"],
        port=lambda i, h, s="", *, receive_updates: Offline(i, h, s, receive_updates),
    )

    assert code == 0
    assert telegram_store.load(tmp_path) is None
    assert "Dispositivos" in capsys.readouterr().out  # where to end it by hand


def test_logout_of_a_session_telegram_already_dropped_says_so(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    telegram_store.save(tmp_path, ACCOUNT)

    class Gone(FakePort):
        def check(self) -> bool:
            return False

    code = cli.main(
        ["--state-dir", str(tmp_path), "telegram", "logout"],
        port=lambda i, h, s="", *, receive_updates: Gone(i, h, s, receive_updates),
    )

    assert code == 0 and telegram_store.load(tmp_path) is None
    assert not FakePort.created[0].logged_out
    assert "já não estava ativa" in capsys.readouterr().out


def test_logout_removes_a_session_this_user_cannot_open(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "telegram.session").write_bytes(b"not for this user")

    assert main(tmp_path, "logout") == 0

    assert not (tmp_path / "telegram.session").exists()
    assert FakePort.created == []


def test_the_telegram_commands_are_part_of_the_cli(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        cli.main(["telegram"], port=factory)

    assert "login" in capsys.readouterr().err
