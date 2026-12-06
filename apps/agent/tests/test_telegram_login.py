"""The login on this PC: QR drawn here, two-step password asked here, session stored here. Telegram
is simulated; the secrets must never be printed, logged or kept when the login fails."""

from __future__ import annotations

from pathlib import Path

import pytest

from promo_agent import telegram_store
from promo_agent.telegram_login import MAX_PASSWORD_TRIES, MAX_QR_CODES, Login, login
from promo_agent.telegram_port import (
    Chat,
    PasswordOutcome,
    QrOutcome,
    TelegramBusy,
    TelegramUnreachable,
)
from promo_agent.telegram_store import TelegramAccount

SESSION = "1BVtsOKwBu-synthetic-session-string-not-real-ZZZZ"
PASSWORD = "synthetic-two-step-password"
API_HASH = "0123456789abcdef0123456789abcdef"


class FakeTelegram:
    """A scripted Telegram: each `qr_wait` pops the next outcome."""

    def __init__(
        self,
        outcomes: list[QrOutcome],
        password: str = PASSWORD,
        start_error: Exception | None = None,
    ) -> None:
        self.outcomes = list(outcomes)
        self.password = password
        self.start_error = start_error
        self.urls = 0
        self.attempts: list[str] = []
        self.closed = False
        self.logged_in = False
        self.busy_after: int | None = None

    def qr_start(self) -> str:
        if self.start_error is not None:
            raise self.start_error
        return self._url()

    def _url(self) -> str:
        self.urls += 1
        return f"tg://login?token=synthetic-{self.urls}"

    def qr_wait(self, seconds: float) -> QrOutcome:
        outcome = self.outcomes.pop(0)
        if outcome == "authorized":
            self.logged_in = True
        return outcome

    def qr_refresh(self) -> str:
        return self._url()

    def submit_password(self, password: str) -> PasswordOutcome:
        self.attempts.append(password)
        if self.busy_after is not None and len(self.attempts) > self.busy_after:
            raise TelegramBusy(30)
        if password == self.password:
            self.logged_in = True
            return "ok"
        return "wrong"

    def session(self) -> str:
        assert self.logged_in, "a session exists only after a successful login"
        return SESSION

    def close(self) -> None:
        self.closed = True

    # Unused here.
    def check(self) -> bool:
        return True

    def list_chats(self) -> list[Chat]:
        return []

    def log_out(self) -> None:
        pass


class Screen:
    """What the owner sees and types: every line printed, every QR drawn, scripted answers."""

    def __init__(
        self, passwords: list[str] | None = None, answers: list[str] | None = None
    ) -> None:
        self.lines: list[str] = []
        self.codes: list[str] = []
        self.passwords = list(passwords or [])
        self.answers = list(answers or [])
        self.asked_password = 0

    def say(self, text: str) -> None:
        self.lines.append(text)

    def show_qr(self, url: str) -> None:
        self.codes.append(url)

    def ask_password(self) -> str:
        self.asked_password += 1
        return self.passwords.pop(0)

    def ask(self, prompt: str) -> str:
        self.lines.append(prompt)
        return self.answers.pop(0)

    def everything(self) -> str:
        return "\n".join(self.lines + self.codes)


def run(
    tmp_path: Path,
    telegram: FakeTelegram,
    screen: Screen,
    *,
    credentials: tuple[int, str] | None = (1234567, API_HASH),
) -> int:
    def connect(api_id: int, api_hash: str) -> FakeTelegram:
        assert (api_id, api_hash) == (1234567, API_HASH)
        return telegram

    return login(
        Login(
            state_dir=tmp_path,
            connect=connect,
            say=screen.say,
            show_qr=screen.show_qr,
            ask_password=screen.ask_password,
            ask=screen.ask,
            ask_secret=lambda prompt: API_HASH,
            api_credentials=credentials,
        )
    )


def saved(tmp_path: Path) -> TelegramAccount | None:
    return telegram_store.load(tmp_path)


def test_scanning_the_qr_stores_the_session_protected_and_says_so(tmp_path: Path) -> None:
    telegram, screen = FakeTelegram(["authorized"]), Screen()

    code = run(tmp_path, telegram, screen)

    assert code == 0
    assert screen.codes == ["tg://login?token=synthetic-1"]
    assert saved(tmp_path) == TelegramAccount(1234567, API_HASH, SESSION)
    assert any("Conectado ao Telegram" in line for line in screen.lines)
    assert telegram.closed and screen.asked_password == 0


def test_no_secret_is_ever_printed(tmp_path: Path) -> None:
    telegram, screen = FakeTelegram(["password_needed"]), Screen([PASSWORD])

    run(tmp_path, telegram, screen)

    shown = screen.everything()
    for secret in (SESSION, PASSWORD, API_HASH):
        assert secret not in shown


def test_an_expired_qr_is_replaced_by_a_new_one_not_reused(tmp_path: Path) -> None:
    telegram, screen = (
        FakeTelegram(["waiting", "expired", "waiting", "expired", "authorized"]),
        Screen(),
    )

    code = run(tmp_path, telegram, screen)

    assert code == 0
    assert screen.codes == [f"tg://login?token=synthetic-{n}" for n in (1, 2, 3)]
    assert saved(tmp_path) is not None
    assert sum("expirou" in line for line in screen.lines) == 2


def test_the_waiting_does_not_redraw_the_code(tmp_path: Path) -> None:
    telegram, screen = FakeTelegram(["waiting"] * 5 + ["authorized"]), Screen()

    run(tmp_path, telegram, screen)

    assert len(screen.codes) == 1


