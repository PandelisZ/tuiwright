"""MkDocs hooks: front-page data, and the documentation in agent-readable form.

Next to the HTML site this writes:

- every page as Markdown, at its source path (``concepts/waiting.md``)
- ``llms.txt``, an index of those files (https://llmstxt.org)
- ``llms-full.txt``, all of them in one file
- ``skills/<name>/SKILL.md``, copies of the bundled agent skills
"""

from __future__ import annotations

import dataclasses
import inspect
import posixpath
import re
import shutil
import sys
from functools import cache
from pathlib import Path
from typing import Any

import markdown as markdown_lib

import tuiwright

sys.path.insert(0, str(Path(__file__).parent))
import demo

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ROOT / ".agents" / "skills"
SUMMARY = (
    "Playwright-style end-to-end testing for terminal apps, as a pytest plugin. It runs the "
    "real program in a pseudo-terminal, sends real key and mouse input, waits for text, and "
    "checks the rendered screen. Works with any TUI or CLI, whatever language it's written in."
)
ESSENTIALS = """\
- Install with `uv add --dev tuiwright` or `pip install tuiwright`. Python 3.11+, macOS and Linux.
- Tests are `async def test_x(tui):`. The `tui` fixture is a `TuiSession`. Set `asyncio_mode = "auto"`.
- Never use `asyncio.sleep` to wait for the app. Follow every action with `wait_for_text`,
  `wait_for_text_gone`, `wait_for_mode`, `wait_for_stable` or `wait_for_exit`.
- To look at an app from a shell, use `tuiwright run -- CMD`, then `tuiwright press`, `type`,
  `click` and `screen`. Each prints the screen. Finish with `tuiwright close`.
- Limit a wait to one box on screen with `region="Box title"`.
- `tui.screen` is an immutable snapshot. Read it again after each wait.
- To write tests, load the `tuiwright-test` skill below. It has a template, rules and the full API.
"""

_pages: dict[str, dict[str, str]] = {}
_nav: list[tuple[str, list[str]]] = []


# -- MkDocs events ------------------------------------------------------------


def on_env(env: Any, config: Any, files: Any) -> Any:
    env.globals["demo"] = _capture()
    env.globals["release"] = latest_release()
    return env


@cache
def _capture() -> dict[str, Any]:
    return demo.capture()


def on_nav(nav: Any, config: Any, files: Any) -> None:
    _nav.clear()
    loose = [item.file.src_uri for item in nav.items if item.is_page]
    for item in nav.items:
        if item.is_section:
            _nav.append((item.title, [p.file.src_uri for p in _walk(item)]))
    _nav.append(("Releases", [uri for uri in loose if uri != "index.md"]))


def _walk(section: Any) -> list[Any]:
    found: list[Any] = []
    for child in section.children:
        found += [child] if child.is_page else _walk(child) if child.is_section else []
    return found


def on_page_markdown(markdown: str, page: Any, config: Any, files: Any) -> str:
    uri = page.file.src_uri
    if uri == "changelog.md":
        markdown = markdown.replace('--8<-- "CHANGELOG.md"', _changelog())
    text = markdown
    if uri == "api.md":
        text = re.sub(r"^::: (\S+)$", lambda m: api_reference(m[1]), text, flags=re.MULTILINE)
    heading = re.search(r"^# (.+)$", text, re.MULTILINE)
    _pages[uri] = {
        "title": heading[1] if heading else page.title,
        "description": page.meta.get("description", ""),
        "text": text.strip() + "\n",
    }
    return markdown


def on_post_build(config: Any) -> None:
    site = Path(config["site_dir"])
    base = config["site_url"]
    for uri, page in _pages.items():
        target = site / uri
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(page["text"], encoding="utf-8")
    for skill in SKILLS.iterdir():
        shutil.copytree(skill, site / "skills" / skill.name, dirs_exist_ok=True)
    (site / "llms.txt").write_text(_llms_index(base), encoding="utf-8")
    (site / "llms-full.txt").write_text(_llms_full(base), encoding="utf-8")


# -- llms.txt -----------------------------------------------------------------


def _llms_index(base: str) -> str:
    out = [f"# tuiwright\n\n> {SUMMARY}\n\nVersion {tuiwright.__version__}.\n\n{ESSENTIALS}"]
    out.append(f"The whole documentation in one file: {base}llms-full.txt\n")
    out.append("## Agent skills\n\nInstall all of them with `npx skills add PandelisZ/tuiwright`.\n")
    for name, description in skills():
        out.append(f"- [{name}]({base}skills/{name}/SKILL.md): {description}")
    for title, uris in _nav:
        out.append(f"\n## {title}\n")
        for uri in uris:
            page = _pages[uri]
            out.append(f"- [{page['title']}]({base}{uri}): {page['description']}")
    return "\n".join(out) + "\n"


