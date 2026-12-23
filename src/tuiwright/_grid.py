"""The character grid: what a terminal does with text, movement and erasing.

This module knows nothing about escape sequences; ``_emulator.py`` translates
those into calls here. Behaviour follows xterm, and is checked against
Alacritty, Ghostty and xterm.js (see ``tests/test_conformance.py``).
"""

from __future__ import annotations

import unicodedata
from collections import deque
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import Final

from wcwidth import wcswidth, wcwidth

from tuiwright.screen import Cell

BLANK: Final = Cell()
_TAB_WIDTH: Final = 8

# DEC Special Graphics: what ``ESC ( 0`` turns ASCII into. ncurses draws
# borders with it when it doesn't trust the terminal's Unicode support.
_LINE_DRAWING: Final = str.maketrans(
    "`afgjklmnopqrstuvwxyz{|}~", "◆▒°±┘┐┌└┼⎺⎻─⎼⎽├┤┴┬│≤≥π≠£·"
)


@lru_cache(maxsize=4096)
def char_width(char: str) -> int:
    # Terminals give spacing combining marks (Devanagari vowel signs, say) a
    # cell of their own; wcwidth counts them as part of the base character.
    return 1 if unicodedata.category(char) == "Mc" else max(0, wcwidth(char))


class Line(list[Cell]):
    """One row of cells. ``frozen`` caches its tuple until the next change."""

    __slots__ = ("frozen",)

    def __init__(self, cells: list[Cell]) -> None:
        super().__init__(cells)
        self.frozen: tuple[Cell, ...] | None = None

    def freeze(self) -> tuple[Cell, ...]:
        if self.frozen is None:
            self.frozen = tuple(self)
        return self.frozen


@dataclass
class SavedCursor:
    """What DECSC saves and DECRC restores."""

    y: int = 0
    x: int = 0
    pen: Cell = BLANK
    wrap_pending: bool = False
    origin: bool = False
    shifted: bool = False
    drawing: tuple[bool, bool] = (False, False)


