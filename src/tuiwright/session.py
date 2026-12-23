"""Layer 5: TuiSession — the user-facing async API.

This module is the only one most users interact with. The lower layers
(_pty, _emulator, _input, screen) are accessible but considered the
internal implementation.
"""

from __future__ import annotations

import asyncio
import os
import re
import shlex
import signal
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
    MODE_MOUSE_SGR,
    MOUSE_TRACKING_MODES,
    Emulator,
)
from tuiwright._env import build_env
from tuiwright._input import (
    NO_BUTTON,
    MouseButton,
    encode_focus,
    encode_key,
    encode_key_event,
    encode_mouse,
    encode_paste,
    is_ambiguous_in_legacy,
    resolve_modifiers,
)
from tuiwright._pty import PtyTransport
from tuiwright._trace.recorder import CastRecorder
from tuiwright._trace.steps import StepLog, step
from tuiwright.locator import (
    Locator,
    by_link,
    by_style,
    by_text,
    explain_missing_region,
    explain_missing_text,
)
from tuiwright.screen import Position, Region, Screen, compile_needle, resolve_region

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
    cast_dir: Path | None = None  # Tempdir per session if None.
    strict_mouse: bool = False   # Raise instead of warning on mouse-mode mismatch.
    answer_queries: bool = True  # Reply to cursor/colour/capability queries.
    scrollback: int = 10_000  # Rows kept after they scroll off the top.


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
        self.name = ""  # Heads the report and names its files; pytest sets it.
        self._pty = PtyTransport()
        self._emu = self._new_emulator()
        self._screen_cache: tuple[Emulator, int, Screen] | None = None
        self._recorder: CastRecorder | None = None
        self._cast_path: Path | None = None
        self._started = False
        self._screen_changed = asyncio.Event()
        self._warned: set[str] = set()
        self._argv: list[str] = []
        self._log = StepLog()
        # Clipboard writes and bells before the last input: what came after is
        # what that input caused, even if it happened before the wait began.
        self._seen_clipboard_writes = 0
        self._seen_bells = 0

    # -- lifecycle -----------------------------------------------------

    async def __aenter__(self) -> TuiSession:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.stop()

    @step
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
        _check_size(self.config.cols, self.config.rows)
        self._emu = self._new_emulator()
        self._argv = shlex.split(cmd) if isinstance(cmd, str) else list(cmd)

        # Cast file: explicit > config.cast_dir > tempdir.
        if cast_path is not None:
            self._cast_path = Path(cast_path)
        else:
            base = self.config.cast_dir or Path(tempfile.gettempdir()) / "tuiwright"
            base.mkdir(parents=True, exist_ok=True)
            name = re.sub(r"[^\w.-]+", "-", self.name).strip("-")[:80] or "session"
            self._cast_path = base / f"{name}-{uuid.uuid4().hex[:8]}.cast"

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
            scrollback=self.config.scrollback,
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
    def full_text(self) -> str:
        """Everything printed so far: rows that scrolled off the top, then the screen.

        For apps that print into the normal terminal and let output scroll
        away. Holds up to ``TuiConfig.scrollback`` rows. A full-screen app
        (``alt_screen``) has no scrollback of its own.
        """
        history = ("".join(c.char for c in row).rstrip() for row in self._emu.grid.history)
        return "\n".join([*history, self.screen.text])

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
        return self._emu.title

    @property
    def clipboard(self) -> str | None:
        """Text the app last copied through the terminal (OSC 52)."""
        return self._emu.clipboard

    @property
    def bell_count(self) -> int:
        """How many times the app has rung the bell."""
        return self._emu.bell_count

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

    # -- locators ------------------------------------------------------

    def get_by_text(
        self,
        needle: str | re.Pattern[str],
        *,
        regex: bool = False,
        region: Region | str | None = None,
    ) -> Locator:
        """A locator for text within a row, on the whole screen or in a box."""
        return by_text(self, needle, regex=regex, region=region)

    def get_by_style(self, *, region: Region | str | None = None, **style: Any) -> Locator:
        """A locator for runs of text with a style, whatever they say.

        For example ``get_by_style(reverse=True)`` for the selected row, or
        ``get_by_style(fg="red", bold=True)``. ``Locator.with_style`` lists
        the names.
        """
        return by_style(self, style, region)

    def get_by_link(
        self,
        uri: str | re.Pattern[str],
        *,
        regex: bool = False,
        region: Region | str | None = None,
    ) -> Locator:
        """A locator for hyperlinks (OSC 8) by their target."""
        return by_link(self, uri, regex=regex, region=region)

    # -- input: keys / text --------------------------------------------

    @step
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

    @step
    async def key_down(self, key: str) -> None:
        """Press a key without releasing it.

        Only apps that ask for key releases (kitty keyboard protocol, event
        types) can tell; raises ``ValueError`` for others.
        """
        await self._send(encode_key_event(key, "down", kitty_flags=self._emu.kitty_flags))

    @step
    async def key_up(self, key: str) -> None:
        """Release a key pressed with ``key_down``."""
        await self._send(encode_key_event(key, "up", kitty_flags=self._emu.kitty_flags))

    @step
    async def send(self, data: bytes) -> None:
        """Write raw bytes to the app, for input nothing else covers."""
        await self._send(data)

    @step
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

    @step
    async def paste(self, text: str) -> None:
        """Paste text as one block, or type it if the app has no paste support."""
        if not self._emu.is_bracketed_paste():
            # The app didn't enable bracketed paste, so the brackets would
            # leak into the buffer. Fall back to plain type.
            await self.type(text)
            return
        await self._send(encode_paste(text))

    # -- input: mouse ---------------------------------------------------

    @step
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
        # Two writes, so apps that distinguish press from release see two events.
        await self._send(
            *(
                self._mouse(button, row, col, modifiers, pressed=pressed)
                for pressed in (True, False)
            )
        )

    @step
    async def mouse_down(
        self, row: int, col: int, *, button: str = "left", modifiers: tuple[str, ...] = ()
    ) -> None:
        """Press a mouse button and hold it."""
        self._require_started()
        self._check_mouse_enabled()
        await self._send(self._mouse(button, row, col, modifiers))

    @step
    async def mouse_up(
        self, row: int, col: int, *, button: str = "left", modifiers: tuple[str, ...] = ()
    ) -> None:
        """Release a mouse button."""
        self._require_started()
        self._check_mouse_enabled()
        await self._send(self._mouse(button, row, col, modifiers, pressed=False))

    def _mouse(
        self,
        button: str | MouseButton,
        row: int,
        col: int,
        modifiers: tuple[str, ...],
        *,
        pressed: bool = True,
        motion: bool = False,
    ) -> bytes:
        screen = self.screen
        if not (0 <= row < screen.rows and 0 <= col < screen.cols):
            raise ValueError(
                f"row {row}, column {col} is outside the screen, which has "
                f"{screen.rows} rows and {screen.cols} columns, counted from 0"
            )
        # Positions count from 0 in the API and from 1 on the wire.
        return encode_mouse(
            button=button,
            row=row + 1,
            col=col + 1,
            pressed=pressed,
            motion=motion,
            modifiers=resolve_modifiers(modifiers),
            sgr=self.mode_enabled(MODE_MOUSE_SGR),
        )

    @step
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
            check,
            timeout=timeout,
            description=f"text {needle!r} to click",
            needs_app=True,
            explain=lambda: self._explain_missing(pattern, f"text {needle!r}", region),
        )
        pos: Position = hits[nth]
        await self.click(pos.row, pos.col, button=button, modifiers=modifiers)
        return pos

    @step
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

    @step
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
        await self._send(self._mouse(button, from_row, from_col, modifiers))
        for i in range(1, steps + 1):
            r = from_row + (to_row - from_row) * i // steps
            c = from_col + (to_col - from_col) * i // steps
            await self._send(self._mouse(button, r, c, modifiers, motion=True))
        await self._send(self._mouse(button, to_row, to_col, modifiers, pressed=False))

    @step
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
        for _ in range(lines):
            await self._send(self._mouse(button, row, col, modifiers))

    @step
    async def hover(self, row: int, col: int, *, modifiers: tuple[str, ...] = ()) -> None:
        """Move the mouse to a position with no button held."""
        self._require_started()
        self._check_mouse_enabled(hover=True)
        await self._send(self._mouse(NO_BUTTON, row, col, modifiers, motion=True))

    # -- input: resize / focus -----------------------------------------

    @step
    async def resize(self, cols: int, rows: int) -> None:
        """Change the terminal size. The app gets SIGWINCH, as with a real window."""
        self._require_started()
        _check_size(cols, rows)
        self._pty.resize(cols, rows)
        self._emu.resize(cols, rows)
        if self._recorder is not None:
            self._recorder.record_resize(cols, rows)
        self.config.cols = cols
        self.config.rows = rows
        await asyncio.sleep(0)

    @step
    async def focus(self, in_: bool = True) -> None:
        """Tell the app its window gained or lost focus, if it asked to know."""
        self._require_started()
        if not self._emu.is_focus_events():
            return  # No-op if the app didn't enable focus reporting.
        await self._send(encode_focus(in_))

    @step
    async def signal(self, sig: signal.Signals | str) -> None:
        """Send the app a signal, such as ``"SIGTERM"`` or ``"SIGHUP"``.

        This is not Ctrl+C, which a raw-mode app receives as a key press:
        use ``press("ctrl+c")`` for that.
        """
        self._require_started()
        self._pty.kill(signal.Signals[sig] if isinstance(sig, str) else sig)

    # -- waits ----------------------------------------------------------

    @step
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
            check,
            timeout=timeout,
            description=f"text {needle!r}",
            needs_app=True,
            explain=lambda: self._explain_missing(pattern, f"text {needle!r}", region),
        )
        return match

    @step
    async def wait_for_output(
        self,
        needle: str | re.Pattern[str],
        *,
        timeout: float | None = None,
        regex: bool = False,
    ) -> Match[str]:
        """Wait until text has been printed, even if it has scrolled away since.

        Searches ``full_text``. Use it for apps that stream into the normal
        terminal; ``wait_for_text`` only sees the current screen.
        """
        pattern = compile_needle(needle, regex=regex)
        match: Match[str] = await self._poll_until(
            lambda: pattern.search(self.full_text),
            timeout=timeout,
            description=f"output {needle!r}",
            needs_app=True,
        )
        return match

    @step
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

        def present() -> bool:
            target = self._live_region(region)
            return target is not None and pattern.search(target.text) is not None

        await self._wait_gone(present, f"text {needle!r}", timeout=timeout)

    async def _wait_gone(
        self, present: Callable[[], bool], what: str, *, timeout: float | None
    ) -> None:
        quiet = self.config.stable_quiet_ms / 1000.0
        gone_since: float | None = None

        def check() -> bool:
            nonlocal gone_since
            exited = self.exit_code is not None
            if present():
                gone_since = None
                return False
            now = time.monotonic()
            gone_since = now if gone_since is None else gone_since
            return exited or now - gone_since >= quiet

        await self._poll_until(
            check, timeout=timeout, description=f"{what} to disappear", needs_app=True
        )

    @step
    async def wait_for_title(
        self, title: str | re.Pattern[str], *, regex: bool = False, timeout: float | None = None
    ) -> str:
        """Wait until the window title contains text, and return the title."""
        pattern = compile_needle(title, regex=regex)
        await self._poll_until(
            lambda: pattern.search(self.title),
            timeout=timeout,
            description=f"window title {title!r}",
            needs_app=True,
            explain=lambda: f"the title is {self.title!r}",
        )
        return self.title

    @step
    async def wait_for_clipboard(
        self,
        text: str | re.Pattern[str] | None = None,
        *,
        regex: bool = False,
        timeout: float | None = None,
    ) -> str:
        """Wait for the app to copy something, and return the clipboard.

        Without ``text``, any copy since the last input counts. With it, the
        clipboard has to contain the text. Only sees copies made through the
        terminal (OSC 52), not ones made with a program such as ``pbcopy``.
        """
        pattern = compile_needle(text, regex=regex) if text is not None else None

        def check() -> bool:
            if pattern is None:
                return self._emu.clipboard_writes > self._seen_clipboard_writes
            return pattern.search(self.clipboard or "") is not None

        await self._poll_until(
            check,
            timeout=timeout,
            description="a copy to the clipboard" if text is None else f"clipboard {text!r}",
            needs_app=True,
            explain=lambda: f"the clipboard is {self.clipboard!r}",
        )
        return self.clipboard or ""

    @step
    async def wait_for_bell(self, *, timeout: float | None = None) -> None:
        """Wait for the bell to ring. One since the last input counts."""
        await self._poll_until(
            lambda: self.bell_count > self._seen_bells,
            timeout=timeout,
            description="the bell",
            needs_app=True,
        )

    @step
    async def wait_for_cursor(
        self,
        *,
        row: int | None = None,
        col: int | None = None,
        hidden: bool | None = None,
        shape: str | None = None,
        timeout: float | None = None,
    ) -> None:
        """Wait until the cursor has every property given.

        ``shape`` is ``"block"``, ``"underline"`` or ``"bar"``.
        """
        given = {"row": row, "col": col, "hidden": hidden, "shape": shape}
        wanted = {name: value for name, value in given.items() if value is not None}
        if not wanted:
            raise ValueError("give at least one of row, col, hidden or shape")
        await self._poll_until(
            lambda: all(getattr(self.screen.cursor, n) == v for n, v in wanted.items()),
            timeout=timeout,
            description="cursor " + ", ".join(f"{n}={v!r}" for n, v in wanted.items()),
            needs_app=True,
            explain=lambda: f"it is {self.screen.cursor}",
        )

    @step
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

    @step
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

    @step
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

    @step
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
        self._require_started()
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
                live = resolve_region(screen, region)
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

    @step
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

    def svg(self, *, out_path: Path | str | None = None) -> str:
        """The current screen as an SVG image."""
        from tuiwright._render import screen_svg

        image = screen_svg(self.screen)
        if out_path is not None:
            Path(out_path).write_text(image, encoding="utf-8")
        return image

    def png(self, *, out_path: Path | str | None = None, scale: int = 2) -> bytes:
        """The current screen as PNG bytes, also written to ``out_path`` if given.

        Drawn with a bundled font, so the result is the same on every
        machine. ``scale`` multiplies the size of a cell (9 x 19 pixels).
        """
        from tuiwright._render import screen_png

        data = screen_png(self.screen, scale=scale)
        if out_path is not None:
            Path(out_path).write_bytes(data)
        return data

    def save_trace(self, path: Path | str, *, error: str | None = None) -> Path:
        """Write an HTML report of every step so far, with the screen after each.

        The same report as Markdown goes next to it, for reading in a terminal
        or giving to a coding agent. The pytest plugin does this for failures.
        """
        from tuiwright._trace.report import write_report

        return write_report(self, Path(path), error=error)

    # -- internals ------------------------------------------------------

    def _require_started(self) -> None:
        if not self._started:
            raise RuntimeError("the session has not been started; call start() first")

    async def _send(self, *writes: bytes) -> None:
        """Write input, recorded as one event, and wait for it to be accepted."""
        self._require_started()
        self._seen_clipboard_writes = self._emu.clipboard_writes
        self._seen_bells = self._emu.bell_count
        self._record_input(b"".join(writes))
        for data in writes:
            self._pty.write_bytes(data)
            await asyncio.sleep(0)  # let the loop service the write/read
        timeout = self.config.default_timeout
        try:
            await asyncio.wait_for(self._pty.drain(), timeout=timeout)
        except TimeoutError:
            raise self._timeout_error(timeout, "the app to read its input") from None

    async def _traced(
        self,
        name: str,
        args: list[Any],
        call: Callable[[], Awaitable[Any]],
        kwargs: dict[str, Any] | None = None,
    ) -> Any:
        return await self._log.run(name, args, kwargs or {}, call, lambda: self.screen)

    def _explain_missing(
        self, pattern: re.Pattern[str], shown: str, region: Region | str | None
    ) -> str:
        area = self._live_region(region)
        if area is None:
            return explain_missing_region(self.screen, region)
        return explain_missing_text(self.screen, area, pattern, shown)

    def _live_region(self, region: Region | str | None) -> Region | None:
        return resolve_region(self.screen, region)

    def _facts(self) -> list[str]:
        """The session's state, one fact per line."""
        code = self.exit_code
        state = "running" if code is None else f"exited with {_describe_exit(code)}"
        lines = [
            f"command: {shlex.join(self._argv)} ({state})",
            f"terminal: {self.config.cols}x{self.config.rows}, modes {sorted(self.screen.modes)}",
        ]
        if self.title:
            lines.append(f"title: {self.title}")
        lines.append(f"cast: {self._cast_path}")
        return lines

    def _describe(self) -> str:
        """The session's state, for error messages and failure reports."""
        return "\n".join(self._facts()) + f"\n--- last screen ---\n{self.screen.text}\n--- end ---"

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
        explain: Callable[[], str] = lambda: "",
    ) -> Any:
        async def check_async() -> Any:
            return check()

        return await self._poll_until_async(
            check_async,
            timeout=timeout,
            description=description,
            needs_app=needs_app,
            explain=explain,
        )

    async def _poll_until_async(
        self,
        check: Callable[[], Awaitable[Any]],
        *,
        timeout: float | None,
        description: str,
        needs_app: bool,
        explain: Callable[[], str] = lambda: "",
    ) -> Any:
        """Poll ``check`` until it returns something truthy, and return that.

        With ``needs_app``, give up as soon as the app has exited: nothing
        can change the screen any more.
        """
        self._require_started()
        timeout = timeout if timeout is not None else self.config.default_timeout
        deadline = time.monotonic() + timeout

        def hint() -> str:
            why = explain()
            return f"{why[0].upper()}{why[1:]}.\n" if why else ""

        while True:
            exited = self.exit_code is not None
            result = await check()
            if result:
                return result
            if needs_app and exited:
                raise TuiExitedError(
                    f"the app exited while waiting for {description}.\n{hint()}{self._describe()}"
                )
            if time.monotonic() >= deadline:
                raise self._timeout_error(timeout, description, hint())
            try:
                await asyncio.wait_for(
                    self._screen_changed.wait(),
                    timeout=max(0, min(self.config.poll_interval, deadline - time.monotonic())),
                )
            except TimeoutError:
                pass


def _check_size(cols: int, rows: int) -> None:
    if cols < 1 or rows < 1:
        raise ValueError(f"a terminal needs at least 1 column and 1 row, not {cols}x{rows}")


def _describe_exit(code: int) -> str:
    if code >= 0:
        return f"code {code}"
    try:
        return signal.Signals(-code).name
    except ValueError:
        return f"signal {-code}"
