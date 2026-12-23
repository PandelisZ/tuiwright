"""Layer 3: encoders that turn high-level intent into PTY bytes.

The goal is parity with what a real terminal emulator (alacritty,
ghostty, xterm in xterm-262color mode) sends when the user presses a
key, clicks the mouse, pastes, or changes focus. This is what apps
written against crossterm / termion / ncurses expect.

References:
- xterm ctlseqs: https://invisible-island.net/xterm/ctlseqs/ctlseqs.html
- vt sequences: https://vt100.net/docs/vt510-rm/chapter4.html
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntFlag
from typing import Final, Literal

ESC: Final[bytes] = b"\x1b"
CSI: Final[bytes] = b"\x1b["
SS3: Final[bytes] = b"\x1bO"


class Mod(IntFlag):
    NONE = 0
    SHIFT = 1
    ALT = 2
    CTRL = 4
    META = 8  # Super / Cmd. Mapped only when explicitly requested.


_MOD_ALIASES: Final[dict[str, Mod]] = {
    "shift": Mod.SHIFT,
    "s": Mod.SHIFT,
    "alt": Mod.ALT,
    "a": Mod.ALT,
    "opt": Mod.ALT,
    "option": Mod.ALT,
    "ctrl": Mod.CTRL,
    "control": Mod.CTRL,
    "c": Mod.CTRL,
    "cmd": Mod.META,
    "meta": Mod.META,
    "super": Mod.META,
    "win": Mod.META,
}


# Canonical names → un-modified byte sequence.
# For named keys, we apply CSI modifier params when modifiers are present.
_NAMED_KEYS: Final[dict[str, bytes]] = {
    # Whitespace / control
    "enter": b"\r",
    "return": b"\r",
    "tab": b"\t",
    "backtab": CSI + b"Z",
    "space": b" ",
    "escape": ESC,
    "esc": ESC,
    "backspace": b"\x7f",
    "delete": CSI + b"3~",
    "insert": CSI + b"2~",
    # Arrows
    "up": CSI + b"A",
    "down": CSI + b"B",
    "right": CSI + b"C",
    "left": CSI + b"D",
    # Navigation
    "home": CSI + b"H",
    "end": CSI + b"F",
    "pageup": CSI + b"5~",
    "pagedown": CSI + b"6~",
    "pgup": CSI + b"5~",
    "pgdn": CSI + b"6~",
    # Function keys (xterm/vt-style - F1-F4 use SS3, F5+ use CSI ~)
    "f1": SS3 + b"P",
    "f2": SS3 + b"Q",
    "f3": SS3 + b"R",
    "f4": SS3 + b"S",
    "f5": CSI + b"15~",
    "f6": CSI + b"17~",
    "f7": CSI + b"18~",
    "f8": CSI + b"19~",
    "f9": CSI + b"20~",
    "f10": CSI + b"21~",
    "f11": CSI + b"23~",
    "f12": CSI + b"24~",
    "f13": CSI + b"25~",
    "f14": CSI + b"26~",
    "f15": CSI + b"28~",
    "f16": CSI + b"29~",
    "f17": CSI + b"31~",
    "f18": CSI + b"32~",
    "f19": CSI + b"33~",
    "f20": CSI + b"34~",
}

# Keys whose unmodified form is a CSI sequence ending in a single final
# letter (arrows, home, end). With modifiers they take ``CSI 1 ; M X``.
_CSI_LETTER_FINALS: Final[dict[str, bytes]] = {
    "up": b"A",
    "down": b"B",
    "right": b"C",
    "left": b"D",
    "home": b"H",
    "end": b"F",
}

# Keys whose unmodified form is ``CSI N ~``. With modifiers they become
# ``CSI N ; M ~``.
_CSI_TILDE_NUMS: Final[dict[str, int]] = {
    "insert": 2,
    "delete": 3,
    "pageup": 5,
    "pgup": 5,
    "pagedown": 6,
    "pgdn": 6,
    "f5": 15,
    "f6": 17,
    "f7": 18,
    "f8": 19,
    "f9": 20,
    "f10": 21,
    "f11": 23,
    "f12": 24,
    "f13": 25,
    "f14": 26,
    "f15": 28,
    "f16": 29,
    "f17": 31,
    "f18": 32,
    "f19": 33,
    "f20": 34,
}

# F1-F4 with modifiers use ``CSI 1 ; M X`` (X is P/Q/R/S).
_CSI_F1_F4_FINALS: Final[dict[str, bytes]] = {
    "f1": b"P",
    "f2": b"Q",
    "f3": b"R",
    "f4": b"S",
}

# Spelled-out names for characters that are awkward in a ``+``-joined spec.
_CHAR_NAMES: Final[dict[str, str]] = {"plus": "+", "minus": "-"}

# Ctrl + punctuation/digits that have a C0 control code in xterm.
_CTRL_CHARS: Final[dict[str, int]] = {
    "@": 0x00, "2": 0x00,
    "[": 0x1B, "3": 0x1B,
    "\\": 0x1C, "4": 0x1C,
    "]": 0x1D, "5": 0x1D,
    "^": 0x1E, "6": 0x1E,
    "_": 0x1F, "/": 0x1F, "7": 0x1F, "-": 0x1F,
    "?": 0x7F, "8": 0x7F,
}  # fmt: skip

# Kitty keyboard protocol progressive-enhancement flags.
KITTY_DISAMBIGUATE: Final[int] = 1
KITTY_EVENT_TYPES: Final[int] = 2
KITTY_ALTERNATE_KEYS: Final[int] = 4
KITTY_ALL_KEYS: Final[int] = 8
KITTY_TEXT: Final[int] = 16

# Keys the protocol identifies by codepoint (``CSI code ; mods u``).
_KITTY_CODES: Final[dict[str, int]] = {
    "escape": 27, "esc": 27, "enter": 13, "return": 13, "tab": 9,
    "backspace": 127, "space": 32,
    **{f"f{n}": 57376 + n - 13 for n in range(13, 21)},
}  # fmt: skip

# Shifted character -> the unshifted key that produces it on a US layout.
_US_UNSHIFTED: Final[dict[str, str]] = dict(
    zip('~!@#$%^&*()_+{}|:"<>?', "`1234567890-=[]\\;',./", strict=True)
)
_US_SHIFTED: Final[dict[str, str]] = {v: k for k, v in _US_UNSHIFTED.items()}


# -----------------------------------------------------------------------
# Key parser
# -----------------------------------------------------------------------


def _parse_combo(spec: str) -> tuple[Mod, str]:
    if spec == " ":
        spec = "space"
    if spec == "+" or spec.endswith("++"):  # the plus key itself: "+", "ctrl++"
        spec = spec[:-1] + "plus"
    parts = [p.strip() for p in spec.split("+") if p.strip()]
    if not parts:
        raise ValueError(f"empty key spec: {spec!r}")
    mods = Mod.NONE
    *mod_parts, key = parts
    for mp in mod_parts:
        m = _MOD_ALIASES.get(mp.lower())
        if m is None:
            raise ValueError(f"unknown modifier {mp!r} in {spec!r}")
        mods |= m
    # Named keys are case-insensitive ("Enter" == "enter"); single chars
    # preserve case so "A" works as the shifted form of "a".
    if len(key) != 1:
        key = key.lower()
    if key == "backtab":
        return mods | Mod.SHIFT, "tab"
    return mods, _CHAR_NAMES.get(key, key)


def encode_key_event(spec: str, event: Literal["down", "up"], *, kitty_flags: int) -> bytes:
    """Only the press or only the release of a key.

    Raises if the app hasn't asked for releases: a terminal can't send one.
    """
    if not kitty_flags & KITTY_EVENT_TYPES:
        raise ValueError(
            "the app has not asked for key releases (kitty keyboard protocol, event types)"
        )
    both = encode_key(spec, kitty_flags=kitty_flags)
    press = encode_key(spec, kitty_flags=kitty_flags & ~KITTY_EVENT_TYPES)
    return press if event == "down" else both.removeprefix(press)


def encode_key(spec: str, *, kitty_flags: int = 0, app_cursor: bool = False) -> bytes:
    """Encode a single key spec like ``"ctrl+shift+f5"`` or ``"enter"``.

    ``kitty_flags`` are the kitty keyboard protocol flags the app has
    enabled (0 = legacy xterm encoding). With event reporting on, the
    result includes the key release, as a real key press would.
    ``app_cursor`` selects the DECCKM form of unmodified arrows/home/end.
    """
    mods, key = _parse_combo(spec)
    if len(key) != 1 and key not in _NAMED_KEYS:
        raise ValueError(f"unknown key name: {key!r}")
    if kitty_flags:
        return _encode_kitty(mods, key, kitty_flags, app_cursor)
    return _encode_legacy(mods, key, app_cursor)


def is_ambiguous_in_legacy(spec: str) -> bool:
    """True if legacy encoding can't tell this combo from the plainer key."""
    mods, key = _parse_combo(spec)
    if len(key) == 1:
        return Mod.CTRL in mods and (Mod.SHIFT in mods or key.isupper())
    if key in ("enter", "return"):
        return bool(mods & (Mod.SHIFT | Mod.CTRL))
    return key == "tab" and Mod.CTRL in mods


