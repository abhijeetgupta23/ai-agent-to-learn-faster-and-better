"""Codex findings on PR 181 (#130): runner ids vs bare test names, and keeping milestone code."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

HTML = (Path(__file__).resolve().parents[1] / "docs" / "visual" / "index.html").read_text(encoding="utf-8")


def _fn(name):
    m = re.search(rf"function {name}\([^)]*\) \{{.*?\n\}}", HTML, re.S) or re.search(rf"function {name}\([^)]*\) \{{[^\n]*\}}", HTML)
    assert m, name
    return m.group(0)


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_runner_ids_map_to_the_bare_names_the_course_lists():
    js = _fn("testName") + "\nconsole.log(JSON.stringify([testName('test_order_status.py::test_lookup'), testName('test_x'), testName('(timeout)')]));"
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == ["test_lookup", "test_x", "(timeout)"]
    body = _fn("runCode") if "function runCode(" in HTML else ""
    run = HTML[HTML.index("async function runCode"):]
    assert "testName(f.test)" in run[:3000]
    del body


def test_code_is_saved_before_each_run_and_offered_on_the_next_milestone():
    run = HTML[HTML.index("async function runCode"):][:3000]
    assert run.index("saveCode()") < run.index("fetch(")
    show = _fn("showMilestone")
    assert "showPrevCode(i)" in show and "savedCode(i) || m.starter_code" in show
    prev = _fn("showPrevCode")
    assert "savedCode(i - 1)" in prev and "textContent" in prev and "innerHTML" not in prev
    assert 'id="prev-code"' in HTML and 'id="prev-code-text"' in HTML


def test_a_load_error_leaves_listed_tests_pending_not_passing():
    """Codex round 2: a "(collection)" failure means no listed test ran."""
    run = HTML[HTML.index("async function runCode"):][:4000]
    assert "runWide" in run
    assert 'state: runWide ? "idle" : "pass"' in run


def test_run_replies_from_a_left_course_or_milestone_are_dropped():
    """Codex round 2: a slow Run must not mark a newly opened course or milestone."""
    run = HTML[HTML.index("async function runCode"):][:4000]
    assert "const gen = runGen;" in run
    assert run.count("if (gen !== runGen) return;") >= 3
    assert "runGen++" in _fn("resetRun")
    assert "resetRun()" in _fn("leaveCourse") and "resetRun()" in _fn("showMilestone")


def test_opening_a_course_cancels_a_pending_lesson_restore():
    """Codex round 3: a slow restore must not replay the old lesson over the course."""
    body = HTML[HTML.index("async function openCourse"):][:2500]
    assert body.index("const gen = ++restoreGen;") < body.index("fetch(")
    assert '["split", "feed"].forEach(id => { document.getElementById(id).hidden = true; });' in body


def test_a_lesson_started_while_the_course_loads_wins():
    """Codex round 4: a late course response must not hide a lesson started meanwhile."""
    body = HTML[HTML.index("async function openCourse"):][:2500]
    check = body.index("if (gen !== restoreGen) { doors.forEach")
    assert check < body.index("courseView = view;") < body.index("courseSession = sid;")
