"""Builds the child's environment so tests don't depend on the host terminal."""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Final

# Variables that describe the terminal the tests were launched *from*. Apps
# use them to pick colours, sizes and escape sequences, so leaking them makes
# a test pass in one terminal and fail in tmux, another emulator, or CI.
_HOST_TERMINAL_VARS: Final[frozenset[str]] = frozenset(
    {
        "CLICOLOR",
        "CLICOLOR_FORCE",
        "COLORFGBG",
        "COLUMNS",
        "FORCE_COLOR",
        "LINES",
        "NO_COLOR",
        "STY",
        "TERMCAP",
        "TERMINFO",
        "TERM_PROGRAM",
        "TERM_PROGRAM_VERSION",
        "TERM_SESSION_ID",
        "TMUX",
        "TMUX_PANE",
        "VTE_VERSION",
        "WINDOWID",
        "WT_SESSION",
    }
)
_HOST_TERMINAL_PREFIXES: Final[tuple[str, ...]] = (
    "ALACRITTY_",
    "GHOSTTY_",
    "ITERM_",
    "KITTY_",
    "KONSOLE_",
    "REX_",
    "WEZTERM_",
    "ZELLIJ",
)

_DEFAULTS: Final[dict[str, str]] = {
    "TERM": "xterm-256color",
    "COLORTERM": "truecolor",
    # Disable any pager that would mess with size.
    "PAGER": "cat",
    "LESS": "-FRX",
}

# What a program needs to start at all when nothing else is inherited.
_ESSENTIAL_VARS: Final[tuple[str, ...]] = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "USER")


def build_env(overrides: Mapping[str, str | None] | None, *, inherit: bool = True) -> dict[str, str]:
    """Merge host environment, tuiwright defaults and the test's overrides.

    An override of ``None`` removes the variable. With ``inherit=False``
    only the essentials (``PATH``, ``HOME``, locale…) come from the host.
    """
    host = os.environ
    env = {
        k: v
        for k, v in host.items()
        if (inherit or k in _ESSENTIAL_VARS)
        and k not in _HOST_TERMINAL_VARS
        and not k.startswith(_HOST_TERMINAL_PREFIXES)
    }
    terminal = {k: _DEFAULTS[k] for k in ("TERM", "COLORTERM")}
    env = {**_DEFAULTS, **env, **terminal}
    for key, value in (overrides or {}).items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    return env
