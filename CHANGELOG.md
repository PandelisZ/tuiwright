# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.4.1] - 2026-12-24

Fixes tests that stalled when an app printed a large image or clipboard copy,
and `tuiwright run` crashing on long session names and paths. Several mistakes
that used to pass silently, such as clicking outside the screen, are now errors.

### Added
- `tuiwright run --clean-env` keeps your environment variables, such as API
  keys, from the app.
- Python 3.14 is tested and supported.

### Changed
- `region="Settings"` prefers a box with exactly that title over an earlier one
  that only contains it, such as "Settings (advanced)".
- Mistakes that used to pass silently are errors: clicking outside the screen, a
  terminal with no rows or columns, waiting before `start()`, and sending input
  from the shell to an app that has exited.
- Shell session names are limited to 32 characters.

### Fixed
- Large images and clipboard contents printed by the app could stall a test.
- `tuiwright run` crashed when the temporary directory's path was long, or on
  macOS with a session name over 35 characters.
- Generated tests no longer import what they don't use.
- Links between pages in `llms-full.txt` were broken.

## [0.4.0] - 2026-12-23

Find things by text, style or link, and click them. Every failed test now
comes with a report that steps through it, and `tuiwright run` lets a coding
agent use an app from the shell. A new terminal engine fixes many drawing
errors and is about 20 times faster.

