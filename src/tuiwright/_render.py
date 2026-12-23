"""Draws a ``Screen`` as SVG or PNG."""

from __future__ import annotations

import io
import re
import unicodedata
from functools import lru_cache
from html import escape
from itertools import groupby
from pathlib import Path
from typing import TYPE_CHECKING, Final

from wcwidth import wcswidth

from tuiwright._glyphs import Arc, Rect, shapes
from tuiwright.screen import Cell, Color, Screen

if TYPE_CHECKING:
    from PIL import Image, ImageDraw, ImageFont

CELL_WIDTH: Final = 9
CELL_HEIGHT: Final = 20
_FONT_SIZE: Final = 15  # JetBrains Mono is 0.6 em wide
_BASELINE: Final = 15

FOREGROUND: Final = "dfe5e7"
BACKGROUND: Final = "12171a"
_THEME: Final = {
    "black": "000000", "red": "e5484d", "green": "46a758", "yellow": "e2b203",
    "blue": "4a8df6", "magenta": "c45fce", "cyan": "22a6b8", "white": "d4d4d8",
    "brightblack": "71717a", "brightred": "ff7b80", "brightgreen": "6fd08c",
    "brightyellow": "ffd84d", "brightblue": "82b1ff", "brightmagenta": "e08ce8",
    "brightcyan": "5fd4e3", "brightwhite": "ffffff",
}  # fmt: skip
_SVG_FONTS: Final = "'JetBrains Mono',ui-monospace,Menlo,Consolas,'DejaVu Sans Mono',monospace"


def _hex(color: Color, default: str) -> str:
    return color.rgb or _THEME.get(color.name, default)


def _mix(a: str, b: str, share: float) -> str:
    """``a`` with ``share`` of ``b`` mixed in."""
    pairs = ((int(a[i : i + 2], 16), int(b[i : i + 2], 16)) for i in (0, 2, 4))
    return "".join(f"{round(x + (y - x) * share):02x}" for x, y in pairs)


def cell_colors(cell: Cell) -> tuple[str, str]:
    """Foreground and background as they appear, after reverse, dim and hidden."""
    fg, bg = _hex(cell.fg, FOREGROUND), _hex(cell.bg, BACKGROUND)
    if cell.reverse:
        fg, bg = bg, fg
    if cell.dim:
        fg = _mix(fg, bg, 0.45)
    return (bg if cell.hidden else fg), bg


# -- SVG -------------------------------------------------------------------------


def screen_svg(screen: Screen, *, label: str | None = None) -> str:
    """An SVG of the screen, readable by screen readers as its text."""
    w, h = screen.cols * CELL_WIDTH, screen.rows * CELL_HEIGHT
    spoken = " ".join(re.sub(r"[\u2500-\u259f]+", " ", screen.text).split()) or "empty"
    text = escape(f"{label}. {spoken}" if label else spoken)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" '
        f'role="img" aria-label="{text}" xml:space="preserve" font-family="{_SVG_FONTS}" font-size="{_FONT_SIZE}">'
        f'<rect width="{w}" height="{h}" fill="#{BACKGROUND}"/>{svg_cells(screen)}</svg>'
    )


def svg_cells(screen: Screen) -> str:
    return "".join(svg_row(row, r * CELL_HEIGHT) for r, row in enumerate(screen.cells)) + (
        svg_cursor(screen)
    )


def svg_cursor(screen: Screen) -> str:
    if screen.cursor.hidden:
        return ""
    return _svg_rect(_cursor(screen, CELL_WIDTH, CELL_HEIGHT), FOREGROUND, 0.5)


def svg_row(row: tuple[Cell, ...], y: int = 0) -> str:
    out = []
    c = 0
    for bg, group in groupby(row, key=lambda cell: cell_colors(cell)[1]):
        n = len(list(group))
        if bg != BACKGROUND:
            x = c * CELL_WIDTH
            out.append(_svg_rect(Rect(x, y, x + n * CELL_WIDTH, y + CELL_HEIGHT), bg))
        c += n
    c = 0
    while c < len(row):
        cell = row[c]
        drawn = shapes(cell.char, CELL_WIDTH, CELL_HEIGHT)
        if drawn is not None:
            fg = cell_colors(cell)[0]
            for shape in drawn:
                out.append(_svg_shape(shape, c * CELL_WIDTH, y, fg))
            c += 1
            continue
        # Runs of ASCII in one style share an element; anything else gets its
        # own, placed on its cell whatever width the reader's font gives it.
        end = c + 1
        while end < len(row) and _same_run(cell, row[end]):
            end += 1
        text = "".join(x.char for x in row[c:end])
        if text.strip():
            lead = len(text) - len(text.lstrip())
            body = text.strip()
            x = (c + lead) * CELL_WIDTH
            fit = f' textLength="{len(body) * CELL_WIDTH}"' if len(body) > 1 and body.isascii() else ""
            out.append(
                f'<text x="{x}" y="{y + _BASELINE}"{fit}{_svg_style(cell)}>{escape(body)}</text>'
            )
        c = end
    return "".join(out)