def _encode_legacy(mods: Mod, key: str, app_cursor: bool) -> bytes:
    if len(key) == 1:
        if Mod.SHIFT in mods:
            key = _US_SHIFTED.get(key, key.upper())
        prefix = ESC if Mod.ALT in mods else b""
        if Mod.META in mods:
            raise ValueError(f"terminals don't send meta/cmd with {key!r}")
        if Mod.CTRL not in mods:
            return prefix + key.encode("utf-8")
        lower = key.lower()
        if "a" <= lower <= "z":
            # Terminals collapse ctrl+shift+letter to ctrl+letter unless the
            # app opted into the kitty protocol.
            return prefix + bytes([ord(lower) - ord("a") + 1])
        if key in _CTRL_CHARS:
            return prefix + bytes([_CTRL_CHARS[key]])
        raise ValueError(f"ctrl+{key} has no legacy terminal encoding")

    base = _NAMED_KEYS[key]
    if mods == Mod.NONE:
        if app_cursor and key in _CSI_LETTER_FINALS:
            return SS3 + _CSI_LETTER_FINALS[key]
        return base

    # Apply xterm-style modifier encoding to named keys.
    param = str(_xterm_modifier_param(mods)).encode()
    if key in _CSI_LETTER_FINALS:
        return CSI + b"1;" + param + _CSI_LETTER_FINALS[key]
    if key in _CSI_TILDE_NUMS:
        return CSI + str(_CSI_TILDE_NUMS[key]).encode() + b";" + param + b"~"
    if key in _CSI_F1_F4_FINALS:
        return CSI + b"1;" + param + _CSI_F1_F4_FINALS[key]

    # enter, tab, space, escape, backspace: alt prefixes ESC, and only a few
    # ctrl/shift combinations have a form of their own.
    if key == "space" and Mod.CTRL in mods:
        base = b"\x00"
    elif key == "backspace" and Mod.CTRL in mods:
        base = b"\x08"
    elif key == "tab" and Mod.SHIFT in mods:
        base = CSI + b"Z"
    return ESC + base if Mod.ALT in mods else base


