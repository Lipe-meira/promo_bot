"""The login QR is drawn in the terminal of this PC. The drawing is read back and compared with
the module matrix of the code, so a wrong glyph or an off-by-one would fail here."""

from __future__ import annotations

import re

import segno

from promo_agent.qr import QUIET_ZONE, render

URL = "tg://login?token=c3ludGhldGljLXRva2VuLW5vdC1yZWFs"
ANSI = re.compile(r"\x1b\[[0-9;]*m")


def matrix(url: str) -> list[list[bool]]:
    code = segno.make(url, error="L", boost_error=False)
    return [[bool(cell) for cell in row] for row in code.matrix]


def padded(url: str) -> list[list[bool]]:
    rows = matrix(url)
    width = len(rows[0]) + 2 * QUIET_ZONE
    blank = [False] * width
    body = [[False] * QUIET_ZONE + row + [False] * QUIET_ZONE for row in rows]
    return [blank] * QUIET_ZONE + body + [blank] * QUIET_ZONE


def read_back_half_blocks(drawing: str) -> list[list[bool]]:
    rows: list[list[bool]] = []
    for line in ANSI.sub("", drawing).split("\n"):
        top: list[bool] = []
        bottom: list[bool] = []
        for glyph in line:
            top.append(glyph in "▀█")
            bottom.append(glyph in "▄█")
        rows += [top, bottom]
    return rows


def test_the_half_block_drawing_is_the_code_with_a_quiet_zone() -> None:
    drawing = render(URL, unicode_blocks=True)

    expected = padded(URL)
    got = read_back_half_blocks(drawing)
    if len(got) > len(expected):  # an odd number of rows ends with an empty half line
        got = got[: len(expected)]
    assert got == expected


def test_it_is_dark_on_light_whatever_the_theme_of_the_terminal() -> None:
    drawing = render(URL, unicode_blocks=True)

    # Black modules on a white background are asked for explicitly on every line.
    for line in drawing.split("\n"):
        assert line.startswith("\x1b[30;47m") and line.endswith("\x1b[0m")


def test_without_block_glyphs_each_module_is_two_plain_characters() -> None:
    drawing = render(URL, unicode_blocks=False)

    assert drawing.isascii()
    plain = ANSI.sub("", drawing).split("\n")
    expected = padded(URL)
    assert len(plain) == len(expected)
    for line, row in zip(plain, expected, strict=True):
        assert line == "".join("##" if dark else "  " for dark in row)


def test_the_quiet_zone_is_at_least_two_modules() -> None:
    assert QUIET_ZONE >= 2


def test_a_different_url_draws_a_different_code() -> None:
    assert render(URL, unicode_blocks=True) != render(URL + "x", unicode_blocks=True)
