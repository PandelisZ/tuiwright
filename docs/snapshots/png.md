---
description: "Save the screen as PNG or SVG, and compare images pixel by pixel when that is worth it."
---

# Screenshots and PNG snapshots

```python
tui.png(out_path="home.png")     # also returns the bytes
tui.svg(out_path="home.svg")     # also returns the text
```

Nothing else needs to be installed. PNG images are drawn with a bundled font
(JetBrains Mono), so they are the same on every machine. `scale` sets the
size: 2 by default, which suits high-density displays.

!!! note "Characters outside the bundled font"

    CJK text is drawn with a font from your system, so it can differ between
    machines. Colour emoji and anything no font has appear as an outlined box.

## Compare images

```python
from tuiwright import PNGSnapshotExtension


async def test_layout_png(tui, snapshot):
    await tui.start("myapp", cols=120, rows=30)
    await tui.wait_for_text("Ready")
    await tui.wait_for_stable(quiet_ms=200)
    assert tui.png() == snapshot(extension_class=PNGSnapshotExtension)
```

Create the image with `pytest --snapshot-update`. It lands in
`tests/__snapshots__/<test_module>/<test_name>.png`.

Two images match if they have the same size and
[`pixelmatch`](https://github.com/whtsky/pixelmatch-py) finds no differing
pixel. To allow more tolerance:

```python
class TolerantPNG(PNGSnapshotExtension):
    threshold = 0.3              # 0.1 by default
    include_anti_alias = False
```

When a test fails, the saved image stays as it was. Run with
`--snapshot-update` and compare the two versions in your diff tool.

## Which kind of snapshot

Use [screen snapshots](cell-grid.md) by default. They include every colour and
style, and a reviewer can read the diff. An image adds little for catching
mistakes, but it is easier to look at: use one for the view that people know
your app by, or for screenshots in your documentation.
