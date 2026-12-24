"""The shipped interaction skill must match the implemented MCP surface."""
from __future__ import annotations

from pathlib import Path
import re

from onto_platform.interfaces.mcp import _READ_TOOLS, _WRITE_TOOLS


ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "onto-platform"


def _markdown_text() -> str:
    return "\n".join(
        path.read_text(encoding="utf-8")
        for path in [SKILL / "SKILL.md", *(SKILL / "references").glob("*.md")])


def test_skill_frontmatter_and_relative_links_are_valid():
    text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    assert text.startswith("---\n")
    assert re.search(r"^name: onto-platform$", text, re.M)
    assert re.search(r"^description:", text, re.M)
    for path in [SKILL / "SKILL.md", *(SKILL / "references").glob("*.md")]:
        for target in re.findall(r"\]\(([^)]+)\)", path.read_text(encoding="utf-8")):
            if target.startswith(("http://", "https://", "#")):
                continue
            assert (path.parent / target).exists(), (path, target)


def test_skill_describes_the_implemented_tool_surface():
    text = _markdown_text()
    for name in (*_READ_TOOLS, *_WRITE_TOOLS):
        assert name in text, f"skill references missing tool {name}"
    assert "execution_record_id" not in text
    assert "not yet hardened" not in text
    assert "idempotency_key" in text
    assert "isError" in text
