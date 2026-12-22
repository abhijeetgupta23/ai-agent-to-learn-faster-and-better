"""Issue #198, the page itself. The served panel's own script runs in Node against a fake browser
(tests/page_dom_189.js, `server.routes`) with a fake admin API. No markup or wording is assumed
beyond what the issue states; data is told apart by the values the fake API returns."""
# ruff: noqa: F811  (fixtures imported from the other tests are named again as arguments)

import base64
import hashlib
import json
import re
import shutil
import subprocess

import pytest

from test_admin_panel_198 import (  # noqa: F401  (the imported fixtures apply here too)
    PART_IDS, ROOT, TOKEN, _admin_env, _env, _no_tracing_env, events, get, jev, log, model, signed_in,
)
from test_judge_gate_189_page import DOM, _Parser, _tree

PAGE = ROOT / "src" / "server" / "admin.html"
node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
TRACE_ID = "ab" * 16
HOSTILE = "<img src=x onerror=alert(1)>"
ROW = {"trace_id": TRACE_ID, "at": "2026-12-22T11:02:00+00:00", "action": "Ran their code",
       "result": "failed", "ms": 4321, "cost_usd": 0.0123}
STEP = {"name": "input_check", "label": "Safety check 198", "start_ms": 12, "ms": None,
        "outcome": "failed", "reason": "JevError198", "detail": "no key " + HOSTILE,
        "model": None, "cost_usd": None}
LINKS = {"logfire": "https://logfire.example.invalid/q198",
         "langsmith": "https://smith.example.invalid/r198"}


def overview(headline="The tutor is working", state="working", **extra):
    return {"headline": headline, "detail": "Detail line 198.", "last_failure_at": None,
            "spend": {"today_usd": 1.23, "cap_usd": 45.0},
            "parts": [{"id": p, "state": state if p == "safety" else "working", "failed": 0,
                       "fallback": 0, "last_at": "2026-12-22T11:00:00+00:00"} for p in PART_IDS],
            **extra}


def api(over=None, rows=(ROW,), steps=(STEP,), status=200, login=204):
    return [
        ["POST", "/admin/login$", login, None],
        ["POST", "/admin/logout$", 204, None],
        ["GET", "/admin/api/overview$", status, over or overview()],
        ["GET", "/admin/api/requests/[0-9a-f]{32}$", status,
         {**ROW, "steps": list(steps), "links": LINKS}],
        ["GET", "/admin/api/requests$", status, {"requests": list(rows), "next": None}],
    ]


def served(signed=True):
    r = get("/admin", signed_in() if signed else None)
    assert r.status_code == (200 if signed else 401), r.status_code
    return r


def scripts(html):
    return re.findall(r"<script\b[^>]*>(.*?)</script>", html, flags=re.S)


