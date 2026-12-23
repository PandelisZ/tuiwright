"""Documentation and agent skills must not drift from the code."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

import tuiwright
from tuiwright import Region, Screen, TuiConfig, TuiSession

ROOT = Path(__file__).parent.parent
SKILLS = sorted((ROOT / ".agents" / "skills").glob("*/SKILL.md"))
PAGES = [*sorted((ROOT / "docs").rglob("*.md")), *SKILLS, ROOT / "README.md"]

OWNERS = {
    "tui": TuiSession,
    "screen": Screen,
    "tui.screen": Screen,
    "region": Region,
    "tui.config": TuiConfig,
}


@pytest.mark.parametrize("page", PAGES, ids=lambda p: str(p.relative_to(ROOT)))
def test_documented_members_exist(page: Path) -> None:
    text = page.read_text(encoding="utf-8")
    for owner, member in re.findall(r"(?<![\w./-])((?:tui\.)?\w+)\.([a-z]\w*)", text):
        cls = OWNERS.get(owner)
        if cls is not None and not (owner == "tui" and member == "config"):
            known = {*dir(cls), *getattr(cls, "__annotations__", {})}
            assert member in known, f"{page.name} mentions {owner}.{member}"


@pytest.mark.parametrize("page", sorted((ROOT / "docs").rglob("*.md")), ids=lambda p: p.name)
def test_pages_have_a_description(page: Path) -> None:
    assert re.match(r"---\n(?:.+\n)*?description: \".+\"\n", page.read_text(encoding="utf-8"))


@pytest.mark.parametrize("skill", SKILLS, ids=lambda p: p.parent.name)
def test_skill_copies_match(skill: Path) -> None:
    copy = ROOT / ".claude" / "skills" / skill.parent.name / "SKILL.md"
    assert skill.read_text(encoding="utf-8") == copy.read_text(encoding="utf-8")


def test_test_skill_covers_the_whole_session_api() -> None:
    text = (ROOT / ".agents/skills/tuiwright-test/SKILL.md").read_text(encoding="utf-8")
    internal = {"config", "cast_path", "stop", "mode_enabled", "png", "assert_region"}
    public = {name for name in vars(TuiSession) if not name.startswith("_")} - internal
    assert {name for name in public if not re.search(rf"\b{name}\b", text)} == set()


def test_versions_agree() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    latest = re.search(r"^## \[(\d[\d.]*)\]", changelog, re.MULTILINE)
    assert latest is not None
    assert project["version"] == tuiwright.__version__ == latest[1]
