"""Locators: narrowing, strictness, and what they say when they fail."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from tuiwright import Match, TuiSession, TuiTimeoutError

Show = Callable[..., Any]

FORM = (
    "\x1b[?1000h\x1b[?1006h"
    "╭ Settings ────────╮\r\n"
    "│ Name  \x1b[7mSave\x1b[0m  Save │\r\n"
    "│ \x1b[1;31mError\x1b[0m  \x1b]8;;https://x.dev/a\x1b\\docs\x1b]8;;\x1b\\ │\r\n"
    "╰──────────────────╯\r\n"
    "Save all\r\n"
)


@pytest.fixture
async def form(tui: TuiSession, script_cmd: Callable[[str], list[str]]) -> TuiSession:
    """Shows FORM, then echoes the bytes it receives."""
    await tui.start(
        script_cmd(
            "import os, sys\n"
            f"sys.stdout.write({FORM!r}); sys.stdout.flush()\n"
            "while True: print(repr(os.read(0, 99)), end='\\r\\n', flush=True)"
        )
    )
    await tui.wait_for_text("Save all")
    return tui


async def test_matches_are_positions_on_screen(form: TuiSession) -> None:
    found = form.get_by_text("Save").matches()
    assert found == [Match(1, 8, 12, "Save"), Match(1, 14, 18, "Save"), Match(4, 0, 4, "Save")]
    assert form.get_by_text(r"S\w+s", regex=True).count() == 1
    assert not form.get_by_text("Nope").is_visible()


async def test_narrowing(form: TuiSession) -> None:
    save = form.get_by_text("Save")
    assert form.get_by_text("Save", region="Settings").count() == 2
    assert [m.col for m in save.with_style(reverse=True).matches()] == [8]
    assert [m.row for m in save.after("Error").matches()] == [4]
    assert [m.row for m in save.before("Error").matches()] == [1, 1]
    assert [m.col for m in save.on_row_of("Name").matches()] == [8, 14]
    assert save.first.matches()[0].col == 8
    assert save.last.matches()[0].row == 4
    assert save.nth(1).matches()[0].col == 14
    assert [m.text for m in save.last.or_(form.get_by_text("Name")).matches()] == ["Name", "Save"]


async def test_by_style_and_link(form: TuiSession) -> None:
    assert [m.text for m in form.get_by_style(fg="red", bold=True).matches()] == ["Error"]
    assert [m.text for m in form.get_by_style(reverse=True).matches()] == ["Save"]
    assert form.get_by_link("https://x.dev/a").matches()[0].text == "docs"
    assert form.get_by_link("https://x.dev").count() == 0  # a plain string is the whole target
    assert form.get_by_link(r"x\.dev", regex=True).count() == 1


async def test_click_needs_one_match(form: TuiSession) -> None:
    with pytest.raises(TuiTimeoutError, match=r"(?s)exactly once.*It matches 3 times: row 1 column 8"):
        await form.get_by_text("Save").click(timeout=0.1)
    match = await form.get_by_text("Save").with_style(reverse=True).click()
    assert match.position == (1, 8)
    await form.wait_for_text(r"\x1b[<0;9;2M")


async def test_waits(form: TuiSession) -> None:
    assert (await form.get_by_text("Save").wait_for()).position == (1, 8)
    assert len(await form.get_by_text("Save").wait_for_count(3)) == 3
    await form.get_by_text("Loading").wait_for_gone()
    with pytest.raises(TuiTimeoutError, match=r"text 'Save' to disappear"):
        await form.get_by_text("Save").wait_for_gone(timeout=0.1)


@pytest.mark.parametrize(
    ("make", "why"),
    [
        (lambda t: t.get_by_text("Error").with_style(fg="green"),
         "'Error' is at row 2, column 2, but fg is red, not green"),
        (lambda t: t.get_by_text("save all"), "row 4 has 'Save all', which differs only in case"),
        (lambda t: t.get_by_text("Save all", region="Settings"),
         "text 'Save all' is on the screen at row 4, column 0, but not inside the region"),
        (lambda t: t.get_by_text("Save", region="Options"),
         "There is no box titled 'Options'. Boxes on screen: 'Settings'"),
        (lambda t: t.get_by_text("Name").after("Error"),
         "It is at row 1, column 2, not after text 'Error'"),
        (lambda t: t.get_by_text("Name").after("Nope"), "Text 'Nope' isn't on the screen"),
        (lambda t: t.get_by_text("Save").nth(5), "There are only 3 matches"),
        (lambda t: t.get_by_link("https://y.dev"), "Links on screen: https://x.dev/a"),
    ],
)  # fmt: skip
async def test_failures_explain_the_nearest_miss(
    form: TuiSession, make: Callable[[TuiSession], Any], why: str
) -> None:
    with pytest.raises(TuiTimeoutError) as caught:
        await make(form).wait_for(timeout=0.05)
    assert why.lower() in str(caught.value).lower()


async def test_plain_waits_explain_too(form: TuiSession) -> None:
    with pytest.raises(TuiTimeoutError, match="Boxes on screen: 'Settings'"):
        await form.wait_for_text("x", region="Options", timeout=0.05)


async def test_a_locator_follows_the_screen(form: TuiSession) -> None:
    echo = form.get_by_text("b'hi'")
    assert not echo.is_visible()
    await form.type("hi")
    await echo.wait_for()


def test_styles_are_checked_when_written() -> None:
    tui = TuiSession()
    with pytest.raises(ValueError, match="unknown colour 'rde'"):
        tui.get_by_style(fg="rde")
    with pytest.raises(ValueError, match="unknown style 'colour'"):
        tui.get_by_text("x").with_style(colour="red")
    with pytest.raises(ValueError, match="unknown underline 'wavy'"):
        tui.get_by_style(underline="wavy")
    with pytest.raises(ValueError, match="at least one"):
        tui.get_by_style()
