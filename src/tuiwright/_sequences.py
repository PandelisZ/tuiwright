"""Splits terminal output into tokens, buffering across chunk boundaries.

Follows the state machine terminals share (https://vt100.net/emu/dec_ansi_parser):
C0 controls inside a CSI sequence take effect immediately, CAN and SUB cancel a
sequence, and ESC starts a new one.
"""

from __future__ import annotations

import re
from collections.abc import Generator, Iterator
from dataclasses import dataclass
from typing import Final


@dataclass(frozen=True, slots=True)
class Text:
    """Printable characters."""

    data: str


@dataclass(frozen=True, slots=True)
class Control:
    """One C0 control character."""

    char: str


@dataclass(frozen=True, slots=True)
class Esc:
    """``ESC`` with optional intermediates and a final byte, such as ``7`` or ``(0``."""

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
    terminator: str = "\x1b\\"  # replies must end the way the request did


@dataclass(frozen=True, slots=True)
class StringSeq:
    """DCS (``P``), SOS (``X``), PM (``^``) or APC (``_``)."""

    kind: str
    payload: str


Token = Text | Control | Esc | Csi | Osc | StringSeq

_SEQUENCE: Final[re.Pattern[str]] = re.compile(
    r"\x1b\[(?P<prefix>[<=>?]?)(?P<params>[0-9:;]*)(?P<inter>[ -/]*)(?P<final>[@-~])"
    r"|\x1b\](?P<osc>[^\x07\x1b\x18\x1a]*)(?P<end>\x07|\x1b\\)"
    r"|\x1b(?P<kind>[PX^_])(?P<string>[^\x1b\x18\x1a]*)\x1b\\"
    r"|\x1b(?P<esc>[ -/]*[0-OQ-WYZ\\`-~])"
)

# A prefix of any of the above: hold it back until the rest arrives.
_INCOMPLETE: Final[re.Pattern[str]] = re.compile(
    r"\x1b(?:\[[<=>?]?[0-9:;]*[ -/]*|\][^\x07\x1b\x18\x1a]*\x1b?|[PX^_][^\x1b\x18\x1a]*\x1b?|[ -/]+)?\Z"
)
# A CSI sequence with something in it that doesn't fit the grammar above.
_CSI_BODY: Final[re.Pattern[str]] = re.compile(r"\x1b\[[\x00-\x17\x19\x1c-\x3f]*")
# What can end or cut short an OSC, DCS or similar string.
_STRING_END: Final[re.Pattern[str]] = re.compile(r"[\x07\x18\x1a\x1b]")
_C0_IN_CSI: Final[re.Pattern[str]] = re.compile(r"[\x00-\x17\x19\x1c-\x1f]")
_TEXT: Final[re.Pattern[str]] = re.compile(r"[^\x00-\x1f\x7f-\x9f]+")


class Tokenizer:
    """Feed it output in any chunks; it yields only complete tokens."""

    def __init__(self) -> None:
        self._pending = ""
        # An unfinished string sequence, in the pieces it arrived in. Images and
        # clipboard contents run to megabytes, too much to rescan per chunk.
        self._string: list[str] = []

    def feed(self, data: str) -> Iterator[Token]:
        if self._string:
            split_end = self._string[-1].endswith("\x1b")  # ESC here, "\\" in this chunk
            self._string.append(data)
            if not split_end and _STRING_END.search(data) is None:
                return
            data = "".join(self._string)
            self._string = []
        data = self._pending + data
        self._pending = ""
        pos = 0
        while pos < len(data):
            text = _TEXT.match(data, pos)
            if text is not None:
                yield Text(text[0])
                pos = text.end()
                continue
            char = data[pos]
            if char != "\x1b":
                if char < " ":  # DEL and C1 controls are ignored
                    yield Control(char)
                pos += 1
                continue
            m = _SEQUENCE.match(data, pos)
            if m is not None:
                yield _to_token(m)
                pos = m.end()
            elif _INCOMPLETE.match(data, pos):
                if data[pos + 1 : pos + 2] in ("]", "P", "X", "^", "_"):
                    self._string = [data[pos:]]
                else:
                    self._pending = data[pos:]
                return
            elif data[pos + 1] == "[":
                end = yield from self._irregular_csi(data, pos)
                if end is None:
                    return
                pos = end
            else:
                pos = _abandon(data, pos)

    def _irregular_csi(self, data: str, pos: int) -> Generator[Token, None, int | None]:
        """Execute controls embedded in a CSI sequence, then the sequence itself."""
        body = _CSI_BODY.match(data, pos)
        assert body is not None
        for control in _C0_IN_CSI.findall(body[0]):
            yield Control(control)
        clean = _C0_IN_CSI.sub("", body[0])
        end = body.end()
        if end == len(data):
            self._pending = clean
            return None
        if data[end] in "\x18\x1a":  # cancelled
            return end + 1
        if data[end] == "\x1b" or not "@" <= data[end] <= "~":
            return end
        m = _SEQUENCE.fullmatch(clean + data[end])
        if m is not None:  # otherwise malformed, and ignored as a whole
            yield _to_token(m)
        return end + 1


def _abandon(data: str, pos: int) -> int:
    """Where to continue after a string or escape that was cut short."""
    for i in range(pos + 1, len(data)):
        if data[i] == "\x1b":
            return i
        if data[i] in "\x18\x1a":
            return i + 1
        if i == pos + 1 and data[i] not in "]PX^_":
            return i  # ESC followed by something it can't introduce
    return len(data)


def _to_token(m: re.Match[str]) -> Token:
    if m["final"] is not None:
        return Csi(m["prefix"], m["params"], m["inter"], m["final"])
    if m["osc"] is not None:
        code, _, payload = m["osc"].partition(";")
        return Osc(code, payload, m["end"])
    if m["esc"] is not None:
        return Esc(m["esc"])
    return StringSeq(m["kind"], m["string"])
