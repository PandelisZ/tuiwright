"""Layer 5: TuiSession — the user-facing async API.

This module is the only one most users interact with. The lower layers
(_pty, _emulator, _input, screen) are accessible but considered the
internal implementation.
"""

from __future__ import annotations

import asyncio
import io
import os
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
import time
import uuid
import warnings
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from tuiwright._emulator import (
    ALT_SCREEN_MODES,
    MODE_APP_CURSOR,
    MODE_BRACKETED_PASTE,
    MODE_FOCUS,
    MODE_MOUSE_ANY,
    MOUSE_TRACKING_MODES,
    Emulator,
)
from tuiwright._env import build_env
from tuiwright._input import (
    NO_BUTTON,
    encode_focus,
    encode_key,
    encode_mouse,
    encode_paste,
    is_ambiguous_in_legacy,
    resolve_button,
    resolve_modifiers,
)
from tuiwright._pty import PtyTransport
from tuiwright._trace.recorder import CastRecorder
from tuiwright.screen import Position, Region, Screen, compile_needle

if TYPE_CHECKING:
    from re import Match


# Default poll interval for wait_for_* — small enough to feel instant,
# large enough to keep CPU at ~0 while idle.
_POLL_SECONDS = 0.02

# Names accepted by mode_enabled() / wait_for_mode(). "kitty_keyboard" is
# handled separately because it isn't a DEC private mode.
_MODE_NAMES: Final[dict[str, frozenset[int]]] = {
    "mouse": MOUSE_TRACKING_MODES,
    "hover": frozenset({MODE_MOUSE_ANY}),
    "paste": frozenset({MODE_BRACKETED_PASTE}),
    "focus": frozenset({MODE_FOCUS}),
    "alt_screen": ALT_SCREEN_MODES,
    "app_cursor": frozenset({MODE_APP_CURSOR}),
}

_SCROLL_BUTTONS: Final[dict[str, str]] = {
    "up": "wheel_up",
    "down": "wheel_down",
    "left": "wheel_left",
    "right": "wheel_right",
}


class TuiTimeoutError(TimeoutError):
    """Raised when a ``wait_for_*`` call exceeds its timeout."""


class TuiExitedError(TuiTimeoutError):
    """Raised when the app exits while a wait still needs it running."""


@dataclass
class TuiConfig:
    """Options for a session. In pytest, set them with ``@pytest.mark.tui``."""

    cols: int = 80
    rows: int = 24
    default_timeout: float = 5.0
    poll_interval: float = _POLL_SECONDS
    stable_quiet_ms: int = 50
    agg_path: str | None = None  # Discovered lazily from PATH if None.
    cast_dir: Path | None = None  # Tempdir per session if None.
    strict_mouse: bool = False   # Raise instead of warning on mouse-mode mismatch.
    answer_queries: bool = True  # Reply to cursor/colour/capability queries.


# -----------------------------------------------------------------------
# Session
# -----------------------------------------------------------------------