def _encode_kitty(mods: Mod, key: str, flags: int, app_cursor: bool) -> bytes:
    """Encode per https://sw.kovidgoyal.net/kitty/keyboard-protocol/."""
    all_keys = bool(flags & KITTY_ALL_KEYS)
    text = ""
    alternate = ""
    if len(key) == 1:
        unshifted = _US_UNSHIFTED.get(key, key.lower())
        if unshifted != key:
            mods |= Mod.SHIFT
        if Mod.SHIFT in mods:
            alternate = _US_SHIFTED.get(unshifted, unshifted.upper())
        if not mods & ~Mod.SHIFT:
            text = alternate or unshifted
        number, final = str(ord(unshifted)), "u"
    elif key in _KITTY_CODES:
        if key == "space" and not mods & ~Mod.SHIFT:
            text = " "
        number, final = str(_KITTY_CODES[key]), "u"
    elif key in _CSI_TILDE_NUMS:
        number, final = str(_CSI_TILDE_NUMS[key]), "~"
    elif key == "f3":  # CSI R would clash with the cursor position report
        number, final = "13", "~"
    else:
        number, final = "1", (_CSI_LETTER_FINALS | _CSI_F1_F4_FINALS)[key].decode()

    param = _xterm_modifier_param(mods)

    def sequence(event: int) -> bytes:
        if final not in "u~" and param == 1 and event == 1:
            return CSI + final.encode()
        code = number
        if alternate and flags & KITTY_ALTERNATE_KEYS:
            code += f":{ord(alternate)}"
        modifier = f"{param}:{event}" if event != 1 else str(param)
        associated = str(ord(text)) if text and flags & KITTY_TEXT and event == 1 else ""
        out = code
        if associated:
            out += f";{modifier if param != 1 else ''};{associated}"
        elif modifier != "1":
            out += f";{modifier}"
        return f"\x1b[{out}{final}".encode()

    # Unless every key is reported as an escape code, text keys and plain
    # enter/tab/backspace keep their legacy bytes.
    legacy_control = key in ("enter", "return", "tab", "backspace") and not mods
    if not all_keys and (text or legacy_control):
        press = text.encode("utf-8") if text else _NAMED_KEYS[key]
    elif not flags & (KITTY_DISAMBIGUATE | KITTY_ALL_KEYS):
        press = _encode_legacy(mods, key, app_cursor)
    else:
        press = sequence(1)
    if not flags & KITTY_EVENT_TYPES or (legacy_control and not all_keys):
        return press
    return press + sequence(3)