def _same_run(a: Cell, b: Cell) -> bool:
    return (
        a.char.isascii() and b.char.isascii() and b.char != "" and _svg_style(a) == _svg_style(b)
    )


@lru_cache(maxsize=4096)
def _svg_style(cell: Cell) -> str:
    out = f' fill="#{cell_colors(cell)[0]}"'
    if cell.bold:
        out += ' font-weight="700"'
    if cell.italic:
        out += ' font-style="italic"'
    lines = [n for n, on in (("underline", cell.underline), ("line-through", cell.strike)) if on]
    if lines:
        wavy = {"curly": " wavy", "dotted": " dotted", "dashed": " dashed", "double": " double"}
        color = "" if cell.underline_color.is_default else f" #{_hex(cell.underline_color, FOREGROUND)}"
        out += f' text-decoration="{" ".join(lines)}{wavy.get(cell.underline_style, "")}{color}"'
    return out


def _svg_shape(shape: Rect | Arc, x: float, y: float, color: str) -> str:
    if isinstance(shape, Rect):
        moved = Rect(x + shape.x0, y + shape.y0, x + shape.x1, y + shape.y1)
        return _svg_rect(moved, color, shape.alpha)
    mx, my = x + CELL_WIDTH / 2, y + CELL_HEIGHT / 2
    radius = CELL_WIDTH / 2
    edge_x = x + (CELL_WIDTH if shape.dx > 0 else 0)
    edge_y = y + (CELL_HEIGHT if shape.dy > 0 else 0)
    path = f"M{mx:g} {edge_y:g}V{my + shape.dy * radius:g}Q{mx:g} {my:g} {edge_x:g} {my:g}"
    return f'<path d="{path}" fill="none" stroke="#{color}" stroke-width="{shape.width:g}"/>'


def _svg_rect(r: Rect, color: str, alpha: float = 1.0) -> str:
    opacity = f' opacity="{alpha:g}"' if alpha != 1 else ""
    return (
        f'<rect x="{r.x0:g}" y="{r.y0:g}" width="{r.x1 - r.x0:g}" height="{r.y1 - r.y0:g}" '
        f'fill="#{color}"{opacity}/>'
    )


