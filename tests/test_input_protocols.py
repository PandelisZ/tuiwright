"""Key encoding beyond the basics: dropped modifiers, DECCKM, kitty."""

from __future__ import annotations

import pytest

from tuiwright._input import encode_key, is_ambiguous_in_legacy
from tuiwright._record.decoders import RecordedAction, decode_input_stream

RODER_FLAGS = 15  # disambiguate | event types | alternate keys | all keys


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        ("alt+enter", b"\x1b\r"),
        ("alt+backspace", b"\x1b\x7f"),
        ("alt+tab", b"\x1b\t"),
        ("ctrl+alt+space", b"\x1b\x00"),
        ("ctrl+A", b"\x01"),
        ("ctrl+]", b"\x1d"),
        ("ctrl+\\", b"\x1c"),
        ("ctrl+/", b"\x1f"),
        ("ctrl+_", b"\x1f"),
        ("+", b"+"),
        ("alt++", b"\x1b+"),
        ("alt+minus", b"\x1b-"),
        (" ", b" "),
        ("shift+1", b"!"),
        ("f13", b"\x1b[25~"),
        ("shift+backtab", b"\x1b[Z"),
    ],
)
def test_legacy(spec: str, expected: bytes) -> None:
    assert encode_key(spec) == expected


def test_unencodable_combo_raises() -> None:
    with pytest.raises(ValueError, match="no legacy terminal encoding"):
        encode_key("ctrl+1")


def test_application_cursor_keys() -> None:
    assert encode_key("up", app_cursor=True) == b"\x1bOA"
    assert encode_key("ctrl+up", app_cursor=True) == b"\x1b[1;5A"
    assert encode_key("pageup", app_cursor=True) == b"\x1b[5~"


@pytest.mark.parametrize(
    ("spec", "flags", "expected"),
    [
        # Disambiguate only: text and plain enter/tab/backspace are unchanged.
        ("a", 1, b"a"),
        ("A", 1, b"A"),
        ("enter", 1, b"\r"),
        ("shift+enter", 1, b"\x1b[13;2u"),
        ("escape", 1, b"\x1b[27u"),
        ("ctrl+a", 1, b"\x1b[97;5u"),
        ("ctrl+1", 1, b"\x1b[49;5u"),
        ("up", 1, b"\x1b[A"),
        ("alt+up", 1, b"\x1b[1;3A"),
        ("f3", 1, b"\x1b[13~"),
        # Event types add a release, except for the three legacy keys.
        ("escape", 3, b"\x1b[27u\x1b[27;1:3u"),
        ("enter", 3, b"\r"),
        ("up", 3, b"\x1b[A\x1b[1;1:3A"),
        # All keys as escape codes.
        ("enter", 8, b"\x1b[13u"),
        ("a", 8, b"\x1b[97u"),
        ("A", 12, b"\x1b[97:65;2u"),
        ("?", 12, b"\x1b[47:63;2u"),
        ("a", 24, b"\x1b[97;;97u"),
        ("enter", RODER_FLAGS, b"\x1b[13u\x1b[13;1:3u"),
    ],
)
def test_kitty(spec: str, flags: int, expected: bytes) -> None:
    assert encode_key(spec, kitty_flags=flags) == expected


def test_ambiguous_in_legacy() -> None:
    assert is_ambiguous_in_legacy("shift+enter")
    assert is_ambiguous_in_legacy("ctrl+shift+p")
    assert not is_ambiguous_in_legacy("alt+enter")
    assert not is_ambiguous_in_legacy("shift+tab")


@pytest.mark.parametrize("flags", [1, 3, RODER_FLAGS])
@pytest.mark.parametrize(
    "spec", ["shift+enter", "ctrl+s", "escape", "shift+tab", "up", "ctrl+pageup", "f5", "alt+x"]
)
def test_recorder_understands_kitty_input(spec: str, flags: int) -> None:
    data = encode_key(spec, kitty_flags=flags)
    assert decode_input_stream(data) == [RecordedAction("press", {"key": spec})]


def test_recorder_joins_kitty_text() -> None:
    data = b"".join(encode_key(c, kitty_flags=RODER_FLAGS) for c in "Hi there?")
    assert decode_input_stream(data) == [RecordedAction("type", {"text": "Hi there?"})]


def test_recorder_ignores_lone_modifier_keys() -> None:
    assert decode_input_stream(b"\x1b[57441;2u\x1b[57441;1:3u") == []
