"""Exit codes, dead apps, slow readers and the child's environment."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable

import pytest

from tuiwright import TuiExitedError, TuiSession, TuiTimeoutError

Script = Callable[[str], list[str]]

PRINT_ENV = "import os, json; print(json.dumps({k: os.environ.get(k) for k in %r}))"


async def test_exit_code(tui: TuiSession, script_cmd: Script) -> None:
    await tui.start(script_cmd("import sys; input(); sys.exit(3)"))
    assert tui.exit_code is None
    await tui.type("\n")
    assert await tui.wait_for_exit() == 3
    assert tui.exit_code == 3
    assert not tui.alive


async def test_crash_is_not_reported_as_success(tui: TuiSession, script_cmd: Script) -> None:
    await tui.start(script_cmd("import os; os.abort()"))
    assert await tui.wait_for_exit() == -6


async def test_wait_for_exit_times_out(tui: TuiSession, demo_cmd: list[str]) -> None:
    await tui.start(demo_cmd)
    await tui.wait_for_text("Ready")
    with pytest.raises(TuiTimeoutError, match=r"waiting for the app to exit(?s:.*)Ready"):
        await tui.wait_for_exit(timeout=0.2)


async def test_exit_is_noticed_while_a_daemon_holds_the_terminal(
    tui: TuiSession, script_cmd: Script
) -> None:
    await tui.start(
        script_cmd(
            "import subprocess, sys;"
            "subprocess.Popen(['sleep', '5'], start_new_session=True); sys.exit(4)"
        )
    )
    assert await tui.wait_for_exit(timeout=3) == 4


async def test_waiting_on_a_dead_app_fails_fast(tui: TuiSession, script_cmd: Script) -> None:
    await tui.start(script_cmd("import sys; print('config error'); sys.exit(2)"))
    started = time.monotonic()
    with pytest.raises(TuiExitedError, match=r"exited with code 2(?s:.*)config error"):
        await tui.wait_for_text("Ready", timeout=20)
    assert time.monotonic() - started < 10


async def test_final_output_is_seen_after_exit(tui: TuiSession, script_cmd: Script) -> None:
    await tui.start(script_cmd("print('all done')"))
    await tui.wait_for_exit()
    await tui.wait_for_text("all done", timeout=1)


async def test_plain_newlines_return_the_carriage(tui: TuiSession, script_cmd: Script) -> None:
    await tui.start(script_cmd("import sys; sys.stdout.write('one\\ntwo\\n')"))
    await tui.wait_for_exit()
    assert (tui.screen.row(0), tui.screen.row(1)) == ("one", "two")


async def test_large_input_does_not_block_the_loop(tui: TuiSession, script_cmd: Script) -> None:
    size = 200_000
    await tui.start(
        script_cmd(
            "import sys, time\n"
            "print('up', flush=True); time.sleep(0.5); n = 0\n"
            f"while n < {size}: n += len(sys.stdin.buffer.raw.read(65536))\n"
            "print('received', n, flush=True); time.sleep(30)"
        )
    )
    await tui.wait_for_text("up")
    ticks = 0

    async def tick() -> None:
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    ticker = asyncio.create_task(tick())
    await tui.type("x" * size)
    ticker.cancel()
    await tui.wait_for_text(f"received {size}")
    assert ticks > 5


async def test_app_that_never_reads_input_times_out(tui: TuiSession, script_cmd: Script) -> None:
    await tui.start(script_cmd("import time; print('up', flush=True); time.sleep(30)"))
    await tui.wait_for_text("up")
    tui.config.default_timeout = 0.3
    with pytest.raises(TuiTimeoutError, match="to read its input"):
        await tui.type("x" * 200_000)


async def test_queries_reach_the_app(tui: TuiSession, script_cmd: Script) -> None:
    await tui.start(
        script_cmd(
            "import sys; sys.stdout.write('ab\\x1b[6n'); sys.stdout.flush();"
            "print(repr(sys.stdin.buffer.raw.read(6)))"
        )
    )
    await tui.wait_for_text(r"b'\x1b[1;3R'")


class TestEnvironment:
    async def _env(self, tui: TuiSession, cmd: list[str], **kwargs: object) -> dict[str, str]:
        await tui.start(cmd, cols=200, **kwargs)  # type: ignore[arg-type]
        await tui.wait_for_exit()
        result: dict[str, str] = json.loads(tui.screen.row(0))
        return result

    async def test_host_terminal_does_not_leak(
        self, tui: TuiSession, script_cmd: Script, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("TERM", "dumb")
        for name in ("TMUX", "TERM_PROGRAM", "NO_COLOR", "KITTY_WINDOW_ID", "COLUMNS"):
            monkeypatch.setenv(name, "1")
        monkeypatch.setenv("MY_VAR", "kept")
        names = ["TERM", "TMUX", "TERM_PROGRAM", "NO_COLOR", "KITTY_WINDOW_ID", "COLUMNS", "MY_VAR"]
        env = await self._env(tui, script_cmd(PRINT_ENV % names))
        assert env.pop("TERM") == "xterm-256color"
        assert env.pop("MY_VAR") == "kept"
        assert set(env.values()) == {None}

    async def test_explicit_values_win_and_none_removes(
        self, tui: TuiSession, script_cmd: Script, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("SECRET", "hunter2")
        cmd = script_cmd(PRINT_ENV % ["TERM", "NO_COLOR", "SECRET"])
        env = await self._env(tui, cmd, env={"TERM": "vt100", "NO_COLOR": "1", "SECRET": None})
        assert env == {"TERM": "vt100", "NO_COLOR": "1", "SECRET": None}

    async def test_without_inheritance(
        self, tui: TuiSession, script_cmd: Script, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("SECRET", "hunter2")
        cmd = script_cmd(PRINT_ENV % ["SECRET", "EXTRA"])
        env = await self._env(tui, cmd, inherit_env=False, env={"EXTRA": "1"})
        assert env == {"SECRET": None, "EXTRA": "1"}


async def test_cast_keeps_split_characters_and_resizes(
    tui: TuiSession, script_cmd: Script
) -> None:
    await tui.start(
        script_cmd(
            "import sys, time; w = sys.stdout.buffer.raw.write\n"
            "for b in '你好'.encode(): w(bytes([b])); time.sleep(0.02)\n"
            "time.sleep(30)"
        )
    )
    await tui.wait_for_text("你好")
    await tui.resize(100, 30)
    await tui.stop()
    events = [json.loads(line) for line in tui.cast_path.read_text().splitlines()[1:]]
    assert "".join(data for _, kind, data in events if kind == "o") == "你好"
    assert ["r", "100x30"] in [event[1:] for event in events]
