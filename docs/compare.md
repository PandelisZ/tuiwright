---
description: "How tuiwright compares with Microsoft tui-test, pexpect, Textual Pilot, teatest and VHS, including where they are the better choice."
---

# How it compares

## Microsoft tui-test

[microsoft/tui-test](https://github.com/microsoft/tui-test) does the same job:
real program, real pseudo-terminal, assertions on the screen. This compares
tuiwright 0.4 with tui-test 0.1.2, in December 2026.

| | tuiwright | tui-test |
|---|---|---|
| Languages | Python | Python, JavaScript, Rust, Go, C, C++ |
| Systems | macOS, Linux | macOS, Linux, Windows |
| Written in | Python; nothing to compile | Rust; native binaries |
| Terminal engine | Its own, [checked against three others](#how-the-terminal-is-checked) | A choice of Alacritty, Ghostty, Rio and xterm.js |
| pytest | Plugin: fixtures, marker, flags, snapshots with syrupy | Helper functions |
| Find by text, style, link | Yes | Yes |
| Find by box title | Yes | No |
| Which rows a failure step changed | Yes | Frame by frame |
| Drive an app from the shell | Yes | Yes, plus a live view |
| Shell commands: prompt, output, exit code | No | Yes |
| Generate a test from a recording | Yes | No |
| Screenshots | PNG, SVG | PNG, SVG |
| Video | asciinema recording only | GIF, APNG, MP4, asciinema, VHS tapes |

**Choose tui-test** if you need Windows, don't write Python, want to test
interactive shells, or need to compare several terminal engines.

**Choose tuiwright** if you use pytest, want tests generated from a recording,
or test framed layouts, where looking inside a titled box keeps tests short.

Locators, the step report and shell sessions in tuiwright 0.4 follow ideas from
tui-test. The code is our own.

## pexpect and expect

They match a stream of text. A full-screen app moves the cursor around and
redraws parts of the screen, so the stream says little about what is visible.
They work well for line-based programs.

## Textual Pilot, teatest and Ratatui's TestBackend

Fast tests inside one framework. They don't start your real program, so they
can't catch problems with startup, arguments, input decoding or restoring the
terminal. Use them for components, and tuiwright for whole flows.

## VHS and asciinema

Made for recording demos. tuiwright saves every session in asciinema's format,
so you can play it back with their tools.

## How the terminal is checked

A test is only as good as the terminal it runs in. tuiwright's test suite plays
over 400 streams of escape sequences, a quarter of them written by hand and the
rest random, and compares the text, cursor and styles with what Alacritty,
Ghostty and xterm.js show. Where those three disagree, it has to match one.

One difference is deliberate: a symbol followed by the emoji selector, such as
⚙️, takes two columns, as Unicode, Ratatui and kitty have it.
