"""Draw a QR code in the terminal: dark modules on a white background, set explicitly, so the
phone can read it on a dark theme too. Pure Python (segno); nothing is sent anywhere."""

from __future__ import annotations

import ctypes
import sys

import segno

#: Light modules around the code. The standard asks for 4; scanners read 2 on a clear background.
QUIET_ZONE = 2
_ON = "\x1b[30;47m"  # black on white
_OFF = "\x1b[0m"


def _rows(url: str) -> list[list[bool]]:
    # Level L: the shortest code that fits a login URL, easiest to read from a screen.
    code = segno.make(url, error="L", boost_error=False)
    body = [[bool(cell) for cell in row] for row in code.matrix]
    width = len(body[0]) + 2 * QUIET_ZONE
    blank = [False] * width
    framed = [[False] * QUIET_ZONE + row + [False] * QUIET_ZONE for row in body]
    return [blank] * QUIET_ZONE + framed + [blank] * QUIET_ZONE


def render(url: str, *, unicode_blocks: bool) -> str:
    rows = _rows(url)
    lines: list[str] = []
    if unicode_blocks:
        glyphs = {(False, False): " ", (True, False): "▀", (False, True): "▄", (True, True): "█"}
        for top, bottom in zip(rows[0::2], [*rows[1::2], [False] * len(rows[0])], strict=True):
            lines.append("".join(glyphs[(a, b)] for a, b in zip(top, bottom, strict=True)))
    else:
        lines = ["".join("##" if dark else "  " for dark in row) for row in rows]
    return "\n".join(f"{_ON}{line}{_OFF}" for line in lines)


def supports_blocks(encoding: str | None) -> bool:
    try:
        "▀▄█".encode(encoding or "ascii")
    except (UnicodeEncodeError, LookupError):
        return False
    return True


def enable_ansi() -> None:
    """Windows consoles only interpret colour sequences once asked to."""

    if sys.platform != "win32":  # pragma: no cover
        return
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = kernel32.GetStdHandle(-11)
    mode = ctypes.c_uint32()
    if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
        kernel32.SetConsoleMode(handle, mode.value | 0x0004)  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
