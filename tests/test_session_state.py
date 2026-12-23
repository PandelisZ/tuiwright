"""Waits for things outside the grid, held input, signals and scrollback."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from tuiwright import TuiConfig, TuiSession, TuiTimeoutError

Script = Callable[[str], list[str]]

# Prints each read, then reacts to a few keys the way an app might.
APP = r"""
import os, sys
out = {{b"t": "\x1b]2;Inbox (3)\x07", b"y": "\x1b]52;c;aGk=\x07", b"b": "\x07",
       b"c": "\x1b[6 q\x1b[10;5H"}}
sys.stdout.write({modes!r} + "up\r\n"); sys.stdout.flush()
while True:
    data = os.read(0, 4096)
    sys.stdout.write(out.get(data) or repr(data) + "\r\n"); sys.stdout.flush()
"""


async def start(tui: TuiSession, script_cmd: Script, modes: str = "") -> None:
    await tui.start(script_cmd(APP.format(modes=modes)))
    await tui.wait_for_text("up")


async def test_title(tui: TuiSession, script_cmd: Script) -> None:
    await start(tui, script_cmd)
    with pytest.raises(TuiTimeoutError, match="The title is ''"):
        await tui.wait_for_title("Inbox", timeout=0.05)
    await tui.press("t")
    assert await tui.wait_for_title(r"\(\d\)", regex=True) == "Inbox (3)"


async def test_clipboard_and_bell_count_from_the_last_input(
    tui: TuiSession, script_cmd: Script
) -> None:
    await start(tui, script_cmd)
    await tui.press("y")
    assert await tui.wait_for_clipboard() == "hi"
    assert await tui.wait_for_clipboard("hi") == "hi"
    await tui.press("b")
    await tui.wait_for_bell()
    await tui.press("x")  # neither copies nor rings
    with pytest.raises(TuiTimeoutError, match="waiting for the bell"):
        await tui.wait_for_bell(timeout=0.05)
    with pytest.raises(TuiTimeoutError, match="The clipboard is 'hi'"):
        await tui.wait_for_clipboard(timeout=0.05)


async def test_cursor(tui: TuiSession, script_cmd: Script) -> None:
    await start(tui, script_cmd)
    await tui.press("c")
    await tui.wait_for_cursor(row=9, col=4, shape="bar", hidden=False)
    with pytest.raises(TuiTimeoutError, match=r"cursor hidden=True(?s:.*)shape='bar'"):
        await tui.wait_for_cursor(hidden=True, timeout=0.05)
    with pytest.raises(ValueError, match="at least one"):
        await tui.wait_for_cursor()


async def test_holding_keys_and_buttons(tui: TuiSession, script_cmd: Script) -> None:
    await start(tui, script_cmd, modes="\x1b[>11u\x1b[?1002h\x1b[?1006h")
    await tui.key_down("a")
    await tui.wait_for_text(r"b'\x1b[97u'")
    await tui.key_up("a")
    await tui.wait_for_text(r"b'\x1b[97;1:3u'")
    await tui.mouse_down(0, 0)
    await tui.wait_for_text(r"b'\x1b[<0;1;1M'")
    await tui.mouse_up(0, 1)
    await tui.wait_for_text(r"b'\x1b[<0;2;1m'")


async def test_key_release_needs_the_protocol(tui: TuiSession, script_cmd: Script) -> None:
    await start(tui, script_cmd)
    with pytest.raises(ValueError, match="has not asked for key releases"):
        await tui.key_down("a")


async def test_original_mouse_encoding(tui: TuiSession, script_cmd: Script) -> None:
    """An app that turned on 1000 but not 1006 expects the byte-per-value form."""
    await start(tui, script_cmd, modes="\x1b[?1000h")
    await tui.click(0, 0)
    await tui.wait_for_text(r"\x1b[M !!")
    await tui.wait_for_text(r"\x1b[M#!!")


async def test_send_and_signal(tui: TuiSession, script_cmd: Script) -> None:
    await start(tui, script_cmd)
    await tui.send(b"\x00\xff")
    await tui.wait_for_text(r"b'\x00\xff'")
    await tui.signal("SIGTERM")
    assert await tui.wait_for_exit() == -15


async def test_output_that_scrolled_away(tui: TuiSession, script_cmd: Script) -> None:
    await tui.start(script_cmd("for i in range(100): print('line', i)"), rows=5)
    await tui.wait_for_exit()
    assert not tui.screen.contains("line 7")
    await tui.wait_for_output(r"^line 7$(?s:.*)^line 99$".replace("^", "(?m:^)").replace("$", "(?m:$)"), regex=True)
    assert tui.full_text.startswith("line 0\nline 1\n")


async def test_scrollback_limit(script_cmd: Script) -> None:
    async with TuiSession(TuiConfig(rows=5, scrollback=10)) as tui:
        await tui.start(script_cmd("for i in range(100): print('line', i)"))
        await tui.wait_for_exit()
        assert tui.full_text.startswith("line 86\n")


async def test_mistakes_are_errors(tui: TuiSession, script_cmd: Script) -> None:
    with pytest.raises(RuntimeError, match=r"call start\(\) first"):
        await tui.wait_for_text("x")
    with pytest.raises(RuntimeError, match=r"call start\(\) first"):
        await tui.wait_for_stable()
    with pytest.raises(ValueError, match="not 0x24"):
        await tui.start(script_cmd("pass"), cols=0)
    tui.config.cols = 80
    await start(tui, script_cmd, modes="\x1b[?1000h\x1b[?1006h")
    for row, col in ((24, 0), (0, 80), (-1, 0)):
        with pytest.raises(ValueError, match="outside the screen, which has 24 rows and 80"):
            await tui.click(row, col)
    with pytest.raises(ValueError, match="not 80x0"):
        await tui.resize(80, 0)
