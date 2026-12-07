"""Watches the Telegram session stored on this PC and reads the channels the account can see.

It runs in its own thread, so that a slow or failing Telegram can never delay the exchange with
the API or the starting and stopping of the process: the main loop only *reads* what this object
last concluded. The session string goes to Telegram (through the port) and nowhere else; what
leaves for the API is the word `connected`, `disconnected` or `unreachable` and, when read, the
list of channel ids, names and kinds.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from promo_agent import telegram_store
from promo_agent.telegram_port import Chat, TelegramBusy, TelegramPort, TelegramUnreachable
from promo_agent.telegram_store import TelegramAccount, UnreadableSession

CHECK_EVERY_SECONDS = 30.0
READ_CHANNELS_EVERY_SECONDS = 600.0
_JOIN_SECONDS = 10.0


@dataclass(frozen=True, eq=False)
class Reading:
    """One reading of the channel list. Compared by identity: it is delivered once."""

    chats: list[Chat]


class TelegramMonitor:
    def __init__(
        self,
        state_dir: Path,
        connect: Callable[[TelegramAccount], TelegramPort],
        *,
        log: Callable[[str], None],
        clock: Callable[[], float] = time.monotonic,
        interval: float = CHECK_EVERY_SECONDS,
        chats_every: float = READ_CHANNELS_EVERY_SECONDS,
    ) -> None:
        self._dir = state_dir
        self._connect = connect
        self._log = log
        self._clock = clock
        self._interval = interval
        self._chats_every = chats_every
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stopped = threading.Event()
        self._thread: threading.Thread | None = None
        # Known at once only when there is nothing to ask Telegram about; otherwise silence is
        # better than a guess, and the first check says.
        self._state: str | None = None if telegram_store.has_session(state_dir) else "disconnected"
        self._pending: Reading | None = None
        self._refresh = False
        self._port: TelegramPort | None = None
        self._account: TelegramAccount | None = None
        self._dead: TelegramAccount | None = None  # an account Telegram refused: not retried
        self._fresh = False  # a reading of this account is held here or on its way
        # The API holds a list read from the account that is connected now. False from the start
        # (the account may have been changed while the agent was stopped), on every change of
        # account and whenever the API drops the names; true only once it stored a reading.
        self._stored = False
        self._listed_at = 0.0
        self._hold_until = 0.0

    # --- what the main loop reads --------------------------------------------------------------

    @property
    def state(self) -> str | None:
        with self._lock:
            return self._state

    def pending(self) -> Reading | None:
        with self._lock:
            return self._pending

    @property
    def chats_stale(self) -> bool:
        """True while the API may be holding names that this account did not read: it is told so
        with every report, and drops them, until a list of this account is stored."""

        with self._lock:
            return not self._stored

    def delivered(self, reading: Reading, *, stored: bool = True) -> None:
        """The API is done with `reading`; `stored` says whether it kept it (it may refuse a list).
        A newer one that arrived meanwhile is kept. A reading of an account that was left
        meanwhile proves nothing about the current one."""

        with self._lock:
            if self._pending is reading:
                self._pending = None
                self._stored = self._stored or stored

    def request_refresh(self) -> None:
        """The owner asked, in the panel, for a new reading."""

        with self._lock:
            self._refresh = True
        self._wake.set()

    # --- thread ---------------------------------------------------------------------------------

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="telegram-monitor", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stopped.is_set():
            self.cycle()
            self._wake.wait(self._interval)
            self._wake.clear()

    def stop(self) -> None:
        self._stopped.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(_JOIN_SECONDS)
            if self._thread.is_alive():  # stuck in the network: it ends with the process
                return
        self._release()

    # --- one look at Telegram -------------------------------------------------------------------

    def cycle(self) -> None:
        try:
            self._cycle()
        except Exception as error:  # a daemon thread that dies would leave the panel stale
            self._lose("unreachable", f"Telegram: erro inesperado ({type(error).__name__}).")

    def _cycle(self) -> None:
        try:
            account = telegram_store.load(self._dir)
        except UnreadableSession:
            self._release()
            self._dead = None
            self._set(
                "disconnected",
                "Telegram desconectado: a sessão guardada não pode ser aberta por este usuário "
                "do Windows. Execute: promo-agent telegram login",
            )
            return
        if account is None:
            self._release()
            self._dead = None
            self._set("disconnected", "Telegram desconectado: não há sessão neste PC.")
            return
        if account == self._dead:
            return
        if account != self._account:
            self._release()
            self._port = self._connect(account)
            self._account = account
        port = self._port
        assert port is not None
        try:
            authorized = port.check()
        except TelegramUnreachable:
            self._lose("unreachable", "Telegram sem resposta; tentando de novo.")
            return
        if not authorized:
            self._dead = account
            self._release()
            self._set(
                "disconnected",
                "Telegram desconectado: a sessão não é mais aceita. "
                "Execute: promo-agent telegram login",
            )
            return
        self._set("connected", "Telegram conectado.")
        now = self._clock()
        with self._lock:
            due = self._refresh or not self._fresh or now - self._listed_at >= self._chats_every
        if not due or now < self._hold_until:
            return
        try:
            chats = port.list_chats()
        except TelegramBusy as busy:
            self._hold_until = now + busy.seconds
            self._log(f"Telegram pediu para aguardar {busy.seconds:.0f} s antes de listar canais.")
            return
        except TelegramUnreachable:
            self._lose("unreachable", "Telegram sem resposta; tentando de novo.")
            return
        with self._lock:
            self._pending = Reading(chats)
            self._refresh = False
            self._fresh = True
            self._listed_at = now
        self._log(f"Canais lidos: {len(chats)}.")

    # --- bookkeeping ----------------------------------------------------------------------------

    def _set(self, state: str, message: str) -> None:
        with self._lock:
            changed = self._state != state
            self._state = state
            if state != "connected":
                self._pending = None
                self._fresh = False
                self._stored = False  # the API drops the names when told so
        if changed:
            self._log(message)

    def _lose(self, state: str, message: str) -> None:
        self._set(state, message)

    def _release(self) -> None:
        port, self._port, self._account = self._port, None, None
        with self._lock:
            self._pending = None
            self._fresh = False
            self._stored = False
        if port is not None:
            try:
                port.close()
            except Exception:  # closing is best effort
                pass
