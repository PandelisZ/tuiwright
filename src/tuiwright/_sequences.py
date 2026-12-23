"""Escape-sequence tokenizer that sits in front of pyte.

pyte's own parser only understands a VT102-era grammar. Sequences modern
TUIs send routinely (colon-separated SGR, DCS/APC strings, ``CSI < u``)
make it bail out half way and draw the rest of the sequence as text. We
split the stream into whole sequences first, so the emulator can handle or
drop each one and only pass pyte what it parses correctly.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final


@dataclass(frozen=True, slots=True)
class Text:
    """Plain text, C0 controls and two-character escapes: pyte handles these."""

    data: str


@dataclass(frozen=True, slots=True)
class Csi:
    prefix: str  # "", "?", ">", "<" or "="
    params: str  # raw, e.g. "38:2::255:0:0;1"
    inter: str  # intermediate bytes, e.g. "$" in ``CSI ? 2026 $ p``
    final: str

    def ints(self) -> list[int]:
        """Semicolon parameters as ints; empty and sub-parameters become 0."""
        if not self.params:
            return []
        return [int(p) if p.isdigit() else 0 for p in self.params.split(";")]


@dataclass(frozen=True, slots=True)
class Osc:
    code: str
    payload: str


@dataclass(frozen=True, slots=True)
class StringSeq:
    """DCS (``P``), SOS (``X``), PM (``^``) or APC (``_``)."""

    kind: str
    payload: str


Token = Text | Csi | Osc | StringSeq

_SEQUENCE: Final[re.Pattern[str]] = re.compile(
    r"\x1b\[(?P<prefix>[<=>?]?)(?P<params>[0-9:;]*)(?P<inter>[ -/]*)(?P<final>[@-~])"
    r"|\x1b\](?P<osc>[^\x07\x1b]*)(?:\x07|\x1b\\)"
    r"|\x1b(?P<kind>[PX^_])(?P<string>(?:[^\x1b]|\x1b[^\\])*)\x1b\\"
)

# A prefix of any of the above: hold it back until the rest arrives.
_INCOMPLETE: Final[re.Pattern[str]] = re.compile(
    r"\x1b(?:"
    r"\[[<=>?]?[0-9:;]*[ -/]*"
    r"|\][^\x07\x1b]*\x1b?"
    r"|[PX^_](?:[^\x1b]|\x1b[^\\])*\x1b?"
    r")?\Z"
)


class Tokenizer:
    """Splits terminal output into tokens, buffering across chunk boundaries."""

    def __init__(self) -> None:
        self._pending = ""

    def feed(self, data: str) -> Iterator[Token]:
        data = self._pending + data
        self._pending = ""
        pos = 0
        while pos < len(data):
            esc = data.find("\x1b", pos)
            if esc == -1:
                yield Text(data[pos:])
                return
            if esc > pos:
                yield Text(data[pos:esc])
            m = _SEQUENCE.match(data, esc)
            if m is not None:
                yield _to_token(m)
                pos = m.end()
            elif _INCOMPLETE.match(data, esc):
                self._pending = data[esc:]
                return
            elif data[esc + 1] in "\x1b]":
                # Cut short by another escape: terminals abandon the first one.
                pos = data.index("\x1b", esc + 1)
            else:
                yield Text(data[esc : esc + 2])
                pos = esc + 2


def _to_token(m: re.Match[str]) -> Token:
    if m["final"] is not None:
        return Csi(m["prefix"], m["params"], m["inter"], m["final"])
    if m["osc"] is not None:
        code, _, payload = m["osc"].partition(";")
        return Osc(code, payload)
    return StringSeq(m["kind"], m["string"])


def normalize_sgr(params: str) -> list[int]:
    """Rewrite SGR parameters into the semicolon form pyte understands.

    Handles ``38:2::R:G:B`` / ``38:5:N`` colours and ``4:N`` underline
    styles, and removes underline colour (58), whose arguments pyte would
    otherwise apply as unrelated attributes.
    """
    out: list[int] = []
    groups = params.split(";")
    i = 0
    while i < len(groups):
        parts = groups[i].split(":")
        head = int(parts[0] or 0)
        i += 1
        if len(parts) > 1:
            subs = [int(p or 0) for p in parts[1:]]
            if head == 4:
                out.append(24 if subs[0] == 0 else 4)
            elif head in (38, 48) and subs[0] == 5 and len(subs) >= 2:
                out += [head, 5, subs[1]]
            elif head in (38, 48) and subs[0] == 2 and len(subs) >= 4:
                out += [head, 2, *subs[-3:]] if len(subs) <= 5 else [head, 2, *subs[2:5]]
            continue
        if head in (38, 48, 58) and i < len(groups):
            args = {"5": 2, "2": 4}.get(groups[i], 1)
            values = [int(g) if g.isdigit() else 0 for g in groups[i : i + args]]
            i += args
            if head != 58:
                out += [head, *values]
            continue
        out.append(head)
    return out
