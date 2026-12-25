"""The standalone SmartUI renderer ships compiled assets; keep its AA guardrails."""

from pathlib import Path
import re

WEB = Path(__file__).resolve().parents[1] / "src/onto_platform/interfaces/web/smart-ui"


def _luminance(color: str) -> float:
    rgb = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
              for v in rgb]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast(foreground: str, background: str) -> float:
    high, low = sorted((_luminance(foreground), _luminance(background)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def test_standalone_tokens_pass_aa_on_smartui_backgrounds():
    css = (WEB / "assets/accessibility.css").read_text()
    tokens = dict(re.findall(r"--([\w-]+):\s*(#[0-9a-fA-F]{6})", css))
    backgrounds = ("#fbf9f4", "#ece8df", "#f6f2e9", "#f3f0e9", "#efe0d8")
    for token in ("muted", "muted-2"):
        for background in backgrounds:
            assert _contrast(tokens[token], background) >= 4.5
    assert _contrast(tokens["clay"], "#efe0d8") >= 4.5


def test_standalone_question_section_is_a_labelled_landmark():
    html = (WEB / "index.html").read_text()
    assert "accessibility.css" in html
    assert "accessibility.js" in html
    script = (WEB / "assets/accessibility.js").read_text()
    assert "question-bar" in script
    assert "业务提问" in script


def test_standalone_inspector_is_a_named_dialog():
    bundle = next((WEB / "assets").glob("index-*.js")).read_text()
    assert 'className:"inspector",role:"dialog"' in bundle
    assert '"aria-label":"关闭编译链路"' in bundle
    script = (WEB / "assets/accessibility.js").read_text()
    assert 'role", next.tagName === "ASIDE"' in script


def test_standalone_identity_popover_is_a_named_dialog():
    bundle = next((WEB / "assets").glob("index-*.js")).read_text()
    assert 'className:"identity-popover",role:"dialog"' in bundle
    assert '"aria-label":"关闭身份与动作权限"' in bundle
    script = (WEB / "assets/accessibility.js").read_text()
    assert ".identity-popover" in script
    assert "关闭身份与动作权限" in script