This release follows an audit against Microsoft's
[tui-test](https://github.com/microsoft/tui-test); see
[how they compare](https://pandelisz.github.io/tuiwright/compare/).

**Upgrading from 0.3:** run `pytest --snapshot-update` and check the diff.
Snapshots now record dim text, underline styles and links, and the 16 theme
colours by name (`"red"`, and `"yellow"` where it used to say `"brown"`). PNG
snapshots are drawn differently. Remove `agg_path` and `png(theme=)`.

### Added
- **Locators**: `get_by_text`, `get_by_style` and `get_by_link`, narrowed with
  `with_style`, `after`, `before`, `on_row_of`, `or_`, `first`, `last` and
  `nth`. They wait, click, hover and drag. Actions need exactly one match.
- **Errors name the nearest miss**: the right text in the wrong colour, case or
  place, or the box titles that do exist.
- **Failure reports**: an HTML page with the screen after every step, and a
  Markdown version for coding agents. `save_trace` writes one at any time.
- **Sessions from the shell**: `tuiwright run`, `press`, `type`, `click`,
  `wait`, `screen`, `screenshot`, `report`, `close` and others.
- **Screenshots without other tools**: `tui.svg()` is new, and `tui.png()` no
  longer needs `agg`.
- **`wait_for_title`, `wait_for_clipboard`, `wait_for_bell`,
  `wait_for_cursor`.**
- **Scrollback**: `full_text`, and `wait_for_output` for text that has scrolled
  away.
- **`key_down`, `key_up`, `mouse_down`, `mouse_up`, `send` and `signal`.**
- **Cells** have `dim`, `hidden`, `underline_style`, `underline_color` and
  `link`; the cursor has a `shape`.
- **`tuiwright-drive`**, an agent skill for the shell commands.

### Changed
- **The terminal engine is our own**, replacing `pyte`. The tests compare it
  with Alacritty, Ghostty and xterm.js on 410 inputs.
- Recordings are named after their test.
- Apps that turn on mouse tracking without SGR mode get the original encoding.

### Fixed
- Clearing the scrollback (`CSI 3 J`, sent by `clear`) blanked the screen.
- Scrolling, inserting and deleting lines could leave old rows behind.
- Borders drawn with the line-drawing character set showed as letters.
- `ESC E`, origin mode, several tab and cursor movements, wide characters at
  the right edge, and overwriting half of a wide character.
- `tuiwright codegen` no longer waits for text that was already on screen, or
  settles twice in a row.

### Removed
- `TuiConfig.agg_path` and the `theme` argument of `png()`.

## [0.3.0] - 2026-12-23

Key presses follow the kitty keyboard protocol, so `shift+enter` arrives as
itself. New waits cover text disappearing, the app exiting and terminal modes,
and `click_text` finds its own target. Crashes are no longer reported as exit
code 0, and tests no longer depend on the terminal you run them from.

**Upgrading from 0.2:** update snapshots that contain wide characters or
PNG images, and pass variables such as `NO_COLOR` or `TERM_PROGRAM` in `env`
if your tests relied on inheriting them.

### Added
- **Kitty keyboard protocol.** `press` follows the protocol flags the app
  enables, so `shift+enter`, `ctrl+enter` and `ctrl+shift+…` arrive as
  themselves. Where the app hasn't enabled it, ambiguous keys warn once.
  `tuiwright codegen` understands recordings made with it.
- **Terminal queries are answered**: cursor position, device attributes,
  colours, mode and keyboard-protocol support. Turn off with
  `TuiConfig.answer_queries`.
- **`wait_for_text_gone`**, which ignores text vanishing mid-redraw.
- **`wait_for_exit`** and `exit_code`. `wait_for_text` and friends raise
  `TuiExitedError` as soon as the app exits.
- **`wait_for_mode` / `mode_enabled`** for mouse, paste, focus and others.
- **`click_text`** waits for text and clicks it. Waits and `click_text`
  accept a box title as `region`.
- **`wait_for_stable(region=…)`** ignores animation elsewhere, and its
  timeout shows what kept changing. Adds `Screen.diff`.
- **`Screen.mask`** hides ids and clocks before snapshotting; `Region`
  gains `find`, `cell` and `cells`.
- **`title`, `clipboard`, `bell_count` and `osc(code)`** expose what the app
  sends outside the grid.
- **`press(times=, delay=)`**, horizontal `scroll`, and modifiers on every
  mouse method. An unknown scroll direction is now an error.
- **Failure reports** include the screen, exit code and cast path for any
  failing test, and casts survive failures in setup fixtures.
- **`screen_snapshot` fixture**; `TuiConfig`, `TuiExitedError` and the
  snapshot extensions are exported from `tuiwright`.

### Changed
- **The child's environment no longer depends on the host terminal.** `TERM`
  is always `xterm-256color`, and `TMUX`, `TERM_PROGRAM`, `NO_COLOR` and
  similar are dropped unless passed in `env`. `env` values may be `None` to
  unset, and `inherit_env=False` starts from a minimal environment.
- `@pytest.mark.tui` rejects unknown arguments.
- The second cell of a wide character has `char == ""` (it was a space).
  Snapshots containing wide characters need `--snapshot-update`.

### Fixed
- **Crashes were reported as exit code 0.** Death by signal N is now `-N`,
  and an exit is noticed even if a background process holds the terminal.
- **Large input froze the event loop** until the app read it.
- **Escape sequences leaked onto the screen** or raised: colon-separated
  SGR, DCS/APC strings, `CSI < u`, wrong parameter counts.
- **The alternate screen** is separate and restored on exit, and plain
  newlines return the carriage.
- **Wide and zero-width characters**: `find("你好")` works, and text after a
  variation selector or joiner is no longer lost.
- **Titled regions** work with rounded, thick and double borders, and with
  other text on the border.
- **Key encoding**: `alt+enter`, `alt+backspace` and `alt+tab` dropped Alt;
  `ctrl+]`, `ctrl+/`, `ctrl+A` and the plus key raised. Adds `f13`–`f20` and
  application cursor keys.
- **Recordings** no longer corrupt characters split across reads, and include
  resizes.
- **`tui.png()` returned an animated GIF** and PNG snapshots compared its first
  frame. It now returns the current screen as a PNG.
- **Generated tests** no longer wait for text that was already visible.

### Documentation
- New site at <https://pandelisz.github.io/tuiwright/>, with `llms.txt`,
  `llms-full.txt` and every page as Markdown.
- The agent skills are rewritten for use in any project:
  `npx skills add PandelisZ/tuiwright`.

## [0.2.1] - 2026-05-16

### Fixed
- `wait_for_stable` now fingerprints the **visible** screen state (cell
  grid + active DEC modes, optionally cursor) instead of counting raw
  PTY byte arrivals. Any TUI with a periodic cursor blink, animated
  spinner, or polling status indicator previously made
  `wait_for_stable` time out unconditionally; it now settles correctly
  while ignoring purely cosmetic redraws.

### Added
- `wait_for_stable(ignore_cursor=True)` kwarg (default `True`). Set to
  `False` to also require the cursor position / visibility to stop
  changing — rarely needed; cursor blink was the most common cause of
  the previous false negatives.

## [0.2.0] - 2026-05-16

Adds `tuiwright record` — an interactive wrapper that records your
session driving a TUI and generates a pytest test that codifies the
behaviour you just demonstrated.

### Added

- `tuiwright record` CLI subcommand: spawns a TUI under a PTY sized
  to match your real terminal, transparently forwards keystrokes /
  mouse / resize, tees everything to an asciinema v2 cast file.
  Reserved <kbd>Ctrl</kbd>+<kbd>]</kbd> hotkey for snapshot / label /
  stop without forwarding the bytes to the TUI.
- `tuiwright codegen` CLI subcommand: turns a cast file into a
  complete pytest async test. Coarse-by-default style collapses runs
  of printable bytes into `tui.type()`, recognises named keys
  (`"enter"`, `"ctrl+s"`, `"alt+left"`), pretty-prints mouse events
  as `tui.click(row=N, col=N)`, and infers waits from the output
  that arrived between actions (`wait_for_text` when there's a
  distinctive new fragment, `wait_for_stable` otherwise).
- `tuiwright replay` CLI subcommand: re-runs a cast against a fresh
  spawn at the original timing, useful for demos and verifying
  recordings.
- New `tuiwright._record` subpackage with `decoders.py` (reverse of
  `_input.py`), `codegen.py`, and `bridge.py`.
- 61 new tests covering decoders (round-trip with encoders), codegen
  (syntactic validity, action emission, wait inference, snapshot
  markers, styles), and the bridge (end-to-end via a PTY pair).
- New docs page: [Record a test](recording.md), plus updates to
  Hello-TUI, Index, and Writing-tests guides.

## [0.1.0] - 2026-05-16

Initial release.

### Added
- `TuiSession` async driver for spawning TUI binaries under a real PTY.
- Input encoders for keys, text, mouse (SGR 1006), bracketed paste, focus
  events, and `TIOCSWINSZ` resize.
- `Screen` / `Region` / `Cell` model with regex search, titled-region
  detection (ratatui-style `┌─ Title ─┐` borders), and live re-resolution
  inside `wait_for_text`.
- Wait primitives: `wait_for_text`, `wait_for_predicate`, `wait_for_stable`.
- DEC private-mode tracking for mouse / paste / focus, with a warning
  (or strict-mode error) when input is sent to an app that hasn't
  enabled the relevant mode.
- Asciinema cast v2 recording of every session.
- `ScreenSnapshotExtension` (syrupy) for cell-grid regression as a
  reviewable ASCII frame plus a JSON sidecar of cell attributes.
- `PNGSnapshotExtension` (syrupy) for pixel regression via `agg` +
  `pixelmatch`, with graceful degradation when `agg` is unavailable.
- Pytest plugin with `tui` and `tui_factory` fixtures, `@pytest.mark.tui`
  marker, and `--tui-trace` / `--tui-cols` / `--tui-rows` /
  `--tui-timeout` CLI flags.
- Raw-mode setup of the slave PTY's line discipline so input bytes
  (notably DEL `\x7f` and Ctrl-S `\x13`) pass through verbatim
  instead of being mangled by VERASE / IXON.
- Example test suite for [gode](https://github.com/cosine-ai/gode) under
  `examples/gode/`.
- 84 self-tests (input encoders, screen model, emulator, end-to-end
  session against a hand-rolled fixture TUI, snapshot round-trip).

[Unreleased]: https://github.com/PandelisZ/tuiwright/compare/v0.4.1...master
[0.4.1]: https://github.com/PandelisZ/tuiwright/releases/tag/v0.4.1
[0.4.0]: https://github.com/PandelisZ/tuiwright/releases/tag/v0.4.0
[0.3.0]: https://pypi.org/project/tuiwright/0.3.0/
[0.2.1]: https://pypi.org/project/tuiwright/0.2.1/
[0.2.0]: https://github.com/PandelisZ/tuiwright/commit/ba97dd3
[0.1.0]: https://github.com/PandelisZ/tuiwright/releases/tag/v0.1.0
