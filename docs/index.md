---
template: home.html
description: "End-to-end tests for terminal apps. tuiwright runs your real program in a real terminal session and checks what is on the screen."
---

# tuiwright

tuiwright runs your real program in a real terminal session, presses keys,
clicks, and checks what is on the screen. You write a normal pytest test.

```bash
uv add --dev tuiwright
```

```python
async def test_add_a_task(tui):
    await tui.start("tasks", cols=56, rows=14)
    await tui.wait_for_text("Renew passport")

    await tui.press("n")
    await tui.wait_for_text("Title", region="New task")
    await tui.type("Ship the release")
    await tui.press("enter")

    await tui.click_text("Ship the release")
    await tui.wait_for_text("2 of 4 done")

    await tui.press("q")
    assert await tui.wait_for_exit() == 0
```

- [Quickstart](quickstart.md): your first test
- [Set up your coding agent](guides/ai-agents.md): skills and `llms.txt`
- [Python API](api.md)
- [Changelog](changelog.md)