class TuiSession:
    """One terminal app running in its own pseudo-terminal.

    In pytest, use the ``tui`` fixture. Elsewhere, use it as an async
    context manager, or call ``start`` and ``stop`` yourself. Input methods
    return once the terminal has accepted the input; follow them with a
    ``wait_for_*`` call for the effect.
    """

    def __init__(self, config: TuiConfig | None = None) -> None:
        self.config = config or TuiConfig()
        self._pty = PtyTransport()
        self._emu = self._new_emulator()
        self._screen_cache: tuple[Emulator, int, Screen] | None = None
        self._recorder: CastRecorder | None = None
        self._cast_path: Path | None = None
        self._started = False
        self._screen_changed = asyncio.Event()
        self._warned: set[str] = set()
        self._argv: list[str] = []

    # -- lifecycle -----------------------------------------------------

    async def __aenter__(self) -> TuiSession:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.stop()

    async def start(
        self,
        cmd: str | list[str],
        *,
        env: Mapping[str, str | None] | None = None,
        inherit_env: bool = True,
        cwd: str | os.PathLike[str] | None = None,
        cols: int | None = None,
        rows: int | None = None,
        cast_path: Path | str | None = None,
    ) -> None:
        """Spawn ``cmd`` in a fresh terminal.

        The child always sees ``TERM=xterm-256color`` and no variables
        describing the host terminal (``TMUX``, ``TERM_PROGRAM``,
        ``NO_COLOR``…), unless ``env`` sets them. An ``env`` value of
        ``None`` removes that variable; ``inherit_env=False`` passes only
        the essentials (``PATH``, ``HOME``, locale) plus ``env``.
        """
        if self._started:
            raise RuntimeError("session already started; create a new one")
        if cols is not None:
            self.config.cols = cols
        if rows is not None:
            self.config.rows = rows
        self._emu = self._new_emulator()
        self._argv = shlex.split(cmd) if isinstance(cmd, str) else list(cmd)

        # Cast file: explicit > config.cast_dir > tempdir.
        if cast_path is not None:
            self._cast_path = Path(cast_path)
        else:
            base = self.config.cast_dir or Path(tempfile.gettempdir()) / "tuiwright"
            base.mkdir(parents=True, exist_ok=True)
            self._cast_path = base / f"session-{uuid.uuid4().hex[:12]}.cast"

        full_env = build_env(env, inherit=inherit_env)
        self._recorder = CastRecorder(
            self._cast_path,
            cols=self.config.cols,
            rows=self.config.rows,
            env=full_env,
            title=shlex.join(self._argv),
        )
        # Hook listeners BEFORE spawning so we don't miss the first chunk
        # (PTYs can emit data the same loop tick the reader is registered).
        self._pty.add_listener(self._on_output)
        try:
            await self._pty.spawn(
                self._argv,
                env=full_env,
                cwd=str(cwd) if cwd is not None else None,
                cols=self.config.cols,
                rows=self.config.rows,
            )
        except BaseException:
            self._recorder.close()
            raise
        self._started = True

    async def stop(self, *, timeout: float = 2.0) -> int:
        """Stop the app: SIGTERM, then SIGKILL after ``timeout`` seconds.

        The fixtures do this for you. Returns the exit code, or 0 if it was
        still running. Use ``wait_for_exit`` to test that the app quits itself.
        """
        if not self._started:
            return 0
        try:
            return await self._pty.stop(timeout=timeout)
        finally:
            if self._recorder is not None:
                self._recorder.close()
            self._started = False

    # -- listeners -----------------------------------------------------

    def _new_emulator(self) -> Emulator:
        return Emulator(
            cols=self.config.cols,
            rows=self.config.rows,
            on_reply=self._pty.write_bytes if self.config.answer_queries else None,
        )

    def _on_output(self, chunk: bytes) -> None:
        self._emu.feed(chunk)
        if self._recorder is not None:
            self._recorder.record_output(chunk)
        # Wake any wait_for_* waiters.
        self._screen_changed.set()
        # Re-arm. A wait coroutine that consumed the event must rebuild
        # its reference before re-awaiting; we use a fresh Event each
        # tick to avoid races.
        self._screen_changed = asyncio.Event()

    def _record_input(self, data: bytes) -> None:
        if self._recorder is not None:
            self._recorder.record_input(data)

    # -- properties ----------------------------------------------------

    @property
    def screen(self) -> Screen:
        """An immutable snapshot of the terminal as it is right now."""
        cached = self._screen_cache
        if cached is None or cached[0] is not self._emu or cached[1] != self._emu.revision:
            cached = (self._emu, self._emu.revision, Screen.from_emulator(self._emu))
            self._screen_cache = cached
        return cached[2]

    @property
    def cast_path(self) -> Path:
        """The asciinema recording of this session."""
        if self._cast_path is None:
            raise RuntimeError("session not started yet")
        return self._cast_path

    @property
    def alive(self) -> bool:
        """Whether the app is still running."""
        return self._pty.alive

    @property
    def exit_code(self) -> int | None:
        """The app's exit code; ``-N`` if signal N killed it, None if running."""
        return self._pty.exit_status

    @property
    def title(self) -> str:
        """The window title the app last set (OSC 0/2)."""
        return self._emu.screen.title

    @property
    def clipboard(self) -> str | None:
        """Text the app last copied through the terminal (OSC 52)."""
        return self._emu.clipboard

    @property
    def bell_count(self) -> int:
        """How many times the app has rung the bell."""
        return self._emu.screen.bell_count

    def osc(self, code: int | str) -> list[str]:
        """Payloads of every OSC sequence with this code, oldest first.

        For out-of-band output with no property of its own, such as
        notifications (9, 777), progress (``9;4``) or hyperlinks (8).
        """
        return [payload for c, payload in self._emu.osc_log if c == str(code)]

    def mode_enabled(self, mode: str | int) -> bool:
        """Whether the app has turned on a terminal mode.

        ``mode`` is ``"mouse"``, ``"hover"``, ``"paste"``, ``"focus"``,
        ``"alt_screen"``, ``"app_cursor"``, ``"kitty_keyboard"`` or a DEC
        private mode number.
        """
        if mode == "kitty_keyboard":
            return self._emu.kitty_flags != 0
        if isinstance(mode, int):
            return mode in self._emu.private_modes
        if mode not in _MODE_NAMES:
            names = ", ".join(sorted([*_MODE_NAMES, "kitty_keyboard"]))
            raise ValueError(f"unknown terminal mode {mode!r}; expected one of {names}")
        return bool(_MODE_NAMES[mode] & self._emu.private_modes)

    # -- input: keys / text --------------------------------------------

    async def press(self, key: str, *, times: int = 1, delay: float = 0.0) -> None:
        """Press a key or combination such as ``"enter"`` or ``"ctrl+s"``.

        Bytes follow the keyboard protocol the app has enabled. ``delay``
        is the gap in seconds between repeats when ``times`` is above 1.
        """
        for i in range(times):
            if i and delay > 0:
                await asyncio.sleep(delay)
            # Re-read each time: a key press may change the app's modes.
            flags = self._emu.kitty_flags
            if not flags and is_ambiguous_in_legacy(key):
                self._warn_once(
                    f"key:{key}",
                    f"{key!r} is indistinguishable from the plainer key because the app "
                    "has not enabled the kitty keyboard protocol.",
                )
            await self._send(
                encode_key(key, kitty_flags=flags, app_cursor=self._emu.app_cursor_keys)
            )

    async def type(self, text: str, *, delay: float = 0.0) -> None:
        """Send each character as its UTF-8 bytes.

        ``delay`` is seconds between characters — useful for apps that
        debounce input or for emulating a human typist in demos.
        """
        if delay <= 0:
            await self._send(text.encode("utf-8"))
            return
        for ch in text:
            await self._send(ch.encode("utf-8"))
            await asyncio.sleep(delay)

    async def paste(self, text: str) -> None:
        """Paste text as one block, or type it if the app has no paste support."""
        if not self._emu.is_bracketed_paste():
            # The app didn't enable bracketed paste, so the brackets would
            # leak into the buffer. Fall back to plain type.
            await self.type(text)
            return
        await self._send(encode_paste(text))

    # -- input: mouse ---------------------------------------------------

    async def click(
        self,
        row: int,
        col: int,
        *,
        button: str = "left",
        modifiers: tuple[str, ...] = (),
    ) -> None:
        """Press and release a mouse button at a position, counted from 0.

        ``button`` is ``"left"``, ``"middle"`` or ``"right"``; ``modifiers``
        is a tuple such as ``("ctrl", "shift")``.
        """
        self._require_started()
        self._check_mouse_enabled()
        mods = resolve_modifiers(modifiers)
        # 0-based → 1-based on the wire. Two writes, so apps that distinguish
        # press from release see two events.
        await self._send(
            *(
                encode_mouse(
                    button=button, row=row + 1, col=col + 1, pressed=pressed, modifiers=mods
                )
                for pressed in (True, False)
            )
        )

    async def click_text(
        self,
        needle: str | re.Pattern[str],
        *,
        nth: int = 0,
        button: str = "left",
        modifiers: tuple[str, ...] = (),
        region: Region | str | None = None,
        regex: bool = False,
        timeout: float | None = None,
    ) -> Position:
        """Wait for text to appear, then click its first cell.

        ``nth`` picks between several matches, top to bottom; ``region``
        (a ``Region`` or a box title) narrows the search. Returns the
        position clicked.
        """
        pattern = compile_needle(needle, regex=regex)

        def check() -> list[Position]:
            target = self._live_region(region)
            hits = target.find(pattern) if target is not None else []
            return hits if len(hits) > nth else []

        hits = await self._poll_until(
            check, timeout=timeout, description=f"text {needle!r} to click", needs_app=True
        )
        pos: Position = hits[nth]
        await self.click(pos.row, pos.col, button=button, modifiers=modifiers)
        return pos

    async def double_click(
        self,
        row: int,
        col: int,
        *,
        button: str = "left",
        interval: float = 0.05,
        modifiers: tuple[str, ...] = (),
    ) -> None:
        """Click twice, ``interval`` seconds apart."""
        await self.click(row, col, button=button, modifiers=modifiers)
        await asyncio.sleep(interval)
        await self.click(row, col, button=button, modifiers=modifiers)

    async def drag(
        self,
        from_row: int,
        from_col: int,
        to_row: int,
        to_col: int,
        *,
        button: str = "left",
        steps: int = 4,
        modifiers: tuple[str, ...] = (),
    ) -> None:
        """Press at one position, move in ``steps``, and release at another."""
        self._require_started()
        self._check_mouse_enabled()
        btn = resolve_button(button)
        mods = resolve_modifiers(modifiers)

        def event(row: int, col: int, *, pressed: bool = True, motion: bool = False) -> bytes:
            return encode_mouse(
                button=btn, row=row + 1, col=col + 1, pressed=pressed, motion=motion, modifiers=mods
            )

        await self._send(event(from_row, from_col))
        for i in range(1, steps + 1):
            r = from_row + (to_row - from_row) * i // steps
            c = from_col + (to_col - from_col) * i // steps
            await self._send(event(r, c, motion=True))
        await self._send(event(to_row, to_col, pressed=False))

    async def scroll(
        self,
        row: int,
        col: int,
        *,
        direction: str = "down",
        lines: int = 1,
        modifiers: tuple[str, ...] = (),
    ) -> None:
        """Turn the wheel ``"up"``, ``"down"``, ``"left"`` or ``"right"``."""
        self._require_started()
        button = _SCROLL_BUTTONS.get(direction)
        if button is None:
            raise ValueError(
                f"unknown scroll direction {direction!r}; expected one of "
                + ", ".join(_SCROLL_BUTTONS)
            )
        self._check_mouse_enabled()
        mods = resolve_modifiers(modifiers)
        for _ in range(lines):
            await self._send(encode_mouse(button=button, row=row + 1, col=col + 1, modifiers=mods))

    async def hover(self, row: int, col: int, *, modifiers: tuple[str, ...] = ()) -> None:
        """Move the mouse to a position with no button held."""
        self._require_started()
        self._check_mouse_enabled(hover=True)
        await self._send(
            encode_mouse(
                button=NO_BUTTON,
                row=row + 1,
                col=col + 1,
                motion=True,
                modifiers=resolve_modifiers(modifiers),
            )
        )

    # -- input: resize / focus -----------------------------------------

    async def resize(self, cols: int, rows: int) -> None:
        """Change the terminal size. The app gets SIGWINCH, as with a real window."""
        self._require_started()
        self._pty.resize(cols, rows)
        self._emu.resize(cols, rows)
        if self._recorder is not None:
            self._recorder.record_resize(cols, rows)
        self.config.cols = cols
        self.config.rows = rows
        await asyncio.sleep(0)

    async def focus(self, in_: bool = True) -> None:
        """Tell the app its window gained or lost focus, if it asked to know."""
        self._require_started()
        if not self._emu.is_focus_events():
            return  # No-op if the app didn't enable focus reporting.
        await self._send(encode_focus(in_))

    # -- waits ----------------------------------------------------------

    async def wait_for_text(
        self,
        needle: str | re.Pattern[str],
        *,
        timeout: float | None = None,
        region: Region | str | None = None,
        regex: bool = False,
    ) -> Match[str]:
        """Wait until text appears, on the whole screen or inside a region.

        ``region`` is a ``Region`` or the title of a box, which may
        not exist yet. Raises ``TuiExitedError`` straight away if the
        app exits without having printed it.
        """
        pattern = compile_needle(needle, regex=regex)

        def check() -> Match[str] | None:
            target = self._live_region(region)
            return pattern.search(target.text) if target is not None else None

        match: Match[str] = await self._poll_until(
            check, timeout=timeout, description=f"text {needle!r}", needs_app=True
        )
        return match

    async def wait_for_text_gone(
        self,
        needle: str | re.Pattern[str],
        *,
        timeout: float | None = None,
        region: Region | str | None = None,
        regex: bool = False,
    ) -> None:
        """Wait until text is no longer visible (or its region has closed).

        The text has to stay gone for ``config.stable_quiet_ms``, because an
        app that clears and redraws makes everything vanish mid-frame. Text
        that was never there also counts as gone, so first wait for it to
        appear if the point is that something dismissed it.
        """
        pattern = compile_needle(needle, regex=regex)
        quiet = self.config.stable_quiet_ms / 1000.0
        gone_since: float | None = None

        def check() -> bool:
            nonlocal gone_since
            exited = self.exit_code is not None
            target = self._live_region(region)
            if target is not None and pattern.search(target.text) is not None:
                gone_since = None
                return False
            now = time.monotonic()
            gone_since = now if gone_since is None else gone_since
            return exited or now - gone_since >= quiet

        await self._poll_until(
            check, timeout=timeout, description=f"text {needle!r} to disappear", needs_app=True
        )

    async def wait_for_mode(self, *modes: str | int, timeout: float | None = None) -> None:
        """Wait until the app has enabled every given terminal mode.

        See ``mode_enabled`` for the names, e.g.
        ``await tui.wait_for_mode("mouse", "paste")``.
        """
        await self._poll_until(
            lambda: all([self.mode_enabled(m) for m in modes]),
            timeout=timeout,
            description=f"terminal modes {', '.join(map(str, modes))}",
            needs_app=True,
        )

    async def wait_for_exit(self, *, timeout: float | None = None) -> int:
        """Wait for the app to exit by itself and return its exit code.

        A negative code ``-N`` means signal N killed it (``-6`` is an abort).
        """
        self._require_started()
        timeout = timeout if timeout is not None else self.config.default_timeout
        try:
            await asyncio.wait_for(self._pty.wait_exit(), timeout=timeout)
        except TimeoutError:
            raise self._timeout_error(timeout, "the app to exit") from None
        code = self.exit_code
        assert code is not None
        return code

    async def wait_for_predicate(
        self,
        predicate: Callable[[Screen], bool | Awaitable[bool]],
        *,
        timeout: float | None = None,
        description: str = "predicate",
    ) -> None:
        """Wait until ``predicate(screen)`` is true. It may be async.

        ``description`` completes "waiting for ..." in the timeout error.
        """
        async def check() -> bool:
            res = predicate(self.screen)
            if asyncio.iscoroutine(res):
                res = await res
            return bool(res)

        await self._poll_until_async(
            check, timeout=timeout, description=description, needs_app=False
        )

    async def wait_for_stable(
        self,
        *,
        quiet_ms: int | None = None,
        timeout: float | None = None,
        ignore_cursor: bool = True,
        region: Region | str | None = None,
    ) -> None:
        """Wait until the *visible* screen state has stopped changing.

        This is content-based, not byte-based: a TUI that pulses a
        cursor blink, ticks a spinner, or polls a status indicator will
        still settle as long as the rendered text + attributes are
        stable. Set ``ignore_cursor=False`` to also require the cursor
        position / visibility to stop changing (rarely needed; cursor
        blink is the most common reason for false negatives).

        Pass ``region`` (a ``Region`` or a box title) to ignore the
        rest of the screen, for example an animation or a clock.
        """
        quiet = (quiet_ms if quiet_ms is not None else self.config.stable_quiet_ms) / 1000.0
        timeout = timeout if timeout is not None else self.config.default_timeout
        deadline = time.monotonic() + timeout

        def fingerprint(screen: Screen) -> tuple[object, ...]:
            # Compare the cell grid (chars + attrs) and the active DEC
            # modes. Cursor visibility / position is usually noise — we
            # only include it when the caller asks.
            if region is None:
                base: tuple[object, ...] = (screen.cells, screen.modes)
            else:
                live = _resolve_region(screen, region)
                base = (None if live is None else live.cells,)
            return base if ignore_cursor else (*base, screen.cursor)

        last_screen = self.screen
        last_state = fingerprint(last_screen)
        last_change = time.monotonic()
        last_diff = ""
        while True:
            await asyncio.sleep(self.config.poll_interval)
            now = time.monotonic()
            screen = self.screen
            if screen is not last_screen:
                current = fingerprint(screen)
                if current != last_state:
                    last_diff = last_screen.diff(screen) or "terminal modes or cursor"
                    last_state = current
                    last_change = now
                last_screen = screen
            if now - last_change >= quiet:
                return
            if now >= deadline:
                raise self._timeout_error(
                    timeout,
                    f"the screen to stay unchanged for {quiet * 1000:.0f}ms",
                    f"--- last change ---\n{last_diff}\n",
                )

    # -- queries / assertions ------------------------------------------

    def region(
        self,
        *,
        title: str | None = None,
        rows: tuple[int, int] | None = None,
        cols: tuple[int, int] | None = None,
    ) -> Region:
        """Part of the current screen, by box title or by row and column ranges.

        Ranges are half-open. Raises ``LookupError`` if no box has the title.
        """
        return self.screen.region(title=title, rows=rows, cols=cols)

    async def assert_region(
        self,
        *,
        title: str | None = None,
        contains: str | re.Pattern[str] | None = None,
        rows: tuple[int, int] | None = None,
        cols: tuple[int, int] | None = None,
        regex: bool = False,
    ) -> None:
        """Check that a region exists and contains text now, without waiting.

        Prefer ``wait_for_text(..., region=...)``, which waits for it.
        """
        reg = self.region(title=title, rows=rows, cols=cols)
        if contains is not None and not reg.contains(contains, regex=regex):
            raise AssertionError(
                f"region {title or (rows, cols)!r} does not contain {contains!r}.\n"
                f"--- region text ---\n{reg.text}\n--- end ---"
            )

    # -- rendering ------------------------------------------------------

    def png(self, *, out_path: Path | str | None = None, theme: str = "asciinema") -> bytes:
        """Render the current screen to a PNG via ``agg``.

        Returns the PNG bytes; if ``out_path`` is given, also writes there.
        Raises ``FileNotFoundError`` if ``agg`` is not installed.
        """
        if self._cast_path is None:
            raise RuntimeError("session not started")
        agg = self.config.agg_path or shutil.which("agg")
        if agg is None:
            raise FileNotFoundError(
                "agg (asciinema-agg) is not installed or not on PATH. "
                "Install via `cargo install --git https://github.com/asciinema/agg` "
                "or `brew install agg`, or set TuiConfig.agg_path."
            )
        from PIL import Image, ImageSequence

        # agg only writes animated GIFs of the whole recording. The screen as
        # it is now is the last frame.
        with tempfile.TemporaryDirectory(prefix="tuiwright-") as tmp:
            gif = Path(tmp) / "session.gif"
            subprocess.run(
                [agg, "--theme", theme, "--cols", str(self.config.cols),
                 "--rows", str(self.config.rows), str(self._cast_path), str(gif)],
                check=True,
                capture_output=True,
            )
            with Image.open(gif) as animation:
                for frame in ImageSequence.Iterator(animation):
                    last = frame.convert("RGB")
        buffer = io.BytesIO()
        last.save(buffer, format="PNG")
        data = buffer.getvalue()
        if out_path is not None:
            Path(out_path).write_bytes(data)
        return data

    # -- internals ------------------------------------------------------

    def _require_started(self) -> None:
        if not self._started:
            raise RuntimeError("call start() before sending input")

    async def _send(self, *writes: bytes) -> None:
        """Write input, recorded as one event, and wait for it to be accepted."""
        self._require_started()
        self._record_input(b"".join(writes))
        for data in writes:
            self._pty.write_bytes(data)
            await asyncio.sleep(0)  # let the loop service the write/read
        timeout = self.config.default_timeout
        try:
            await asyncio.wait_for(self._pty.drain(), timeout=timeout)
        except TimeoutError:
            raise self._timeout_error(timeout, "the app to read its input") from None

    def _live_region(self, region: Region | str | None) -> Region | None:
        return _resolve_region(self.screen, region)

    def _describe(self) -> str:
        """The session's state, for error messages and failure reports."""
        code = self.exit_code
        state = "running" if code is None else f"exited with {_describe_exit(code)}"
        lines = [
            f"command: {shlex.join(self._argv)} ({state})",
            f"terminal: {self.config.cols}x{self.config.rows}, modes {sorted(self.screen.modes)}",
        ]
        if self.title:
            lines.append(f"title: {self.title}")
        lines.append(f"cast: {self._cast_path}")
        return "\n".join(lines) + f"\n--- last screen ---\n{self.screen.text}\n--- end ---"

    def _timeout_error(self, timeout: float, waiting_for: str, detail: str = "") -> TuiTimeoutError:
        return TuiTimeoutError(
            f"timed out after {timeout}s waiting for {waiting_for}.\n{detail}{self._describe()}"
        )

    def _warn_once(self, key: str, message: str) -> None:
        if key not in self._warned:
            self._warned.add(key)
            warnings.warn(message, stacklevel=4)

    def _check_mouse_enabled(self, *, hover: bool = False) -> None:
        if self._emu.is_mouse_tracking():
            if hover and not self.mode_enabled("hover"):
                self._warn_once(
                    "hover",
                    "Sending hover but the app only tracks the mouse while a button is "
                    "held (no mode 1003). A real terminal would not send this.",
                )
            return
        if self.config.strict_mouse:
            raise RuntimeError(
                "mouse input sent but the app has not enabled mouse tracking "
                "(modes 1000/1002/1003). Set TuiConfig.strict_mouse=False to warn instead."
            )
        self._warn_once(
            "mouse",
            "Sending mouse event but the app has not enabled mouse tracking. "
            "The app likely won't see this input. Wait for the app to fully start "
            '(`await tui.wait_for_mode("mouse")`).',
        )

    async def _poll_until(
        self,
        check: Callable[[], Any],
        *,
        timeout: float | None,
        description: str,
        needs_app: bool,
    ) -> Any:
        async def check_async() -> Any:
            return check()

        return await self._poll_until_async(
            check_async, timeout=timeout, description=description, needs_app=needs_app
        )

    async def _poll_until_async(
        self,
        check: Callable[[], Awaitable[Any]],
        *,
        timeout: float | None,
        description: str,
        needs_app: bool,
    ) -> Any:
        """Poll ``check`` until it returns something truthy, and return that.

        With ``needs_app``, give up as soon as the app has exited: nothing
        can change the screen any more.
        """
        timeout = timeout if timeout is not None else self.config.default_timeout
        deadline = time.monotonic() + timeout
        while True:
            exited = self.exit_code is not None
            result = await check()
            if result:
                return result
            if needs_app and exited:
                raise TuiExitedError(
                    f"the app exited while waiting for {description}.\n{self._describe()}"
                )
            if time.monotonic() >= deadline:
                raise self._timeout_error(timeout, description)
            try:
                await asyncio.wait_for(
                    self._screen_changed.wait(),
                    timeout=max(0, min(self.config.poll_interval, deadline - time.monotonic())),
                )
            except TimeoutError:
                pass


def _resolve_region(screen: Screen, region: Region | str | None) -> Region | None:
    """Re-derive a region from the current screen.

    A Region is a view of one immutable Screen, so waits must look its
    title or bounds up again on every poll. None means it isn't there.
    """
    if region is None:
        return screen.region(rows=(0, screen.rows), cols=(0, screen.cols))
    title = region if isinstance(region, str) else region.title
    if title is not None:
        try:
            return screen.region(title=title)
        except LookupError:
            return None
    assert isinstance(region, Region)
    rows = (min(region.top, screen.rows), min(region.bottom, screen.rows))
    return screen.region(rows=rows, cols=(region.left, region.right))


def _describe_exit(code: int) -> str:
    if code >= 0:
        return f"code {code}"
    try:
        return signal.Signals(-code).name
    except ValueError:
        return f"signal {-code}"
