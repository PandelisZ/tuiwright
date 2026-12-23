"""Runs the front page's example test for real and captures every step.

The page shows this module's ``TEST`` and the screens, error, snapshot diff
and generated code that came out of running it, so none of it can go stale:
if the example breaks, the documentation build fails.
"""

from __future__ import annotations

import ast
import asyncio
import difflib
import inspect
import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import DiffLexer, PythonLexer

from tuiwright import Screen, TuiSession, TuiTimeoutError
from tuiwright._input import encode_focus, encode_key, encode_mouse, encode_paste
from tuiwright._record.codegen import generate_test
from tuiwright._render import screen_svg
from tuiwright._snapshot.cells import _serialize_screen

TEST = """\
await tui.start("tasks", cols=56, rows=14)
await tui.wait_for_text("Renew passport")

await tui.press("n")
await tui.wait_for_text("Title", region="New task")
await tui.type("Ship the release")
await tui.press("enter")

await tui.click_text("Ship the release")
await tui.wait_for_text("2 of 4 done")

await tui.press("q")
assert await tui.wait_for_exit() == 0
"""

@dataclass
class Step:
    """One line of the test; ``svg`` is None for blank lines."""

    code: str
    svg: str | None = None


def python(source: str) -> str:
    return highlight(source, PythonLexer(), HtmlFormatter(nowrap=True)).rstrip("\n")


async def _run(directory: Path) -> dict[str, Any]:
    async with TuiSession() as tui:
        start = tui.start

        async def start_with_cast(*args: Any, **kwargs: Any) -> None:
            await start(*args, cast_path=directory / "session.cast", **kwargs)

        tui.start = start_with_cast  # type: ignore[method-assign]
        steps: list[Step] = []
        screens: dict[str, Screen] = {}
        for line in TEST.splitlines():
            if not line:
                steps.append(Step(""))
                continue
            code = compile(line, "<docs example>", "exec", ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
            result = eval(code, {"tui": tui})
            if inspect.isawaitable(result):
                await result
            if tui.alive:
                await tui.wait_for_stable(quiet_ms=80)
            screens[line] = tui.screen
            steps.append(Step(python(line), screen_svg(tui.screen, label=f"Terminal after: {line}")))

    async with TuiSession() as tui:
        await tui.start("tasks", cols=56, rows=14, cast_path=directory / "failure.cast")
        await tui.wait_for_text("Renew passport")
        failure = ""
        try:
            await tui.wait_for_text("Call the bank", timeout=1)
        except TuiTimeoutError as error:
            failure = f"{type(error).__name__}: {error}"

    before = screens['await tui.press("enter")']
    after = screens['await tui.wait_for_text("2 of 4 done")']
    return {
        "steps": steps,
        # The dialog is the most telling moment; show it until the reader picks another.
        "first": next(i for i, s in enumerate(TEST.splitlines()) if ".type(" in s),
        "failure": failure.replace(str(directory), "traces"),
        "snapshot_diff": _snapshot_diff(before, after),
        "generated": _generated(directory / "session.cast"),
    }


def _snapshot_diff(before: Screen, after: Screen) -> str:
    # The frame is the part people read; the cell attributes follow it as JSON.
    frames = [_serialize_screen(s).split("\n{")[0].splitlines()[2:9] for s in (before, after)]
    lines = list(difflib.unified_diff(*frames, lineterm="", n=9))[3:]
    return highlight("\n".join(lines), DiffLexer(), HtmlFormatter(nowrap=True))


def _generated(cast: Path) -> str:
    source = generate_test(cast, command="tasks", test_name="test_add_a_task")
    return python(source[source.index("async def") :].strip())


def _bytes(data: bytes) -> str:
    return repr(data)[2:-1]


def input_table() -> list[tuple[str, str]]:
    """What each call puts on the wire, from the real encoders."""
    click = [encode_mouse(button="left", row=5, col=11, pressed=p) for p in (True, False)]
    return [
        ('press("ctrl+s")', _bytes(encode_key("ctrl+s"))),
        ('press("alt+left")', _bytes(encode_key("alt+left"))),
        ('press("shift+enter")', _bytes(encode_key("shift+enter", kitty_flags=1))),
        ("click(4, 10)", _bytes(b"".join(click))),
        ('paste("two\\nlines")', _bytes(encode_paste("two\nlines"))),
        ("focus(False)", _bytes(encode_focus(False))),
    ]


def capture() -> dict[str, Any]:
    app = Path(__file__).with_name("tasks_app.py").resolve()
    with tempfile.TemporaryDirectory() as tmp:
        command = Path(tmp) / "bin" / "tasks"
        command.parent.mkdir()
        command.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{app}"\n')
        command.chmod(0o755)
        path = os.environ["PATH"]
        os.environ["PATH"] = f"{command.parent}{os.pathsep}{path}"
        try:
            return {**asyncio.run(_run(Path(tmp))), "input": input_table()}
        finally:
            os.environ["PATH"] = path
