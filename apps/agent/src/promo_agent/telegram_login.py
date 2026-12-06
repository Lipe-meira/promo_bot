"""`promo-agent telegram login`: the QR is drawn here, the two-step password is typed here, the
session is stored here (encrypted for this Windows user). Nothing of it goes to the panel or the
API; only Telegram itself, from this machine, sees the login.

Every dependency (Telegram, the screen, the keyboard) is passed in, so the whole flow is exercised
with a simulated Telegram and no network.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from promo_agent import telegram_store
from promo_agent.telegram_port import TelegramBusy, TelegramPort, TelegramUnreachable
from promo_agent.telegram_store import TelegramAccount, UnreadableSession

#: A QR code is valid for about half a minute; a few new ones are drawn before giving up.
MAX_QR_CODES = 6
MAX_PASSWORD_TRIES = 3
_WAIT_SECONDS = 5.0
_API_HASH = re.compile(r"[0-9a-fA-F]{32}")


@dataclass(frozen=True)
class Login:
    state_dir: Path
    connect: Callable[[int, str], TelegramPort]
    say: Callable[[str], None]
    show_qr: Callable[[str], None]
    #: Typed without echo.
    ask_password: Callable[[], str]
    ask: Callable[[str], str]
    ask_secret: Callable[[str], str]
    #: From the environment, if the owner set it there.
    api_credentials: tuple[int, str] | None = None


def _api_credentials(setup: Login) -> tuple[int, str]:
    if setup.api_credentials is not None:
        return setup.api_credentials
    try:
        known = telegram_store.load(setup.state_dir)
    except UnreadableSession:
        known = None
    if known is not None:
        return known.api_id, known.api_hash
    setup.say(
        "Para conectar é preciso o api_id e o api_hash da sua conta, criados em "
        "https://my.telegram.org (API development tools). Eles ficam só neste PC."
    )
    while True:
        raw = setup.ask("api_id (só números): ").strip()
        if raw.isdecimal() and int(raw) > 0:
            api_id = int(raw)
            break
        setup.say("api_id inválido: informe apenas o número.")
    while True:
        api_hash = setup.ask_secret("api_hash (não aparece na tela): ").strip()
        if _API_HASH.fullmatch(api_hash):
            return api_id, api_hash
        setup.say("api_hash inválido: são 32 caracteres hexadecimais.")


def _confirm_replacing(setup: Login) -> bool:
    if not telegram_store.has_session(setup.state_dir):
        return True
    reply = setup.ask(
        "Já existe uma sessão do Telegram guardada neste PC. Substituir por um novo login? (s/N) "
    )
    if reply.strip().lower() in {"s", "sim"}:
        return True
    setup.say("Nada foi alterado.")
    return False


def _password(setup: Login, telegram: TelegramPort) -> bool:
    setup.say("Sua conta tem verificação em duas etapas: digite a senha aqui (ela não aparece).")
    for attempt in range(1, MAX_PASSWORD_TRIES + 1):
        typed = setup.ask_password()
        if not typed:
            setup.say("A senha não pode ficar em branco.")
            continue
        if telegram.submit_password(typed) == "ok":
            return True
        if attempt < MAX_PASSWORD_TRIES:
            setup.say(f"Senha incorreta ({attempt} de {MAX_PASSWORD_TRIES}). Tente de novo.")
    setup.say("Senha incorreta. Nada foi guardado.")
    return False


def _scan(setup: Login, telegram: TelegramPort) -> bool:
    """Draw the QR (a new one each time it expires) until the phone accepts it and, if the
    account asks for it, the password is right. True once Telegram has accepted the login."""

    setup.say(
        "No celular: Telegram → Configurações → Dispositivos → Conectar dispositivo, "
        "e aponte a câmera para o QR abaixo."
    )
    setup.show_qr(telegram.qr_start())
    shown = 1
    while True:
        outcome = telegram.qr_wait(_WAIT_SECONDS)
        if outcome == "authorized":
            return True
        if outcome == "password_needed":
            return _password(setup, telegram)
        if outcome == "expired":
            if shown >= MAX_QR_CODES:
                setup.say("O QR não foi lido a tempo. Nada foi guardado; repita o comando.")
                return False
            setup.say("O QR expirou; gerando outro.")
            setup.show_qr(telegram.qr_refresh())
            shown += 1


def login(setup: Login) -> int:
    if not _confirm_replacing(setup):
        return 1
    api_id, api_hash = _api_credentials(setup)
    telegram = setup.connect(api_id, api_hash)
    try:
        if not _scan(setup, telegram):
            return 1
        account = TelegramAccount(api_id, api_hash, telegram.session())
        try:
            telegram_store.save(setup.state_dir, account)
        except OSError:
            setup.say(
                "Não foi possível guardar a sessão com a proteção do Windows. Nada foi salvo."
            )
            return 1
    except TelegramUnreachable:
        setup.say("Não foi possível falar com o Telegram. Confira a internet e tente de novo.")
        return 1
    except TelegramBusy as busy:
        setup.say(f"O Telegram pediu para aguardar {busy.seconds:.0f} s. Tente de novo depois.")
        return 1
    except KeyboardInterrupt:
        setup.say("Login cancelado. Nada foi guardado.")
        return 1
    finally:
        telegram.close()
    setup.say("Conectado ao Telegram. A sessão ficou guardada neste PC, protegida pelo Windows.")
    return 0
