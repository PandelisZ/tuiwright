"""The small terminal app shown on the documentation's front page."""

import os
import re
import sys
import termios
import tty

COLS = 56
RESET, DIM, BOLD = "\x1b[0m", "\x1b[38;2;138;148;153m", "\x1b[1m"
GREEN, YELLOW, STRIKE = "\x1b[38;2;126;211;150m", "\x1b[38;2;255;214;92m", "\x1b[9m"

tasks = [["Water the plants", True], ["Renew passport", False], ["Book dentist", False]]
draft: str | None = None


def at(row: int, col: int, text: str) -> str:
    return f"\x1b[{row + 1};{col + 1}H{text}{RESET}"


def box(top: int, left: int, height: int, width: int, title: str, right: str = "") -> str:
    right = f" {right} " if right else ""
    bar = "─" * (width - len(title) - len(right) - 6)
    out = at(top, left, f"╭─ {BOLD}{title}{RESET} {bar}{DIM}{right}{RESET}─╮")
    for row in range(top + 1, top + height - 1):
        out += at(row, left, "│" + " " * (width - 2) + "│")
    return out + at(top + height - 1, left, "╰" + "─" * (width - 2) + "╯")


def draw() -> None:
    done = sum(finished for _, finished in tasks)
    out = "\x1b[?25l\x1b[2J" + box(0, 0, 11, COLS, "Tasks", f"{done} of {len(tasks)} done")
    for i, (name, finished) in enumerate(tasks):
        mark = f"{GREEN}✓{RESET} {DIM}{STRIKE}" if finished else f"{YELLOW}○{RESET} "
        out += at(2 + i, 3, mark + name)
    out += at(12, 2, f"{BOLD}n{RESET} {DIM}new{RESET}   {BOLD}click{RESET} {DIM}done{RESET}")
    out += at(12, COLS - 8, f"{BOLD}q{RESET} {DIM}quit")
    if draft is not None:
        out += box(3, 10, 5, 36, "New task")
        out += at(5, 13, f"{DIM}Title{RESET}  {draft}")
        out += f"\x1b[6;{21 + len(draft)}H\x1b[?25h"
    sys.stdout.write(out)
    sys.stdout.flush()


def handle(data: str) -> bool:
    global draft
    click = re.match(r"\x1b\[<0;\d+;(\d+)M", data)
    if click:
        index = int(click[1]) - 3
        if 0 <= index < len(tasks):
            tasks[index][1] = not tasks[index][1]
    elif draft is None:
        if data == "n":
            draft = ""
        return data != "q"
    elif data == "\r":
        tasks.append([draft, False])
        draft = None
    elif data == "\x1b":
        draft = None
    elif data.isprintable():
        draft += data
    return True


def main() -> None:
    saved = termios.tcgetattr(0)
    tty.setraw(0)
    sys.stdout.write("\x1b[?1049h\x1b[?1000h\x1b[?1006h")
    try:
        draw()
        while handle(os.read(0, 1024).decode()):
            draw()
    finally:
        sys.stdout.write("\x1b[?1000l\x1b[?1006l\x1b[?25h\x1b[?1049l")
        sys.stdout.flush()
        termios.tcsetattr(0, termios.TCSADRAIN, saved)


if __name__ == "__main__":
    main()
