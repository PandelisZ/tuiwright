"""The emulator must agree with real terminals on sequences modern TUIs send."""

from __future__ import annotations

import time

import pytest

from tuiwright._emulator import Emulator
from tuiwright.screen import Position, Screen


def render(data: bytes | str, cols: int = 40, rows: int = 5) -> Screen:
    emu = Emulator(cols=cols, rows=rows)
    emu.feed(data.encode() if isinstance(data, str) else data)
    return Screen.from_emulator(emu)


@pytest.mark.parametrize(
    "sequence",
    [
        b"\x1b[4:3m",  # undercurl
        b"\x1b[38:2::255:0:0m",
        b"\x1b[58;2;255;0;0m",  # underline colour
        b"\x1bP+q544e\x1b\\",
        b"\x1b_Gi=1;AAAA\x1b\\",
        b"\x1b]8;;http://example.com\x1b\\",
        b"\x1b[>15u",
        b"\x1b[<1u",  # Roder sends this on exit; an earlier parser drew "1u"
        b"\x1b[=1;1u",
        b"\x1b[>4;2m",
        b"\x1b[!p",
        b"\x1b[2 q",
        b"\x1b[?2026$p",
        b"\x1b[1;2;3A",  # wrong parameter count
        b"\x1b[?5n",
        b"\x1b]0;cut short\x1b[0m",
    ],
)
@pytest.mark.parametrize("split", [False, True])
def test_no_sequence_leaks_onto_the_screen(sequence: bytes, split: bool) -> None:
    emu = Emulator(cols=20, rows=2)
    data = sequence + b"ok"
    for chunk in [bytes([b]) for b in data] if split else [data]:
        emu.feed(chunk)
    assert Screen.from_emulator(emu).text.strip() == "ok"


def test_colon_and_semicolon_colours_agree() -> None:
    expected = render("\x1b[38;2;255;136;0mx").cell(0, 0)
    assert expected.fg.rgb == "ff8800"
    assert render("\x1b[38:2::255:136:0mx").cell(0, 0) == expected
    assert render("\x1b[38:2:255:136:0mx").cell(0, 0) == expected


def test_underline_colour_does_not_become_other_attributes() -> None:
    cell = render("\x1b[1;58;2;4;7;9;3mx").cell(0, 0)
    assert (cell.bold, cell.italic, cell.underline, cell.reverse) == (True, True, False, False)
    assert cell.underline_color.rgb == "040709"


def test_wide_characters_have_no_phantom_spaces() -> None:
    s = render("你好 world")
    assert s.text.startswith("你好 world")
    assert s.contains("你好")
    # Columns, not string offsets: each wide character fills two cells.
    assert s.find("world") == [Position(0, 5)]
    assert s.cell(0, 1).char == ""


def test_text_after_zero_width_characters_survives() -> None:
    s = render("\u2699\ufe0f Menu 👩\u200d💻 done")
    assert "\u2699\ufe0f Menu" in s.text
    assert "done" in s.text


def test_emoji_presentation_is_two_cells_wide() -> None:
    assert render("\u2699\ufe0f x").find("x") == [Position(0, 3)]
    assert render("\u2699 x").find("x") == [Position(0, 2)]


def test_alternate_screen_restores_the_shell() -> None:
    emu = Emulator(cols=20, rows=4)
    emu.feed(b"$ app\r\n\x1b[?1049h\x1b[HFULL SCREEN")
    assert Screen.from_emulator(emu).text.strip() == "FULL SCREEN"
    emu.feed(b"\x1b[?1049lgoodbye")
    assert Screen.from_emulator(emu).text.strip() == "$ app\ngoodbye"


def test_alternate_screen_restore_after_shrinking() -> None:
    emu = Emulator(cols=20, rows=6)
    emu.feed(b"1\r\n2\r\n3\r\n4\r\n5\r\nprompt\x1b[?1049h")
    emu.resize(4, 2)
    emu.feed(b"\x1b[?1049l")
    s = Screen.from_emulator(emu)
    assert s.text == "5\nprom"
    assert s.cursor.row == 1


def test_scroll_and_repeat() -> None:
    assert render(b"a\r\nb\r\nc\x1b[1S", rows=3).text == "b\nc\n"
    assert render(b"a\r\nb\x1b[1T", rows=3).text == "\na\nb"
    assert render(b"-\x1b[3b").text.startswith("----")


@pytest.mark.parametrize(
    ("query", "reply"),
    [
        (b"ab\x1b[6n", b"\x1b[1;3R"),
        (b"\x1b[5n", b"\x1b[0n"),
        (b"\x1b[c", b"\x1b[?62;22c"),
        (b"\x1b[?u", b"\x1b[?0u"),
        (b"\x1b[>5u\x1b[?u", b"\x1b[?5u"),
        (b"\x1b[?2004h\x1b[?2004$p", b"\x1b[?2004;1$y"),
        (b"\x1b[18t", b"\x1b[8;5;40t"),
        (b"\x1b]11;?\x07", b"\x1b]11;rgb:0000/0000/0000\x07"),
        (b"\x1bP+q544e\x1b\\", b"\x1bP0+r\x1b\\"),
    ],
)
def test_queries_are_answered(query: bytes, reply: bytes) -> None:
    replies: list[bytes] = []
    Emulator(cols=40, rows=5, on_reply=replies.append).feed(query)
    assert replies == [reply]


def test_kitty_flags_stack() -> None:
    emu = Emulator(cols=10, rows=2)
    for data, flags in [
        (b"\x1b[>1u", 1),
        (b"\x1b[>15u", 15),
        (b"\x1b[<u", 1),
        (b"\x1b[=2;2u", 3),
        (b"\x1b[=1;3u", 2),
        (b"\x1b[?1049h", 0),  # each screen has its own stack
        (b"\x1b[?1049l", 2),
        (b"\x1b[<9u", 0),
    ]:
        emu.feed(data)
        assert emu.kitty_flags == flags, data


def test_title_clipboard_bell_and_osc_log() -> None:
    emu = Emulator(cols=10, rows=2)
    emu.feed(b"\x1b]2;My App\x07\x1b]52;c;aMOpbGxv\x07\x07\x1b]9;4;1;50\x1b\\")
    assert emu.title == "My App"
    assert emu.clipboard == "héllo"
    assert emu.bell_count == 1  # the BELs ending an OSC don't count
    assert ("9", "4;1;50") in emu.osc_log


@pytest.mark.parametrize(
    ("start", "end"), [("\x1b]0;", "\x07"), ("\x1b]0;", "\x1b\\"), ("\x1b_G", "\x1b\\"), ("\x1bPq", "\x1b\\")]
)
def test_megabytes_in_one_string_sequence(start: str, end: str) -> None:
    """Images arrive as thousands of chunks; rescanning them all took minutes."""
    emu = Emulator(cols=20, rows=2)
    began = time.monotonic()
    emu.feed(start.encode())
    for _ in range(4000):
        emu.feed(b"x" * 1000)
    for byte in end.encode() + b"done":
        emu.feed(bytes([byte]))
    assert Screen.from_emulator(emu).row(0) == "done"
    assert time.monotonic() - began < 5


def test_a_string_cut_short_across_chunks() -> None:
    emu = Emulator(cols=20, rows=2)
    for chunk in (b"\x1b]0;tit", b"le", b"\x1b", b"[1mok"):
        emu.feed(chunk)
    screen = Screen.from_emulator(emu)
    assert screen.row(0) == "ok"
    assert screen.cell(0, 0).bold
