"""The real Telegram layer, driven by a fake Telethon client: no connection is ever opened. The
entities and the errors are the library's own, so the mapping is checked against its real types."""

from __future__ import annotations

import datetime
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import pytest
from telethon import errors
from telethon.tl import types

from promo_agent.telegram_port import Chat, TelegramBusy, TelegramUnreachable
from promo_agent.telethon_port import TelethonPort, build_client, clean_title

NOW = datetime.datetime.now(tz=datetime.UTC)


def channel(
    id: int,
    title: str = "Canal",
    *,
    broadcast: bool = True,
    megagroup: bool = False,
    username: str | None = None,
    usernames: list[Any] | None = None,
    left: bool = False,
) -> types.Channel:
    return types.Channel(
        id=id,
        title=title,
        photo=types.ChatPhotoEmpty(),
        date=NOW,
        broadcast=broadcast,
        megagroup=megagroup,
        username=username,
        usernames=usernames,
        left=left,
    )


def dialogs(*entities: Any) -> list[Any]:
    return [SimpleNamespace(entity=entity) for entity in entities]


class FakeQr:
    def __init__(self, client: FakeClient) -> None:
        self.client = client
        self.urls = 0
        self.expires = datetime.datetime.now(tz=datetime.UTC) + datetime.timedelta(seconds=30)
        self.url = "tg://login?token=synthetic-0"

    async def recreate(self) -> None:
        self.urls += 1
        self.url = f"tg://login?token=synthetic-{self.urls}"

    async def wait(self, timeout: float) -> Any:
        step = self.client.qr_script.pop(0)
        if isinstance(step, BaseException):
            raise step
        return step


class FakeSession:
    def save(self) -> str:
        return "1BVts-synthetic-exported-session"


class FakeClient:
    def __init__(self) -> None:
        self.connected = False
        self.dialog_list: list[Any] = []
        self.me_error: BaseException | None = None
        self.connect_error: BaseException | None = None
        self.dialog_error: BaseException | None = None
        self.qr_script: list[Any] = []
        self.password_error: BaseException | None = None
        self.passwords: list[str] = []
        self.session = FakeSession()
        self.logged_out = False
        self.requested_limit: int | None = None

    async def connect(self) -> None:
        if self.connect_error is not None:
            raise self.connect_error
        self.connected = True

    async def disconnect(self) -> None:
        self.connected = False

    def is_connected(self) -> bool:
        return self.connected

    async def get_me(self) -> Any:
        if self.me_error is not None:
            raise self.me_error
        return SimpleNamespace(id=1)

    async def iter_dialogs(self, limit: int | None = None) -> AsyncIterator[Any]:
        self.requested_limit = limit
        if self.dialog_error is not None:
            raise self.dialog_error
        for item in self.dialog_list:
            yield item

    async def qr_login(self) -> FakeQr:
        return FakeQr(self)

    async def sign_in(self, *, password: str) -> Any:
        self.passwords.append(password)
        if self.password_error is not None:
            raise self.password_error
        return SimpleNamespace(id=1)

    async def log_out(self) -> bool:
        self.logged_out = True
        return True


@pytest.fixture
def client() -> FakeClient:
    return FakeClient()


@pytest.fixture
def port(client: FakeClient) -> TelethonPort:
    instance = TelethonPort(client=client)
    yield instance  # type: ignore[misc]
    instance.close()


# --- the session ------------------------------------------------------------------------------


def test_an_accepted_session_is_checked_with_a_real_request_each_time(
    port: TelethonPort, client: FakeClient
) -> None:
    assert port.check() is True
    client.me_error = errors.AuthKeyUnregisteredError(request=None)

    # `is_user_authorized` remembers a first "yes" forever; the check must ask Telegram again.
    assert port.check() is False


