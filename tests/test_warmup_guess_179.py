"""
Offline checks for issue #179: guess-first warm-up while the first lesson builds.
Reads docs/visual/index.html only (page-only story). No browser, no network, no LLM.
"""

from __future__ import annotations

import re

from test_visual_accessibility import HTML


def _branch(event: str) -> str:
    """Source of the `if (event === "<event>") { ... }` branch inside dispatch()."""
    m = re.search(rf'if\s*\(\s*event\s*===\s*"{event}"\s*\)\s*\{{', HTML)
    assert m, f"dispatch() has no {event} branch"
    depth, i = 0, m.end() - 1
    for j in range(i, len(HTML)):
        depth += {"{": 1, "}": -1}.get(HTML[j], 0)
        if depth == 0:
            return HTML[m.start() : j + 1]
    raise AssertionError("unbalanced braces")


def _function(name: str) -> str:
    m = re.search(rf"function\s+{name}\s*\(", HTML)
    assert m, f"function {name}() not found"
    i = HTML.index("{", m.end())
    depth = 0
    for j in range(i, len(HTML)):
        depth += {"{": 1, "}": -1}.get(HTML[j], 0)
        if depth == 0:
            return HTML[m.start() : j + 1]
    raise AssertionError("unbalanced braces")


def _warmup_functions() -> str:
    """Every function whose body mentions the warm-up ids (the page's warm-up code)."""
    out = []
    for m in re.finditer(r"function\s+(\w+)\s*\(", HTML):
        src = _function(m.group(1))
        if "warmup" in src and m.group(1) != "dispatch":
            out.append(src)
    return "\n".join(out)


def _warmup_code() -> str:
    return _warmup_functions() + "\n" + _branch("gap")


def test_page_uses_the_agreed_ids_and_class():
    assert "warmup-guess" in HTML
    assert re.search(r"""["'`]warmup["'`]|id=["']?warmup\b""", HTML)
    assert "your-guess" in HTML


def test_gap_event_shows_warmup_inside_the_journey_card():
    gap_and_helpers = _warmup_code()
    assert "warmup" in _branch("gap") or _warmup_functions()
    assert 'getElementById("journey")' in gap_and_helpers or "#journey" in gap_and_helpers


def test_warmup_names_the_topic_with_humanize_concept():
    code = _warmup_code()
    assert "humanizeConcept" in code
    assert "A guess is fine" in code


def test_warmup_has_a_visible_label_one_text_box_and_no_submit_button():
    code = _warmup_code()
    assert re.search(r"<label[^>]*for=[\"']?warmup-guess", code)
    assert re.search(r"<(input|textarea)[^>]*id=[\"']warmup-guess[\"']", code)
    assert 'placeholder="A guess is fine"' in code or "placeholder='A guess is fine'" in code
    assert "<button" not in code and "createElement(\"button\")" not in code
    assert code.count("warmup-guess") >= 1 and len(re.findall(r"<(?:input|textarea)\b", code)) == 1


def test_warmup_is_optional_and_never_blocks_the_lesson():
    art = _branch("artifact")
    assert "showLesson(" in art and "renderLesson(" in _function("showLesson")
    art += _function("showLesson")
    # the lesson is rendered whether or not a guess exists: no early return on an empty box
    assert not re.search(r"if\s*\(\s*!\s*guess[^)]*\)\s*return", art)
    assert "disabled" not in _warmup_code()


def test_guess_shows_above_the_lesson_body_as_plain_text():
    rl = _function("renderLesson")
    art = _branch("artifact")
    both = rl + art + _warmup_functions()
    assert "your-guess" in both
    assert "Your guess: " in both
    # plain text only: set via textContent, never interpolated into innerHTML
    assert "textContent" in both
    for m in re.finditer(r"innerHTML\s*=\s*[^;]*", both):
        assert "guess" not in m.group(0).lower().replace("your-guess", ""), m.group(0)


def test_empty_guess_adds_no_guess_line():
    both = _function("renderLesson") + _branch("artifact") + _warmup_functions()
    assert re.search(r"\.trim\(\)", both), "guess must be trimmed so blank shows nothing"
    assert re.search(r"if\s*\(\s*\w*guess\w*", both, re.I)


def test_warmup_block_is_removed_after_the_lesson_renders():
    art = _branch("artifact")
    helpers = _warmup_functions()
    assert re.search(r"warmup[\s\S]{0,200}\.remove\(\)|\.remove\(\)[\s\S]{0,200}warmup", art + helpers)


def test_guess_is_page_only_not_sent_or_stored():
    for banned in ("fetch(", "localStorage", "sessionStorage", "sendBeacon", "XMLHttpRequest"):
        assert banned not in _warmup_functions(), banned
    start = _function("startSession")
    assert "warmup" not in start.lower()
    assert "guess" not in start.lower()


def test_only_the_kickoff_gets_a_warmup():
    # the warm-up is guarded so a later lesson or teacher reply (no fresh journey card) never gets one
    code = _warmup_code()
    assert re.search(r"getElementById\(\"journey\"\)", code)
    assert "warmup" not in _branch("teacher_turn")
    assert re.search(r"if\s*\(\s*!\s*\w*journey\w*\s*\)\s*return|if\s*\(\s*\w*journey\w*\s*\)|getElementById\(\"warmup\"\)", code)


def test_text_box_is_at_least_44px_tall_and_readable():
    rule = re.search(r"#warmup-guess[^{]*\{([^}]*)\}", HTML)
    assert rule, "no CSS rule for #warmup-guess"
    m = re.search(r"min-height:\s*(\d+)px", rule.group(1))
    assert m and int(m.group(1)) >= 44
    body = rule.group(1)
    assert "width: 100%" in body or "max-width: 100%" in body
    assert "var(--" in body or "color" in body  # theme-aware colours, so light and dark both pass


def test_warmup_does_not_widen_the_page_on_phones():
    css = " ".join(re.findall(r"#warmup[^{]*\{[^}]*\}", HTML))
    assert css
    assert not re.search(r"(?<!min-)width:\s*\d{3,}px", css)
    assert "white-space: nowrap" not in css
