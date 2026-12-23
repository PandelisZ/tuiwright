"""Waits, clicks and key presses added for real-world suites."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from tuiwright import Position, TuiSession, TuiTimeoutError

Script = Callable[[str], list[str]]

# Echoes the raw bytes of each read, so tests can see what was really sent.
ECHO = """
import os, sys
sys.stdout.write({modes!r} + "up\\r\\n"); sys.stdout.flush()
while True:
    print(repr(os.read(0, 4096)), end="\\r\\n", flush=True)
"""

ANIMATED = """
import itertools, sys, time
for n in itertools.count():
    sys.stdout.write("\\x1b[H\\u256d Files \\u2500\\u2500\\u2500 x \\u256e\\r\\n"
                     "\\u2502 a.txt       \\u2502\\r\\n"
                     "\\u2570\\u2500\\u2500\\u2500\\u2500\\u2500\\u2500\\u2500\\u2500"
                     "\\u2500\\u2500\\u2500\\u2500\\u2500\\u256f\\r\\ntick %d" % n)
    sys.stdout.flush(); time.sleep(0.01)
"""


async def start_echo(tui: TuiSession, script_cmd: Script, modes: str = "") -> None:
    await tui.start(script_cmd(ECHO.format(modes=modes)))
    await tui.wait_for_text("up")


async def test_wait_for_text_gone(tui: TuiSession, demo_cmd: list[str]) -> None:
    await tui.start(demo_cmd)
    await tui.wait_for_text("Ready")
    await tui.press("ctrl+s")
    await tui.wait_for_text_gone("Ready")
    with pytest.raises(TuiTimeoutError, match="'Saved' to disappear"):
        await tui.wait_for_text_gone("Saved", timeout=0.2)


async def test_text_vanishing_mid_redraw_is_not_gone(tui: TuiSession, script_cmd: Script) -> None:
    await tui.start(
        script_cmd(
            "import sys, time\n"
            "def w(s): sys.stdout.write(s); sys.stdout.flush()\n"
            "for _ in range(40): w('\\x1b[2J\\x1b[H'); time.sleep(0.005); w('Dialog'); time.sleep(0.005)\n"
            "w('\\x1b[2J\\x1b[HClosed'); time.sleep(30)"
        )
    )
    await tui.wait_for_text("Dialog")
    await tui.wait_for_text_gone("Dialog")
    assert tui.screen.row(0) == "Closed"


async def test_modes_by_name(tui: TuiSession, demo_cmd: list[str]) -> None:
    await tui.start(demo_cmd)
    await tui.wait_for_mode("mouse", "paste", "focus", "alt_screen", 1006)
    assert not tui.mode_enabled("hover")
    assert not tui.mode_enabled("kitty_keyboard")
    with pytest.raises(ValueError, match="unknown terminal mode"):
        tui.mode_enabled("mose")


async def test_click_text(tui: TuiSession, demo_cmd: list[str]) -> None:
    await tui.start(demo_cmd)
    await tui.wait_for_mode("mouse")
    assert await tui.click_text("Events:") == Position(5, 0)
    await tui.wait_for_text("click left R=6 C=1")
    # The log now holds "click left ..." twice over: pick the second match.
    await tui.click_text("Events:")
    await tui.wait_for_text(r"click left.*\n.*click left", regex=True)
    pos = await tui.click_text("click left", nth=1, button="right")
    await tui.wait_for_text(f"click right R={pos.row + 1} C=1")


async def test_click_text_names_what_is_missing(tui: TuiSession, demo_cmd: list[str]) -> None:
    await tui.start(demo_cmd)
    await tui.wait_for_mode("mouse")
    with pytest.raises(TuiTimeoutError, match="text 'Nope' to click"):
        await tui.click_text("Nope", timeout=0.2)


async def test_press_times(tui: TuiSession, demo_cmd: list[str]) -> None:
    await tui.start(demo_cmd)
    await tui.wait_for_text("Ready")
    await tui.type("abcdef")
    await tui.wait_for_text("abcdef")
    await tui.press("backspace", times=3)
    await tui.wait_for_text_gone("abcd")
    assert tui.screen.row(3) == "abc"


async def test_press_follows_the_kitty_protocol(tui: TuiSession, script_cmd: Script) -> None:
    await start_echo(tui, script_cmd, modes="\x1b[>1u")
    await tui.press("shift+enter")
    await tui.wait_for_text(r"b'\x1b[13;2u'")


async def test_ambiguous_key_warns_in_legacy(tui: TuiSession, script_cmd: Script) -> None:
    await start_echo(tui, script_cmd)
    with pytest.warns(UserWarning, match=r"'shift\+enter' is indistinguishable"):
        await tui.press("shift+enter")
    await tui.wait_for_text(r"b'\r'")


async def test_application_cursor_mode(tui: TuiSession, script_cmd: Script) -> None:
    await start_echo(tui, script_cmd, modes="\x1b[?1h")
    await tui.press("up")
    await tui.wait_for_text(r"b'\x1bOA'")


async def test_horizontal_scroll_and_modifiers(tui: TuiSession, script_cmd: Script) -> None:
    await start_echo(tui, script_cmd, modes="\x1b[?1003h\x1b[?1006h")
    await tui.scroll(0, 0, direction="left", modifiers=("shift",))
    await tui.wait_for_text(r"b'\x1b[<70;1;1M'")
    await tui.hover(2, 3, modifiers=("ctrl",))
    await tui.wait_for_text(r"b'\x1b[<51;4;3M'")
    with pytest.raises(ValueError, match="unknown scroll direction"):
        await tui.scroll(0, 0, direction="sideways")


async def test_hover_warns_when_a_terminal_would_not_send_it(
    tui: TuiSession, demo_cmd: list[str]
) -> None:
    await tui.start(demo_cmd)
    await tui.wait_for_mode("mouse")
    with pytest.warns(UserWarning, match="no mode 1003"):
        await tui.hover(1, 1)


async def test_stable_region_ignores_animation_elsewhere(
    tui: TuiSession, script_cmd: Script
) -> None:
    await tui.start(script_cmd(ANIMATED))
    await tui.wait_for_text("a.txt", region="Files")
    await tui.wait_for_stable(region="Files", quiet_ms=150)
    with pytest.raises(TuiTimeoutError, match=r"last change ---\nrow 3:\n  - tick \d+"):
        await tui.wait_for_stable(quiet_ms=150, timeout=0.5)


async def test_side_channels(tui: TuiSession, script_cmd: Script) -> None:
    await tui.start(
        script_cmd(
            "import sys, time; sys.stdout.write("
            "'\\x1b]2;Inbox (3)\\x07\\x1b]52;c;aGk=\\x07\\x07\\x1b]9;done\\x07up');"
            "sys.stdout.flush(); time.sleep(30)"
        )
    )
    await tui.wait_for_text("up")
    assert (tui.title, tui.clipboard, tui.bell_count) == ("Inbox (3)", "hi", 1)
    assert tui.osc(9) == ["done"]


async def test_screen_is_cached_until_output_arrives(
    tui: TuiSession, demo_cmd: list[str]
) -> None:
    await tui.start(demo_cmd)
    await tui.wait_for_text("Ready")
    await tui.wait_for_stable()
    before = tui.screen
    assert tui.screen is before
    await tui.type("x")
    await tui.wait_for_text("x", region=tui.region(rows=(3, 4), cols=(0, 5)))
    assert tui.screen is not before
