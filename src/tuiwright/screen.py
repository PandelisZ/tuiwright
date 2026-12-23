"""Layer 4: the public screen model.

These types are what users of tuiwright write assertions against. The
emulator (``_emulator.py``) is internal; ``Screen`` is the stable
contract.

Cells are addressed ``(row, col)`` with 0-based indices. Rows count
from the top of the visible viewport; cols count from the left.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from tuiwright._emulator import Emulator


# -----------------------------------------------------------------------
# Primitives
# -----------------------------------------------------------------------


class Position(NamedTuple):
    row: int
    col: int


@dataclass(frozen=True, slots=True)
class Color:
    """A foreground or background colour.

    The 16 colours a terminal theme defines have a ``name``: ``"red"``,
    ``"brightblack"``… Any other colour has ``rgb``, a hex triple such as
    ``"ff8800"``, and an empty name. ``"default"`` is the terminal's own.
    """

    name: str = "default"
    rgb: str | None = None

    @classmethod
    def from_index(cls, index: int) -> Color:
        """One of the 256 palette colours; the first 16 are the named ones."""
        return _PALETTE[index]

    @classmethod
    def parse(cls, value: str) -> Color:
        """A colour from a name or hex triple, with or without ``#``."""
        text = value.lower().removeprefix("#")
        if text == "default" or text in _NAMED_RGB:
            return cls(name=text)
        if len(text) == 6 and all(c in "0123456789abcdef" for c in text):
            return cls(name="", rgb=text)
        raise ValueError(
            f"unknown colour {value!r}; use a hex triple, 'default' or one of "
            + ", ".join(_NAMED_RGB)
        )

    @property
    def is_default(self) -> bool:
        """Whether this is the terminal's own colour, not one the app set."""
        return self.name == "default" and self.rgb is None

    def hex(self, default: str = "e5e5e5") -> str:
        """A concrete hex triple, using xterm's values for named colours."""
        return self.rgb or _NAMED_RGB.get(self.name, default)

    def __str__(self) -> str:
        return f"#{self.rgb}" if self.rgb else self.name


_NAMED_RGB = {
    "black": "000000", "red": "cd0000", "green": "00cd00", "yellow": "cdcd00",
    "blue": "0000ee", "magenta": "cd00cd", "cyan": "00cdcd", "white": "e5e5e5",
    "brightblack": "7f7f7f", "brightred": "ff0000", "brightgreen": "00ff00",
    "brightyellow": "ffff00", "brightblue": "5c5cff", "brightmagenta": "ff00ff",
    "brightcyan": "00ffff", "brightwhite": "ffffff",
}  # fmt: skip
DEFAULT_COLOR = Color()
ANSI_COLORS = tuple(Color(name) for name in _NAMED_RGB)


