"""Regenerate ``tests/data/conformance.json`` from other terminal emulators.

    uv run --no-project --with tui-test python scripts/conformance.py

Plays each byte stream into the Alacritty, Ghostty and xterm.js engines that
microsoft/tui-test bundles, and stores what they show. Terminals disagree on
corner cases, so the test accepts any of the three results.
"""

from __future__ import annotations

import asyncio
import json
import random
import tempfile
from pathlib import Path
from typing import Any

from tui_test import TuiTest

COLS, ROWS = 20, 8
ENGINES = ("alacritty", "ghostty", "xtermjs")
OUT = Path(__file__).parents[1] / "tests" / "data" / "conformance.json"
E = "\x1b["

CASES = {
    'autowrap': 'abcdefghijklmnopqrstuvwxyz0123456789ABCDEFGHIJ',
    'pending wrap cr': 'xxxxxxxxxxxxxxxxxxxx\r!',
    'pending wrap bs': 'xxxxxxxxxxxxxxxxxxxx\x08!',
    'wrap off': '\x1b[?7labcdefghijklmnopqrstuvwxyz',
    'tabs': 'a\tb\tc',
    'tab stops clear': '\x1b[3g\ta',
    'HTS': '\x1b[5C\x1bH\r\tx',
    'CBT': 'a\tb\t\x1b[Zx',
    'CHT': '\x1b[2Ix',
    'ED0': 'aaaa\r\nbbbb\r\ncccc\x1b[2;3H\x1b[J',
    'ED1': 'aaaa\r\nbbbb\r\ncccc\x1b[2;3H\x1b[1J',
    'ED2': 'aaaa\x1b[2Jx',
    'ED3': 'aaaa\x1b[3Jx',
    'EL0': 'aaaaaa\r\x1b[3C\x1b[K',
    'EL1': 'aaaaaa\r\x1b[3C\x1b[1K',
    'EL2': 'aaaaaa\x1b[2Kx',
    'ECH': 'abcdef\r\x1b[2Xz',
    'DCH': 'abcdef\r\x1b[2P',
    'ICH': 'abcdef\r\x1b[2@',
    'IRM': 'abcdef\r\x1b[4hXY\x1b[4l',
    'IL': 'a\r\nb\r\nc\x1b[2H\x1b[L',
    'DL': 'a\r\nb\r\nc\x1b[1H\x1b[M',
    'IL col': 'abc\r\nabc\x1b[L!',
    'DL col': 'abc\r\nabc\x1b[M!',
    'alt mode 47 cursor': 'ab\x1b[?47h\x1b[5;5Hx\x1b[?47l!',
    'lf pending': 'xxxxxxxxxxxxxxxxxxxx\n!',
    'tab pending': 'xxxxxxxxxxxxxxxxxxxx\t!',
    'margins scroll': 'a\r\nb\r\nc\r\nd\r\ne\x1b[2;4r\x1b[4H\n\nX',
    'RI': 'a\r\nb\x1b[H\x1bMc',
    'RI margins': 'a\r\nb\r\nc\r\nd\x1b[2;3r\x1b[2H\x1bMz',
    'IND': 'a\x1bDb',
    'NEL': 'a\x1bEb',
    'SU': 'a\r\nb\r\nc\x1b[2S',
    'SD': 'a\r\nb\r\nc\x1b[2T',
    'SU margins': 'a\r\nb\r\nc\r\nd\x1b[2;3r\x1b[S',
    'origin': '\x1b[2;4r\x1b[?6h\x1b[1;1HX\x1b[9;1HY',
    'CUP clamp': '\x1b[99;99HX',
    'CUU margins': '\x1b[3;5r\x1b[4H\x1b[9AX',
    'CNL CPL': 'ab\x1b[2Ec\x1b[Fd',
    'CHA HPA VPA': '\x1b[5Ga\x1b[3dB\x1b[2`c',
    'HPR VPR': 'a\x1b[3ab\x1b[2ec',
    'DECSC': 'ab\x1b7\x1b[31m\x1b[4;4Hx\x1b8y',
    'SCOSC': 'ab\x1b[s\x1b[4;4Hx\x1b[uy',
    '1048': 'ab\x1b[?1048h\x1b[4;4Hx\x1b[?1048ly',
    'alt 1049': 'main\x1b[?1049h\x1b[Halt\x1b[?1049l!',
    'alt 47': 'main\x1b[?47halt\x1b[?47l!',
    'alt 1047': 'main\x1b[?1047halt\x1b[?1047l!',
    'alt enter cursor': 'main\x1b[?1049hX',
    'alt twice': 'm\x1b[?1049hA\x1b[?1049hB\x1b[?1049lC',
    'RIS': '\x1b[31mabc\x1bcx',
    'DECSTR': '\x1b[31;1mabc\x1b[!px',
    'DECALN': '\x1b#8',
    'charset': '\x1b(0lqqk\x1b(Bx',
    'SO SI': '\x1b)0\x0eqqx\x0fqq',
    'REP': 'ab\x1b[3b',
    'REP wide': '\u4f60\x1b[2b',
    'bold': '\x1b[1mB\x1b[22mb',
    'dim': '\x1b[2mD\x1b[22md',
    'bold dim': '\x1b[1;2mD\x1b[22md',
    'hidden': '\x1b[8mh\x1b[28mv',
    'italic': '\x1b[3mI\x1b[23mi',
    'under': '\x1b[4mU\x1b[24mu',
    'curl': '\x1b[4:3mU',
    'double': '\x1b[21mU\x1b[24mu',
    'ucolor': '\x1b[4;58;5;9mU\x1b[59mu',
    'strike': '\x1b[9mS\x1b[29ms',
    'reverse': '\x1b[7mR\x1b[27mr',
    'blink': '\x1b[5mB\x1b[25mb',
    'fg16': '\x1b[30m0\x1b[31m1\x1b[32m2\x1b[33m3\x1b[34m4\x1b[35m5\x1b[36m6\x1b[37m7\x1b[90m0\x1b[91m1\x1b[92m2\x1b[93m3\x1b[94m4\x1b[95m5\x1b[96m6\x1b[97m7',
    'bg16': '\x1b[40m0\x1b[41m1\x1b[42m2\x1b[43m3\x1b[44m4\x1b[45m5\x1b[46m6\x1b[47m7\x1b[100m0\x1b[101m1\x1b[102m2\x1b[103m3\x1b[104m4\x1b[105m5\x1b[106m6\x1b[107m7',
    '256': '\x1b[38;5;0m#\x1b[38;5;1m#\x1b[38;5;7m#\x1b[38;5;8m#\x1b[38;5;15m#\x1b[38;5;16m#\x1b[38;5;21m#\x1b[38;5;196m#\x1b[38;5;231m#\x1b[38;5;232m#\x1b[38;5;255m#',
    'rgb': '\x1b[38;2;1;2;3;48;2;4;5;6mx',
    'rgb colon': '\x1b[38:2:1:2:3mx\x1b[48:2::4:5:6my',
    'BCE EL': '\x1b[44m\x1b[Kx',
    'BCE ED': '\x1b[41m\x1b[2Jx',
    'BCE scroll': '\x1b[42m\n\n\n\n\n\n\nx',
    'BCE ICH': 'abc\r\x1b[43m\x1b[2@',
    'wide': '\u4f60\u597dx',
    'wide edge': 'aaaaaaaaaaaaaaaaaaa\u4f60b',
    'overwrite wide left': '\u4f60\u597d\rX',
    'overwrite wide right': '\u4f60\u597d\r\x1b[CX',
    'emoji': '\U0001f469x',
    'zwj': '\U0001f469\u200d\U0001f4bbx',
    'vs16': '\u2699\ufe0fx',
    'flag': '\U0001f1ec\U0001f1e7x',
    'skin': '\U0001f44d\U0001f3fdx',
    'combining': 'e\u0301x',
    'keycap': '1\ufe0f\u20e3x',
    'vs15': '\u2699\ufe0ex',
    'hangul jamo': '\u1112\u1161\u11abx',
    'zwsp': 'a\u200bb',
    'thai': '\u0e01\u0e33x',
    'devanagari': '\u0915\u094d\u0937\u093fx',
    'C1 csi': 'a\x9b31mb',
    'DEL': 'a\x7fb',
    'NUL': 'a\x00b',
    'VT FF': 'a\x0bb\x0cc',
    'LNM': '\x1b[20ha\nb',
    'DCS': '\x1bPq#0;2;0;0;0\x1b\\ok',
    'APC': '\x1b_Gx\x1b\\ok',
    'CAN in csi': '\x1b[3\x18mok',
    'ESC in csi': '\x1b[3\x1b[1mok',
    'ctl in csi': '\x1b[3\r1mok',
    'osc bel': '\x1b]0;t\x07ok',
    'unknown csi': '\x1b[5;5yok',
    'priv SGR': '\x1b[?4mok',
    'xtmod': '\x1b[>4;1mok',
    'cursor hide': '\x1b[?25lx',
    'link': '\x1b]8;id=a;http://x\x1b\\ln k\x1b]8;;\x1b\\z',
    'link sgr0': '\x1b]8;;http://x\x07a\x1b[0mb\x1b]8;;\x07c',
}