def test_giving_up_after_too_many_expired_codes_stores_nothing(tmp_path: Path) -> None:
    telegram, screen = FakeTelegram(["expired"] * (MAX_QR_CODES + 2)), Screen()

    code = run(tmp_path, telegram, screen)

    assert code == 1
    assert len(screen.codes) == MAX_QR_CODES
    assert saved(tmp_path) is None
    assert telegram.closed
    assert any("não foi lido" in line or "nenhum" in line.lower() for line in screen.lines)


def test_two_step_verification_asks_for_the_password_on_this_pc(tmp_path: Path) -> None:
    telegram, screen = FakeTelegram(["password_needed"]), Screen([PASSWORD])

    code = run(tmp_path, telegram, screen)

    assert code == 0
    assert telegram.attempts == [PASSWORD]
    assert screen.asked_password == 1
    assert saved(tmp_path) is not None


def test_a_wrong_password_can_be_retyped_a_few_times(tmp_path: Path) -> None:
    telegram, screen = FakeTelegram(["password_needed"]), Screen(["wrong-1", PASSWORD])

    code = run(tmp_path, telegram, screen)

    assert code == 0
    assert telegram.attempts == ["wrong-1", PASSWORD]
    assert any("incorreta" in line for line in screen.lines)


def test_wrong_passwords_stop_after_the_limit_and_nothing_is_stored(tmp_path: Path) -> None:
    telegram = FakeTelegram(["password_needed"])
    screen = Screen([f"wrong-{n}" for n in range(MAX_PASSWORD_TRIES)])

    code = run(tmp_path, telegram, screen)

    assert code == 1
    assert len(telegram.attempts) == MAX_PASSWORD_TRIES
    assert saved(tmp_path) is None
    assert telegram.closed


def test_an_empty_password_is_not_sent_to_telegram_and_counts_as_a_try(tmp_path: Path) -> None:
    telegram, screen = FakeTelegram(["password_needed"]), Screen(["", PASSWORD])

    code = run(tmp_path, telegram, screen)

    assert code == 0
    assert telegram.attempts == [PASSWORD]


def test_telegram_asking_to_wait_during_the_password_is_reported_and_stops(tmp_path: Path) -> None:
    telegram, screen = FakeTelegram(["password_needed"]), Screen(["x", "y"])
    telegram.busy_after = 0

    code = run(tmp_path, telegram, screen)

    assert code == 1
    assert saved(tmp_path) is None
    assert any("30 s" in line and "aguardar" in line for line in screen.lines)


def test_telegram_out_of_reach_at_the_start_is_said_plainly_and_stores_nothing(
    tmp_path: Path,
) -> None:
    telegram = FakeTelegram([], start_error=TelegramUnreachable())
    screen = Screen()

    code = run(tmp_path, telegram, screen)

    assert code == 1
    assert saved(tmp_path) is None
    assert screen.codes == []
    assert any("Não foi possível falar com o Telegram" in line for line in screen.lines)
    assert telegram.closed


def test_losing_telegram_while_waiting_stores_nothing(tmp_path: Path) -> None:
    class Dropping(FakeTelegram):
        def qr_wait(self, seconds: float) -> QrOutcome:
            raise TelegramUnreachable()

    telegram, screen = Dropping([]), Screen()

    code = run(tmp_path, telegram, screen)

    assert code == 1
    assert saved(tmp_path) is None


def test_an_interrupted_login_by_ctrl_c_stores_nothing_and_closes(tmp_path: Path) -> None:
    class Interrupted(FakeTelegram):
        def qr_wait(self, seconds: float) -> QrOutcome:
            raise KeyboardInterrupt

    telegram, screen = Interrupted([]), Screen()

    code = run(tmp_path, telegram, screen)

    assert code == 1
    assert saved(tmp_path) is None and telegram.closed


def test_a_failed_login_leaves_an_existing_session_alone(tmp_path: Path) -> None:
    previous = TelegramAccount(1234567, API_HASH, "2PREVIOUS-synthetic")
    telegram_store.save(tmp_path, previous)
    telegram, screen = FakeTelegram(["expired"] * (MAX_QR_CODES + 1)), Screen(answers=["s"])

    code = run(tmp_path, telegram, screen)

    assert code == 1
    assert saved(tmp_path) == previous


@pytest.mark.parametrize("reply", ["", "n", "N", "nao", "talvez"])
def test_replacing_an_existing_session_needs_an_explicit_yes(tmp_path: Path, reply: str) -> None:
    previous = TelegramAccount(1234567, API_HASH, "2PREVIOUS-synthetic")
    telegram_store.save(tmp_path, previous)
    telegram, screen = FakeTelegram(["authorized"]), Screen(answers=[reply])

    code = run(tmp_path, telegram, screen)

    assert code == 1
    assert saved(tmp_path) == previous
    assert screen.codes == []


def test_an_explicit_yes_replaces_the_session(tmp_path: Path) -> None:
    telegram_store.save(tmp_path, TelegramAccount(1234567, API_HASH, "2PREVIOUS-synthetic"))
    telegram, screen = FakeTelegram(["authorized"]), Screen(answers=["s"])

    code = run(tmp_path, telegram, screen)

    assert code == 0
    assert saved(tmp_path) == TelegramAccount(1234567, API_HASH, SESSION)


def test_the_api_credentials_are_asked_once_and_validated(tmp_path: Path) -> None:
    screen = Screen(answers=["abc", "0", "1234567"])
    telegram = FakeTelegram(["authorized"])

    code = run(tmp_path, telegram, screen, credentials=None)

    assert code == 0
    assert saved(tmp_path) == TelegramAccount(1234567, API_HASH, SESSION)
    assert sum("api_id" in line for line in screen.lines) >= 3
