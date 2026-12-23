"""Unit tests for the Screen / Region model."""

from __future__ import annotations

import pytest

from tuiwright._emulator import Emulator
from tuiwright.screen import Position, Screen


def make_screen(rendered: list[str], cols: int | None = None) -> Screen:
    """Build a Screen by feeding plain text rows to a fresh emulator."""
    cols = cols if cols is not None else max(len(r) for r in rendered)
    rows = len(rendered)
    emu = Emulator(cols=cols, rows=rows)
    payload = "\r\n".join(r.ljust(cols) for r in rendered)
    emu.feed(payload.encode("utf-8"))
    return Screen.from_emulator(emu)


class TestScreenBasics:
    def test_text_concatenates_rows(self) -> None:
        s = make_screen(["hello", "world"])
        assert s.text == "hello\nworld"

    def test_row_indexing(self) -> None:
        s = make_screen(["abc", "def"])
        assert s.row(0) == "abc"
        assert s.row(1) == "def"

    def test_default_cell(self) -> None:
        s = make_screen(["x"], cols=5)
        assert s.cells[0][0].char == "x"
        assert s.cells[0][1].char == " "
        assert s.cells[0][1].has_default_attrs()

    def test_dimensions(self) -> None:
        s = make_screen(["hello"], cols=10)
        assert s.cols == 10
        assert s.rows == 1


class TestSearch:
    def test_find_returns_positions(self) -> None:
        s = make_screen(["one two", "two one"])
        hits = s.find("two")
        assert hits == [Position(0, 4), Position(1, 0)]

    def test_find_regex(self) -> None:
        s = make_screen(["error 42", "warn 7"])
        hits = s.find(r"\d+", regex=True)
        assert {h.col for h in hits} >= {5, 6}

    def test_row_containing(self) -> None:
        s = make_screen(["nope", "yes target", "nope"])
        assert s.row_containing("target") == 1
        assert s.row_containing("missing") is None

    def test_contains(self) -> None:
        s = make_screen(["hi"])
        assert s.contains("hi")
        assert not s.contains("bye")


class TestEquality:
    def test_two_identical_screens_are_equal(self) -> None:
        a = make_screen(["same", "rows"])
        b = make_screen(["same", "rows"])
        assert a == b

    def test_differing_text_unequal(self) -> None:
        a = make_screen(["one"])
        b = make_screen(["two"])
        assert a != b


class TestRegion:
    def test_explicit_rows_cols(self) -> None:
        s = make_screen(["aaaa", "bbbb", "cccc", "dddd"])
        r = s.region(rows=(1, 3), cols=(0, 4))
        assert r.text == "bbbb\ncccc"
        assert r.rows == 2
        assert r.cols == 4

    def test_titled_region_detection(self) -> None:
        s = make_screen(
            [
                "┌─ Logs ──┐",
                "│ line 1  │",
                "│ line 2  │",
                "└─────────┘",
            ]
        )
        r = s.region(title="Logs")
        assert r is not None
        assert "line 1" in r.text
        assert "line 2" in r.text

    def test_titled_region_missing(self) -> None:
        s = make_screen(["just text"])
        try:
            s.region(title="Logs")
        except LookupError:
            pass
        else:
            raise AssertionError("expected LookupError")

    def test_every_ratatui_border_type(self) -> None:
        for tl, tr, bl, br, h, v in ("┌┐└┘─│", "╭╮╰╯─│", "┏┓┗┛━┃", "╔╗╚╝═║"):
            s = make_screen(
                [f"{tl}{h} Logs {h}{tr}", f"{v} line 1 {v}"[:9] + v, f"{bl}{h * 8}{br}"]
            )
            assert s.region(title="Logs").text.strip() == "line 1", tl

    def test_border_with_close_button_and_second_title(self) -> None:
        """Roder's modals put a clickable close button next to the corner."""
        s = make_screen(
            [
                "Menu bar: Menu",
                "  ╭ Menu (Esc close) ── \u00d7 ╮",
                "  │ Models                │",
                "  ├───────────────────────┤",
                "  │ Themes                │",
                "  ╰───────────────────────╯",
            ]
        )
        for title in ("Menu", "\u00d7"):
            r = s.region(title=title)
            assert (r.top, r.bottom, r.left, r.right) == (2, 5, 3, 26)

    def test_side_by_side_boxes(self) -> None:
        s = make_screen(["╭ A ─╮╭ B ─╮", "│ 1  ││ 2  │", "╰────╯╰────╯"])
        assert s.region(title="A").text.strip() == "1"
        assert s.region(title="B").text.strip() == "2"

    def test_text_between_boxes_is_not_a_title(self) -> None:
        s = make_screen(["╭──╮ B ╭──╮", "│  │   │  │", "╰──╯   ╰──╯"])
        with pytest.raises(LookupError):
            s.region(title="B")

    def test_region_find_returns_screen_positions(self) -> None:
        s = make_screen(["╭ A ─╮╭ B ─╮", "│ x  ││ x  │", "╰────╯╰────╯"])
        r = s.region(title="B")
        assert r.find("x") == [Position(1, 8)]
        assert r.cell(0, 1).char == "x"
        assert len(r.cells) == 1


class TestMaskAndDiff:
    def test_mask_hides_only_the_match(self) -> None:
        s = make_screen(["thread 1a2b idle"])
        assert s.mask(r"(?<=thread )\w+", regex=True).text == "thread XXXX idle"
        assert s.mask("absent") == s

    def test_mask_covers_wide_characters_by_column(self) -> None:
        emu = Emulator(cols=8, rows=1)
        emu.feed("你好 x".encode())
        s = Screen.from_emulator(emu)
        assert s.mask("好", char="*").row_padded(0) == "你** x  "

    def test_mask_rejects_long_replacement(self) -> None:
        with pytest.raises(ValueError, match="single character"):
            make_screen(["x"]).mask("x", char="ab")

    def test_diff(self) -> None:
        a = make_screen(["one", "two"])
        assert a.diff(a) == ""
        assert a.diff(make_screen(["one", "2  "])) == "row 1:\n  - two\n  + 2"
        assert a.diff(make_screen(["one"])) == "size: 3x2 -> 3x1"
        red = make_screen(["\x1b[31mone\x1b[0m", "two"], cols=3)
        assert a.diff(red) == "row 0: style changed in columns 0-2"


def test_exact_box_title_wins() -> None:
    s = make_screen(
        [
            "╭ Settings (advanced) ╮",
            "│ first               │",
            "╰─────────────────────╯",
            "╭─ Settings ───── x ─╮ ",
            "│ second             │ ",
            "╰────────────────────╯ ",
        ]
    )
    assert "second" in s.region(title="Settings").text
    assert "first" in s.region(title="Settings (").text
    assert "first" in s.region(title="Sett").text