def _xterm_modifier_param(mods: Mod) -> int:
    bits = 0
    if Mod.SHIFT in mods:
        bits |= 1
    if Mod.ALT in mods:
        bits |= 2
    if Mod.CTRL in mods:
        bits |= 4
    if Mod.META in mods:
        bits |= 8
    return bits + 1


# -----------------------------------------------------------------------
# Mouse (SGR 1006)
# -----------------------------------------------------------------------


@dataclass(frozen=True)
class MouseButton:
    code: int


LEFT = MouseButton(0)
MIDDLE = MouseButton(1)
RIGHT = MouseButton(2)
WHEEL_UP = MouseButton(64)
WHEEL_DOWN = MouseButton(65)
WHEEL_LEFT = MouseButton(66)
WHEEL_RIGHT = MouseButton(67)
NO_BUTTON = MouseButton(3)  # motion with nothing held down (hover)

_BUTTON_ALIASES: Final[dict[str, MouseButton]] = {
    "left": LEFT,
    "middle": MIDDLE,
    "right": RIGHT,
    "wheel_up": WHEEL_UP,
    "wheelup": WHEEL_UP,
    "wheel_down": WHEEL_DOWN,
    "wheeldown": WHEEL_DOWN,
    "wheel_left": WHEEL_LEFT,
    "wheel_right": WHEEL_RIGHT,
}


def resolve_button(button: str | MouseButton) -> MouseButton:
    if isinstance(button, MouseButton):
        return button
    b = _BUTTON_ALIASES.get(button.lower())
    if b is None:
        raise ValueError(f"unknown mouse button: {button!r}")
    return b


def resolve_modifiers(names: tuple[str, ...]) -> Mod:
    mods = Mod.NONE
    for name in names:
        mod = _MOD_ALIASES.get(name.lower())
        if mod is None:
            raise ValueError(f"unknown modifier {name!r}")
        mods |= mod
    return mods


def _mouse_modifier_bits(mods: Mod) -> int:
    bits = 0
    if Mod.SHIFT in mods:
        bits |= 4
    if Mod.ALT in mods:
        bits |= 8
    if Mod.CTRL in mods:
        bits |= 16
    return bits


def encode_mouse(
    *,
    button: str | MouseButton,
    row: int,
    col: int,
    pressed: bool = True,
    modifiers: Mod | tuple[str, ...] = Mod.NONE,
    motion: bool = False,
    sgr: bool = True,
) -> bytes:
    """Encode a single mouse event.

    Rows and columns are 1-based, matching the wire format. The session
    layer accepts 0-based coordinates and adds 1 before calling here.
    ``sgr=False`` gives the original encoding, for apps that never turned
    on mode 1006: one byte per value, and releases don't say which button.
    """
    btn = resolve_button(button)
    mods = resolve_modifiers(modifiers) if isinstance(modifiers, tuple) else modifiers
    cb = btn.code | _mouse_modifier_bits(mods)
    if motion:
        cb |= 32
    if not sgr:
        if not pressed:
            cb = cb & ~0b11 | 0b11
        if max(row, col) > 223:
            raise ValueError("this app's mouse mode can't express positions beyond column 223")
        return CSI + b"M" + bytes([32 + cb, 32 + col, 32 + row])
    final = b"M" if pressed else b"m"
    return CSI + b"<" + str(cb).encode() + b";" + str(col).encode() + b";" + str(row).encode() + final


# -----------------------------------------------------------------------
# Bracketed paste
# -----------------------------------------------------------------------

PASTE_START: Final[bytes] = CSI + b"200~"
PASTE_END: Final[bytes] = CSI + b"201~"


def encode_paste(text: str) -> bytes:
    payload = text.encode("utf-8")
    if PASTE_END in payload:
        raise ValueError(
            "paste payload contains the bracketed-paste end marker; "
            "this would break out of the paste and be a security smell. "
            "Use type() to send mixed content instead."
        )
    return PASTE_START + payload + PASTE_END


# -----------------------------------------------------------------------
# Focus events
# -----------------------------------------------------------------------

FOCUS_IN: Final[bytes] = CSI + b"I"
FOCUS_OUT: Final[bytes] = CSI + b"O"


def encode_focus(in_: bool) -> bytes:
    return FOCUS_IN if in_ else FOCUS_OUT
