"""`promo-agent pair | run | status | unpair | telegram login | logout | status`."""

from __future__ import annotations

import argparse
import getpass
import os
import signal
import sys
import time
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Protocol

from promo_agent.client import (
    ApiClient,
    BadPairingCode,
    RateLimited,
    Unreachable,
    api_origin,
)
from promo_agent.credentials import Pairing, forget, load, save
from promo_agent.instance import AlreadyRunning, single_instance
from promo_agent.qr import enable_ansi, render, supports_blocks
from promo_agent.runner import Runner
from promo_agent.supervisor import Supervisor
from promo_agent.telegram_login import Login, login
from promo_agent.telegram_monitor import TelegramMonitor
from promo_agent.telegram_port import TelegramBusy, TelegramPort, TelegramUnreachable
from promo_agent.telegram_store import TelegramAccount, UnreadableSession
from promo_agent.telethon_port import TelethonPort

LOGIN_HINT = "promo-agent telegram login"


class PortFactory(Protocol):
    def __call__(
        self, api_id: int, api_hash: str, session: str = "", *, receive_updates: bool
    ) -> TelegramPort: ...


def default_port(
    api_id: int, api_hash: str, session: str = "", *, receive_updates: bool
) -> TelegramPort:
    return TelethonPort.for_account(api_id, api_hash, session, receive_updates=receive_updates)


def default_state_dir() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "PromoBotAgent"


