"""The Telegram session is kept on this PC only, encrypted for this Windows user (DPAPI)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from promo_agent.telegram_store import (
    TelegramAccount,
    UnreadableSession,
    forget,
    has_session,
    load,
    save,
)

ACCOUNT = TelegramAccount(
    api_id=1234567,
    api_hash="0123456789abcdef0123456789abcdef",
    session="1BVtsOKwBu-synthetic-session-string-not-real-AAAA",
)


def test_a_saved_account_comes_back_identical(tmp_path: Path) -> None:
    save(tmp_path, ACCOUNT)

    assert load(tmp_path) == ACCOUNT


def test_nothing_secret_is_readable_in_the_file_or_in_the_repr(tmp_path: Path) -> None:
    save(tmp_path, ACCOUNT)

    stored = b"".join(path.read_bytes() for path in tmp_path.iterdir())
    for secret in (ACCOUNT.session, ACCOUNT.api_hash, str(ACCOUNT.api_id)):
        assert secret.encode() not in stored
    assert ACCOUNT.session not in repr(ACCOUNT) and ACCOUNT.api_hash not in repr(ACCOUNT)


def test_the_file_is_not_a_plain_json_document_of_the_account(tmp_path: Path) -> None:
    save(tmp_path, ACCOUNT)

    for path in tmp_path.iterdir():
        with pytest.raises(ValueError):
            json.loads(path.read_bytes())


def test_without_a_file_there_is_no_session(tmp_path: Path) -> None:
    assert load(tmp_path) is None
    assert has_session(tmp_path) is False


def test_has_session_does_not_need_to_decrypt_anything(tmp_path: Path) -> None:
    save(tmp_path, ACCOUNT)

    assert has_session(tmp_path) is True


def test_forget_removes_the_session_and_is_harmless_when_there_is_none(tmp_path: Path) -> None:
    save(tmp_path, ACCOUNT)

    forget(tmp_path)
    forget(tmp_path)

    assert load(tmp_path) is None
    assert list(tmp_path.iterdir()) == []


def test_saving_again_replaces_the_session(tmp_path: Path) -> None:
    save(tmp_path, ACCOUNT)
    newer = TelegramAccount(ACCOUNT.api_id, ACCOUNT.api_hash, "2NEW-synthetic-session")

    save(tmp_path, newer)

    assert load(tmp_path) == newer
    assert [path.name for path in tmp_path.iterdir()] == ["telegram.session"]


@pytest.mark.parametrize("junk", [b"", b"not encrypted at all", b"\x01\x00\x00\x00" + b"x" * 40])
def test_a_file_this_user_cannot_decrypt_is_reported_never_guessed(
    tmp_path: Path, junk: bytes
) -> None:
    (tmp_path / "telegram.session").write_bytes(junk)

    with pytest.raises(UnreadableSession):
        load(tmp_path)


def test_a_file_that_decrypts_to_something_else_is_also_unreadable(tmp_path: Path) -> None:
    from promo_agent.dpapi import protect

    (tmp_path / "telegram.session").write_bytes(protect(b'{"api_id": "x"}'))

    with pytest.raises(UnreadableSession):
        load(tmp_path)
