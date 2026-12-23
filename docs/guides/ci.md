---
description: "GitHub Actions and GitLab CI setup, recordings as artifacts, slow runners and parallel runs."
---

# Run in CI

`tuiwright` tests run unchanged in CI as long as the runner has a
sane PTY (`/dev/ptmx`) and your TUI binary's deps. macOS and Linux
runners on GitHub Actions, CircleCI, and GitLab CI all qualify.

## GitHub Actions

A complete workflow that:

- Tests on Ubuntu + macOS, Python 3.11 / 3.12 / 3.13
- Installs `agg` for PNG snapshot tests
- Runs a 5-iteration flake check
- Uploads recordings of failed tests

```yaml title=".github/workflows/test.yml"
name: Tests

on:
  push:
    branches: [main, master]
  pull_request:

jobs:
  test:
    name: ${{ matrix.os }} · py${{ matrix.python }}
    runs-on: ${{ matrix.os }}
    strategy:
      fail-fast: false
      matrix:
        os: [ubuntu-latest, macos-latest]
        python: ["3.11", "3.12", "3.13"]
    steps:
      - uses: actions/checkout@v4

      - name: Install uv
        uses: astral-sh/setup-uv@v6
        with:
          enable-cache: true

      - name: Install Python
        run: uv python install ${{ matrix.python }}

      - name: Install agg (for PNG snapshots)
        run: cargo install --git https://github.com/asciinema/agg

      - name: Install your TUI binary
        run: cargo build --release && cp target/release/myapp /usr/local/bin/

      - name: Sync deps
        run: uv sync --group dev --python ${{ matrix.python }}

      - name: Test (3 iterations for flake check)
        run: |
          for i in 1 2 3; do
            uv run pytest --tui-timeout=15 --tui-trace-dir=traces -v
          done

      - name: Upload failure artifacts
        uses: actions/upload-artifact@v4
        if: failure()
        with:
          name: failures-${{ matrix.os }}-py${{ matrix.python }}
          path: |
            traces/
```

## GitLab CI

```yaml title=".gitlab-ci.yml"
test:
  image: python:3.12-slim
  before_script:
    - apt-get update && apt-get install -y curl
    - curl -LsSf https://astral.sh/uv/install.sh | sh
    - export PATH="$HOME/.local/bin:$PATH"
    - uv sync --group dev
  script:
    - uv run pytest --tui-timeout=15 --tui-trace-dir=traces
  artifacts:
    when: on_failure
    paths:
      - traces/
```

## Cold-start delays

CI runners are slower than your laptop, particularly:

- **First test in a job** — the runner warms up, Python imports take
  longer.
- **First spawn of a release-build binary** — disk cache cold.

Compensate:

```bash
# in CI, bump timeouts
pytest --tui-timeout=15
```

Or in your test code:

```python
@pytest.mark.tui(timeout=15)
async def test_thing(tui):
    ...
```

## Saving cast files on failure

Recordings of failed tests are kept, by default in each test's `tmp_path`.
`--tui-trace-dir=traces` collects them in one folder to upload, as in the
workflow above.

Open them locally with
[asciinema-player](https://docs.asciinema.org/manual/player/), or
render to GIF with `agg cast.cast out.gif` for sharing in an issue.

## Caching

Both `uv` and `cargo install` have good caches that GitHub Actions
supports natively:

```yaml
- uses: astral-sh/setup-uv@v6
  with:
    enable-cache: true

- uses: Swatinem/rust-cache@v2
```

The `agg` install costs ~30 s without cache, ~5 s with.

## Parallelism

`tuiwright` tests are independent — every test gets its own PTY and
its own session — so you can run them in parallel safely:

```bash
uv run pytest -n auto             # requires pytest-xdist
```

Each parallel worker spawns its own child process; no shared state.

Beware of test count vs. runner CPU: each PTY child uses one core
during render bursts. On a 4-core runner, `-n 4` is the practical
maximum for most apps.

## Determinism

Pin every variable that affects rendering:

```python
@pytest.mark.tui(cols=120, rows=30)
async def test_layout(tui, screen_snapshot):
    await tui.start("myapp", env={
        "LANG": "C.UTF-8",
        "TZ": "UTC",
    })
    ...
```

Without these, snapshots may differ between platforms. `TERM` and the other
terminal variables are already
[the same everywhere](../concepts/sessions.md#common-environment-knobs).