def _palette() -> Iterator[Color]:
    yield from ANSI_COLORS
    levels = (0, 95, 135, 175, 215, 255)
    for i in range(216):
        channels = (levels[i // 36], levels[i // 6 % 6], levels[i % 6])
        yield Color("", "".join(f"{c:02x}" for c in channels))
    for i in range(24):
        yield Color("", f"{8 + 10 * i:02x}" * 3)


_PALETTE = tuple(_palette())


@dataclass(frozen=True, slots=True)
class Cell:
    """A single rendered terminal cell.

    A wide character (CJK, emoji) occupies two cells: the first holds the
    character and the second has ``char == ""``. ``underline_style`` is
    ``"none"``, ``"single"``, ``"double"``, ``"curly"``, ``"dotted"`` or
    ``"dashed"``; ``link`` is the target of a hyperlink (OSC 8).
    """

    char: str = " "
    fg: Color = DEFAULT_COLOR
    bg: Color = DEFAULT_COLOR
    bold: bool = False
    dim: bool = False
    italic: bool = False
    underline_style: str = "none"
    underline_color: Color = DEFAULT_COLOR
    reverse: bool = False
    hidden: bool = False
    strike: bool = False
    blink: bool = False
    link: str = ""

    @property
    def underline(self) -> bool:
        """Whether the cell is underlined, in any style."""
        return self.underline_style != "none"

    def has_default_attrs(self) -> bool:
        """Whether the cell has no colour, style or link."""
        return replace(self, char=" ") == _DEFAULT_CELL


_DEFAULT_CELL = Cell()


@dataclass(frozen=True, slots=True)
class Cursor:
    """Where the cursor is. ``shape`` is ``"block"``, ``"underline"`` or ``"bar"``."""

    row: int
    col: int
    hidden: bool = False
    shape: str = "block"


# -----------------------------------------------------------------------
# Screen
# -----------------------------------------------------------------------


@dataclass(frozen=True)
class Screen:
    """An immutable snapshot of the terminal grid."""

    rows: int
    cols: int
    cells: tuple[tuple[Cell, ...], ...]
    cursor: Cursor
    modes: frozenset[int] = field(default_factory=frozenset)

    # -- construction --------------------------------------------------

    @classmethod
    def from_emulator(cls, emu: Emulator) -> Screen:
        return cls(
            rows=emu.rows,
            cols=emu.cols,
            cells=emu.cells(),
            cursor=emu.cursor,
            modes=emu.private_modes,
        )

    # -- text views ----------------------------------------------------

    @property
    def text(self) -> str:
        """All rows joined with ``\\n``, trailing spaces stripped per row."""
        return "\n".join(self.row(i) for i in range(self.rows))

    def row(self, i: int) -> str:
        """One row as text, without trailing spaces."""
        return "".join(c.char for c in self.cells[i]).rstrip()

    def row_padded(self, i: int) -> str:
        """One row as text, padded to the full width."""
        return "".join(c.char for c in self.cells[i])

    def cell(self, row: int, col: int) -> Cell:
        """The cell at a position, counted from 0."""
        return self.cells[row][col]

    # -- search --------------------------------------------------------

    def find(self, needle: str | re.Pattern[str], *, regex: bool = False) -> list[Position]:
        """Every match, as the position of its first cell."""
        pattern = compile_needle(needle, regex=regex)
        return [
            Position(r, start)
            for r, row in enumerate(self.cells)
            for start, _ in match_columns(row, pattern)
        ]

    def row_containing(
        self, needle: str | re.Pattern[str], *, regex: bool = False
    ) -> int | None:
        """Index of the first row containing the text, or None."""
        hits = self.find(needle, regex=regex)
        return hits[0].row if hits else None

    def contains(self, needle: str | re.Pattern[str], *, regex: bool = False) -> bool:
        """Whether the text appears within a single row."""
        return bool(self.find(needle, regex=regex))

    # -- comparison ----------------------------------------------------

    def mask(
        self, needle: str | re.Pattern[str], *, regex: bool = False, char: str = "X"
    ) -> Screen:
        """A copy with every match overwritten by ``char``.

        Use it to hide ids, clocks and versions before snapshotting::

            assert tui.screen.mask(r"(?<=thread )[0-9a-f]{8}", regex=True) == screen_snapshot
        """
        if len(char) != 1:
            raise ValueError(f"mask char must be a single character, got {char!r}")
        pattern = compile_needle(needle, regex=regex)
        rows = []
        for row in self.cells:
            hits = {c for start, end in match_columns(row, pattern) for c in range(start, end)}
            rows.append(
                tuple(replace(cell, char=char) if c in hits else cell for c, cell in enumerate(row))
                if hits
                else row
            )
        return replace(self, cells=tuple(rows))

    def diff(self, other: Screen) -> str:
        """What changed between this screen and a later one, row by row.

        Returns ``""`` if the grids are identical. Rows whose text matches
        but whose colours or attributes differ are reported as such.
        """
        if (self.rows, self.cols) != (other.rows, other.cols):
            return f"size: {self.cols}x{self.rows} -> {other.cols}x{other.rows}"
        out: list[str] = []
        for r, (before, after) in enumerate(zip(self.cells, other.cells, strict=True)):
            if before == after:
                continue
            if self.row(r) != other.row(r):
                out += [f"row {r}:", f"  - {self.row(r)}", f"  + {other.row(r)}"]
            else:
                cols = [c for c in range(self.cols) if before[c] != after[c]]
                out.append(f"row {r}: style changed in columns {cols[0]}-{cols[-1]}")
        return "\n".join(out)

    # -- regions -------------------------------------------------------

    def region(
        self,
        *,
        title: str | None = None,
        rows: tuple[int, int] | None = None,
        cols: tuple[int, int] | None = None,
    ) -> Region:
        """Part of the screen, by box title or by row and column ranges.

        A title gives the inside of the first box with that title, or failing
        that, the first whose top border contains it. Ranges are half-open: ``rows=(0, 1)`` is the
        first row. Raises ``LookupError`` if no box has the title.
        """
        if title is not None:
            found = _find_titled_region(self, title)
            if found is None:
                raise LookupError(f"no titled region matching {title!r}")
            return found
        if rows is None or cols is None:
            raise ValueError("either title= or both rows= and cols= must be given")
        r0, r1 = rows
        c0, c1 = cols
        return Region(screen=self, top=r0, bottom=r1, left=c0, right=c1, title=None)


# -----------------------------------------------------------------------
# Region
# -----------------------------------------------------------------------


@dataclass(frozen=True)
class Region:
    """A rectangular sub-view of a ``Screen``.

    Bounds are *inclusive* on top/left and *exclusive* on bottom/right
    (standard Python slice convention).
    """

    screen: Screen
    top: int
    bottom: int
    left: int
    right: int
    title: str | None = None

    @property
    def rows(self) -> int:
        """Height in rows."""
        return self.bottom - self.top

    @property
    def cols(self) -> int:
        """Width in columns."""
        return self.right - self.left

    @property
    def text(self) -> str:
        """All rows joined with ``\\n``, trailing spaces stripped per row."""
        return "\n".join(self.row(i) for i in range(self.rows))

    def row(self, i: int) -> str:
        """One row of the region as text, without trailing spaces."""
        cells = self.screen.cells[self.top + i][self.left : self.right]
        return "".join(c.char for c in cells).rstrip()

    @property
    def cells(self) -> tuple[tuple[Cell, ...], ...]:
        """The grid of cells inside the region."""
        return tuple(row[self.left : self.right] for row in self.screen.cells[self.top : self.bottom])

    def cell(self, row: int, col: int) -> Cell:
        """The cell at a position relative to the region."""
        return self.screen.cells[self.top + row][self.left + col]

    def find(self, needle: str | re.Pattern[str], *, regex: bool = False) -> list[Position]:
        """Every match, in *screen* coordinates, ready to pass to ``click``."""
        pattern = compile_needle(needle, regex=regex)
        return [
            Position(self.top + r, self.left + start)
            for r, row in enumerate(self.cells)
            for start, _ in match_columns(row, pattern)
        ]

    def contains(self, needle: str | re.Pattern[str], *, regex: bool = False) -> bool:
        """Whether the text appears within a single row of the region."""
        return bool(self.find(needle, regex=regex))

    def contains_position(self, row: int, col: int) -> bool:
        """Whether a screen position lies inside the region."""
        return self.top <= row < self.bottom and self.left <= col < self.right


def resolve_region(screen: Screen, region: Region | str | None) -> Region | None:
    """Re-derive a region from the current screen.

    A Region is a view of one immutable Screen, so waits must look its
    title or bounds up again on every poll. None means it isn't there.
    """
    if region is None:
        return screen.region(rows=(0, screen.rows), cols=(0, screen.cols))
    title = region if isinstance(region, str) else region.title
    if title is not None:
        return _find_titled_region(screen, title)
    assert isinstance(region, Region)
    rows = (min(region.top, screen.rows), min(region.bottom, screen.rows))
    return screen.region(rows=rows, cols=(region.left, region.right))


# -----------------------------------------------------------------------
# Text matching
# -----------------------------------------------------------------------


def compile_needle(needle: str | re.Pattern[str], *, regex: bool = False) -> re.Pattern[str]:
    if isinstance(needle, re.Pattern):
        return needle
    return re.compile(needle if regex else re.escape(needle))


def match_columns(row: Sequence[Cell], pattern: re.Pattern[str]) -> Iterator[tuple[int, int]]:
    """Yield the ``(start, end)`` columns of each match in a row.

    String offsets aren't columns once a row holds wide or combining
    characters, so map every character back to the cell it came from.
    """
    text = "".join(cell.char for cell in row)
    if len(text) == len(row) and all(len(cell.char) == 1 for cell in row):
        columns: Sequence[int] = range(len(row) + 1)
    else:
        columns = [c for c, cell in enumerate(row) for _ in cell.char] + [len(row)]
    for m in pattern.finditer(text):
        yield columns[m.start()], columns[m.end()]


# -----------------------------------------------------------------------
# Titled-region detection (heuristic)
# -----------------------------------------------------------------------

# Every ratatui BorderType (plain, rounded, thick, double) plus mixed-weight
# corners from the box-drawing block.
_TOP_LEFT = frozenset("┌┍┎┏╭╔╒╓")
_TOP_RIGHT = frozenset("┐┑┒┓╮╗╕╖")
_BOTTOM_LEFT = frozenset("└┕┖┗╰╚╘╙")
# Left edge, including the tees where a separator joins it.
_LEFT_EDGE = frozenset("│┃║╎╏┆┇┊┋├┝┠┣╞╟╠")


_BORDER_LINE = re.compile(r"[\u2500-\u257f]+")


def _find_titled_region(screen: Screen, title: str) -> Region | None:
    """Find the inside of a box whose top border contains ``title``.

    A box with exactly that title wins over one that only contains it, so
    ``"Settings"`` isn't mistaken for ``"Settings (advanced)"``.

    The nearest corner on each side of the title must be a top-left and a
    top-right one; other text on the border (a second title, a close
    button) is fine. The left edge must then run unbroken to a bottom-left
    corner.
    """
    if not title:
        raise ValueError("region title must not be empty")
    pattern = re.compile(re.escape(title))
    partial: Region | None = None
    for top, row in enumerate(screen.cells):
        for start, end in match_columns(row, pattern):
            left = _nearest_corner(row, range(start - 1, -1, -1), _TOP_LEFT, _TOP_RIGHT)
            right = _nearest_corner(row, range(end, len(row)), _TOP_RIGHT, _TOP_LEFT)
            if left is None or right is None:
                continue
            bottom = _find_bottom(screen, top, left)
            if bottom is None:
                continue
            region = Region(screen, top + 1, bottom, left + 1, right, title)
            border = "".join(cell.char for cell in row[left + 1 : right])
            if title.strip() in (part.strip() for part in _BORDER_LINE.split(border)):
                return region
            partial = partial or region
    return partial


def box_titles(screen: Screen) -> list[str]:
    """What the top borders on screen say, for error messages."""
    titles = []
    for row in screen.cells:
        for left, cell in enumerate(row):
            if cell.char not in _TOP_LEFT:
                continue
            right = _nearest_corner(row, range(left + 1, len(row)), _TOP_RIGHT, _TOP_LEFT)
            if right is not None:
                text = "".join(c.char for c in row[left + 1 : right])
                title = re.sub(r"[\u2500-\u257f]+", " ", text).strip()
                if title:
                    titles.append(re.sub(r"\s{2,}", " ", title))
    return titles


def _nearest_corner(
    row: Sequence[Cell], columns: range, wanted: frozenset[str], other: frozenset[str]
) -> int | None:
    for c in columns:
        if row[c].char in wanted:
            return c
        if row[c].char in other:
            return None
    return None


def _find_bottom(screen: Screen, top: int, left: int) -> int | None:
    for r in range(top + 1, screen.rows):
        char = screen.cells[r][left].char
        if char in _BOTTOM_LEFT:
            return r
        if char not in _LEFT_EDGE:
            return None
    return None
