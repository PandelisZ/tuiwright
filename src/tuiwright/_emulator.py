"""Layer 2: terminal emulator wrapping pyte with DEC mode tracking.

Parses bytes emitted by the child process into a 2D ``Screen``, and
exposes which private DEC modes (mouse, bracketed paste, focus) the app
has enabled. The session layer uses these flags to (1) decide whether
mouse input is meaningful and (2) wrap pasted text in the right brackets.
"""

from __future__ import annotations

import base64
import binascii
import codecs
import copy
from collections import defaultdict, deque
from collections.abc import Callable, Iterable
from typing import Any, Final

import pyte
from pyte.screens import Char as PyteChar
from pyte.screens import StaticDefaultDict
from wcwidth import wcswidth, wcwidth

from tuiwright._sequences import Csi, Osc, StringSeq, Text, Tokenizer, normalize_sgr

# DEC private modes we care about. See xterm ctlseqs for the full set.
MODE_MOUSE_X10: Final[int] = 1000
MODE_MOUSE_BUTTON: Final[int] = 1002
MODE_MOUSE_ANY: Final[int] = 1003
MODE_MOUSE_SGR: Final[int] = 1006
MODE_FOCUS: Final[int] = 1004
MODE_BRACKETED_PASTE: Final[int] = 2004
MODE_ALT_SCREEN: Final[int] = 1049
MODE_APP_CURSOR: Final[int] = 1

ALT_SCREEN_MODES: Final[frozenset[int]] = frozenset({47, 1047, MODE_ALT_SCREEN})

# What we tell apps that ask (OSC 10/11): light text on a dark background.
_FOREGROUND: Final[str] = "rgb:e5e5/e5e5/e5e5"
_BACKGROUND: Final[str] = "rgb:0000/0000/0000"
_MAX_OSC_LOG: Final[int] = 1000

MOUSE_TRACKING_MODES: Final[frozenset[int]] = frozenset(
    {MODE_MOUSE_X10, MODE_MOUSE_BUTTON, MODE_MOUSE_ANY}
)


class TrackedScreen(pyte.Screen):
    """pyte.Screen that exposes the set of private DEC modes currently on.

    pyte handles a few private modes internally (origin mode, autowrap,
    etc.) but doesn't expose mouse / bracketed-paste / focus modes in a
    queryable way. We override ``set_mode`` / ``reset_mode`` to keep a
    side-table.
    """

    private_modes: set[int]

    def __init__(self, columns: int, lines: int) -> None:
        self._main: tuple[Any, Any] | None = None  # (buffer, cursor) while in alt screen
        self.bell_count = 0
        super().__init__(columns, lines)
        # Don't rely on subclass __dict__ ordering; set after super init.
        self.private_modes = set()

    def set_mode(self, *modes: int, **kwargs: Any) -> None:
        super().set_mode(*modes, **kwargs)
        if kwargs.get("private"):
            self.private_modes.update(modes)
            if ALT_SCREEN_MODES.intersection(modes):
                self._enter_alt_screen()

    def reset_mode(self, *modes: int, **kwargs: Any) -> None:
        super().reset_mode(*modes, **kwargs)
        if kwargs.get("private"):
            self.private_modes.difference_update(modes)
            if ALT_SCREEN_MODES.intersection(modes):
                self._leave_alt_screen()

    def reset(self) -> None:
        super().reset()
        self._main = None
        self.private_modes = set()

    def bell(self, *args: Any) -> None:
        self.bell_count += 1

    # -- alternate screen -----------------------------------------------

    @property
    def in_alt_screen(self) -> bool:
        return self._main is not None

    def _enter_alt_screen(self) -> None:
        if self._main is not None:
            return
        self._main = (self.buffer, copy.copy(self.cursor))
        self.buffer = defaultdict(lambda: StaticDefaultDict[int, PyteChar](self.default_char))

    def _leave_alt_screen(self) -> None:
        if self._main is None:
            return
        self.buffer, self.cursor = self._main
        self._main = None
        # The window may have shrunk meanwhile. Drop rows from the top, as
        # terminals do, so the cursor's line stays visible.
        overflow = max(0, self.cursor.y - (self.lines - 1))
        rows = {y - overflow: row for y, row in self.buffer.items() if y >= overflow}
        self.buffer.clear()
        for y, row in rows.items():
            if y < self.lines:
                for x in [x for x in row if x >= self.columns]:
                    del row[x]
                self.buffer[y] = row
        self.cursor.y -= overflow
        self.cursor.x = min(self.cursor.x, self.columns)

    # -- drawing ----------------------------------------------------------

    def draw(self, data: str) -> None:
        """Draw text, keeping joiners and variation selectors.

        pyte abandons the rest of the string at the first zero-width,
        non-combining character, so ``"\u2699\ufe0f Menu"`` lost ``Menu``.
        """
        if data.isascii():
            super().draw(data)
            return
        start = 0
        for i, ch in enumerate(data):
            if ord(ch) < 0x300 or wcwidth(ch) > 0:
                continue
            super().draw(data[start:i])
            start = i + 1
            if wcwidth(ch) == 0:
                self._attach_zero_width(ch)
        super().draw(data[start:])

    def _attach_zero_width(self, ch: str) -> None:
        x = self.cursor.x - 1
        row = self.buffer[self.cursor.y]
        if x > 0 and row[x].data == "":  # right half of a wide character
            x -= 1
        if x < 0:
            return
        was_wide = wcswidth(row[x].data) == 2
        row[x] = row[x]._replace(data=row[x].data + ch)
        # Emoji presentation (U+FE0F) widens symbols such as U+2699 to two
        # cells, in modern terminals and in the width tables TUIs lay out with.
        if ch == "\ufe0f" and not was_wide and wcswidth(row[x].data) == 2 and x + 1 < self.columns:
            row[x + 1] = row[x]._replace(data="")
            self.cursor.x = x + 2

    def scroll(self, count: int) -> None:
        """Scroll the margins' contents up (positive) or down (negative)."""
        x, y = self.cursor.x, self.cursor.y
        self.cursor.y = self.margins.top if self.margins else 0
        if count > 0:
            self.delete_lines(count)
        else:
            self.insert_lines(-count)
        self.cursor.x, self.cursor.y = x, y


