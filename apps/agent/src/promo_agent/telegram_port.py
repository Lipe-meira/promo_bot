"""What the agent needs from Telegram, as a small synchronous interface.

The real implementation (`telethon_port`) talks to Telegram with the account of the owner; tests
use a simulated one. Everything the owner types or scans stays on the PC: this interface has no
call that sends a credential anywhere but to Telegram itself, from this machine.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

QrOutcome = Literal["authorized", "waiting", "expired", "password_needed"]
PasswordOutcome = Literal["ok", "wrong"]


class TelegramUnreachable(Exception):
    """Telegram did not answer (network, timeout, or a failure that says nothing about the
    session). The session is not judged on this."""


class TelegramBusy(Exception):
    """Telegram asked to wait (flood control)."""

    def __init__(self, seconds: float) -> None:
        super().__init__(seconds)
        self.seconds = seconds


@dataclass(frozen=True)
class Chat:
    """A channel or supergroup the account can read. `chat_id` is the `-100…` id the bot uses."""

    chat_id: str
    title: str
    kind: Literal["channel", "supergroup"]
    private: bool


class TelegramPort(Protocol):
    # --- an existing session ---------------------------------------------------------------
    def check(self) -> bool:
        """Connect if needed; True while Telegram still accepts the session, False once it is
        gone (revoked, expired, account closed). Raises `TelegramUnreachable`."""

    def list_chats(self) -> list[Chat]:
        """Read-only: the channels and supergroups of the account, newest activity first."""

    # --- logging in ------------------------------------------------------------------------
    def qr_start(self) -> str:
        """Connect and ask for a login QR; returns the `tg://login?token=…` link to draw."""

    def qr_wait(self, seconds: float) -> QrOutcome:
        """Wait up to `seconds` for the phone to accept the QR. `waiting`: not yet and the code
        is still valid; `expired`: draw a new one; `password_needed`: two-step verification."""

    def qr_refresh(self) -> str:
        """A new link for a new QR after `expired`."""

    def submit_password(self, password: str) -> PasswordOutcome: ...

    def session(self) -> str:
        """The session string, after a successful login. A secret: never print or send it."""

    def log_out(self) -> None:
        """End this session at Telegram."""

    def close(self) -> None: ...
