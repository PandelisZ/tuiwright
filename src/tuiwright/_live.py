"""Sessions that outlive the command that started them.

``tuiwright run`` leaves the app running in a background process, and later
commands talk to it over a Unix socket. That lets a coding agent, or a person
in a shell, drive an app one command at a time. Each command answers with the
screen it led to.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Final

from tuiwright.locator import Locator
from tuiwright.session import TuiConfig, TuiSession, TuiTimeoutError

DEFAULT_NAME: Final = "default"
_IDLE_LIMIT: Final = 3600.0  # seconds without a command before a session closes itself
_SETTLE_QUIET_MS: Final = 100
_SETTLE_TIMEOUT: Final = 1.0  # an animated app never settles; show it anyway
# Commands that need the app to be there to receive something.
_INPUT_COMMANDS: Final = frozenset({"press", "type", "paste", "click", "scroll", "resize"})
_MAX_NAME: Final = 32
_MAX_SOCKET_PATH: Final = 103  # macOS; Linux allows a few more
_MAX_MESSAGE: Final = 64 * 1024 * 1024


class LiveError(Exception):
    """Something the user should read, without a traceback."""


# -- where sessions live ---------------------------------------------------------


def _directory() -> Path:
    """A directory only this user can enter: whoever opens a socket can type."""
    name = f"tuiwright-{os.getuid()}"
    path = Path(tempfile.gettempdir()) / name
    if len(os.fsencode(path)) + len("/.sock") + _MAX_NAME > _MAX_SOCKET_PATH:
        path = Path("/tmp") / name  # the usual place is too deep for a socket
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    if path.is_symlink() or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise LiveError(f"{path} must be a private directory owned by you")
    return path


def _socket_path(name: str) -> Path:
    if not re.fullmatch(rf"[A-Za-z0-9_.-]{{1,{_MAX_NAME}}}", name):
        raise LiveError(
            f"a session name is up to {_MAX_NAME} letters, digits, dots, dashes or underscores"
        )
    return _directory() / f"{name}.sock"


def names() -> list[str]:
    """Running sessions. Clears up after any that were killed."""
    found = []
    for path in sorted(_directory().glob("*.sock")):
        if _connectable(path):
            found.append(path.stem)
        else:
            path.unlink(missing_ok=True)
    return found


def _connectable(path: Path) -> bool:
    try:
        with socket.socket(socket.AF_UNIX) as probe:
            probe.connect(str(path))
        return True
    except OSError:
        return False


# -- client --------------------------------------------------------------------------


def request(name: str, command: str, **args: Any) -> dict[str, Any]:
    """Run one command in a session. Raises ``LiveError`` if it fails."""
    path = _socket_path(name)
    try:
        with socket.socket(socket.AF_UNIX) as connection:
            connection.connect(str(path))
            connection.sendall(json.dumps({"command": command, **args}).encode() + b"\n")
            with connection.makefile("rb") as replies:
                line = replies.readline()
    except (FileNotFoundError, ConnectionError) as error:
        running = ", ".join(names()) or "none"
        raise LiveError(
            f"no session named {name!r} (running: {running}). Start one with `tuiwright run`."
        ) from error
    if not line:
        raise LiveError(f"session {name!r} ended before it answered")
    reply: dict[str, Any] = json.loads(line)
    if "error" in reply:
        raise LiveError(reply["error"])
    return reply


def launch(name: str, **start: Any) -> dict[str, Any]:
    """Start a background session and the app in it."""
    path = _socket_path(name)
    if name in names():
        raise LiveError(
            f"session {name!r} is already running. Close it first, or pick another name with -s."
        )
    log = path.with_suffix(".log")
    with log.open("wb") as output:
        process = subprocess.Popen(
            [sys.executable, "-m", "tuiwright._live", name],
            stdin=subprocess.DEVNULL, stdout=output, stderr=output, start_new_session=True,
        )  # fmt: skip
    deadline = time.monotonic() + 15
    while not _connectable(path):
        if process.poll() is not None or time.monotonic() > deadline:
            process.kill()
            raise LiveError(f"the session process didn't start:\n{log.read_text(errors='replace')}")
        time.sleep(0.02)
    try:
        return request(name, "start", **start)
    except LiveError:
        process.wait(timeout=5)
        raise


# -- server ----------------------------------------------------------------------------


class _Server:
    def __init__(self, name: str) -> None:
        self.path = _socket_path(name)
        self.session = TuiSession(TuiConfig())
        self.session.name = name
        self.closing = asyncio.Event()
        self.last_used = time.monotonic()

    async def serve(self) -> None:
        self.path.unlink(missing_ok=True)
        server = await asyncio.start_unix_server(self._connected, str(self.path), limit=_MAX_MESSAGE)
        try:
            while not self.closing.is_set():
                remaining = self.last_used + _IDLE_LIMIT - time.monotonic()
                if remaining <= 0:
                    break
                try:
                    await asyncio.wait_for(self.closing.wait(), remaining)
                except TimeoutError:
                    pass
        finally:
            self.path.unlink(missing_ok=True)
            server.close()
            await self.session.stop()
        self.path.with_suffix(".log").unlink(missing_ok=True)  # only of use after a crash

    async def _connected(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self.last_used = time.monotonic()
        try:
            line = await reader.readline()
            if not line:
                return  # somebody checking whether we're here
            reply = await self._answer(json.loads(line))
            writer.write(json.dumps(reply).encode() + b"\n")
            await writer.drain()
        except ConnectionError:
            pass  # the client gave up waiting
        finally:
            writer.close()
            self.last_used = time.monotonic()

    async def _answer(self, message: dict[str, Any]) -> dict[str, Any]:
        command = message.pop("command")
        code = self.session.exit_code
        if command in _INPUT_COMMANDS and code is not None:
            return {"error": f"the app has exited with code {code}, so nothing can receive this"}
        try:
            extra = await getattr(self, f"_do_{command}")(**message)
            return {**self._state(), **(extra or {})}
        except (TuiTimeoutError, ValueError, LookupError, RuntimeError, OSError) as error:
            if command == "start":
                self.closing.set()
            return {"error": str(error)}

    def _state(self) -> dict[str, Any]:
        tui = self.session
        cursor = tui.screen.cursor
        return {
            "session": tui.name,
            "screen": tui.screen.text,
            "cols": tui.screen.cols,
            "rows": tui.screen.rows,
            "cursor": None if cursor.hidden else [cursor.row, cursor.col],
            "title": tui.title,
            "exit_code": tui.exit_code,
            "cast": str(tui.cast_path),
        }

    async def _settle(self) -> None:
        try:
            await self.session.wait_for_stable(quiet_ms=_SETTLE_QUIET_MS, timeout=_SETTLE_TIMEOUT)
        except TuiTimeoutError:
            pass

    # -- commands. Their parameters are the message's fields. -------------------

    async def _do_start(
        self,
        argv: list[str],
        cwd: str,
        cols: int,
        rows: int,
        env: dict[str, str],
        clean_env: bool,
    ) -> None:
        self.session.config.cast_dir = self.path.parent / "casts"
        await self.session.start(
            argv, cwd=cwd, cols=cols, rows=rows, env=env, inherit_env=not clean_env
        )
        await self._settle()

    async def _do_screen(self, scrollback: bool = False) -> dict[str, Any] | None:
        return {"screen": self.session.full_text} if scrollback else None

    async def _do_press(self, keys: list[str], times: int) -> None:
        for _ in range(times):
            for key in keys:
                await self.session.press(key)
        await self._settle()

    async def _do_type(self, text: str, enter: bool) -> None:
        await self.session.type(text)
        if enter:
            await self.session.press("enter")
        await self._settle()

    async def _do_paste(self, text: str) -> None:
        await self.session.paste(text)
        await self._settle()

    def _find(self, text: str, regex: bool, region: str | None, nth: int | None) -> Locator:
        found = self.session.get_by_text(text, regex=regex, region=region)
        return found if nth is None else found.nth(nth)

    async def _do_click(
        self,
        text: str | None,
        at: list[int] | None,
        regex: bool,
        region: str | None,
        nth: int | None,
        button: str,
        double: bool,
        timeout: float | None,
    ) -> None:
        if at is not None:
            row, col = at
        elif text is not None:
            match = await self._find(text, regex, region, nth)._one(timeout)
            row, col = match.position
        else:
            raise ValueError("say what to click: text, or --at ROW COL")
        await (self.session.double_click if double else self.session.click)(row, col, button=button)
        await self._settle()

    async def _do_scroll(self, direction: str, lines: int, at: list[int] | None) -> None:
        screen = self.session.screen
        row, col = at or (screen.rows // 2, screen.cols // 2)
        await self.session.scroll(row, col, direction=direction, lines=lines)
        await self._settle()

    async def _do_resize(self, cols: int, rows: int) -> None:
        await self.session.resize(cols, rows)
        await self._settle()

    async def _do_wait(
        self,
        text: str | None,
        gone: bool,
        exit: bool,
        stable: bool,
        regex: bool,
        region: str | None,
        timeout: float | None,
    ) -> None:
        tui = self.session
        if text is not None:
            wait = tui.wait_for_text_gone if gone else tui.wait_for_text
            await wait(text, regex=regex, region=region, timeout=timeout)
        elif exit:
            await tui.wait_for_exit(timeout=timeout)
        elif stable:
            await tui.wait_for_stable(timeout=timeout)
        else:
            raise ValueError("say what to wait for: text, --stable or --exit")

    async def _do_screenshot(self, path: str) -> dict[str, Any]:
        if path.endswith(".svg"):
            self.session.svg(out_path=path)
        elif path.endswith(".png"):
            self.session.png(out_path=path)
        else:
            raise ValueError("a screenshot path must end in .png or .svg")
        return {"path": path}

    async def _do_report(self, path: str) -> dict[str, Any]:
        return {"path": str(self.session.save_trace(path))}

    async def _do_close(self) -> None:
        self.closing.set()


if __name__ == "__main__":
    asyncio.run(_Server(sys.argv[1]).serve())
