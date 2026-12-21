"""
Offline checks for issue #171: each browser gets its own learner id.
Reads docs/visual/index.html only. The visitorId() function is pulled out of the
page source and run in node with a fake localStorage / crypto. No network, no LLM.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

from test_visual_accessibility import HTML


def _function_source(name: str) -> str:
    m = re.search(rf"function\s+{name}\s*\(", HTML)
    assert m, f"function {name}() not found in the page"
    i = HTML.index("{", m.end())
    depth = 0
    for j in range(i, len(HTML)):
        depth += {"{": 1, "}": -1}.get(HTML[j], 0)
        if depth == 0:
            return HTML[m.start() : j + 1]
    raise AssertionError(f"unbalanced braces in {name}()")


def _run_node(body: str) -> dict:
    if not shutil.which("node"):
        pytest.skip("node not installed")
    key = re.search(r"const\s+LEARNER_KEY\s*=\s*[^;\n]+;?", HTML)
    assert key, "const LEARNER_KEY not found"
    prelude = """
const crypto = require('crypto').webcrypto;
let store = {};
let THROW = false;
const localStorage = {
  getItem(k){ if (THROW) throw new Error('blocked'); return k in store ? store[k] : null; },
  setItem(k,v){ if (THROW) throw new Error('blocked'); store[k] = String(v); },
};
"""
    script = prelude + key.group(0) + "\n" + _function_source("visitorId") + "\n" + body
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_page_has_no_hardcoded_learner_id():
    assert 'value="alice"' not in HTML
    assert '"alice"' not in HTML and "'alice'" not in HTML


def test_learner_key_constant_is_lf_learner_id():
    assert re.search(r'const\s+LEARNER_KEY\s*=\s*"lf_learner_id"', HTML)


def test_visitor_id_creates_and_stores_a_random_hex_id():
    r = _run_node(
        "const a = visitorId(); const b = visitorId();"
        "console.log(JSON.stringify({a, b, stored: store[LEARNER_KEY]}));"
    )
    assert re.fullmatch(r"learner-[0-9a-f]{16}", r["a"])
    assert r["stored"] == r["a"]
    assert r["b"] == r["a"]  # second call keeps the same id


def test_visitor_id_returns_the_stored_id():
    r = _run_node(
        "store[LEARNER_KEY] = 'learner-0123456789abcdef';"
        "console.log(JSON.stringify({a: visitorId()}));"
    )
    assert r["a"] == "learner-0123456789abcdef"


def test_visitor_id_differs_between_fresh_browsers():
    r = _run_node(
        "const a = visitorId(); store = {}; const b = visitorId();"
        "console.log(JSON.stringify({a, b}));"
    )
    assert r["a"] != r["b"]


def test_visitor_id_survives_blocked_local_storage():
    r = _run_node(
        "THROW = true; const a = visitorId();"
        "console.log(JSON.stringify({a}));"
    )
    assert re.fullmatch(r"learner-[0-9a-f]{16}", r["a"])


def test_normal_start_sends_visitor_id():
    src = _function_source("startSession")
    assert "visitorId()" in src
    assert 'getElementById("user")' not in src


def test_demo_uses_its_own_id_and_never_changes_the_visitor_id():
    start = _function_source("startSession")
    feat = _function_source("runFeatured")
    # the demo's own id is sent when a seed is pending
    assert "pendingSeed" in start and "user_id" in start
    assert re.search(r"demo|FEATURED|user_id", feat)
    # the demo path must not overwrite the stored visitor id or a shared user field
    assert "LEARNER_KEY" not in feat
    assert "localStorage" not in feat
    assert 'getElementById("user")' not in feat
    # the normal id is only ever written inside visitorId()
    # the learner id key is written only inside visitorId()
    assert HTML.count("LEARNER_KEY") == 1 + _function_source("visitorId").count("LEARNER_KEY")
