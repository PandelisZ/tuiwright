"""Box-drawing and block characters as shapes.

Fonts only join these up when the line height suits them, so screenshots
draw them from geometry instead, for SVG and PNG alike.
"""

from __future__ import annotations

import unicodedata
from functools import lru_cache
from typing import Final, NamedTuple


class Rect(NamedTuple):
    x0: float
    y0: float
    x1: float
    y1: float
    alpha: float = 1.0


class Arc(NamedTuple):
    """A rounded corner joining the middles of two edges, such as ``right, down``."""

    dx: int  # -1 towards the left edge, 1 towards the right
    dy: int  # -1 towards the top edge, 1 towards the bottom
    width: float


Shape = Rect | Arc

_LIGHT: Final = 1
_HEAVY: Final = 2
_DOUBLE: Final = 3
_SIDES: Final = {
    "UP": ("up",), "DOWN": ("down",), "LEFT": ("left",), "RIGHT": ("right",),
    "VERTICAL": ("up", "down"), "HORIZONTAL": ("left", "right"),
}  # fmt: skip
_WEIGHTS: Final = {"LIGHT": _LIGHT, "HEAVY": _HEAVY, "SINGLE": _LIGHT, "DOUBLE": _DOUBLE}
_ARCS: Final = {"╭": (1, 1), "╮": (-1, 1), "╰": (1, -1), "╯": (-1, -1)}
# Quarters of the cell, clockwise from the top left, for U+2596 to U+259F.
_QUADRANTS: Final = ("3", "2", "0", "023", "02", "013", "012", "1", "13", "123")


@lru_cache(maxsize=512)
def shapes(char: str, width: float, height: float) -> tuple[Shape, ...] | None:
    """What to draw for a character in a cell, or None if the font should."""
    if len(char) != 1 or not "\u2500" <= char <= "\u259f":
        return None
    if char >= "\u2580":
        return _block(ord(char), width, height)
    if char in _ARCS:
        return (Arc(*_ARCS[char], max(1.0, round(width / 9))),)
    arms = _arms(unicodedata.name(char))
    return None if arms is None else _lines(arms, width, height)


def _arms(name: str) -> dict[str, int] | None:
    """Line weights per side, read from the character's Unicode name.

    ``BOX DRAWINGS DOWN LIGHT AND RIGHT HEAVY`` gives down 1, right 2. Dashed
    lines come out solid. Diagonals are left to the font.
    """
    if "DIAGONAL" in name:
        return None
    arms: dict[str, int] = {}
    weight = 0
    for part in name.removeprefix("BOX DRAWINGS ").split(" AND "):
        words = part.split()
        weight = next((_WEIGHTS[w] for w in words if w in _WEIGHTS), weight)
        # "VERTICAL AND RIGHT HEAVY": the weight comes later, and covers both.
        later = next((_WEIGHTS[w] for w in name.split() if w in _WEIGHTS), _LIGHT)
        for word in words:
            for side in _SIDES.get(word, ()):
                arms[side] = weight or later
    return arms


def _lines(arms: dict[str, int], width: float, height: float) -> tuple[Shape, ...]:
    thin = max(1.0, round(width / 9))
    middle_x, middle_y = round((width - thin) / 2), round((height - thin) / 2)
    # Offsets of the strokes a line is made of, and their thickness.
    strokes = {
        _LIGHT: ((0.0, thin),),
        _HEAVY: ((-thin, 3 * thin),),
        _DOUBLE: ((-thin, thin), (thin, thin)),
    }
    reach = {side: max(o + t for o, t in strokes[w]) for side, w in arms.items()}
    across_x = max([thin, *(reach[s] for s in ("up", "down") if s in arms)])
    across_y = max([thin, *(reach[s] for s in ("left", "right") if s in arms)])
    out: list[Shape] = []
    for side, weight in arms.items():
        for offset, thickness in strokes[weight]:
            if side in ("up", "down"):
                x = middle_x + offset
                near = middle_y + thin - across_y
                y0, y1 = (0, middle_y + across_y) if side == "up" else (near, height)
                out.append(Rect(x, y0, x + thickness, y1))
            else:
                y = middle_y + offset
                near = middle_x + thin - across_x
                x0, x1 = (0, middle_x + across_x) if side == "left" else (near, width)
                out.append(Rect(x0, y, x1, y + thickness))
    return tuple(out)


def _block(code: int, w: float, h: float) -> tuple[Shape, ...]:
    if code == 0x2580:
        return (Rect(0, 0, w, h / 2),)
    if code <= 0x2588:  # lower one eighth to full
        return (Rect(0, h - h * (code - 0x2580) / 8, w, h),)
    if code <= 0x258F:  # left seven eighths down to one eighth
        return (Rect(0, 0, w * (0x2590 - code) / 8, h),)
    if code == 0x2590:
        return (Rect(w / 2, 0, w, h),)
    if code <= 0x2593:  # shades
        return (Rect(0, 0, w, h, (code - 0x2590) / 4),)
    if code == 0x2594:
        return (Rect(0, 0, w, h / 8),)
    if code == 0x2595:
        return (Rect(w * 7 / 8, 0, w, h),)
    quarters = {
        "0": Rect(0, 0, w / 2, h / 2),
        "1": Rect(w / 2, 0, w, h / 2),
        "2": Rect(w / 2, h / 2, w, h),
        "3": Rect(0, h / 2, w / 2, h),
    }
    return tuple(quarters[q] for q in _QUADRANTS[code - 0x2596])
