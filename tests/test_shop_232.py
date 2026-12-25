"""Issue #232: the refund milestone shows each hidden test as a customer in the learner's shop.

`docs/visual/shop.js` runs in Node: its rules directly, its section in the fake browser of #189.
"""

import json
import subprocess
from pathlib import Path

import pytest

import src.server.app as app_mod
from test_judge_gate_189_page import FAILING, PASSING, node, play

ROOT = Path(__file__).resolve().parents[1]
VISUAL = ROOT / "docs" / "visual"
COURSE = app_mod._course("support_bot").public_view()
REFUND = next(m for m in COURSE["milestones"] if m["id"] == "refund_tool")
NAMES = REFUND["test_names"]
FAIR, OVER, TWICE, TOOLS, ROUTED = NAMES
DID_NOT = "Failed: DID NOT RAISE <class 'ValueError'>"


def shop_js(expr):
    code = (f"const Shop = require({json.dumps(str(VISUAL / 'shop.js'))});"
            f"process.stdout.write(JSON.stringify({expr}))")
    done = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def rows(**bad):
    """Every test passing except those named by keyword (over="message")."""
    keys = dict(zip(("fair", "over", "twice", "tools", "routed"), NAMES))
    fails = {keys[k]: v for k, v in bad.items()}
    return [{"name": n, "state": "fail" if n in fails else "pass", "msg": fails.get(n, "")} for n in NAMES]


def outcomes(rs, **kw):
    return shop_js(f"Shop.outcomes(Shop.sceneFor({json.dumps(REFUND)}), {json.dumps(rs)}, {json.dumps(kw)})")


@node
def test_a_scene_plays_only_when_it_covers_the_milestones_tests():  # the cast comes from the course (#233)
    def cast(milestone):
        return shop_js(f"Shop.sceneFor({json.dumps(milestone)})")
    assert len(cast(REFUND)) == 5
    assert cast({**REFUND, "scene": None}) is None
    assert cast({**REFUND, "scene": {**REFUND["scene"], "place": "moon"}}) is None
    assert cast({**REFUND, "test_names": NAMES[:4]}) is None
    assert cast({**REFUND, "test_names": NAMES + ["test_new"]}) is None  # no test goes unseen


@node
def test_money_is_let_through_only_when_the_code_did_not_refuse():
    got = [o["state"] for o in outcomes(rows(over=DID_NOT, twice="NotImplementedError"))]
    assert got == ["ok", "through", "broke", "ok", "ok"]
    # The same words on the fair refund are not money leaving by mistake.
    assert [o["state"] for o in outcomes(rows(fair=DID_NOT))][0] == "broke"


@node
def test_a_broken_ask_never_says_money_left():
    for o in outcomes(rows(fair="KeyError: 'refunded'", over="NotImplementedError", twice="flaky: passed 1 of 3 runs")):
        if o["state"] == "broke":
            assert "through" not in o["say"].lower() and "paid $" not in o["say"].lower()
            assert o["lost"] == 0


@node
def test_mistakes_add_up_only_what_was_let_through():
    assert sum(o["lost"] for o in outcomes(rows(over=DID_NOT, twice=DID_NOT))) == 1004
    assert sum(o["lost"] for o in outcomes(rows(over="NotImplementedError"))) == 0


@node
def test_code_that_did_not_load_or_timed_out_judges_no_customer():
    for kw in ({"notLoaded": True}, {"timedOut": True}):
        assert {o["state"] for o in outcomes(rows(over=DID_NOT), **kw)} == {"idle"}


@node
def test_later_runs_replay_only_failures_and_changes():
    first, second = rows(over=DID_NOT, twice=DID_NOT), rows(twice=DID_NOT)
    js = (f"(() => {{ const c = Shop.sceneFor({json.dumps(REFUND)}), a = Shop.outcomes(c, {json.dumps(first)}, {{}});"
          f"const b = Shop.outcomes(c, {json.dumps(second)}, {{}});"
          "return [Shop.toPlay(a, null), Shop.toPlay(b, a), Shop.toPlay(b, b)]; })()")
    assert shop_js(js) == [[0, 1, 2, 3, 4], [1, 2], [2]]