def _random_streams(count: int) -> list[str]:
    rng = random.Random(7)

    def number(high: int) -> str:
        return str(rng.randint(0, high)) if rng.random() < 0.85 else ""

    sgr = ["0", "1", "2", "3", "4", "7", "22", "31", "42", "38;5;99", "48;2;9;8;7"]
    modes = ["?7l", "?7h", "?6h", "?6l", "?1049h", "?1049l", "4h", "4l"]
    pieces = [
        (10, lambda: "".join(rng.choice("abcXYZ019 .-") for _ in range(rng.randint(1, 14)))),
        (2, lambda: rng.choice(["\u4f60", "\u00e9", "\u2500", "\u2502", "\U0001f44d"])),
        (4, lambda: rng.choice(["\r", "\n", "\r\n", "\b", "\t"])),
        (5, lambda: f"{E}{number(9)};{number(24)}H"),
        (5, lambda: E + number(4) + rng.choice("ABCDEFG")),
        (3, lambda: E + rng.choice(["", "0", "1", "2"]) + rng.choice("JK")),
        (4, lambda: E + number(4) + rng.choice("LMPX@ST")),
        (5, lambda: f"{E}{rng.choice(sgr)}m"),
        (2, lambda: rng.choice(["\x1bM", "\x1bD", "\x1bE", "\x1b7", "\x1b8"])),
        (1, lambda: f"{E}{rng.randint(1, 3)};{rng.randint(4, 8)}r"),
        (1, lambda: E + rng.choice(modes)),
    ]
    weights = [weight for weight, _ in pieces]
    makers = [make for _, make in pieces]
    return [
        "".join(make() for make in rng.choices(makers, weights, k=rng.randint(6, 30)))
        for _ in range(count)
    ]


