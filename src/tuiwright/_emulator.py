"""Layer 2: the terminal emulator.

Interprets what the app prints: escape sequences move the cursor, set colours
and switch modes on a ``Grid``. It also tracks the modes the session needs to
know about (mouse, bracketed paste, focus, keyboard protocol), answers the
queries a real terminal would, and keeps what the app sends outside the grid
(title, clipboard, bells).
"""

from __future__ import annotations

import base64
import binascii
import codecs
from collections import deque
from collections.abc import Callable
from dataclasses import replace
from typing import Final

from tuiwright._grid import BLANK, Grid
from tuiwright._sequences import Control, Csi, Esc, Osc, StringSeq, Text, Token, Tokenizer
from tuiwright.screen import ANSI_COLORS, DEFAULT_COLOR, Cell, Color, Cursor

# DEC private modes we care about. See xterm ctlseqs for the full set.
MODE_APP_CURSOR: Final[int] = 1
MODE_ORIGIN: Final[int] = 6
MODE_AUTOWRAP: Final[int] = 7
MODE_CURSOR_VISIBLE: Final[int] = 25
MODE_MOUSE_X10: Final[int] = 1000
MODE_MOUSE_BUTTON: Final[int] = 1002
MODE_MOUSE_ANY: Final[int] = 1003
MODE_FOCUS: Final[int] = 1004
MODE_MOUSE_SGR: Final[int] = 1006
MODE_SAVE_CURSOR: Final[int] = 1048
MODE_ALT_SCREEN: Final[int] = 1049
MODE_BRACKETED_PASTE: Final[int] = 2004

ALT_SCREEN_MODES: Final[frozenset[int]] = frozenset({47, 1047, MODE_ALT_SCREEN})
MOUSE_TRACKING_MODES: Final[frozenset[int]] = frozenset(
    {MODE_MOUSE_X10, MODE_MOUSE_BUTTON, MODE_MOUSE_ANY}
)

# What we tell apps that ask (OSC 10/11/12): light text on a dark background.
_DYNAMIC_COLORS: Final[dict[str, str]] = {"10": "e5e5e5", "11": "000000", "12": "e5e5e5"}
_MAX_OSC_LOG: Final[int] = 1000

_UNDERLINES: Final[tuple[str, ...]] = ("none", "single", "double", "curly", "dotted", "dashed")
_CURSOR_SHAPES: Final[tuple[str, ...]] = ("block", "underline", "bar")

# SGR codes that set or clear plain attributes.
_ATTRIBUTES: Final[dict[int, dict[str, object]]] = {
    1: {"bold": True}, 2: {"dim": True}, 3: {"italic": True}, 5: {"blink": True},
    6: {"blink": True}, 7: {"reverse": True}, 8: {"hidden": True}, 9: {"strike": True},
    21: {"underline_style": "double"}, 22: {"bold": False, "dim": False}, 23: {"italic": False},
    24: {"underline_style": "none"}, 25: {"blink": False}, 27: {"reverse": False},
    28: {"hidden": False}, 29: {"strike": False}, 39: {"fg": DEFAULT_COLOR},
    49: {"bg": DEFAULT_COLOR}, 59: {"underline_color": DEFAULT_COLOR},
}  # fmt: skip