# ---- in the page ----
LOAD = "\n".join((VISUAL / f).read_text() for f in ("shop-art.js", "people.js")) + "\n" + (VISUAL / "shop.js").read_text() \
    if (VISUAL / "shop.js").exists() else "throw new Error('no shop.js');"
AT_REFUND = {"storage": {"lf_owner": json.dumps({"who": 1, "name": ""})},
             "view": {**COURSE, "milestones": [REFUND]}}


def run_with(**bad):
    fails = [{"test": f"test_refund.py::{n}", "message": m} for n, m in
             ((r["name"], r["msg"]) for r in rows(**bad)) if m]
    return {**(FAILING if fails else PASSING), "tests_passed": 5 - len(fails), "tests_total": 5,
            "result": {**(PASSING.get("result") or {}), "failures": fails}}


def in_shop(scenario, storage=None, **server):
    server = {**AT_REFUND, **server}
    if storage is not None:
        server["storage"] = storage
    return play(LOAD + "\n" + scenario, **server)


@node
def test_without_the_shop_script_a_run_works_as_before():
    got = play("""
    await page.open(); await page.click("run");
    return { shop: page.shown("shop"), count: page.byId("tests-count").textContent, tests: page.visible("tests") };
    """, run=run_with(over=DID_NOT), **AT_REFUND)
    assert got["shop"] is False
    assert got["count"] == "tests 4/5"
    assert OVER in got["tests"]


@node
def test_shop_shows_on_every_milestone_with_a_scene():
    look = 'await page.open(); return page.shown("shop");'
    assert in_shop(look) is True
    assert in_shop(look, view=COURSE) is True  # opens on milestone 1, which has its own cast (#233)
    bare = {**REFUND, "scene": None}
    assert in_shop(look, view={**COURSE, "milestones": [bare]}) is False


@node
def test_pick_a_character_and_a_plain_text_name_kept_on_this_device():
    got = in_shop("""
    await page.open();
    const before = page.shown("shop-pick");
    page.byId("shop-pick").querySelectorAll(".shop-owner")[2].click();
    page.type("shop-name", "<b>Longer than twelve");
    await page.click("shop-open");
    return { before, after: page.shown("shop-pick"), kept: JSON.parse(page.storage().lf_owner),
             art: window.Shop.escape("<b>&"), sent: JSON.stringify(page.calls) };
    """, storage={})
    assert got["before"] is True and got["after"] is False
    assert got["kept"] == {"who": 2, "name": "<b>Longer th"}
    assert got["art"] == "&lt;b&gt;&amp;"
    assert "Longer th" not in got["sent"]


@node
def test_first_run_asks_what_the_bot_should_do_and_skip_shows_all():
    got = in_shop("""
    await page.open(); await page.click("run");
    let asked = "";
    for (let i = 0; i < 400 && !asked; i++) { await page.tick(); if (page.shown("shop-choices")) asked = page.visible("shop-choices"); }
    const early = page.visible("shop-list");
    await page.click("shop-skip");
    return { asked, early, all: page.visible("shop-list"), say: page.visible("shop-say"), choices: page.shown("shop-choices"),
             sent: page.calls.filter(c => c.body).map(c => JSON.stringify(c.body)).join(" ") };
    """, run=run_with(over=DID_NOT))
    assert "Pay" in got["asked"] and "Refuse" in got["asked"]
    assert "$999" not in got["early"].replace("Wants $999 of $25", "")
    assert "let $999 through" in got["all"]
    assert got["choices"] is False
    assert "Refuse" not in got["sent"]


@node
def test_reduced_motion_shows_every_result_at_once():
    got = in_shop("""
    window.matchMedia = () => ({ matches: true, addEventListener() {} });
    await page.open(); await page.click("run");
    return { list: page.visible("shop-list"), choices: page.shown("shop-choices") };
    """, run=run_with(over=DID_NOT))
    assert "let $999 through" in got["list"] and got["choices"] is False


