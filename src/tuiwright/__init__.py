"""tuiwright — Playwright-style end-to-end testing for TUI applications.

Drives any TUI binary under a real PTY + terminal emulator, with cell-grid
and PNG snapshot regression.

Quick start:

    async def test_app(tui, screen_snapshot):
        await tui.start("myapp")
        await tui.wait_for_text("Ready")
        await tui.type("hello")
        await tui.press("enter")
        assert tui.screen == screen_snapshot
"""

from typing import TYPE_CHECKING, Any

from tuiwright.locator import Locator, Match
from tuiwright.screen import Cell, Color, Cursor, Position, Region, Screen
from tuiwright.session import TuiConfig, TuiExitedError, TuiSession, TuiTimeoutError

if TYPE_CHECKING:
    from tuiwright._snapshot import PNGSnapshotExtension, ScreenSnapshotExtension

__all__ = [
    "Cell",
    "Color",
    "Cursor",
    "Locator",
    "Match",
    "PNGSnapshotExtension",
    "Position",
    "Region",
    "Screen",
    "ScreenSnapshotExtension",
    "TuiConfig",
    "TuiExitedError",
    "TuiSession",
    "TuiTimeoutError",
    "__version__",
]

__version__ = "0.4.1"


def __getattr__(name: str) -> Any:
    # Loaded on demand: they pull in syrupy and Pillow, which the CLI and
    # plain TuiSession users don't need.
    if name in ("PNGSnapshotExtension", "ScreenSnapshotExtension"):
        from tuiwright import _snapshot

        return getattr(_snapshot, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