class Grid:
    def __init__(self, cols: int, rows: int, scrollback: int) -> None:
        self.cols = cols
        self.rows = rows
        self.history: deque[tuple[Cell, ...]] = deque(maxlen=scrollback)
        self._styled: dict[Cell, dict[str, Cell]] = {}
        self.reset()

    def reset(self) -> None:
        """Back to power-on state. History survives, as in xterm."""
        self.pen = BLANK
        self.y = 0
        self.x = 0
        # Set after writing the last column: the *next* character wraps.
        self.wrap_pending = False
        self.autowrap = True
        self.insert = False
        self.origin = False
        self.newline_mode = False
        self.shifted = False  # SO/SI: which of the two character sets is active
        self.drawing = [False, False]  # whether each set is line drawing
        self.tabs = set(range(0, self.cols, _TAB_WIDTH))
        self.lines = [self._blank_line() for _ in range(self.rows)]
        self._main: list[Line] | None = None  # the main screen while in the alternate one
        self.saved = {False: SavedCursor(), True: SavedCursor()}
        self.top = 0
        self.bottom = self.rows - 1

    # -- pen -------------------------------------------------------------

    @property
    def pen(self) -> Cell:
        """Attributes for new text, held as a blank cell."""
        return self._pen

    @pen.setter
    def pen(self, value: Cell) -> None:
        self._pen = value
        # Equal cells are shared, so a full screen costs one lookup per cell.
        self._cells = self._styled.setdefault(value, {})
        self._erased = Cell(bg=value.bg) if not value.bg.is_default else BLANK

    def _cell(self, char: str) -> Cell:
        cell = self._cells.get(char)
        if cell is None:
            cell = self._cells[char] = replace(self._pen, char=char)
        return cell

    def _blank_line(self) -> Line:
        return Line([BLANK] * self.cols)

    def _erased_line(self) -> Line:
        return Line([self._erased] * self.cols)

    # -- drawing ---------------------------------------------------------

    def draw(self, text: str) -> None:
        if self.drawing[self.shifted]:
            text = text.translate(_LINE_DRAWING)
        for char in text:
            width = 1 if char < "\u0300" else char_width(char)
            if width == 0:
                self._combine(char)
            else:
                self._put(char, width)

    def _put(self, char: str, width: int) -> None:
        if self.wrap_pending and self.autowrap:
            self._wrap()
        if self.x + width > self.cols:
            if width > self.cols or not self.autowrap:
                return
            # A wide character never straddles two rows.
            self._write(self.lines[self.y], self.x, [self._cell(" ")])
            self._wrap()
        if self.insert:
            self.insert_chars(width)
        line, x = self.lines[self.y], self.x
        self._write(line, x, [self._cell(char)] if width == 1 else [self._cell(char), self._cell("")])
        self.x += width
        self.wrap_pending = False
        if self.x == self.cols:
            self.x -= 1
            self.wrap_pending = self.autowrap

    def _wrap(self) -> None:
        self.x = 0
        self.wrap_pending = False
        self.index()

    def _combine(self, char: str) -> None:
        """Attach a zero-width character to the one before the cursor."""
        x = self.x if self.wrap_pending else self.x - 1
        line = self.lines[self.y]
        if x > 0 and line[x].char == "":
            x -= 1
        if x < 0:
            return
        before = line[x]
        after = replace(before, char=before.char + char)
        line[x] = after
        line.frozen = None
        # Emoji presentation widens symbols such as U+2699 to two cells in the
        # width tables TUIs lay out with. (Alacritty keeps them narrow.)
        if char == "\ufe0f" and x + 1 < self.cols and wcswidth(before.char) == 1:
            if wcswidth(after.char) == 2:
                self._write(line, x + 1, [replace(before, char="")], keep_left=True)
                self.wrap_pending = self.autowrap and x + 2 == self.cols
                self.x = min(x + 2, self.cols - 1)

    def _write(self, line: Line, x: int, cells: list[Cell], *, keep_left: bool = False) -> None:
        """Replace cells, blanking the other half of any wide character cut in two."""
        end = x + len(cells)
        if line[x].char == "" and x > 0 and not keep_left:
            line[x - 1] = replace(line[x - 1], char=" ")
        if end < self.cols and line[end].char == "":
            line[end] = replace(line[end], char=" ")
        line[x:end] = cells
        line.frozen = None

    # -- movement --------------------------------------------------------

    def move_to(self, y: int, x: int) -> None:
        """Absolute move; ``y`` counts from the top margin in origin mode."""
        low, high = (self.top, self.bottom) if self.origin else (0, self.rows - 1)
        self.y = min(max(y + low, low), high)
        self.move_to_column(x)

    def move_to_column(self, x: int) -> None:
        self.x = min(max(x, 0), self.cols - 1)
        self.wrap_pending = False

    def move_vertically(self, count: int) -> None:
        """Relative move that stops at a margin, unless already outside it."""
        if count < 0:
            limit = self.top if self.y >= self.top else 0
            self.y = max(self.y + count, limit)
        else:
            limit = self.bottom if self.y <= self.bottom else self.rows - 1
            self.y = min(self.y + count, limit)
        self.wrap_pending = False

    def tab(self, count: int = 1) -> None:
        for _ in range(count):
            self.x = min((t for t in self.tabs if self.x < t < self.cols), default=self.cols - 1)

    def back_tab(self, count: int = 1) -> None:
        for _ in range(count):
            self.x = max((t for t in self.tabs if t < self.x), default=0)
        self.wrap_pending = False

    def index(self) -> None:
        """Down one row, scrolling at the bottom margin."""
        if self.y == self.bottom:
            self.scroll_up(1)
        elif self.y < self.rows - 1:
            self.y += 1

    def reverse_index(self) -> None:
        if self.y == self.top:
            self.scroll_down(1)
        elif self.y > 0:
            self.y -= 1
        self.wrap_pending = False

    def set_margins(self, top: int, bottom: int) -> None:
        bottom = min(bottom, self.rows - 1)
        if top < bottom:
            self.top, self.bottom = top, bottom
            self.move_to(0, 0)

    # -- scrolling, inserting and deleting ---------------------------------

    def scroll_up(self, count: int, top: int | None = None) -> None:
        keep_history = top is None and self.top == 0 and self._main is None
        top = self.top if top is None else top
        count = min(count, self.bottom - top + 1)
        if keep_history:
            self.history.extend(line.freeze() for line in self.lines[top : top + count])
        del self.lines[top : top + count]
        at = self.bottom - count + 1
        self.lines[at:at] = [self._erased_line() for _ in range(count)]

    def scroll_down(self, count: int, top: int | None = None) -> None:
        top = self.top if top is None else top
        count = min(count, self.bottom - top + 1)
        del self.lines[self.bottom - count + 1 : self.bottom + 1]
        self.lines[top:top] = [self._erased_line() for _ in range(count)]

    def insert_lines(self, count: int) -> None:
        if self.top <= self.y <= self.bottom:
            self.scroll_down(count, self.y)
            self.move_to_column(0)

    def delete_lines(self, count: int) -> None:
        if self.top <= self.y <= self.bottom:
            self.scroll_up(count, self.y)
            self.move_to_column(0)

    def insert_chars(self, count: int) -> None:
        line, x = self.lines[self.y], self.x
        count = min(count, self.cols - x)
        self._write(line, x, [])  # split a wide character under the cursor
        kept = list(line[x : self.cols - count])
        if kept and len(kept) < self.cols - x and line[self.cols - count].char == "":
            kept[-1] = replace(kept[-1], char=" ")  # its right half falls off
        line[x:] = [self._erased] * count + kept
        line.frozen = None
        self.wrap_pending = False

    def delete_chars(self, count: int) -> None:
        line, x = self.lines[self.y], self.x
        count = min(count, self.cols - x)
        self._write(line, x, [self._erased] * count)
        del line[x : x + count]
        line.extend([self._erased] * count)
        self.wrap_pending = False

    # -- erasing -----------------------------------------------------------

    def erase_chars(self, count: int) -> None:
        self._erase(self.y, self.x, min(self.x + count, self.cols))

    def erase_line(self, how: int) -> None:
        start, end = {0: (self.x, self.cols), 1: (0, self.x + 1), 2: (0, self.cols)}.get(how, (0, 0))
        self._erase(self.y, start, end)

    def erase_display(self, how: int) -> None:
        if how == 3:  # scrollback only: the screen stays as it is
            self.history.clear()
            return
        if how in (0, 1):
            self.erase_line(how)
        rows = {0: range(self.y + 1, self.rows), 1: range(self.y), 2: range(self.rows)}
        for y in rows.get(how, ()):
            self._erase(y, 0, self.cols)

    def _erase(self, y: int, start: int, end: int) -> None:
        if start < end:
            self._write(self.lines[y], start, [self._erased] * (end - start))
            self.wrap_pending = False

    def fill(self, char: str) -> None:
        """DECALN, the screen alignment test."""
        self.lines = [Line([Cell(char)] * self.cols) for _ in range(self.rows)]
        self.top, self.bottom = 0, self.rows - 1
        self.y = self.x = 0
        self.wrap_pending = False

    # -- saved cursor and alternate screen -----------------------------------

    @property
    def in_alt_screen(self) -> bool:
        return self._main is not None

    def save_cursor(self) -> None:
        self.saved[self.in_alt_screen] = SavedCursor(
            self.y, self.x, self.pen, self.wrap_pending, self.origin, self.shifted,
            (self.drawing[0], self.drawing[1]),
        )  # fmt: skip

    def restore_cursor(self) -> None:
        saved = self.saved[self.in_alt_screen]
        self.y = min(saved.y, self.rows - 1)
        self.x = min(saved.x, self.cols - 1)
        self.pen = saved.pen
        self.wrap_pending = saved.wrap_pending
        self.origin = saved.origin
        self.shifted = saved.shifted
        self.drawing = list(saved.drawing)

    def enter_alt_screen(self) -> None:
        if self._main is None:
            self._main = self.lines
            self.lines = [self._erased_line() for _ in range(self.rows)]

    def leave_alt_screen(self) -> None:
        if self._main is not None:
            self.lines, self._main = self._main, None

    # -- resizing ------------------------------------------------------------

    def resize(self, cols: int, rows: int) -> None:
        """Change size without re-wrapping: apps redraw after SIGWINCH.

        If the cursor would end up below the last row, rows leave at the top,
        so the line being edited stays visible.
        """
        in_alt = self.in_alt_screen
        main_y = self.saved[False].y if in_alt else self.y
        overflow = max(0, main_y - (rows - 1))
        main = self._main if self._main is not None else self.lines
        self.history.extend(line.freeze() for line in main[:overflow])
        self.saved[False].y = max(0, self.saved[False].y - overflow)
        if in_alt:
            self._main = self._fit(main[overflow:], cols, rows)
            alt_overflow = max(0, self.y - (rows - 1))
            self.lines = self._fit(self.lines[alt_overflow:], cols, rows)
            self.y -= alt_overflow
        else:
            self.lines = self._fit(main[overflow:], cols, rows)
            self.y -= overflow
        if cols > self.cols:
            first = -(-self.cols // _TAB_WIDTH) * _TAB_WIDTH
            self.tabs.update(range(first, cols, _TAB_WIDTH))
        self.cols, self.rows = cols, rows
        self.x = min(self.x, cols - 1)
        self.wrap_pending = False
        self.top, self.bottom = 0, rows - 1

    @staticmethod
    def _fit(lines: list[Line], cols: int, rows: int) -> list[Line]:
        out = []
        for line in lines[:rows]:
            cells = list(line[:cols])
            if len(line) > cols and line[cols].char == "":
                cells[-1] = replace(cells[-1], char=" ")
            out.append(Line(cells + [BLANK] * (cols - len(cells))))
        return out + [Line([BLANK] * cols) for _ in range(rows - len(out))]
