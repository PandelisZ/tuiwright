---
description: "Install the agent skills, prompts, an AGENTS.md template, and llms.txt."
---

# Set up your coding agent

A coding agent that builds terminal interfaces usually can't see them.
With tuiwright it can start the app, look at the screen, use it, and leave
a test behind.

## Install the skills

```bash
npx skills add PandelisZ/tuiwright
```

The [skills](https://github.com/vercel-labs/skills) installer detects your
agent (Claude Code, Codex, Cursor and others) and puts the files where it
looks for them. Add `-g` to install them for all your projects.

| Skill | The agent uses it to |
|---|---|
| [`tuiwright-test`](https://pandelisz.github.io/tuiwright/skills/tuiwright-test/SKILL.md) | Look at the app, then write a test. Has a template, rules and the full API. |
| [`tuiwright-drive`](https://pandelisz.github.io/tuiwright/skills/tuiwright-drive/SKILL.md) | Use an app from the shell, one command at a time, and see the screen after each |
| [`tuiwright-run`](https://pandelisz.github.io/tuiwright/skills/tuiwright-run/SKILL.md) | Pick the right command, read failures, and update snapshots only when you approve |
| [`tuiwright-debug`](https://pandelisz.github.io/tuiwright/skills/tuiwright-debug/SKILL.md) | Find the cause of a flaky, hanging or failing test |

Each skill is one Markdown file, so you can also copy them by hand into
`.claude/skills/` or `.agents/skills/`.

## Ask for a test

Describe what a user does and what they should see:

```text
Add a tuiwright test for the help screen. Pressing ? opens it, it lists the
keyboard shortcuts, and Escape closes it.
```

For a project with no tests yet:

```text
Read https://pandelisz.github.io/tuiwright/llms.txt and add end-to-end tests
for this project's terminal interface with tuiwright. Run the app and look at
its screen first. Start with startup, the most used action and a clean exit.
```

## Tell it about your project

Agents work faster when they don't have to rediscover how your app starts.
Put this in your `AGENTS.md` or `CLAUDE.md` and fill in the blanks:

```markdown
## Terminal UI tests

- End-to-end tests are in `tests/e2e` and use tuiwright.
  Docs: https://pandelisz.github.io/tuiwright/llms.txt
- Build first: `<build command>`. Run: `uv run pytest tests/e2e -q`.
- Start the app with the `app` fixture in `conftest.py`. It uses a temporary
  home directory and no real credentials.
- The app is ready when `<text at the bottom of the screen>` is visible.
- After changing the interface, run the tests and look at `tui.screen.text`.
- Never use `asyncio.sleep` to wait for the app.
- Ask before running `--snapshot-update`.
```

A matching fixture:

```python title="tests/e2e/conftest.py"
import pytest_asyncio


@pytest_asyncio.fixture
async def app(tui, tmp_path):
    await tui.start(
        ["target/debug/myapp"],
        env={"HOME": str(tmp_path)},
        inherit_env=False,
        cwd=tmp_path,
        cols=100,
        rows=30,
    )
    await tui.wait_for_text("? help")
    return tui
```

## Documentation for agents

| Address | Contents |
|---|---|
| [`/llms.txt`](https://pandelisz.github.io/tuiwright/llms.txt) | The essentials and a list of every page |
| [`/llms-full.txt`](https://pandelisz.github.io/tuiwright/llms-full.txt) | All documentation in one file, including the API |
| `/<page>.md` | Any page as Markdown, for example [`/concepts/waiting.md`](https://pandelisz.github.io/tuiwright/concepts/waiting.md) |

Every page also has a "Copy page as Markdown" button.

## Let the agent see its own work

`tuiwright run` keeps the app open between commands, and each command prints
the screen. That is enough for an agent to check a layout while it is still
working on it:

```bash
tuiwright run -- target/debug/myapp
tuiwright press ?
tuiwright screenshot help.png
tuiwright close
```

See [Drive an app from the shell](cli-sessions.md).

When a test fails, point the agent at the `.md` file named in the output. It
has the error, the last screen and [every step](reports.md).
