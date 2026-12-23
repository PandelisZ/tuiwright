"""Locators: a description of something on screen, looked up when it's used.

A locator holds no screen contents. Every wait and action evaluates it
against the session's current screen, so it can be created before the thing
it describes exists, and reused after the screen has changed.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any, Final, NamedTuple

from tuiwright.screen import (
    Cell,
    Color,
    Position,
    Region,
    Screen,
    box_titles,
    compile_needle,
    match_columns,
    resolve_region,
)

if TYPE_CHECKING:
    from tuiwright.session import TuiSession

_COLORS: Final = ("fg", "bg", "underline_color")
_FLAGS: Final = ("bold", "dim", "italic", "reverse", "hidden", "strike", "blink")
_UNDERLINES: Final = ("none", "single", "double", "curly", "dotted", "dashed")


class Match(NamedTuple):
    """Something a locator found: columns ``col`` to ``end`` of one row."""

    row: int
    col: int
    end: int
    text: str

    @property
    def position(self) -> Position:
        """The first cell."""
        return Position(self.row, self.col)


Style = tuple[tuple[str, Any], ...]


def parse_style(style: dict[str, Any]) -> Style:
    """Validate ``fg="red", bold=True, ...`` and convert colours."""
    if not style:
        raise ValueError(f"give at least one of {', '.join([*_COLORS, *_FLAGS, 'underline'])}")
    out: list[tuple[str, Any]] = []
    for name, value in style.items():
        if name in _COLORS:
            out.append((name, value if isinstance(value, Color) else Color.parse(value)))
        elif name in _FLAGS:
            out.append((name, bool(value)))
        elif name == "underline":
            if isinstance(value, str) and value not in _UNDERLINES:
                raise ValueError(
                    f"unknown underline {value!r}; use a bool or one of {', '.join(_UNDERLINES)}"
                )
            out.append(("underline_style" if isinstance(value, str) else "underline", value))
        else:
            known = ", ".join([*_COLORS, *_FLAGS, "underline"])
            raise ValueError(f"unknown style {name!r}; use {known}")
    return tuple(out)


def _mismatch(cell: Cell, style: Style) -> str | None:
    for name, want in style:
        have = getattr(cell, name)
        if have != want:
            return f"{name.removesuffix('_style')} is {have}, not {want}"
    return None


# -- queries ---------------------------------------------------------------------

# Each step maps the screen and the matches so far to new matches. The second
# result explains an empty list; it ends up in timeout errors.
_Result = tuple[list[Match], str]


@dataclass(frozen=True)
class _Query:
    description: str
    run: Callable[[Screen], _Result]


def _text_query(
    pattern: re.Pattern[str], shown: str, region: Region | str | None
) -> Callable[[Screen], _Result]:
    def run(screen: Screen) -> _Result:
        area = resolve_region(screen, region)
        if area is None:
            return [], explain_missing_region(screen, region)
        found = [
            Match(area.top + r, area.left + start, area.left + end, _text(row[start:end]))
            for r, row in enumerate(area.cells)
            for start, end in match_columns(row, pattern)
            if end > start
        ]
        return found, "" if found else explain_missing_text(screen, area, pattern, shown)

    return run


def _cell_query(
    accept: Callable[[Cell], bool], what: str, region: Region | str | None
) -> Callable[[Screen], _Result]:
    """Runs of neighbouring cells that satisfy ``accept``, trimmed of blanks."""

    def run(screen: Screen) -> _Result:
        area = resolve_region(screen, region)
        if area is None:
            return [], explain_missing_region(screen, region)
        found = []
        for r, row in enumerate(area.cells):
            start = None
            for c in range(len(row) + 1):
                if c < len(row) and accept(row[c]):
                    start = c if start is None else start
                elif start is not None:
                    text = _text(row[start:c])
                    if text.strip():
                        lead = len(text) - len(text.lstrip())
                        end = c - (len(text) - len(text.rstrip()))
                        found.append(
                            Match(area.top + r, area.left + start + lead, area.left + end, text.strip())
                        )
                    start = None
        return found, "" if found else f"nothing on the screen has {what}"

    return run


def _text(cells: tuple[Cell, ...]) -> str:
    return "".join(cell.char for cell in cells)


def explain_missing_region(screen: Screen, region: Region | str | None) -> str:
    title = region.title if isinstance(region, Region) else region
    titles = box_titles(screen)
    boxes = ", ".join(repr(t) for t in titles) if titles else "none"
    return f"there is no box titled {title!r}. Boxes on screen: {boxes}"


def explain_missing_text(
    screen: Screen, area: Region, pattern: re.Pattern[str], shown: str
) -> str:
    """The nearest miss: right text in the wrong place, or in the wrong case."""
    outside = [
        (r, start)
        for r, row in enumerate(screen.cells)
        for start, end in match_columns(row, pattern)
        if end > start and not area.contains_position(r, start)
    ]
    if outside:
        r, c = outside[0]
        return f"{shown} is on the screen at row {r}, column {c}, but not inside the region"
    if not pattern.flags & re.IGNORECASE:
        loose = re.compile(pattern.pattern, pattern.flags | re.IGNORECASE)
        for r, row in enumerate(area.cells):
            for start, end in match_columns(row, loose):
                if end > start:
                    text = _text(row[start:end])
                    return f"row {area.top + r} has {text!r}, which differs only in case"
    return ""


# -- locator -----------------------------------------------------------------------


class Locator:
    """Finds text, styles or links on the current screen each time it is used.

    Get one from ``tui.get_by_text``, ``get_by_style`` or ``get_by_link`` and
    narrow it down::

        save = tui.get_by_text("Save", region="Settings").with_style(bold=True)
        await save.click()

    Actions need exactly one match; pick one with ``first``, ``last`` or
    ``nth`` if there are several.
    """

    def __init__(self, session: TuiSession, query: _Query) -> None:
        self._session = session
        self._query = query

    def __repr__(self) -> str:
        return f"<Locator {self.description}>"

    @property
    def description(self) -> str:
        """What it looks for, in words. Appears in errors and reports."""
        return self._query.description

    def _then(self, description: str, step: Callable[[Screen, list[Match]], _Result]) -> Locator:
        inner = self._query

        def run(screen: Screen) -> _Result:
            found, why = inner.run(screen)
            return step(screen, found) if found else ([], why)

        return Locator(self._session, _Query(f"{inner.description} {description}", run))

    # -- narrowing ---------------------------------------------------------------

    def with_style(self, **style: Any) -> Locator:
        """Keep matches whose visible characters all have a style.

        Takes ``fg``, ``bg`` and ``underline_color`` (a name such as
        ``"red"`` or a hex triple), ``bold``, ``dim``, ``italic``,
        ``reverse``, ``hidden``, ``strike``, ``blink`` and ``underline``
        (true, false, or a style such as ``"curly"``).
        """
        wanted = parse_style(style)
        what = _describe_style(style)

        def step(screen: Screen, found: list[Match]) -> _Result:
            kept, why = [], ""
            for match in found:
                cells = screen.cells[match.row][match.col : match.end]
                wrong = next((m for c in cells if c.char.strip() and (m := _mismatch(c, wanted))), None)
                if wrong is None:
                    kept.append(match)
                elif not why:
                    why = f"{match.text!r} is at row {match.row}, column {match.col}, but {wrong}"
            return kept, why

        return self._then(f"with {what}", step)

    def after(self, anchor: Locator | str) -> Locator:
        """Keep matches that come after another one, in reading order.

        The anchor is a locator or text. If it matches more than once, the
        first match counts; use ``.last`` or ``.nth`` on it to choose.
        """
        return self._relative(anchor, "after", lambda m, a: (m.row, m.col) >= (a.row, a.end))

    def before(self, anchor: Locator | str) -> Locator:
        """Keep matches that come before another one, in reading order."""
        return self._relative(anchor, "before", lambda m, a: (m.row, m.end) <= (a.row, a.col))

    def on_row_of(self, anchor: Locator | str) -> Locator:
        """Keep matches on the same row as another one, such as a table row."""
        return self._relative(anchor, "on the row of", lambda m, a: m.row == a.row)

    def _relative(
        self, anchor: Locator | str, relation: str, holds: Callable[[Match, Match], bool]
    ) -> Locator:
        other = self._session.get_by_text(anchor) if isinstance(anchor, str) else anchor
        what = other._query.description

        def step(screen: Screen, found: list[Match]) -> _Result:
            anchors, why = other._query.run(screen)
            if not anchors:
                return [], f"{what} isn't on the screen" + (f": {why}" if why else "")
            kept = [m for m in found if holds(m, anchors[0])]
            where = f"row {found[0].row}, column {found[0].col}"
            return kept, "" if kept else f"it is at {where}, not {relation} {what}"

        return self._then(f"{relation} {what}", step)

    def or_(self, other: Locator) -> Locator:
        """Matches of either locator, top to bottom."""
        mine, theirs = self._query, other._query

        def run(screen: Screen) -> _Result:
            left, why = mine.run(screen)
            right, _ = theirs.run(screen)
            return sorted({*left, *right}), why

        return Locator(self._session, _Query(f"{mine.description} or {theirs.description}", run))

    @property
    def first(self) -> Locator:
        """Only the first match, top to bottom."""
        return self._then("(first)", lambda _, found: (found[:1], ""))

    @property
    def last(self) -> Locator:
        """Only the last match."""
        return self._then("(last)", lambda _, found: (found[-1:], ""))

    def nth(self, index: int) -> Locator:
        """Only the match at an index, counted from 0."""
        if index < 0:
            raise ValueError("nth() counts from 0; use .last for the last match")

        def step(_: Screen, found: list[Match]) -> _Result:
            return found[index : index + 1], f"there are only {len(found)} matches"

        return self._then(f"(nth {index})", step)

    # -- reading -------------------------------------------------------------------

    def matches(self) -> list[Match]:
        """What matches right now, top to bottom. Doesn't wait."""
        return self._query.run(self._session.screen)[0]

    def count(self) -> int:
        """How many matches there are right now. Doesn't wait."""
        return len(self.matches())

    def is_visible(self) -> bool:
        """Whether there is at least one match right now. Doesn't wait."""
        return bool(self.matches())

    # -- waiting ---------------------------------------------------------------------

    async def wait_for(self, *, timeout: float | None = None) -> Match:
        """Wait until there is at least one match, and return the first."""
        found: list[Match] = await self._session._traced(
            "wait_for", [self], lambda: self._until(bool, "", timeout)
        )
        return found[0]

    async def wait_for_count(self, count: int, *, timeout: float | None = None) -> list[Match]:
        """Wait until there are exactly ``count`` matches."""
        if count < 1:
            raise ValueError("wait_for_count needs at least 1; use wait_for_gone for none")
        found: list[Match] = await self._session._traced(
            "wait_for_count",
            [self, count],
            lambda: self._until(lambda f: len(f) == count, f" to match {count} times", timeout),
        )
        return found

    async def wait_for_gone(self, *, timeout: float | None = None) -> None:
        """Wait until nothing matches, and that has lasted a moment.

        As with ``wait_for_text_gone``, something that was never there also
        counts as gone.
        """
        await self._session._traced(
            "wait_for_gone",
            [self],
            lambda: self._session._wait_gone(
                self.is_visible, self._query.description, timeout=timeout
            ),
        )

    async def _until(
        self, enough: Callable[[list[Match]], bool], goal: str, timeout: float | None
    ) -> list[Match]:
        def explain() -> str:
            found, why = self._query.run(self._session.screen)
            if found:
                places = ", ".join(f"row {m.row} column {m.col}" for m in found[:5])
                return f"it matches {len(found)} times: {places}"
            return why

        def check() -> list[Match]:
            found = self.matches()
            return found if found and enough(found) else []

        found: list[Match] = await self._session._poll_until(
            check,
            timeout=timeout,
            description=self._query.description + goal,
            needs_app=True,
            explain=explain,
        )
        return found

    async def _one(self, timeout: float | None) -> Match:
        found = await self._until(
            lambda f: len(f) == 1,
            " to match exactly once (narrow it down, or use .first, .last or .nth())",
            timeout,
        )
        return found[0]

    # -- acting -------------------------------------------------------------------------

    async def click(
        self,
        *,
        button: str = "left",
        modifiers: tuple[str, ...] = (),
        timeout: float | None = None,
    ) -> Match:
        """Wait for exactly one match and click its first cell."""

        async def act() -> Match:
            match = await self._one(timeout)
            await self._session.click(match.row, match.col, button=button, modifiers=modifiers)
            return match

        result: Match = await self._session._traced("click", [self], act)
        return result

    async def double_click(
        self, *, button: str = "left", timeout: float | None = None
    ) -> Match:
        """Wait for exactly one match and double-click its first cell."""

        async def act() -> Match:
            match = await self._one(timeout)
            await self._session.double_click(match.row, match.col, button=button)
            return match

        result: Match = await self._session._traced("double_click", [self], act)
        return result

    async def hover(self, *, timeout: float | None = None) -> Match:
        """Wait for exactly one match and move the mouse to its first cell."""

        async def act() -> Match:
            match = await self._one(timeout)
            await self._session.hover(match.row, match.col)
            return match

        result: Match = await self._session._traced("hover", [self], act)
        return result

    async def drag_to(
        self, target: Locator, *, button: str = "left", timeout: float | None = None
    ) -> None:
        """Drag from this match to another locator's match."""

        async def act() -> None:
            start = await self._one(timeout)
            end = await target._one(timeout)
            await self._session.drag(start.row, start.col, end.row, end.col, button=button)

        await self._session._traced("drag_to", [self, target], act)