class Emulator:
    """A terminal without a window: feed it bytes, read the grid and modes.

    ``on_reply`` receives the bytes a real terminal would send back when
    the app queries it (cursor position, device attributes, colours…).
    """

    def __init__(
        self,
        *,
        cols: int,
        rows: int,
        on_reply: Callable[[bytes], None] | None = None,
        scrollback: int = 10_000,
    ) -> None:
        self.grid = Grid(cols, rows, scrollback)
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._tokenizer = Tokenizer()
        self._on_reply = on_reply
        self.revision = 0  # bumped by every change; tells callers when to look again
        self.clipboard: str | None = None
        self.clipboard_writes = 0
        self.bell_count = 0
        self.osc_log: deque[tuple[str, str]] = deque(maxlen=_MAX_OSC_LOG)
        self._reset_state()

    def _reset_state(self) -> None:
        self.title = ""
        self._titles: list[str] = []
        self._modes: set[int] = set()
        self._cursor_hidden = False
        self._cursor_shape = _CURSOR_SHAPES[0]
        # The kitty protocol keeps one flag stack per screen (main, alternate).
        self._kitty: dict[bool, list[int]] = {False: [0], True: [0]}
        self._colors: dict[str, str] = {}  # what the app set with OSC 4/10/11/12
        self._last_char = ""

    # -- state -----------------------------------------------------------

    @property
    def cols(self) -> int:
        return self.grid.cols

    @property
    def rows(self) -> int:
        return self.grid.rows

    def cells(self) -> tuple[tuple[Cell, ...], ...]:
        return tuple(line.freeze() for line in self.grid.lines)

    @property
    def cursor(self) -> Cursor:
        return Cursor(self.grid.y, self.grid.x, self._cursor_hidden, self._cursor_shape)

    @property
    def private_modes(self) -> frozenset[int]:
        return frozenset(self._modes)

    def is_mouse_tracking(self) -> bool:
        return bool(self._modes & MOUSE_TRACKING_MODES)

    def is_bracketed_paste(self) -> bool:
        return MODE_BRACKETED_PASTE in self._modes

    def is_focus_events(self) -> bool:
        return MODE_FOCUS in self._modes

    @property
    def app_cursor_keys(self) -> bool:
        return MODE_APP_CURSOR in self._modes

    @property
    def kitty_flags(self) -> int:
        """Active kitty keyboard protocol flags; 0 means legacy encoding."""
        return self._kitty[self.grid.in_alt_screen][-1]

    # -- input -------------------------------------------------------------

    def resize(self, cols: int, rows: int) -> None:
        self.grid.resize(cols, rows)
        self.revision += 1

    def feed(self, chunk: bytes) -> None:
        if not chunk:
            return
        for token in self._tokenizer.feed(self._decoder.decode(chunk)):
            self._handle(token)
        self.revision += 1

    def _handle(self, token: Token) -> None:
        if isinstance(token, Text):
            self.grid.draw(token.data)
            self._last_char = token.data[-1]
        elif isinstance(token, Control):
            self._control(token.char)
        elif isinstance(token, Csi):
            self._csi(token)
        elif isinstance(token, Esc):
            self._escape(token.data)
        elif isinstance(token, Osc):
            self._osc(token)
        else:
            self._string(token)

    def _reply(self, text: str) -> None:
        if self._on_reply is not None:
            self._on_reply(text.encode())

    def _control(self, char: str) -> None:
        grid = self.grid
        if char == "\r":
            grid.move_to_column(0)
        elif char in "\n\v\f":
            grid.index()
            if grid.newline_mode:
                grid.move_to_column(0)
        elif char == "\b":
            grid.move_to_column(grid.x - 1)
        elif char == "\t":
            grid.tab()
        elif char == "\a":
            self.bell_count += 1
        elif char in "\x0e\x0f":
            grid.shifted = char == "\x0e"

    def _escape(self, data: str) -> None:
        grid = self.grid
        if data == "7":
            grid.save_cursor()
        elif data == "8":
            grid.restore_cursor()
        elif data == "D":
            grid.index()
        elif data == "E":
            grid.index()
            grid.move_to_column(0)
        elif data == "M":
            grid.reverse_index()
        elif data == "H":
            grid.tabs.add(grid.x)
        elif data == "c":
            grid.reset()
            self._reset_state()
        elif data == "#8":
            grid.fill("E")
        elif data[0] in "()" and len(data) == 2:
            grid.drawing[data[0] == ")"] = data[1] == "0"

    # -- CSI -----------------------------------------------------------------

    def _csi(self, seq: Csi) -> None:
        args = seq.ints()
        first = args[0] if args else 0
        key = seq.prefix + seq.inter + seq.final
        grid = self.grid
        count = first or 1
        if key == "m":
            grid.pen = _apply_sgr(grid.pen, seq.params)
        elif key in ("H", "f"):
            grid.move_to(count - 1, ((args[1] if len(args) > 1 else 0) or 1) - 1)
        elif key in ("A", "k"):
            grid.move_vertically(-count)
        elif key in ("B", "e"):
            grid.move_vertically(count)
        elif key in ("C", "a"):
            grid.move_to_column(grid.x + count)
        elif key in ("D", "j"):
            grid.move_to_column(grid.x - count)
        elif key in ("E", "F"):
            grid.move_vertically(count if key == "E" else -count)
            grid.move_to_column(0)
        elif key in ("G", "`"):
            grid.move_to_column(count - 1)
        elif key == "d":
            grid.move_to(count - 1, grid.x)
        elif key in ("J", "?J"):
            grid.erase_display(first)
        elif key in ("K", "?K"):
            grid.erase_line(first)
        elif key == "X":
            grid.erase_chars(count)
        elif key == "@":
            grid.insert_chars(count)
        elif key == "P":
            grid.delete_chars(count)
        elif key == "L":
            grid.insert_lines(count)
        elif key == "M":
            grid.delete_lines(count)
        elif key == "S":
            grid.scroll_up(count)
        elif key == "T" and len(args) <= 1:
            grid.scroll_down(count)
        elif key == "I":
            grid.tab(count)
        elif key == "Z":
            grid.back_tab(count)
        elif key == "g":
            if first == 0:
                grid.tabs.discard(grid.x)
            elif first == 3:
                grid.tabs.clear()
        elif key == "r":
            grid.set_margins(count - 1, ((args[1] if len(args) > 1 else 0) or grid.rows) - 1)
        elif key == "b":
            grid.draw(self._last_char * min(count, grid.cols * grid.rows))
        elif key == "s" and not args:
            grid.save_cursor()
        elif key == "u":
            grid.restore_cursor()
        elif key in ("h", "l"):
            self._ansi_modes(args, seq.final == "h")
        elif key in ("?h", "?l"):
            for mode in args:
                self._private_mode(mode, seq.final == "h")
        elif key == "!p":
            self._soft_reset()
        elif key == " q":
            self._cursor_shape = _CURSOR_SHAPES[min(max(first - 1, 0) // 2, 2)]
        elif key in (">u", "<u", "=u"):
            self._kitty_flags(seq.prefix, args)
        elif key == "t" and first in (22, 23):
            self._title_stack(push=first == 22)
        else:
            self._query(key, args)

    def _ansi_modes(self, modes: list[int], on: bool) -> None:
        if 4 in modes:
            self.grid.insert = on
        if 20 in modes:
            self.grid.newline_mode = on

    def _private_mode(self, mode: int, on: bool) -> None:
        grid = self.grid
        (self._modes.add if on else self._modes.discard)(mode)
        if mode == MODE_CURSOR_VISIBLE:
            self._cursor_hidden = not on
        elif mode == MODE_AUTOWRAP:
            grid.autowrap = on
        elif mode == MODE_ORIGIN:
            grid.origin = on
            grid.move_to(0, 0)
        elif mode == MODE_SAVE_CURSOR:
            (grid.save_cursor if on else grid.restore_cursor)()
        elif mode in ALT_SCREEN_MODES:
            if on:
                if grid.in_alt_screen:
                    return
                if mode == MODE_ALT_SCREEN:
                    grid.save_cursor()
                grid.enter_alt_screen()
            else:
                grid.leave_alt_screen()
                if mode == MODE_ALT_SCREEN:
                    grid.restore_cursor()

    def _soft_reset(self) -> None:
        grid = self.grid
        grid.pen = BLANK
        grid.insert = grid.origin = grid.shifted = False
        grid.autowrap = True
        grid.drawing = [False, False]
        grid.top, grid.bottom = 0, grid.rows - 1
        self._cursor_hidden = False
        self._modes.discard(MODE_APP_CURSOR)

    def _title_stack(self, *, push: bool) -> None:
        if push:
            self._titles.append(self.title)
        elif self._titles:
            self.title = self._titles.pop()

    def _query(self, key: str, args: list[int]) -> None:
        first = args[0] if args else 0
        if key in ("n", "?n"):
            mark = key[:-1]
            if first == 5:
                self._reply("\x1b[0n")
            elif first == 6:
                row = self.grid.y + 1 - (self.grid.top if self.grid.origin else 0)
                col = self.grid.x + 1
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
            state = 1 if first in self._modes else 2
            self._reply(f"\x1b[?{first};{state}$y")
        elif key == "$p":
            self._reply(f"\x1b[{first};0$y")
        elif key == "t" and first == 18:
            self._reply(f"\x1b[8;{self.rows};{self.cols}t")

    def _kitty_flags(self, prefix: str, args: list[int]) -> None:
        stack = self._kitty[self.grid.in_alt_screen]
        value = args[0] if args else 0
        if prefix == ">":
            stack.append(value)
        elif prefix == "<":
            del stack[max(1, len(stack) - (value or 1)) :]
        else:
            how = args[1] if len(args) > 1 else 1
            current = stack[-1]
            stack[-1] = {2: current | value, 3: current & ~value}.get(how, value)

    # -- strings ---------------------------------------------------------------

    def _osc(self, seq: Osc) -> None:
        self.osc_log.append((seq.code, seq.payload))
        if seq.code in ("0", "2"):
            self.title = seq.payload
        elif seq.code == "8":
            uri = seq.payload.partition(";")[2]
            self.grid.pen = replace(self.grid.pen, link=uri)
        elif seq.code in _DYNAMIC_COLORS:
            # One sequence can address several: each value moves on to the next code.
            for code, value in enumerate(seq.payload.split(";"), start=int(seq.code)):
                self._color(str(code), str(code), value, seq.terminator)
        elif seq.code == "4":
            parts = seq.payload.split(";")
            for index, value in zip(parts[::2], parts[1::2], strict=False):
                if index.isdigit() and int(index) < 256:
                    self._color(f"4;{index}", index, value, seq.terminator)
        elif seq.code in ("104", "110", "111", "112"):
            self._reset_colors(seq)
        elif seq.code == "52":
            self._copy(seq.payload.partition(";")[2])

    def _color(self, name: str, key: str, value: str, terminator: str) -> None:
        """Set a terminal colour, or report it if ``value`` is ``?``."""
        if value != "?":
            self._colors[name] = value
            return
        if name in self._colors:
            spec = self._colors[name]
        else:
            rgb = _DYNAMIC_COLORS.get(name) or Color.from_index(int(key)).hex()
            spec = "rgb:" + "/".join(rgb[i : i + 2] * 2 for i in (0, 2, 4))
        self._reply(f"\x1b]{name};{spec}{terminator}")

    def _reset_colors(self, seq: Osc) -> None:
        if seq.code != "104":
            self._colors.pop(seq.code[1:], None)
            return
        chosen = [f"4;{index}" for index in seq.payload.split(";") if index]
        for name in chosen or [n for n in self._colors if n.startswith("4;")]:
            self._colors.pop(name, None)

    def _copy(self, data: str) -> None:
        if data == "?":
            return
        try:
            self.clipboard = base64.b64decode(data, validate=True).decode("utf-8", "replace")
        except binascii.Error:
            return
        self.clipboard_writes += 1

    def _string(self, seq: StringSeq) -> None:
        if seq.kind != "P":
            return
        if seq.payload.startswith("+q"):  # XTGETTCAP: we advertise nothing
            self._reply("\x1bP0+r\x1b\\")
        elif seq.payload.startswith("$q"):  # DECRQSS: likewise
            self._reply("\x1bP0$r\x1b\\")


# -- SGR -----------------------------------------------------------------------


def _apply_sgr(pen: Cell, params: str) -> Cell:
    """The pen after ``CSI params m``.

    Colours come as ``38;5;n``, ``38;2;r;g;b`` or, with colons,
    ``38:2::r:g:b``. Resetting leaves a hyperlink open: only OSC 8 ends it.
    """
    changes: dict[str, object] = {}
    groups = params.split(";")
    i = 0
    while i < len(groups):
        head, *subs = groups[i].split(":")
        code = int(head or 0)
        i += 1
        if code in (38, 48, 58):
            if not subs:
                size = {"5": 2, "2": 4}.get(groups[i], 1) if i < len(groups) else 0
                subs = groups[i : i + size]
                i += size
            color = _extended_color(subs)
            if color is not None:
                changes[{38: "fg", 48: "bg", 58: "underline_color"}[code]] = color
        elif code == 4:
            style = int(subs[0] or 0) if subs else 1
            changes["underline_style"] = _UNDERLINES[style] if style < len(_UNDERLINES) else "single"
        elif code == 0:
            pen, changes = (replace(BLANK, link=pen.link) if pen.link else BLANK), {}
        elif code in _ATTRIBUTES:
            changes.update(_ATTRIBUTES[code])
        elif 30 <= code <= 37 or 90 <= code <= 97:
            changes["fg"] = ANSI_COLORS[code - 30 if code < 90 else code - 82]
        elif 40 <= code <= 47 or 100 <= code <= 107:
            changes["bg"] = ANSI_COLORS[code - 40 if code < 100 else code - 92]
    return replace(pen, **changes) if changes else pen  # type: ignore[arg-type]


def _extended_color(parts: list[str]) -> Color | None:
    values = [int(p) if p.isdigit() else 0 for p in parts]
    if len(values) >= 2 and values[0] == 5 and values[1] < 256:
        return Color.from_index(values[1])
    if len(values) >= 4 and values[0] == 2:
        # The colon form has a colour space before the channels: 2:<space>:r:g:b
        red, green, blue = values[2:5] if len(values) >= 5 else values[1:4]
        if max(red, green, blue) < 256:
            return Color(name="", rgb=f"{red:02x}{green:02x}{blue:02x}")
    return None