def _llms_full(base: str) -> str:
    out = [f"# tuiwright {tuiwright.__version__} documentation\n\n> {SUMMARY}\n\n{ESSENTIALS}"]
    for _, uris in _nav:
        for uri in uris:
            if uri != "changelog.md":
                text = _absolute_links(_pages[uri]["text"], uri, base)
                out.append(f"\n---\n\nSource: {base}{uri}\n\n{text}")
    return "\n".join(out)


def _absolute_links(text: str, uri: str, base: str) -> str:
    def fix(m: re.Match[str]) -> str:
        path = posixpath.normpath(posixpath.join(posixpath.dirname(uri), m[1]))
        if path not in _pages:
            raise ValueError(f"{uri} links to {path}, which is not a page")
        return f"]({base}{path}{m[2] or ''})"

    return re.sub(r"\]\((?!https?:|#|mailto:)([^)#\s]+)(#[^)]*)?\)", fix, text)


def skills() -> list[tuple[str, str]]:
    found = []
    for path in sorted(SKILLS.glob("*/SKILL.md")):
        meta = path.read_text(encoding="utf-8").split("---")[1]
        found.append((path.parent.name, re.search(r"^description: (.+)$", meta, re.M)[1]))
    return found


# -- changelog ----------------------------------------------------------------


def _changelog() -> str:
    """CHANGELOG.md without an ``Unreleased`` heading that has nothing under it."""
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    text = re.sub(r"^# Changelog\n+", "", text)
    return re.sub(r"## \[Unreleased\]\s+(?=## \[)", "", text)


def latest_release() -> dict[str, Any]:
    text = _changelog()
    head = re.search(r"^## \[([\d.]+)\] - (\S+)\n(.*?)(?=^## \[|\Z)", text, re.M | re.S)
    summary = markdown_lib.markdown(head[3].split("\n### ")[0].strip())
    return {"version": head[1], "date": head[2], "summary": summary}


# -- API reference as Markdown --------------------------------------------------


def api_reference(path: str) -> str:
    """Signatures and docstrings of what a ``:::`` directive in api.md names."""
    module, _, name = path.rpartition(".")
    __import__(module)
    obj = getattr(sys.modules[module], name)
    out = [f"### `{name}`\n\n{_own_doc(obj)}"]
    if dataclasses.is_dataclass(obj):
        fields = "\n".join(f"{f.name}: {f.type}{_default(f)}" for f in dataclasses.fields(obj))
        out.append(f"```python\n{fields}\n```")
    for member, value in vars(obj).items():
        if member.startswith(("_", "from_")):
            continue
        if isinstance(value, property):
            returns = inspect.signature(value.fget).return_annotation  # type: ignore[arg-type]
            out.append(f"#### `{member}: {returns}` (property)\n\n{inspect.getdoc(value) or ''}")
        elif inspect.isfunction(value) or isinstance(value, classmethod):
            function = value.__func__ if isinstance(value, classmethod) else value
            kind = "async def" if inspect.iscoroutinefunction(function) else "def"
            code = f"{kind} {member}{_signature(function)}"
            doc = inspect.getdoc(value) or ""
            out.append(f"#### `{member}`\n\n```python\n{code}\n```\n\n{doc}")
    return "\n\n".join(part.strip() for part in out)


def _own_doc(obj: Any) -> str:
    # dataclass() writes the signature into __doc__ when there is no docstring.
    doc = inspect.getdoc(obj) or ""
    return "" if doc.startswith(f"{obj.__name__}(") else doc


def _default(field: dataclasses.Field[Any]) -> str:
    return "" if field.default is dataclasses.MISSING else f" = {field.default!r}"


def _signature(function: Any) -> str:
    signature = inspect.signature(function)
    parts, star = [], False
    for p in list(signature.parameters.values())[1:]:
        if p.kind is p.KEYWORD_ONLY and not star:
            parts.append("*")
            star = True
        name = {p.VAR_POSITIONAL: "*", p.VAR_KEYWORD: "**"}.get(p.kind, "") + p.name
        star = star or p.kind is p.VAR_POSITIONAL
        note = "" if p.annotation is p.empty else f": {p.annotation}"
        default = "" if p.default is p.empty else f" = {p.default!r}"
        parts.append(name + note + default)
    returns = signature.return_annotation
    tail = "" if returns is inspect.Signature.empty else f" -> {returns}"
    line = f"({', '.join(parts)}){tail}"
    return line if len(line) < 80 else "(\n" + "".join(f"    {p},\n" for p in parts) + f"){tail}"
