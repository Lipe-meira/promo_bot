"""The pairing kept on this PC. The token is encrypted with Windows DPAPI for the current user:
copying the file to another account or machine does not copy the access."""

from __future__ import annotations

import base64
import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

from promo_agent.dpapi import protect, unprotect

if sys.platform != "win32":  # pragma: no cover - this agent is a Windows program
    raise ImportError("promo_agent runs on Windows only")

_FILE = "pairing.json"


@dataclass(frozen=True)
class Pairing:
    api_url: str
    workspace_id: str
    token: str = field(repr=False)


def save(state_dir: Path, pairing: Pairing) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    protected = protect(pairing.token.encode())
    document = {
        "api_url": pairing.api_url,
        "workspace_id": pairing.workspace_id,
        "token_protected": base64.b64encode(protected).decode(),
    }
    temporary = state_dir / f"{_FILE}.tmp"
    temporary.write_text(json.dumps(document), encoding="utf-8")
    os.replace(temporary, state_dir / _FILE)


def load(state_dir: Path) -> Pairing | None:
    try:
        document = json.loads((state_dir / _FILE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    token = unprotect(base64.b64decode(document["token_protected"]))
    return Pairing(document["api_url"], document["workspace_id"], token.decode())


def forget(state_dir: Path) -> None:
    (state_dir / _FILE).unlink(missing_ok=True)
