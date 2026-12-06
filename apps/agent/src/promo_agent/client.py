"""The calls the agent makes, always outwards: pair once, then report and ask, and hand over the
list of Telegram channels when it was read.

The token goes only to the address it was paired with: HTTPS (or this PC), no redirects, no proxy
taken from the environment.
"""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlsplit

from promo_agent.telegram_port import Chat

PAIR_PATH = "/v1/agent/pair"
SYNC_PATH = "/v1/agent/sync"
CHATS_PATH = "/v1/agent/telegram-chats"
ACTIONS: tuple[str, ...] = ("start", "stop")
# Used when a 429 does not say, in seconds, how long to wait.
_DEFAULT_RETRY_AFTER = 15.0
_LONGEST_RETRY_AFTER = 3600.0


class Unreachable(Exception):
    """No usable answer: network, server error or something unexpected. Worth retrying."""


class NotPaired(Exception):
    """The API refused the token: the agent was removed or replaced in the panel."""


class BadPairingCode(Exception):
    """The code is wrong, expired or already used."""


class RateLimited(Exception):
    """Too many calls (429). Neither the pairing nor the code is affected: wait."""

    def __init__(self, seconds: float) -> None:
        super().__init__(seconds)
        self.seconds = seconds


@dataclass(frozen=True)
class Command:
    id: int
    action: Literal["start", "stop"]


@dataclass(frozen=True)
class SyncReply:
    command: Command | None
    poll_seconds: float
    #: The owner asked, in the panel, for a new reading of the channel list.
    refresh_chats: bool = False


def api_origin(url: str) -> str:
    """`https://host[:port]`; plain http only towards this PC."""

    parts = urlsplit(url.strip())
    local = parts.hostname in {"localhost", "127.0.0.1", "::1"}
    if (
        not parts.hostname
        or not (parts.scheme == "https" or (parts.scheme == "http" and local))
        or parts.path not in {"", "/"}
        or parts.query
        or parts.fragment
        or parts.username
        or parts.password
    ):
        raise ValueError("use https://host[:port] (http only for localhost)")
    return f"{parts.scheme}://{parts.netloc}"


def retry_after_seconds(header: str | None) -> float:
    """`Retry-After` given in seconds, kept between 1 s and 1 h; anything else, 15 s."""

    value = (header or "").strip()
    if not value.isdecimal():
        return _DEFAULT_RETRY_AFTER
    return min(max(float(value), 1.0), _LONGEST_RETRY_AFTER)


def report_body(
    state: str,
    completed_command_id: int | None,
    last_event: str | None,
    closing: bool,
    telegram_state: str | None = None,
    chats_stale: bool = False,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "process_state": state,
        "completed_command_id": completed_command_id,
        "last_event": last_event,
        "closing": closing,
    }
    # Only a word about the session (`connected`, `disconnected`, `unreachable`), never the session.
    if telegram_state is not None:
        body["telegram_state"] = telegram_state
    # Said only while true: the names the API holds may be of an account that is no longer here.
    if chats_stale:
        body["chats_stale"] = True
    return body


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


class ApiClient:
    def __init__(self, url: str, token: str | None = None, timeout: float = 10.0) -> None:
        self._origin = api_origin(url)
        self._token = token
        self._timeout = timeout
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)

    def _send(self, method: str, path: str, body: dict[str, Any]) -> tuple[int, Any]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self._token is not None:
            headers["Authorization"] = f"Bearer {self._token}"
        request = urllib.request.Request(
            self._origin + path,
            data=json.dumps(body, ensure_ascii=False).encode(),
            headers=headers,
            method=method,
        )
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                return response.status, json.loads(response.read(65536))
        except urllib.error.HTTPError as error:
            error.close()
            if error.code == 429:
                raise RateLimited(retry_after_seconds(error.headers.get("Retry-After"))) from None
            return error.code, None
        # HTTPException (cut or non-HTTP answer) is neither an OSError nor a ValueError.
        except (OSError, ValueError, http.client.HTTPException) as error:
            raise Unreachable(type(error).__name__) from None

    def _post(self, path: str, body: dict[str, Any]) -> tuple[int, Any]:
        return self._send("POST", path, body)

    def pair(self, code: str) -> tuple[str, str]:
        status, payload = self._post(PAIR_PATH, {"code": code})
        if status in {401, 422}:
            raise BadPairingCode()
        try:
            if status != 201:
                raise KeyError(status)
            return str(payload["agent_token"]), str(payload["workspace_id"])
        except (KeyError, TypeError):
            raise Unreachable(f"status {status}") from None

    def sync(
        self,
        state: str,
        completed_command_id: int | None = None,
        last_event: str | None = None,
        closing: bool = False,
        telegram_state: str | None = None,
        chats_stale: bool = False,
    ) -> SyncReply:
        status, payload = self._post(
            SYNC_PATH,
            report_body(
                state, completed_command_id, last_event, closing, telegram_state, chats_stale
            ),
        )
        if status == 401:
            raise NotPaired()
        try:
            if status != 200:
                raise KeyError(status)
            poll = min(max(float(payload["poll_interval_seconds"]), 1.0), 30.0)
            raw = payload["command"]
            command = None
            # Anything that is not exactly start or stop is not a command of this agent.
            if raw is not None and raw["action"] in ACTIONS:
                command = Command(int(raw["id"]), raw["action"])
        except (KeyError, TypeError, ValueError):
            raise Unreachable(f"status {status}") from None
        # A missing or odd value is "no": an API that predates the list never asks for one.
        return SyncReply(command, poll, payload.get("refresh_chats") is True)

    def put_chats(self, chats: Sequence[Chat]) -> Literal["stored", "not_connected", "invalid"]:
        """Hand over the channels read from Telegram: ids, names, kind and whether private.
        `not_connected`: the API has not yet been told that Telegram is connected (retry);
        `invalid`: the API refused the content (do not resend the same list)."""

        status, _ = self._send(
            "PUT",
            CHATS_PATH,
            {
                "chats": [
                    {
                        "chat_id": chat.chat_id,
                        "title": chat.title,
                        "kind": chat.kind,
                        "private": chat.private,
                    }
                    for chat in chats
                ]
            },
        )
        if status == 401:
            raise NotPaired()
        if status == 200:
            return "stored"
        if status == 409:
            return "not_connected"
        if status == 422:
            return "invalid"
        raise Unreachable(f"status {status}")