def _style(cell: Any) -> list[Any]:
    flags = "".join(
        letter
        for letter, on in zip(
            "bdirhs",
            (cell.bold, cell.dim, cell.italic, cell.inverse, cell.invisible, cell.strike),
            strict=True,
        )
        if on
    )
    return [str(cell.fg), str(cell.bg), flags, cell.underline_style, cell.link]


async def _play(engine: str, data: str, directory: Path, name: str) -> dict[str, Any] | None:
    path = directory / f"{engine}-{abs(hash(name))}"
    path.write_bytes(data.encode() + b"\x1b]2;ENDED\x07")
    async with TuiTest.ephemeral(backend=engine) as terminal:
        script = f"stty raw -echo; cat {path}; sleep 60"
        await terminal.run("sh", "-c", script, cols=COLS, rows=ROWS)
        try:
            await terminal.wait_title("ENDED", timeout=8000)
        except Exception:
            return None  # this engine lost the title; the others still count
        cursor = await terminal.get_cursor()
        text = [""] * ROWS
        styles = {}
        for cell in await terminal.cells(0, 0, COLS, ROWS):
            text[cell.y] += cell.char.replace("\t", " ")
            style = _style(cell)
            if style != ["default", "default", "", "none", ""]:
                styles[f"{cell.y},{cell.x}"] = style
        rows = [row.rstrip() for row in text]
        return {"rows": rows, "cursor": [cursor["y"], cursor["x"]], "styles": styles}


async def main() -> None:
    streams = {**CASES, **{f"random-{i}": s for i, s in enumerate(_random_streams(300))}}
    limit = asyncio.Semaphore(12)
    out: dict[str, Any] = {}

    async def one(name: str, data: str, directory: Path) -> None:
        async with limit:
            results = [await _play(engine, data, directory, name) for engine in ENGINES]
        accepted = []
        for result in results:
            if result is not None and result not in accepted:
                accepted.append(result)
        out[name] = {"input": data, "accepted": accepted}

    with tempfile.TemporaryDirectory() as tmp:
        await asyncio.gather(*(one(n, d, Path(tmp)) for n, d in streams.items()))
    ordered = {name: out[name] for name in streams}
    OUT.write_text(json.dumps(ordered, ensure_ascii=True, separators=(",", ":"), indent=0) + "\n")


if __name__ == "__main__":
    asyncio.run(main())
