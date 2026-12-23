---
description: "Requirements and installation with uv, pip or Poetry."
---

# Install

## Requirements

| | Minimum |
|---|---|
| Python | 3.11 |
| OS | macOS, Linux (Windows ConPTY support is on the roadmap) |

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

## What gets installed

`tuiwright` has these runtime dependencies:

| Package | Why |
|---|---|
| `ptyprocess` | The PTY transport layer |
| `wcwidth` | Character widths |
| `pytest` + `pytest-asyncio` | Test runner integration |
| `syrupy` | Snapshot infrastructure |
| `pillow`, `pixelmatch` | Drawing and comparing PNG images |

None of them needs a compiler: Pillow installs as a prebuilt package.

## Editor support

The package ships with `py.typed`, so editors and type checkers see full types for the fixtures and API.

## Troubleshooting

??? question "I get `ModuleNotFoundError: No module named 'tuiwright'` in CI"

    The `tui` fixture is discovered via pytest entry points. If you're
    running pytest in a venv that doesn't have `tuiwright` installed,
    you'll see this. Confirm with `pip list | grep tuiwright`.

??? question "Tests work locally but timeout in CI"

    CI runners are slower than your laptop, especially the first
    cold-start. Bump the default timeout with `--tui-timeout=15` or set
    it per-test with `@pytest.mark.tui(timeout=15)`.
