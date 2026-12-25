"""Issue #233: every milestone brings its own scene, and a course that forgets one doesn't load."""

import json
import shutil
from pathlib import Path

import pytest

import src.server.app as app_mod
from src.course import CourseError, load_course
from test_course_door_130 import client, hdr, make_session, _env  # noqa: F401  (the fixture stubs the runner)
from test_judge_gate_189_page import PASSING, node
from test_shop_232 import DID_NOT, in_shop, shop_js

SAMPLE = Path(__file__).resolve().parents[1] / "courses" / "support_bot"
VIEW = app_mod._course("support_bot").public_view()
ORDER = VIEW["milestones"][0]


def edited(tmp_path, change):
    dest = tmp_path / "course"
    shutil.copytree(SAMPLE, dest)
    data = json.loads((dest / "course.json").read_text())
    change(data["milestones"][1])
    (dest / "course.json").write_text(json.dumps(data))
    return dest


@pytest.mark.parametrize("change, says", [
    (lambda m: m.pop("scene"), "no scene"),
    (lambda m: m["scene"]["cast"].pop(), "test_tools_are_not_keyword_routed"),
    (lambda m: m["scene"]["cast"][0].update(test="test_ghost"), "test_ghost"),
    (lambda m: m["scene"]["cast"].append(m["scene"]["cast"][0]), "test_refund_within_policy_succeeds"),
])
def test_a_course_with_a_missing_or_wrong_scene_does_not_load(tmp_path, change, says):
    with pytest.raises(CourseError) as err:
        load_course(edited(tmp_path, change))
    assert "refund_tool" in str(err.value) and says in str(err.value)


@pytest.mark.parametrize("change", [
    lambda c: c.update(through="The bot let $10 through."),  # a fair refund can't be let through by mistake
    lambda c: c.pop("amount"),  # money moves, so the scene needs to know how much
    lambda c: c.update(who=9),
    lambda c: c.update(options=["Pay"]),
    lambda c: c.update(right=2),
    lambda c: c.update(ask="x" * 200),  # would run out of its bubble
])
def test_a_cast_member_that_cannot_be_played_is_refused(tmp_path, change):
    with pytest.raises(CourseError, match="scene"):
        load_course(edited(tmp_path, lambda m: change(m["scene"]["cast"][0])))


def test_every_milestone_of_the_sample_course_has_a_scene_for_each_test():
    for m in VIEW["milestones"]:
        assert sorted(c["test"] for c in m["scene"]["cast"]) == sorted(m["test_names"])


def test_the_right_choices_stay_on_the_server_until_a_run():
    for m in VIEW["milestones"]:
        assert all("right" not in c for c in m["scene"]["cast"])


def test_a_run_brings_the_right_choices():
    sid = make_session()
    r = client().post(f"/agent/sessions/{sid}/action", headers=hdr(), json={
        "action": "run", "course_id": "support_bot", "milestone_id": "order_status_tool", "code": "x = 1"})
    assert r.json()["scene_right"]["test_unknown_order_gives_a_clear_error"] == 1
    right = app_mod._course("support_bot").scene_right("refund_tool")
    assert right["test_refund_over_order_total_is_refused"] == 1
    assert right["test_refund_within_policy_succeeds"] == 0


@node
def test_an_order_that_does_not_exist_is_made_up_only_when_the_code_did_not_refuse():
    names = ORDER["test_names"]
    def said(msg):
        rs = [{"name": n, "state": "fail" if "unknown" in n else "pass", "msg": msg if "unknown" in n else ""} for n in names]
        got = shop_js(f"Shop.outcomes(Shop.sceneFor({json.dumps(ORDER)}), {json.dumps(rs)}, {{}})")
        return got[names.index("test_unknown_order_gives_a_clear_error")]
    assert said(DID_NOT)["state"] == "through" and said(DID_NOT)["lost"] == 0  # no money in this scene
    assert said("KeyError: '9999'")["state"] == "broke"


@node
def test_the_money_sign_shows_only_where_money_moves():
    look = 'await page.open(); return page.byId("shop-stage").textContent;'
    assert "by mistake" in in_shop(look)
    assert "by mistake" not in in_shop(look, view=VIEW)


@node
def test_words_from_a_course_are_shown_as_plain_text():
    cast = [{**c, "ask": "<b>hi</b>", "fact": "<i>x</i>"} for c in ORDER["scene"]["cast"]]
    view = {**VIEW, "milestones": [{**ORDER, "scene": {"place": "shop", "cast": cast}}]}
    drawn = in_shop("""
    await page.open(); await page.click("run");
    for (let i = 0; i < 400 && !page.shown("shop-choices"); i++) await page.tick();
    return Shop.bubbleFor(["<b>hi</b>", "<i>x</i>"]);
    """, view=view)
    assert "<b>" not in drawn and "<i>" not in drawn and "&lt;b&gt;" in drawn


@node
def test_the_tills_words_are_shown_as_plain_text():  # Codex, PR 241
    cast = [{**c, "till": "<b>gone</b>"} for c in ORDER["scene"]["cast"]]
    view = {**VIEW, "milestones": [{**ORDER, "scene": {"place": "shop", "cast": cast}}]}
    passed = {**PASSING, "tests_passed": 3, "tests_total": 3,
              "result": {**(PASSING.get("result") or {}), "failures": []}}
    seen = in_shop("""
    await page.open(); await page.click("run");
    for (let i = 0; i < 400 && !page.shown("shop-choices"); i++) await page.tick();
    page.byId("shop-choices").querySelectorAll("button")[0].click();
    let drawn = "";
    for (let i = 0; i < 400 && !drawn.includes("gone"); i++) { await page.tick(); drawn = page.byId("shop-stage").textContent; }
    return drawn;
    """, view=view, run=passed)
    assert "&lt;b&gt;gone" in seen