@pytest.mark.parametrize(
    "error",
    [
        errors.AuthKeyUnregisteredError(request=None),
        errors.SessionRevokedError(request=None),
        errors.SessionExpiredError(request=None),
        errors.UserDeactivatedError(request=None),
    ],
)
def test_a_session_telegram_refuses_is_not_authorized(
    port: TelethonPort, client: FakeClient, error: BaseException
) -> None:
    client.me_error = error

    assert port.check() is False


@pytest.mark.parametrize(
    "error",
    [
        ConnectionError("synthetic"),
        OSError("synthetic"),
        TimeoutError(),
        TimeoutError(),
        errors.ServerError(request=None, message="synthetic"),
    ],
)
def test_a_network_failure_says_nothing_about_the_session(
    port: TelethonPort, client: FakeClient, error: BaseException
) -> None:
    client.connect_error = error

    with pytest.raises(TelegramUnreachable):
        port.check()


def test_a_flood_wait_is_reported_with_the_time_telegram_asked(
    port: TelethonPort, client: FakeClient
) -> None:
    client.me_error = errors.FloodWaitError(request=None, capture=42)

    with pytest.raises(TelegramBusy) as busy:
        port.check()

    assert busy.value.seconds == 42


# --- the channels -----------------------------------------------------------------------------


def test_only_channels_and_supergroups_are_listed_with_the_id_the_bot_uses(
    port: TelethonPort, client: FakeClient
) -> None:
    client.dialog_list = dialogs(
        channel(1_000_001_001, "Ofertas"),
        channel(1_000_001_002, "Casa de testes", broadcast=False, megagroup=True, username="casa"),
        types.Chat(
            id=3003,
            title="Grupo antigo",
            photo=types.ChatPhotoEmpty(),
            participants_count=3,
            date=NOW,
            version=1,
        ),
        types.User(id=4004, first_name="Pessoa"),
        channel(1_000_001_005, "Que saí", left=True),
    )

    chats = port.list_chats()

    assert chats == [
        Chat("-1001000001001", "Ofertas", "channel", True),
        Chat("-1001000001002", "Casa de testes", "supergroup", False),
    ]


def test_a_legacy_channel_whose_id_the_registry_cannot_hold_is_left_out(
    port: TelethonPort, client: FakeClient
) -> None:
    client.dialog_list = dialogs(channel(1234567, "Antigo"), channel(1_234_567_890, "Atual"))

    assert [chat.chat_id for chat in port.list_chats()] == ["-1001234567890"]


def test_private_means_no_public_username_of_any_kind(
    port: TelethonPort, client: FakeClient
) -> None:
    active = types.Username(username="novo", editable=True, active=True)
    inactive = types.Username(username="velho", editable=False, active=False)
    client.dialog_list = dialogs(
        channel(1_000_000_001, "Público", username="publico"),
        channel(1_000_000_002, "Só na lista", usernames=[active]),
        channel(1_000_000_003, "Nome desativado", usernames=[inactive]),
        channel(1_000_000_004, "Sem nome"),
    )

    assert [chat.private for chat in port.list_chats()] == [False, False, True, True]


def test_titles_are_made_safe_for_display_and_bounded(
    port: TelethonPort, client: FakeClient
) -> None:
    client.dialog_list = dialogs(
        channel(1_000_000_001, "  Promo\u202e \n Tech\x00  "),
        channel(1_000_000_002, "x" * 200),
        channel(1_000_000_003, "\x00\u202e  "),
    )

    titles = [chat.title for chat in port.list_chats()]

    assert titles == ["Promo Tech", "x" * 64, "(sem nome)"]


def test_the_list_is_bounded_and_stops_reading_dialogs_at_the_cap(
    port: TelethonPort, client: FakeClient
) -> None:
    client.dialog_list = dialogs(*(channel(1_000_000_000 + n, f"c{n}") for n in range(700)))

    chats = port.list_chats()

    assert len(chats) == 500
    assert client.requested_limit is not None and client.requested_limit <= 2000


