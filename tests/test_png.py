"""PNG rendering. ``agg`` turns a whole recording into an animated GIF."""

from __future__ import annotations

import io
import shutil
import stat
import sys
from pathlib import Path

import pytest
from PIL import Image

from tuiwright import PNGSnapshotExtension, TuiSession

RED, BLUE = (255, 0, 0), (0, 0, 255)

FAKE_AGG = f"""#!{sys.executable}
import sys
from PIL import Image
frames = [Image.new("RGB", (8, 8), c) for c in ({RED}, {BLUE})]
frames[0].save(sys.argv[-1], format="GIF", save_all=True, append_images=frames[1:])
"""


async def test_png_is_the_last_frame(
    tui: TuiSession, demo_cmd: list[str], tmp_path: Path
) -> None:
    agg = tmp_path / "agg"
    agg.write_text(FAKE_AGG)
    agg.chmod(agg.stat().st_mode | stat.S_IXUSR)
    tui.config.agg_path = str(agg)
    await tui.start(demo_cmd)
    out = tmp_path / "screen.png"
    data = tui.png(out_path=out)
    assert out.read_bytes() == data
    with Image.open(io.BytesIO(data)) as image:
        assert image.format == "PNG"
        assert image.convert("RGB").getpixel((0, 0)) == BLUE


async def test_png_without_agg(
    tui: TuiSession, demo_cmd: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    await tui.start(demo_cmd)
    monkeypatch.setenv("PATH", "")
    with pytest.raises(FileNotFoundError, match="agg"):
        tui.png()


@pytest.mark.skipif(shutil.which("agg") is None, reason="agg is not installed")
async def test_real_agg_shows_the_current_screen(tui: TuiSession, demo_cmd: list[str]) -> None:
    await tui.start(demo_cmd)
    await tui.wait_for_text("Ready")
    await tui.wait_for_stable(quiet_ms=200)
    before = tui.png()
    same = tui.png()
    await tui.type("a much longer line of text")
    await tui.wait_for_text("a much longer line")
    await tui.wait_for_stable(quiet_ms=200)
    after = tui.png()

    compare = PNGSnapshotExtension().matches
    assert compare(serialized_data=same, snapshot_data=before)
    assert not compare(serialized_data=after, snapshot_data=before)
