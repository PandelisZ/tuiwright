"""Screenshots, drawn without any external program."""

from __future__ import annotations

import io
from pathlib import Path
from xml.etree import ElementTree

import pytest
from PIL import Image

from tuiwright import PNGSnapshotExtension, TuiSession
from tuiwright._emulator import Emulator
from tuiwright._glyphs import Rect, shapes
from tuiwright._render import (
    BACKGROUND,
    CELL_HEIGHT,
    CELL_WIDTH,
    cell_colors,
    screen_png,
    screen_svg,
)
from tuiwright.screen import Cell, Color, Screen


def render(data: str, cols: int = 10, rows: int = 3) -> Screen:
    emu = Emulator(cols=cols, rows=rows)
    emu.feed(("\x1b[?25l" + data).encode())
    return Screen.from_emulator(emu)


def pixels(screen: Screen) -> Image.Image:
    return Image.open(io.BytesIO(screen_png(screen, scale=1))).convert("RGB")


def test_png_size_and_background() -> None:
    image = pixels(render("\x1b[48;2;1;2;3m \x1b[0m"))
    assert image.size == (10 * CELL_WIDTH, 3 * CELL_HEIGHT)
    assert image.getpixel((4, 4)) == (1, 2, 3)
    assert image.getpixel((CELL_WIDTH, 4)) == tuple(bytes.fromhex(BACKGROUND))


def test_every_character_leaves_a_mark() -> None:
    blank = pixels(render(""))
    for char in "aé─╭█▒⠋→你👍":
        assert pixels(render(char)).tobytes() != blank.tobytes(), char


@pytest.mark.parametrize("box", ["┌┐└┘│─", "┏┓┗┛┃━", "╔╗╚╝║═", "╭╮╰╯│─"])
def test_borders_join_up(box: str) -> None:
    """Walking along each border never crosses the background."""
    tl, tr, bl, br, v, h = box
    image = pixels(render(f"{tl}{h}{h}{tr}\r\n{v}  {v}\r\n{bl}{h}{h}{br}", cols=4))
    background = tuple(bytes.fromhex(BACKGROUND))
    for y in range(CELL_HEIGHT, 2 * CELL_HEIGHT):
        row = [image.getpixel((x, y)) != background for x in range(CELL_WIDTH)]
        assert any(row), y
    for x in range(CELL_WIDTH, 3 * CELL_WIDTH):
        assert any(image.getpixel((x, y)) != background for y in range(CELL_HEIGHT)), x


def test_box_characters_cover_the_whole_block() -> None:
    for code in range(0x2500, 0x25A0):
        drawn = shapes(chr(code), 9, 20)
        if drawn is None:
            assert 0x2571 <= code <= 0x2573  # diagonals: the font has them
        else:
            for shape in drawn:
                if isinstance(shape, Rect):
                    assert 0 <= shape.x0 < shape.x1 <= 9, chr(code)
                    assert 0 <= shape.y0 < shape.y1 <= 20, chr(code)


def test_reverse_dim_and_hidden_colours() -> None:
    red = Color.parse("ff0000")
    assert cell_colors(Cell("x", fg=red))[0] == "ff0000"
    assert cell_colors(Cell("x", fg=red, reverse=True)) == (BACKGROUND, "ff0000")
    assert cell_colors(Cell("x", fg=red, dim=True))[0] not in ("ff0000", BACKGROUND)
    assert cell_colors(Cell("x", fg=red, hidden=True)) == (BACKGROUND, BACKGROUND)


def test_svg_is_well_formed_and_readable() -> None:
    svg = screen_svg(render("a  b <&>\r\n\x1b[4:3;1;31m你好\x1b[0m ─█"), label="Demo")
    root = ElementTree.fromstring(svg)
    assert root.get("aria-label") == "Demo. a b <&> 你好"
    texts = [node.text for node in root.iter("{http://www.w3.org/2000/svg}text")]
    assert texts == ["a  b <&>", "你", "好"]
    assert "underline wavy" in svg


async def test_session_screenshots(tui: TuiSession, demo_cmd: list[str], tmp_path: Path) -> None:
    await tui.start(demo_cmd)
    await tui.wait_for_text("Events:")
    await tui.wait_for_stable()
    before = tui.png(out_path=tmp_path / "screen.png")
    assert (tmp_path / "screen.png").read_bytes() == before == tui.png()
    assert tui.svg(out_path=tmp_path / "screen.svg") == (tmp_path / "screen.svg").read_text()
    await tui.type("more")
    await tui.wait_for_text("more")
    assert not PNGSnapshotExtension().matches(serialized_data=tui.png(), snapshot_data=before)