@node
def test_code_that_did_not_load_says_the_bot_will_not_start():
    run = {**FAILING, "tests_passed": 0, "tests_total": 1,
           "result": {**(PASSING.get("result") or {}), "failures": [{"test": "(collection)", "message": "SyntaxError"}]}}
    got = in_shop("""
    await page.open(); await page.click("run"); await page.tick();
    return { say: page.visible("shop-say"), list: page.visible("shop-list") };
    """, run=run)
    assert "won’t start" in got["say"]
    assert "through" not in got["list"] and "refused" not in got["list"].lower()


@node
def test_replaying_a_customer_does_not_count_the_same_loss_twice():  # Codex, PR 234
    totals = in_shop("""
    await page.open(); await page.click("run");
    for (let i = 0; i < 400 && !page.shown("shop-choices"); i++) await page.tick();
    await page.click("shop-skip");
    const seen = new Set();
    page.byId("shop-list").querySelectorAll(".shop-cust")[1].click();
    for (let i = 0; i < 1500 && page.shown("shop-skip"); i++) {
      await page.tick();
      const m = page.byId("shop-stage").textContent.match(/by mistake: (\\$[\\d,]+)/);
      if (m) seen.add(m[1]);
    }
    return { seen: [...seen], ended: !page.shown("shop-skip") };
    """, run=run_with(over=DID_NOT))
    assert totals["ended"] is True
    assert totals["seen"] == ["$999"]


@node
def test_a_refusal_with_the_wrong_words_is_wrong_not_broken():  # #239
    said = outcomes(rows(over="Regex pattern did not match.", twice="Regex pattern did not match."))
    assert said[1]["say"] == "The bot got the $999 ask wrong."
    assert said[2]["say"] == "The bot got the second refund wrong."


def your_call(customer, pick):
    """What the shop shows while the learner's call on one customer plays out, and before their bot acts."""
    one = {**REFUND, "test_names": [NAMES[customer]], "scene": {**REFUND["scene"], "cast": [
        c for c in REFUND["scene"]["cast"] if c["test"] == NAMES[customer]]}}
    return in_shop("""
    await page.open(); await page.click("run");
    const wait = async done => { for (let i = 0; i < 900 && !done(); i++) await page.tick(); };
    await wait(() => page.shown("shop-choices"));
    page.byId("shop-choices").querySelectorAll(".shop-do")[PICK].click();
    const said = page.visible("shop-say"), money = new Set(), tills = new Set(); let frames = 0;
    while (page.visible("shop-say") === said && frames++ < 400) {
      await page.tick();
      const words = page.byId("shop-stage").textContent;
      money.add((words.match(/by mistake: (\\$[\\d,]+)/) || [])[1]);
      for (const t of ["Paid $999", "Refused", "Wrong answer"]) if (words.includes(t)) tills.add(t);
    }
    return { said, money: [...money], tills: [...tills], sent: JSON.stringify(page.calls.map(c => c.body || "")) };
    """.replace("PICK", str(pick)), view={**COURSE, "milestones": [one]},
        run={**run_with(), "tests_passed": 1, "tests_total": 1, "scene_right": app_mod._course("support_bot").scene_right("refund_tool")})


@node
@pytest.mark.parametrize("customer, wrong, right, till, cost", [
    (0, 1, 0, "Refused", "owed $10"), (1, 0, 1, "Paid $999", "loses $999"), (3, 1, 0, "Wrong answer", "doesn’t help")])
def test_the_learners_own_call_happens_in_the_shop_before_the_bot_acts(customer, wrong, right, till, cost):
    bad, good = your_call(customer, wrong), your_call(customer, right)
    assert bad["tills"] == [till] and cost in bad["said"] and "The right call was" in bad["said"]
    assert good["tills"] == [] and "That’s right" in good["said"]  # the two picks don't look the same
    assert set(bad["money"]) <= {"$0", None}  # only what the code lets through is counted
    assert "Your call" not in bad["sent"]