class Emulator:
    """Holds the screen, feeds bytes into it, and exposes mode state.

    Resize is *active* — call ``resize`` to change the simulated
    terminal dimensions; the wrapped pyte screen and stream are reset
    consistently.

    ``on_reply`` receives the bytes a real terminal would send back when
    the app queries it (cursor position, device attributes, colours…).
    """

    def __init__(
        self, *, cols: int, rows: int, on_reply: Callable[[bytes], None] | None = None
    ) -> None:
        self._cols = cols
        self._rows = rows
        self._screen = TrackedScreen(cols, rows)
        self._stream = pyte.Stream(self._screen)
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._tokenizer = Tokenizer()
        self._on_reply = on_reply
        self._revision = 0  # bumped on every feed; used for stable-screen waits
        # The kitty protocol keeps one flag stack per screen (main, alternate).
        self._kitty: dict[bool, list[int]] = {False: [0], True: [0]}
        self._last_char = ""
        self.clipboard: str | None = None
        self.osc_log: deque[tuple[str, str]] = deque(maxlen=_MAX_OSC_LOG)

    # -- feeding --------------------------------------------------------

    def feed(self, chunk: bytes) -> None:
        if not chunk:
            return
        for token in self._tokenizer.feed(self._decoder.decode(chunk)):
            if isinstance(token, Text):
                self._stream.feed(token.data)
                self._last_char = "" if token.data[0] == "\x1b" else token.data[-1]
            elif isinstance(token, Csi):
                self._csi(token)
            elif isinstance(token, Osc):
                self._osc(token)
            elif isinstance(token, StringSeq):
                self._string(token)
        self._revision += 1

    def _reply(self, text: str) -> None:
        if self._on_reply is not None:
            self._on_reply(text.encode())

    def _csi(self, seq: Csi) -> None:
        args = seq.ints()
        first = args[0] if args else 0
        key = seq.prefix + seq.inter + seq.final
        screen = self._screen
        if key == "m":
            screen.select_graphic_rendition(*normalize_sgr(seq.params))
        elif key in ("?h", "?l"):
            (screen.set_mode if seq.final == "h" else screen.reset_mode)(*args, private=True)
        elif key == "S":
            screen.scroll(first or 1)
        elif key == "T" and len(args) <= 1:
            screen.scroll(-(first or 1))
        elif key == "b":
            if self._last_char and self._last_char.isprintable():
                screen.draw(self._last_char * (first or 1))
        elif key == "s" and not args:
            screen.save_cursor()
        elif key == "u":
            screen.restore_cursor()
        elif key in (">u", "<u", "=u"):
            self._kitty_flags(seq.prefix, args)
        elif key in ("n", "?n", "c", ">c", ">q", "?u", "?$p", "$p", "t"):
            self._query(key, args)
        elif not seq.inter and seq.prefix in ("", "?") and (not seq.prefix or seq.final in "JK"):
            try:
                self._stream.feed(f"\x1b[{seq.params}{seq.final}")
            except TypeError:
                pass  # Wrong parameter count. Terminals ignore these; pyte raises.

    def _query(self, key: str, args: list[int]) -> None:
        first = args[0] if args else 0
        if key in ("n", "?n"):
            mark = key[:-1]
            if first == 5:
                self._reply("\x1b[0n")
            elif first == 6:
                row = self._screen.cursor.y + 1
                col = min(self._screen.cursor.x + 1, self._cols)
                self._reply(f"\x1b[{mark}{row};{col}R")
        elif key == "c" and first == 0:
            self._reply("\x1b[?62;22c")
        elif key == ">c" and first == 0:
            self._reply("\x1b[>0;0;0c")
        elif key == ">q":
            self._reply("\x1bP>|tuiwright\x1b\\")
        elif key == "?u":
            self._reply(f"\x1b[?{self.kitty_flags}u")
        elif key == "?$p":
            state = 1 if first in self._screen.private_modes else 2
            self._reply(f"\x1b[?{first};{state}$y")
        elif key == "$p":
            self._reply(f"\x1b[{first};0$y")
        elif key == "t" and first == 18:
            self._reply(f"\x1b[8;{self._rows};{self._cols}t")

    def _kitty_flags(self, prefix: str, args: list[int]) -> None:
        stack = self._kitty[self._screen.in_alt_screen]
        value = args[0] if args else 0
        if prefix == ">":
            stack.append(value)
        elif prefix == "<":
            del stack[max(1, len(stack) - (value or 1)) :]
        else:
            how = args[1] if len(args) > 1 else 1
            current = stack[-1]
            stack[-1] = {2: current | value, 3: current & ~value}.get(how, value)

    def _osc(self, seq: Osc) -> None:
        self.osc_log.append((seq.code, seq.payload))
        if seq.code in ("0", "2"):
            self._screen.set_title(seq.payload)
        elif seq.code in ("10", "11") and seq.payload == "?":
            colour = _FOREGROUND if seq.code == "10" else _BACKGROUND
            self._reply(f"\x1b]{seq.code};{colour}\x1b\\")
        elif seq.code == "52":
            data = seq.payload.partition(";")[2]
            if data != "?":
                try:
                    self.clipboard = base64.b64decode(data, validate=True).decode(
                        "utf-8", "replace"
                    )
                except binascii.Error:
                    pass

    def _string(self, seq: StringSeq) -> None:
        if seq.kind != "P":
            return
        if seq.payload.startswith("+q"):  # XTGETTCAP: we advertise nothing
            self._reply("\x1bP0+r\x1b\\")
        elif seq.payload.startswith("$q"):  # DECRQSS: likewise
            self._reply("\x1bP0$r\x1b\\")

    # -- query ----------------------------------------------------------

    @property
    def screen(self) -> TrackedScreen:
        return self._screen

    @property
    def cols(self) -> int:
        return self._cols

    @property
    def rows(self) -> int:
        return self._rows

    @property
    def revision(self) -> int:
        return self._revision

    @property
    def private_modes(self) -> frozenset[int]:
        return frozenset(self._screen.private_modes)

    def is_mouse_tracking(self) -> bool:
        return bool(self._screen.private_modes & MOUSE_TRACKING_MODES)

    def is_bracketed_paste(self) -> bool:
        return MODE_BRACKETED_PASTE in self._screen.private_modes

    def is_focus_events(self) -> bool:
        return MODE_FOCUS in self._screen.private_modes

    @property
    def app_cursor_keys(self) -> bool:
        return MODE_APP_CURSOR in self._screen.private_modes

    @property
    def kitty_flags(self) -> int:
        """Active kitty keyboard protocol flags; 0 means legacy encoding."""
        return self._kitty[self._screen.in_alt_screen][-1]

    # -- mutation -------------------------------------------------------

    def resize(self, cols: int, rows: int) -> None:
        self._cols = cols
        self._rows = rows
        self._screen.resize(rows, cols)
        self._revision += 1

    # -- cell access ---------------------------------------------------

    def cells(self) -> list[list[PyteChar]]:
        """Materialise the full grid as a 2D list, including empty cells."""
        buf = self._screen.buffer
        default = self._screen.default_char
        out: list[list[PyteChar]] = []
        for y in range(self._rows):
            row_buf: Any = buf.get(y, {})
            out.append([row_buf.get(x, default) for x in range(self._cols)])
        return out

    def cell_rows_text(self) -> Iterable[str]:
        """Yield each row as a string, padded to the column count."""
        buf = self._screen.buffer
        default_char = self._screen.default_char.data
        for y in range(self._rows):
            row_buf: Any = buf.get(y, {})
            chars: list[str] = []
            for x in range(self._cols):
                ch = row_buf.get(x)
                chars.append(ch.data if ch is not None else default_char)
            yield "".join(chars).rstrip()