def _cursor(screen: Screen, w: int, h: int) -> Rect:
    x, y = screen.cursor.col * w, screen.cursor.row * h
    thin = max(1, w // 6)
    if screen.cursor.shape == "bar":
        return Rect(x, y, x + thin, y + h)
    if screen.cursor.shape == "underline":
        return Rect(x, y + h - thin, x + w, y + h)
    return Rect(x, y, x + w, y + h)


# -- PNG -------------------------------------------------------------------------

# Tried in order for characters the bundled font lacks, such as CJK.
_FALLBACK_FONTS: Final = (
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/Apple Symbols.ttf",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)


@lru_cache(maxsize=16)
def _font(path: str, size: int) -> ImageFont.FreeTypeFont:
    from PIL import ImageFont

    # The basic layout engine doesn't apply ligatures, which would break the grid.
    return ImageFont.truetype(path, size, layout_engine=ImageFont.Layout.BASIC)


def _bundled(*, bold: bool) -> str:
    name = "JetBrainsMono-Bold.ttf" if bold else "JetBrainsMono-Regular.ttf"
    return str(Path(__file__).parent / "_fonts" / name)


@lru_cache(maxsize=4096)
def _font_for(char: str, bold: bool, size: int) -> ImageFont.FreeTypeFont | None:
    for path in (_bundled(bold=bold), *(f for f in _FALLBACK_FONTS if Path(f).exists())):
        font = _font(path, size)
        if bytes(font.getmask(char)) != bytes(font.getmask("\U0010ffff")):  # not the "missing" box
            return font
    return None


def screen_png(screen: Screen, *, scale: int = 2) -> bytes:
    from PIL import Image, ImageDraw

    w, h = CELL_WIDTH * scale, CELL_HEIGHT * scale
    image = Image.new("RGB", (screen.cols * w, screen.rows * h), f"#{BACKGROUND}")
    draw = ImageDraw.Draw(image)
    for r, row in enumerate(screen.cells):
        for c, cell in enumerate(row):
            bg = cell_colors(cell)[1]
            if bg != BACKGROUND:
                draw.rectangle((c * w, r * h, (c + 1) * w - 1, (r + 1) * h - 1), fill=f"#{bg}")
    if not screen.cursor.hidden:
        at = _cursor(screen, w, h)
        under = screen.cells[screen.cursor.row][screen.cursor.col]
        color = _mix(cell_colors(under)[1], FOREGROUND, 0.5)
        draw.rectangle((at.x0, at.y0, at.x1 - 1, at.y1 - 1), fill=f"#{color}")
    for r, row in enumerate(screen.cells):
        for c, cell in enumerate(row):
            if cell.char.strip() or cell.underline or cell.strike:
                _draw_cell(image, draw, cell, c * w, r * h, w, h, scale)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _draw_cell(
    image: Image.Image, draw: ImageDraw.ImageDraw, cell: Cell, x: int, y: int, w: int, h: int, scale: int
) -> None:
    from PIL import Image, ImageDraw

    fg, bg = cell_colors(cell)
    drawn = shapes(cell.char, w, h)
    if drawn is not None:
        for shape in drawn:
            if isinstance(shape, Arc):
                _draw_arc(draw, shape, x, y, w, h, fg)
            else:
                box = (x + shape.x0, y + shape.y0, x + shape.x1 - 1, y + shape.y1 - 1)
                draw.rectangle(box, fill=f"#{_mix(bg, fg, shape.alpha)}")
    elif cell.char.strip():
        # Marks combine with the base; joined emoji and selectors can't be drawn.
        base = cell.char[0]
        text = base + "".join(m for m in cell.char[1:] if unicodedata.combining(m))
        font = _font_for(base, cell.bold, _FONT_SIZE * scale)
        baseline = y + _BASELINE * scale
        if font is None:  # nothing installed has it: leave a visible box
            right = x + w * max(1, wcswidth(cell.char)) - scale
            draw.rectangle((x + scale, y + 4 * scale, right, baseline), outline=f"#{fg}")
        elif cell.italic:
            mask = Image.new("L", (2 * w, h))
            ImageDraw.Draw(mask).text((w // 2, _BASELINE * scale), text, 255, font, anchor="ls")
            slant = (1, 0.2, -0.2 * _BASELINE * scale, 0, 1, 0)
            mask = mask.transform(mask.size, Image.Transform.AFFINE, slant, Image.Resampling.BICUBIC)
            image.paste(f"#{fg}", (x - w // 2, y), mask)
        else:
            draw.text((x, baseline), text, f"#{fg}", font, anchor="ls")
    thick = max(1, scale)
    if cell.strike:
        draw.rectangle((x, y + h // 2, x + w - 1, y + h // 2 + thick - 1), fill=f"#{fg}")
    if cell.underline:
        line = fg if cell.underline_color.is_default else _hex(cell.underline_color, fg)
        _draw_underline(draw, cell.underline_style, x, y + (_BASELINE + 2) * scale, w, thick, line)


def _draw_underline(
    draw: ImageDraw.ImageDraw, style: str, x: int, y: int, w: int, thick: int, color: str
) -> None:
    fill = f"#{color}"
    if style == "curly":
        quarter = w / 4
        points = [(x + i * quarter, y + thick * (1 if i % 2 else -0.5)) for i in range(5)]
        draw.line(points, fill=fill, width=thick, joint="curve")
        return
    pieces = {"dotted": 4, "dashed": 2}.get(style)
    if pieces:
        step = w / pieces
        for i in range(pieces):
            draw.rectangle((x + i * step, y, x + (i + 0.5) * step - 1, y + thick - 1), fill=fill)
        return
    draw.rectangle((x, y, x + w - 1, y + thick - 1), fill=fill)
    if style == "double":
        draw.rectangle((x, y + 2 * thick, x + w - 1, y + 3 * thick - 1), fill=fill)


def _draw_arc(
    draw: ImageDraw.ImageDraw, arc: Arc, x: int, y: int, w: int, h: int, color: str
) -> None:
    fill = f"#{color}"
    t = int(arc.width)
    left, top = x + round((w - t) / 2), y + round((h - t) / 2)  # where straight lines run
    radius = w // 2
    if arc.dy > 0:
        draw.rectangle((left, top + radius, left + t - 1, y + h - 1), fill=fill)
    else:
        draw.rectangle((left, y, left + t - 1, top + t - 1 - radius), fill=fill)
    # The quarter circle's bounding box, on the side of the cell the arc opens to.
    x0 = left if arc.dx > 0 else left + t - 1 - 2 * radius
    y0 = top if arc.dy > 0 else top + t - 1 - 2 * radius
    start = {(1, 1): 180, (-1, 1): 270, (-1, -1): 0, (1, -1): 90}[arc.dx, arc.dy]
    draw.arc((x0, y0, x0 + 2 * radius, y0 + 2 * radius), start, start + 90, fill=fill, width=t)
