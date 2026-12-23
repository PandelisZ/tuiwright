"""The emulator against what Alacritty, Ghostty and xterm.js show for the same bytes.

``scripts/conformance.py`` records the expected results.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tuiwright._emulator import Emulator
from tuiwright.screen import Cell, Color, Screen

CASES: dict[str, Any] = json.loads(
    (Path(__file__).parent / "data" / "conformance.json").read_text(encoding="utf-8")
)

# These three keep the character narrow. We follow Unicode, ratatui, kitty and
# WezTerm: U+FE0F makes it two cells wide.
EMOJI_PRESENTATION = {"vs16", "keycap"}


def _color(value: str) -> Color:
    if value.isdigit():
        return Color.from_index(int(value))
    return Color.parse(value)


def _cell(style: list[Any], char: str) -> Cell:
    fg, bg, flags, underline, link = style
    names = {"b": "bold", "d": "dim", "i": "italic", "r": "reverse", "h": "hidden", "s": "strike"}
    attrs: dict[str, Any] = {names[f]: True for f in flags}
    return Cell(char, _color(fg), _color(bg), underline_style=underline, link=link, **attrs)


def _differences(screen: Screen, expected: dict[str, Any]) -> list[str]:
    if [screen.row(r) for r in range(screen.rows)] != expected["rows"]:
        return [f"text: {screen.text!r} != {chr(10).join(expected['rows'])!r}"]
    found = []
    if [screen.cursor.row, screen.cursor.col] != expected["cursor"]:
        found.append(f"cursor: {screen.cursor} != {expected['cursor']}")
    plain = ["default", "default", "", "none", ""]
    for r, row in enumerate(screen.cells):
        for c, cell in enumerate(row):
            want = _cell(expected["styles"].get(f"{r},{c}", plain), cell.char)
            # Compare only what every engine reports.
            have = Cell(
                cell.char, cell.fg, cell.bg, cell.bold, cell.dim, cell.italic,
                cell.underline_style, reverse=cell.reverse, hidden=cell.hidden,
                strike=cell.strike, link=cell.link,
            )  # fmt: skip
            if have != want:
                found.append(f"cell {r},{c}: {have} != {want}")
    return found


@pytest.mark.parametrize("name", [n for n in CASES if n not in EMOJI_PRESENTATION])
@pytest.mark.parametrize("split", [False, True], ids=["whole", "split"])
def test_matches_a_real_terminal(name: str, split: bool) -> None:
    case = CASES[name]
    data = case["input"].encode()
    emu = Emulator(cols=20, rows=8)
    for chunk in [data[i : i + 1] for i in range(len(data))] if split else [data]:
        emu.feed(chunk)
    screen = Screen.from_emulator(emu)
    results = [_differences(screen, expected) for expected in case["accepted"]]
    assert [] in results, f"input {case['input']!r}\n" + "\n".join(r[0] for r in results if r)