def say(message: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {message}", flush=True)


def _pair(state_dir: Path, api: str) -> int:
    try:
        url = api_origin(api)
    except ValueError as error:
        print(f"Endereço inválido: {error}")
        return 1
    # Typed, not passed as an argument: it stays out of the shell history.
    code = input("Código de pareamento (mostrado no painel): ").strip()
    try:
        token, workspace_id = ApiClient(url).pair(code)
    except BadPairingCode:
        print("Código inválido, vencido ou já usado. Gere outro no painel.")
        return 1
    except RateLimited as refusal:
        print(
            f"Muitas tentativas. Aguarde {refusal.seconds:.0f} s e repita o comando; "
            "o código continua válido até vencer."
        )
        return 1
    except Unreachable:
        print("Não foi possível falar com a API. Confira o endereço e tente de novo.")
        return 1
    save(state_dir, Pairing(url, workspace_id, token))
    print("Pareado. Agora execute: promo-agent run")
    return 0


def waiter(leaving: list[int], process: Supervisor) -> Callable[[float], bool]:
    """The wait between two calls to the API. It keeps looking at the process, so that the
    stop deadline does not depend on the network or on the polling interval."""

    def wait(seconds: float) -> bool:
        deadline = time.monotonic() + seconds
        while not leaving and time.monotonic() < deadline:
            _ = process.state
            time.sleep(min(0.2, max(deadline - time.monotonic(), 0)))
        return bool(leaving)

    return wait


def _run(state_dir: Path, port: PortFactory) -> int:
    pairing = load(state_dir)
    if pairing is None:
        print("Este PC ainda não está pareado. Execute: promo-agent pair --api <endereço>")
        return 1
    leaving: list[int] = []
    for name in ("SIGINT", "SIGBREAK", "SIGTERM"):
        signal.signal(getattr(signal, name), lambda number, _: leaving.append(number))

    say(f"Agente em execução para {pairing.api_url}. Ctrl+C encerra, esperando o processo sair.")
    supervisor = Supervisor()
    # The Telegram session, if there is one, is watched in its own thread: whatever happens to it,
    # the process the panel starts and stops is not delayed.
    monitor = TelegramMonitor(
        state_dir,
        lambda account: port(
            account.api_id, account.api_hash, account.session, receive_updates=False
        ),
        log=lambda text: say(text),
    )
    monitor.start()
    runner = Runner(
        ApiClient(pairing.api_url, pairing.token), supervisor, log=say, telegram=monitor
    )
    try:
        asked_to_leave = runner.run(waiter(leaving, supervisor))
    finally:
        monitor.stop()
    say("Agente encerrado.")
    return 0 if asked_to_leave else 1


def _telegram_status(state_dir: Path) -> int:
    from promo_agent import telegram_store

    try:
        known = telegram_store.load(state_dir)
    except UnreadableSession:
        print(
            "A sessão do Telegram guardada neste PC não pode ser aberta por este usuário do "
            f"Windows. Execute: {LOGIN_HINT}"
        )
        return 0
    if known is None:
        print(f"Nenhuma sessão do Telegram neste PC. Para conectar, execute: {LOGIN_HINT}")
    else:
        print(
            "Sessão do Telegram guardada neste PC, protegida pelo Windows. O painel mostra se o "
            "Telegram está conectado."
        )
    return 0


def _telegram_login(state_dir: Path, port: PortFactory) -> int:
    enable_ansi()
    blocks = supports_blocks(getattr(sys.stdout, "encoding", None))

    def draw(url: str) -> None:
        print(f"\n{render(url, unicode_blocks=blocks)}\n", flush=True)

    return login(
        Login(
            state_dir=state_dir,
            connect=lambda api_id, api_hash: port(api_id, api_hash, receive_updates=True),
            say=say,
            show_qr=draw,
            ask_password=lambda: getpass.getpass("Senha da verificação em duas etapas: "),
            ask=input,
            ask_secret=getpass.getpass,
        )
    )


def _telegram_logout(state_dir: Path, port: PortFactory) -> int:
    from promo_agent import telegram_store

    account: TelegramAccount | None
    try:
        account = telegram_store.load(state_dir)
    except UnreadableSession:
        telegram_store.forget(state_dir)
        print("A sessão guardada não podia ser aberta e foi removida deste PC.")
        return 0
    if account is None:
        print("Nenhuma sessão do Telegram neste PC.")
        return 0
    telegram = port(account.api_id, account.api_hash, account.session, receive_updates=False)
    try:
        if telegram.check():
            telegram.log_out()
            print("Sessão encerrada no Telegram.")
        else:
            print("A sessão já não estava ativa no Telegram.")
    except (TelegramUnreachable, TelegramBusy):
        print(
            "Não foi possível falar com o Telegram agora. Para encerrar a sessão por lá, abra o "
            "Telegram no celular: Configurações → Dispositivos."
        )
    finally:
        telegram.close()
    telegram_store.forget(state_dir)
    print("Sessão removida deste PC.")
    return 0


def main(argv: Sequence[str] | None = None, *, port: PortFactory = default_port) -> int:
    parser = argparse.ArgumentParser(prog="promo-agent", description="Agente local do Promo Bot")
    parser.add_argument("--state-dir", type=Path, default=default_state_dir())
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("pair", help="parear com um workspace").add_argument("--api", required=True)
    commands.add_parser("run", help="conectar e atender iniciar/parar")
    commands.add_parser("status", help="mostrar o pareamento deste PC")
    commands.add_parser("unpair", help="apagar o pareamento deste PC")
    telegram = commands.add_parser("telegram", help="conta do Telegram usada neste PC")
    telegram_commands = telegram.add_subparsers(dest="telegram_command", required=True)
    telegram_commands.add_parser("login", help="conectar por QR (o QR e a senha ficam neste PC)")
    telegram_commands.add_parser("logout", help="encerrar a sessão e apagá-la deste PC")
    telegram_commands.add_parser("status", help="dizer se há uma sessão guardada neste PC")
    args = parser.parse_args(argv)
    state_dir: Path = args.state_dir

    if args.command == "telegram":
        if args.telegram_command == "status":
            return _telegram_status(state_dir)
        try:
            # A login may happen while `run` is running; not two of them, nor a login and a logout.
            with single_instance(state_dir, "telegram.lock"):
                if args.telegram_command == "login":
                    return _telegram_login(state_dir, port)
                return _telegram_logout(state_dir, port)
        except AlreadyRunning:
            print("Já há outro login ou logout do Telegram em andamento neste PC.")
            return 1

    if args.command == "status":
        pairing = load(state_dir)
        if pairing is None:
            print("Não pareado.")
        else:
            print(f"Pareado com {pairing.api_url} (workspace {pairing.workspace_id}).")
        return 0
    try:
        lock: AbstractContextManager[None] = single_instance(state_dir)
        with lock:
            if args.command == "pair":
                return _pair(state_dir, args.api)
            if args.command == "run":
                return _run(state_dir, port)
            forget(state_dir)
            print("Pareamento apagado deste PC. Remova também o agente no painel.")
            return 0
    except AlreadyRunning:
        print("Já existe um agente em execução neste PC. Encerre-o antes.")
        return 1


def entrypoint() -> None:
    raise SystemExit(main(sys.argv[1:]))


if __name__ == "__main__":
    entrypoint()