def _describe_style(style: dict[str, Any]) -> str:
    return " ".join(f"{name}={value}" for name, value in style.items())


def by_text(
    session: TuiSession,
    needle: str | re.Pattern[str],
    *,
    regex: bool,
    region: Region | str | None,
) -> Locator:
    pattern = compile_needle(needle, regex=regex)
    shown = f"text {needle!r}" if isinstance(needle, str) else f"text matching {pattern.pattern!r}"
    return Locator(
        session, _Query(shown + _describe_region(region), _text_query(pattern, shown, region))
    )


def by_style(session: TuiSession, style: dict[str, Any], region: Region | str | None) -> Locator:
    wanted = parse_style(style)
    what = _describe_style(style)
    run = _cell_query(lambda cell: _mismatch(cell, wanted) is None, what, region)
    return Locator(session, _Query(f"text with {what}{_describe_region(region)}", run))


def by_link(
    session: TuiSession,
    uri: str | re.Pattern[str],
    *,
    regex: bool,
    region: Region | str | None,
) -> Locator:
    pattern = compile_needle(uri, regex=regex)
    exact = isinstance(uri, str) and not regex
    matches = pattern.fullmatch if exact else pattern.search
    what = f"a link to {uri!r}" if isinstance(uri, str) else f"a link matching {pattern.pattern!r}"

    def run(screen: Screen) -> _Result:
        area = resolve_region(screen, region)
        if area is None:
            return [], explain_missing_region(screen, region)
        links = {cell.link for row in area.cells for cell in row if cell.link}
        found: list[Match] = []
        for link in filter(matches, links):
            found += _cell_query(partial(_has_link, link), what, area)(screen)[0]
        if found:
            return sorted(found), ""
        return [], f"links on screen: {', '.join(sorted(links)) or 'none'}"

    return Locator(session, _Query(what + _describe_region(region), run))


def _has_link(uri: str, cell: Cell) -> bool:
    return cell.link == uri


def _describe_region(region: Region | str | None) -> str:
    if region is None:
        return ""
    if isinstance(region, str):
        return f" in {region!r}"
    if region.title is not None:
        return f" in {region.title!r}"
    return f" in rows {region.top}-{region.bottom - 1}, columns {region.left}-{region.right - 1}"