def test_nothing_is_ever_sent_or_changed_while_listing(
    port: TelethonPort, client: FakeClient
) -> None:
    client.dialog_list = dialogs(channel(1_000_000_001, "Canal"))

    port.list_chats()

    assert client.passwords == [] and client.logged_out is False


def test_listing_failures_are_translated(port: TelethonPort, client: FakeClient) -> None:
    client.dialog_error = errors.FloodWaitError(request=None, capture=9)
    with pytest.raises(TelegramBusy):
        port.list_chats()
    client.dialog_error = ConnectionError("synthetic")
    with pytest.raises(TelegramUnreachable):
        port.list_chats()


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("Ofertas", "Ofertas"),
        ("  a   b  ", "a b"),
        ("👨‍💻 Dev", "👨‍💻 Dev"),
        ("é", "é"),
        ("", "(sem nome)"),
    ],
)
def test_clean_title(raw: str, clean: str) -> None:
    assert clean_title(raw) == clean


# --- logging in -------------------------------------------------------------------------------


def test_the_qr_link_comes_from_telegram_and_a_new_one_replaces_it(
    port: TelethonPort, client: FakeClient
) -> None:
    assert port.qr_start() == "tg://login?token=synthetic-0"
    assert port.qr_refresh() == "tg://login?token=synthetic-1"


def test_scanning_the_qr_authorizes_and_the_session_can_then_be_exported(
    port: TelethonPort, client: FakeClient
) -> None:
    port.qr_start()
    client.qr_script = [SimpleNamespace(id=1)]

    assert port.qr_wait(5) == "authorized"
    assert port.session() == "1BVts-synthetic-exported-session"


def test_a_code_nobody_scanned_is_waiting_until_it_expires(
    port: TelethonPort, client: FakeClient
) -> None:
    qr = port.qr_start() and port._qr
    client.qr_script = [TimeoutError(), TimeoutError()]
    assert port.qr_wait(5) == "waiting"

    qr.expires = datetime.datetime.now(tz=datetime.UTC) - datetime.timedelta(seconds=1)

    assert port.qr_wait(5) == "expired"


def test_two_step_verification_is_reported_and_the_password_is_checked(
    port: TelethonPort, client: FakeClient
) -> None:
    port.qr_start()
    client.qr_script = [errors.SessionPasswordNeededError(request=None)]
    assert port.qr_wait(5) == "password_needed"

    assert port.submit_password("synthetic-right") == "ok"
    client.password_error = errors.PasswordHashInvalidError(request=None)
    assert port.submit_password("synthetic-wrong") == "wrong"
    assert client.passwords == ["synthetic-right", "synthetic-wrong"]


def test_the_password_is_not_kept_after_it_is_sent(port: TelethonPort, client: FakeClient) -> None:
    port.qr_start()

    port.submit_password("synthetic-secret-password")

    assert "synthetic-secret-password" not in repr(vars(port))


def test_flood_during_the_password_is_reported(port: TelethonPort, client: FakeClient) -> None:
    port.qr_start()
    client.password_error = errors.FloodWaitError(request=None, capture=15)

    with pytest.raises(TelegramBusy):
        port.submit_password("x")


def test_logging_out_ends_the_session_at_telegram(port: TelethonPort, client: FakeClient) -> None:
    port.log_out()

    assert client.logged_out is True


def test_closing_disconnects_and_is_safe_twice(client: FakeClient) -> None:
    instance = TelethonPort(client=client)
    instance.check()
    assert client.connected

    instance.close()
    instance.close()

    assert not client.connected


# --- the real client is only built, never connected, in these tests --------------------------


def test_the_real_client_is_built_without_touching_the_network() -> None:
    client = build_client("", 1234567, "0123456789abcdef0123456789abcdef", receive_updates=False)

    assert client.is_connected() is False
    assert client.flood_sleep_threshold == 0  # a flood wait is reported, not slept on a thread
