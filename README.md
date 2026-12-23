# tuiwright

**End-to-end tests for terminal apps.**

tuiwright runs your real program in a real terminal session, presses keys,
clicks, and checks what is on the screen. You write a normal pytest test. It
works with any terminal app, whatever language or framework it uses.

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

[Documentation](https://pandelisz.github.io/tuiwright/) ·
[Quickstart](https://pandelisz.github.io/tuiwright/quickstart/) ·
[Changelog](https://pandelisz.github.io/tuiwright/changelog/) ·
[llms.txt](https://pandelisz.github.io/tuiwright/llms.txt)

## Install

```bash
uv add --dev tuiwright        # or: pip install tuiwright
```

Python 3.11 or later, on macOS or Linux. pytest finds the plugin by itself.
Turn on asyncio mode in `pyproject.toml`:

```toml
[tool.pytest.ini_options]
asyncio_mode = "auto"
```

## Use it with a coding agent

```bash
npx skills add PandelisZ/tuiwright
```

This installs four skills: writing tests, running them, debugging them, and
using an app from the shell.
Or tell any agent to read `https://pandelisz.github.io/tuiwright/llms.txt`.
See [Set up your coding agent](https://pandelisz.github.io/tuiwright/guides/ai-agents/).

## What it does

**Waits instead of sleeping.** `wait_for_text`, `wait_for_text_gone`,
`wait_for_stable`, `wait_for_mode` and `wait_for_exit` return as soon as the
app gets there.

**Shows the screen when a test fails:**

```
TuiTimeoutError: timed out after 1s waiting for text 'Call the bank'.
command: tasks (running)
terminal: 56x14, modes [1000, 1006, 1049]
cast: traces/session.cast
--- last screen ---
╭─ Tasks ──────────────────────────────── 1 of 3 done ─╮
│                                                      │
│  ✓ Water the plants                                  │
│  ○ Renew passport                                    │
│  ○ Book dentist                                      │
╰──────────────────────────────────────────────────────╯
--- end ---
```

**Sends what a terminal sends.** Keys (including the kitty keyboard
protocol), mouse, paste, focus and resize. It also answers the app's terminal
queries.

**Compares whole screens.** `assert tui.screen == screen_snapshot` saves
characters, colours and styles to a text file that reads well in a diff. `tui.png()`
and `tui.svg()` take screenshots.

**Finds things by text, style or link.**
`await tui.get_by_text("Delete").on_row_of("report.pdf").click()`. If it doesn't
match, the error names the nearest miss.

**Writes a report for every failed test**: a page that steps through the test
with the screen after each step, and a Markdown version for coding agents.

**Works from the shell too.** `tuiwright run -- myapp` keeps an app open;
`tuiwright press`, `type` and `click` print the screen after each command.

**Writes tests for you.** `tuiwright record -o tests/test_flow.py myapp` lets
you use the app, then generates a test with a wait after each step.

## Compared with other tools

| Tool | Difference |
|---|---|
| `pexpect`, `expect` | Match a stream of text; they don't know where things are on a full-screen display |
| Textual `Pilot`, `teatest`, Ratatui's `TestBackend` | Fast tests inside one framework, without your real program or a terminal. Use both. |
| `vhs`, `asciinema` | Made for recording demos |
| Microsoft `tui-test` | The same idea in Rust, for six languages and Windows too. [Side by side](https://pandelisz.github.io/tuiwright/compare/) |

## Limitations

- macOS and Linux only. Windows support is on the roadmap.
- Sixel and kitty graphics are ignored: images don't appear in `tui.screen`.

## Contributing

See [CONTRIBUTING.md](https://github.com/PandelisZ/tuiwright/blob/master/CONTRIBUTING.md),
and [AGENTS.md](https://github.com/PandelisZ/tuiwright/blob/master/AGENTS.md)
for a map of the code.

## License

MIT

The bundled font, JetBrains Mono, is under the SIL Open Font License 1.1.
