"""Story #173: lesson text renders as written (brackets plain, --- and code fences)."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

PAGE = Path(__file__).resolve().parent.parent / "docs" / "visual" / "index.html"
SRC = PAGE.read_text()

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node missing")


def _extract(name: str) -> str:
    m = re.search(rf"^function {name}\(.*?^}}", SRC, re.S | re.M)
    if not m:
        m = re.search(rf"^function {name}\([^\n]*\}}\s*$", SRC, re.M)
    assert m, f"function {name} not found in page"
    return m.group(0)


def render(md: str) -> str:
    js = "\n".join(_extract(n) for n in ("esc", "inline", "mdToHtml"))
    js += "\nconsole.log(JSON.stringify(mdToHtml(JSON.parse(process.argv[1]))));"
    out = subprocess.run(["node", "-e", js, json.dumps(md)], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def _math_block() -> str:
    m = re.search(r"function renderMath\(.*?^}", SRC, re.S | re.M)
    assert m
    return m.group(0)


def test_math_delimiters_use_real_backslashes():
    block = _math_block()
    for tok in ('"\\\\("', '"\\\\)"', '"\\\\["', '"\\\\]"'):
        assert tok in block, f"missing {tok}"


def test_plain_brackets_are_never_math_delimiters():
    block = _math_block()
    for bad in ('left: "("', 'left: "["', 'right: ")"', 'right: "]"'):
        assert bad not in block
    assert '"$$"' in block and '"$"' in block
    # a single backslash before ( ) [ ] inside a JS string collapses to a bare bracket
    assert not re.search(r'(?<!\\)\\[()\[\]]', block)


@needs_node
@pytest.mark.parametrize("rule", ["---", "***", "___", "-----", "  ---  "])
def test_horizontal_rule_becomes_hr(rule):
    assert render(f"before\n{rule}\nafter") == "<p>before</p><hr><p>after</p>"


@needs_node
def test_two_dashes_is_not_a_rule():
    assert "<hr>" not in render("--")


@needs_node
def test_fenced_block_becomes_pre_code():
    html = render("intro\n```\nline1\nline2\n```\nafter")
    assert "<pre><code>line1\nline2</code></pre>" in html
    assert "```" not in html
    assert html.startswith("<p>intro</p>") and html.endswith("<p>after</p>")


@needs_node
def test_fence_with_language_word():
    html = render("```python\nx = 1\n```")
    assert "<pre><code>x = 1</code></pre>" in html
    assert "python" not in html


@needs_node
def test_fence_content_is_escaped_and_unformatted():
    html = render("```\n<b>hi</b> **bold** *it* `c`\n- item\n# head\n---\n```")
    assert "&lt;b&gt;hi&lt;/b&gt; **bold** *it* `c`" in html
    assert "<strong>" not in html and "<em>" not in html
    assert "<ul>" not in html and "<h4>" not in html and "<hr>" not in html


@needs_node
def test_fence_keeps_blank_lines_and_indent():
    html = render("```\na\n\n  b\n```")
    assert "<pre><code>a\n\n  b</code></pre>" in html


@needs_node
def test_unclosed_fence_runs_to_end():
    html = render("```\ncode\nmore")
    assert "<pre><code>code\nmore</code></pre>" in html


@needs_node
def test_other_markdown_unchanged():
    html = render("## Title\n\n- a\n- b\n\nText with **bold**, *it* and `code` (as a judge) [see above]")
    assert html == (
        "<h4>Title</h4><ul><li>a</li><li>b</li></ul>"
        "<p>Text with <strong>bold</strong>, <em>it</em> and <code>code</code> (as a judge) [see above]</p>"
    )
