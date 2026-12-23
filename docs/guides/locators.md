---
description: "Find text, styles and links on screen, narrow them down, then wait for them or click them."
---

# Find things on screen

A locator describes something on the screen. It is looked up each time you use
it, so you can create it before the thing exists and keep it after the screen
has changed.

```python
save = tui.get_by_text("Save", region="Settings")

await save.wait_for()
await save.click()
await save.wait_for_gone()
```

For a plain wait, `await tui.wait_for_text("Saved")` is shorter and does the
same. Use a locator when style matters, when text appears more than once, or
when you use the same thing several times.

## What you can look for

```python
tui.get_by_text("Save")                        # text within one row
tui.get_by_text(r"item \d+", regex=True)
tui.get_by_style(reverse=True)                 # the selected row in most apps
tui.get_by_style(fg="red", bold=True)          # any red, bold text
tui.get_by_link("https://example.com/docs")    # a hyperlink (OSC 8), by its target
```

All three take `region`, a box title or a [`Region`](../concepts/screens.md).

Styles are `fg`, `bg`, `underline_color`, `bold`, `dim`, `italic`, `reverse`,
`hidden`, `strike`, `blink` and `underline`. A colour is a name such as `"red"`
or `"brightblue"`, or a hex triple such as `"ff8800"`. `underline` is true,
false, or a style: `"single"`, `"double"`, `"curly"`, `"dotted"`, `"dashed"`.

## Narrow it down

```python
tui.get_by_text("Passed").with_style(fg="green")
tui.get_by_text("Delete").on_row_of("report.pdf")
tui.get_by_text("Save").after("Danger zone")
tui.get_by_text("Save").before("Danger zone")
tui.get_by_text("Yes").or_(tui.get_by_text("OK"))
tui.get_by_text("Save").first                  # or .last, or .nth(1)
```

`after` and `before` go by reading order: left to right, then down.

## Wait or act

| Call | What it does |
|---|---|
| `await loc.wait_for()` | Waits for at least one match and returns the first |
| `await loc.wait_for_count(3)` | Waits for exactly three matches |
| `await loc.wait_for_gone()` | Waits until nothing matches |
| `await loc.click()` | Waits for exactly one match and clicks it. `button=`, `modifiers=` |
| `await loc.double_click()`, `await loc.hover()` | The same, for a double-click or a mouse move |
| `await loc.drag_to(other)` | Drags from this match to another locator's |
| `loc.matches()`, `loc.count()`, `loc.is_visible()` | What is there now, without waiting |

Actions need **exactly one** match. If there are several, the call fails and
lists them, because clicking whichever came first tends to hide a mistake.
Say `.first` if any will do.

A match has `row`, `col`, `end` and `text`.

## When it doesn't match

The error names the nearest miss, so you often don't need to look further:

```
TuiTimeoutError: timed out after 5.0s waiting for text 'Deployed' with fg=green.
'Deployed' is at row 4, column 9, but fg is red, not green.
```

It also says when the text is there in a different case, when it is outside
the region, when no box has that title (and which titles there are), and when
the text you searched `after` isn't on the screen.
