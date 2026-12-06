"""The Telegram account of the owner, kept on this PC and nowhere else.

One file, `telegram.session`, holds the API credentials of the Telegram application together with
the session string that Telethon produced after the login. The whole document is encrypted with
Windows DPAPI for the current user, so a copy of the file is useless on another account or
machine. Nothing in this module (or anywhere in the agent) sends any of it to the API.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from promo_agent.dpapi import protect, unprotect

_FILE = "telegram.session"


class UnreadableSession(Exception):
    """The file exists but this Windows user cannot open it, or it is not what was written."""


@dataclass(frozen=True)
class TelegramAccount:
    api_id: int
    api_hash: str = field(repr=False)
    session: str = field(repr=False)


def save(state_dir: Path, account: TelegramAccount) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    document = json.dumps(
        {"api_id": account.api_id, "api_hash": account.api_hash, "session": account.session}
    )
    temporary = state_dir / f"{_FILE}.tmp"
    temporary.write_bytes(protect(document.encode()))
    os.replace(temporary, state_dir / _FILE)


def load(state_dir: Path) -> TelegramAccount | None:
    try:
        raw = (state_dir / _FILE).read_bytes()
    except FileNotFoundError:
        return None
    try:
        document = json.loads(unprotect(raw))
        api_id, api_hash, session = document["api_id"], document["api_hash"], document["session"]
        if not (isinstance(api_id, int) and isinstance(api_hash, str) and isinstance(session, str)):
            raise TypeError
        return TelegramAccount(api_id, api_hash, session)
    except (OSError, ValueError, KeyError, TypeError):
        raise UnreadableSession() from None


def has_session(state_dir: Path) -> bool:
    return (state_dir / _FILE).exists()


def forget(state_dir: Path) -> None:
    (state_dir / _FILE).unlink(missing_ok=True)
