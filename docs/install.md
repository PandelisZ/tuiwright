---
description: "Requirements, installation with uv, pip or Poetry, and the optional agg tool for PNG snapshots."
---

# Install

## Requirements

| | Minimum |
|---|---|
| Python | 3.11 |
| OS | macOS, Linux (Windows ConPTY support is on the roadmap) |
| Optional | [`agg`](https://github.com/asciinema/agg) for PNG snapshot regression |

## Install the package

=== "uv"

    ```bash
    uv add --dev tuiwright
    ```

=== "pip"

    ```bash
    pip install tuiwright
    ```

=== "poetry"

    ```bash
    poetry add --group dev tuiwright
    ```

pytest finds the plugin by itself; there is nothing to add to `conftest.py`.
Tests are async functions, so turn on asyncio mode in `pyproject.toml`:

```toml
[tool.pytest.ini_options]
asyncio_mode = "auto"
```

Verify the install:

```bash
python -c "import tuiwright; print(tuiwright.__version__)"
```

## Install `agg` (optional, for PNG snapshots)

[`agg`](https://github.com/asciinema/agg) renders terminal recordings as
images. `tuiwright` runs it when you call `tui.png()` or compare against a
[PNG snapshot](snapshots/png.md).

=== "Homebrew (macOS)"

    ```bash
    brew install agg
    ```

=== "Cargo (any OS)"

    ```bash
    cargo install --git https://github.com/asciinema/agg
    ```

Without `agg`, cell-grid snapshots still work — only PNG assertions
require it, and they raise a clear error pointing at this page if it's
missing.

## What gets installed

`tuiwright` has these runtime dependencies:

| Package | Why |
|---|---|
| `ptyprocess` | The PTY transport layer |
| `pyte`, `wcwidth` | Terminal emulator and character widths |
| `pytest` + `pytest-asyncio` | Test runner integration |
| `syrupy` | Snapshot infrastructure |
| `pillow`, `pixelmatch` | PNG comparison |

None of them needs a compiler: Pillow installs as a prebuilt package.

## Editor support

The package ships with `py.typed`, so editors and type checkers see full types for the fixtures and API.

## Troubleshooting

??? question "I get `ModuleNotFoundError: No module named 'tuiwright'` in CI"

    The `tui` fixture is discovered via pytest entry points. If you're
    running pytest in a venv that doesn't have `tuiwright` installed,
    you'll see this. Confirm with `pip list | grep tuiwright`.

??? question "Tests fail with `FileNotFoundError: agg`"

    PNG snapshot assertions need the `agg` binary on your `PATH`.
    Install it as shown above, or remove PNG snapshot assertions and
    rely on [cell-grid snapshots](snapshots/cell-grid.md) only.

??? question "Tests work locally but timeout in CI"

    CI runners are slower than your laptop, especially the first
    cold-start. Bump the default timeout with `--tui-timeout=15` or set
    it per-test with `@pytest.mark.tui(timeout=15)`.