def play(html, scenario, routes):
    parser = _Parser()
    parser.feed(html)
    payload = {"tree": _tree(parser.root), "script": "\n".join(scripts(html)),
               "server": {"routes": routes}, "scenario": scenario}
    done = subprocess.run(["node", str(DOM)], input=json.dumps(payload), capture_output=True,
                          text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def seen(html, routes):
    return play(html, "await page.tick(); await page.tick(); return page.visible();", routes)


def test_the_page_lives_outside_the_public_folder(log):
    assert PAGE.is_file()
    assert not (ROOT / "docs" / "visual" / "admin.html").exists()
    assert get("/visual/admin.html").status_code == 404


def test_the_page_never_writes_data_as_html():
    source = PAGE.read_text(encoding="utf-8")
    code = "\n".join(scripts(source))
    code = re.sub(r"/\*.*?\*/|(?<!:)//[^\n]*", "", code, flags=re.S)
    for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert banned not in code


@pytest.mark.parametrize("signed", [True, False], ids=["panel", "sign-in"])
def test_the_page_is_sized_for_phones_and_its_policy_lets_its_own_script_run(log, signed):
    r = served(signed)
    assert re.search(r'<meta[^>]*name=["\']viewport["\'][^>]*width=device-width', r.text)
    policy = {d.split()[0]: d.split()[1:] for d in
              r.headers["content-security-policy"].split(";") if d.strip()}
    allowed = policy.get("script-src", policy.get("default-src"))
    for tag, body in re.findall(r"(<script\b[^>]*>)(.*?)</script>", r.text, flags=re.S):
        if "src=" in tag or allowed is None:
            continue
        nonce = re.search(r'nonce=["\']([^"\']+)', tag)
        digest = base64.b64encode(hashlib.sha256(body.encode()).digest()).decode()
        assert ("'unsafe-inline'" in allowed or f"'sha256-{digest}'" in allowed
                or (nonce and f"'nonce-{nonce[1]}'" in allowed)), (allowed, tag)


@node
def test_signing_in_posts_the_token_in_the_body_and_never_in_a_url(log):
    calls = play(served(signed=False).text, f"""
    const form = page.document.querySelector("form");
    const input = form.querySelector("input");
    input.value = "{TOKEN}"; input.dispatchEvent(page.event("input"));
    const button = form.querySelector("button");
    button ? button.click() : form.requestSubmit();
    await page.tick(); await page.tick();
    return page.calls;
    """, api())
    [sent] = [c for c in calls if c["url"].endswith("/admin/login")]
    assert sent["method"] == "POST" and sent["body"] == {"token": TOKEN}
    assert not [c for c in calls if TOKEN in c["url"]]


@node
def test_the_top_line_spend_and_recent_requests_are_shown(log):
    text = seen(served().text, api(overview("The tutor is failing at the safety check",
                                            state="failing")))
    for wanted in ("The tutor is failing at the safety check", "Ran their code", "1.23", "45"):
        assert wanted in text, (wanted, text)


@node
def test_each_part_has_a_word_label_for_its_state_not_only_colour(log):
    html = served().text
    texts = [seen(html, api(overview(state=s))) for s in
             ("working", "recovered", "failing", "quiet")]
    assert len(set(texts)) == 4, texts
    for name in ("safety", "teacher", "judge|review", "run", "stor|saved", "page"):
        assert re.search(name, texts[0], flags=re.I), name


@node
def test_opening_a_request_shows_its_steps_as_plain_text_with_both_links(log):
    got = play(served().text, """
    await page.tick();
    const holds = page.document.all().filter(e => e.textContent.includes("Ran their code"));
    holds[holds.length - 1].click();
    await page.tick(); await page.tick();
    return { text: page.visible(), calls: page.calls.map(c => c.url),
             links: page.document.all().filter(e => e.tagName === "A")
                        .map(e => e.href || e.getAttribute("href")) };
    """, api())
    assert [u for u in got["calls"] if u.endswith(f"/admin/api/requests/{TRACE_ID}")]
    for wanted in ("Safety check 198", "JevError198", "no key " + HOSTILE):
        assert wanted in got["text"], (wanted, got["text"])
    assert set(LINKS.values()) <= set(got["links"])


@node
def test_the_list_can_be_filtered_to_failures_and_to_fallbacks(log):
    urls = play(served().text, """
    await page.tick();
    const kinds = ["BUTTON", "INPUT", "A", "OPTION", "LI"];
    const controls = () => page.document.all().filter(e =>
      kinds.includes(e.tagName) || e.getAttribute("role") === "tab");
    for (let i = 0; i < controls().length; i++) {
      const c = controls()[i];
      if (c.tagName !== "OPTION") { c.click(); await page.tick(); }
    }
    for (const s of page.document.all().filter(e => e.tagName === "SELECT"))
      for (const v of ["failed", "fallback"]) {
        s.value = v; s.dispatchEvent(page.event("change")); await page.tick();
      }
    return page.calls.map(c => c.url);
    """, api())
    assert [u for u in urls if "result=failed" in u], urls
    assert [u for u in urls if "result=fallback" in u], urls


@node
def test_loading_empty_and_error_states_each_look_different(log):
    html = served().text
    loading = seen(html, api(status=0))
    empty = seen(html, api(overview("Nobody has used the tutor in the last 24 hours"), rows=()))
    error = seen(html, api(status=500))
    full = seen(html, api())
    assert loading, "something is shown while loading"
    assert len({loading, empty, error, full}) == 4, (loading, empty, error, full)
    assert "Nobody has used the tutor in the last 24 hours" in empty
    assert "Ran their code" not in error
