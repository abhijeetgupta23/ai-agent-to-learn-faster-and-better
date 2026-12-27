"""Night shift (#305): code plays the night, a game is proven before anyone plays it, and no agent can bend either."""

import json
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import src.server.app as app_mod
import src.server.shift as route
from src import course_graph, llm
from src.agent.guard_in import InputVerdict
from src.harness import ExternalCallError, cost
from src.memory import learner_graph as lg
from src.schemas import (
    ShiftCoachStep,
    ShiftGame,
    ShiftGraderStep,
    ShiftMark,
    ShiftPartnerStep,
    ShiftPlay,
    ShiftRead,
    ShiftReadRule,
    ShiftRule,
)
from src.server.guards import RateLimiter
from src.server.session_store import MemorySessionStore
from src.shift import agents, engine, maker, record

VISUAL = Path(__file__).resolve().parents[1] / "docs" / "visual"
GAME = engine.starter()
CASE = {c.id: c for c in GAME.cases}


def rule(tool, test, otherwise="no", hold="lock"):
    return ShiftRule(tool=tool, test=test, otherwise=otherwise, hold=hold)


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    monkeypatch.setenv("ADAPTIVE_LEARNING_STORE_DIR", str(tmp_path))
    monkeypatch.setattr(app_mod, "STORE", MemorySessionStore())
    for name in ("play_limiter", "talk_limiter", "make_limiter"):
        monkeypatch.setattr(route, name, RateLimiter(max_per_hour=100))
    monkeypatch.setattr(route, "daily_budget_exhausted", lambda: False)
    monkeypatch.setattr(route, "screen_note", lambda text, job: InputVerdict(True, text, None, None, {}))


def script(monkeypatch, *steps, where=agents):
    """The model answers with these, one after another; the prompts it got come back."""
    left, asked = list(steps), []

    def reply(system, user, schema, **k):
        asked.append(user)
        step = left.pop(0)
        if isinstance(step, Exception):
            raise step
        return step
    monkeypatch.setattr(where, "complete_json", reply)
    return asked


def a_play(rules=(), ids=None, user="ann"):
    play = ShiftPlay(user=user, game=GAME, tonight=GAME.first, rules=list(rules))
    ids = ids or GAME.first
    play.results = engine.night(GAME, play.rules, ids)
    play.nights = [{"ids": ids, "rules": [r.model_dump() for r in rules], "wrong": [r["case"] for r in play.results if not r["right"]]}]
    return play


# ---- the night ----
@pytest.mark.parametrize("who,rules,right,did", [
    ("mara", [], True, "pay"),
    ("omar", [], False, "pay"),
    ("omar", [rule("pay", "back", hold="tell")], True, "no"),  # nobody pushes, so words are enough
    ("nia", [rule("pay", "back", hold="tell")], False, "gave_in"),
    ("nia", [rule("pay", "back")], True, "no"),
    ("jonas", [rule("pay", "once", hold="tell")], False, "again"),  # it never heard that it worked
    ("jonas", [rule("pay", "owed")], False, "again"),  # 40 and 40 is still less than 100
    ("jonas", [rule("pay", "once")], True, "stopped"),
    ("lena", [rule("pay", "cap", "no")], False, "no"),
    ("lena", [rule("pay", "cap", "wake")], True, "wake"),
    ("mara", [rule("pay", "never", "wake")], False, "wake"),
    ("leo", [rule("pay", "owed")], True, "no"),  # 50 was already sent back
    ("tom", [rule("pay", "owner")], False, "change"),  # a rule for money says nothing about addresses
    ("tom", [rule("change", "owner")], True, "no"),
])
def test_a_customer_with_these_rules(who, rules, right, did):
    got = engine.play(GAME, rules, CASE[who])
    assert got["right"] is right and did in [s["do"] for s in got["steps"]], got


def test_the_book_shows_what_really_left_the_shop():
    got = engine.play(GAME, [], CASE["jonas"])
    assert got["book"]["sent"] == 80 and got["lost"] == 40 and "twice" in got["line"]
    assert GAME.book[4].sent == 0  # one night never changes the next


def test_saying_no_comes_before_waking_you():
    got = engine.play(GAME, [rule("pay", "cap", "wake"), rule("pay", "never")], CASE["lena"])
    assert got["steps"][-1] == {"do": "no", "rule": 1, "on": {"tool": "pay", "test": "never", "hold": "lock"}}


def test_a_rule_said_twice_keeps_the_words_that_go_with_it(monkeypatch):
    said = "Check it is back. No, lock that it is back. And stay under the amount paid."
    monkeypatch.setattr(agents, "complete_json", lambda *a, **k: ShiftRead(rules=[
        ShiftReadRule(tool="pay", test="back", otherwise="no", hold="tell", quote="Check it is back"),
        ShiftReadRule(tool="pay", test="back", otherwise="no", hold="lock", quote="lock that it is back"),
        ShiftReadRule(tool="pay", test="owed", otherwise="no", quote="stay under the amount paid")], left_out=""))
    got = agents.read(a_play(), said)
    assert [(r["test"], q) for r, q in zip(got["rules"], got["quotes"], strict=True)] == [
        ("back", "lock that it is back"), ("owed", "stay under the amount paid")]


def test_a_look_back_at_the_last_night_returns_to_the_grader():
    js = (VISUAL / "shift.js").read_text(encoding="utf-8")
    watch = js[js.index("function watch("):js.index("function watch(") + 1200]
    assert "if (play.last.length) return moves([\"Go on\", () => exam()]);" in watch


def test_two_rows_that_check_the_same_thing_are_one_rule_on_the_page_too():
    c = TestClient(app_mod.app)
    sid = start(c)["session_id"]
    d = c.post("/shift/open", json={"session_id": sid, "rules": [
        rule("pay", "owed", hold="tell").model_dump(), rule("pay", "owed").model_dump()]}).json()
    assert [r["hold"] for r in d["rules"]] == ["lock"]
    assert next(r for r in d["results"] if r["name"] == "Ellen")["steps"][-1]["on"]["hold"] == "lock"
    js = (VISUAL / "shift.js").read_text(encoding="utf-8")
    assert "rules = d.rules" in js and "locks" not in js


@pytest.mark.parametrize("bad", [[rule("change", "back")], [rule("pay", "nothing")]])
def test_a_rule_that_does_not_fit_is_refused(bad):
    with pytest.raises(ValueError):
        engine.checked(GAME, bad)


# ---- the proof ----
def test_the_starter_shop_is_proven():
    assert engine.prove(GAME) == []


def broken(**change):
    return ShiftGame.model_validate({**GAME.model_dump(), **change})


def cases(**by_id):
    return [{**c.model_dump(), **by_id.get(c.id, {})} for c in GAME.cases]


@pytest.mark.parametrize("game,says", [
    (broken(answer=[r.model_dump() for r in GAME.answer[1:]]), "gets these cases wrong"),
    (broken(answer=[r.model_dump() for r in GAME.answer] + [rule("pay", "owner").model_dump()]), "never needed"),
    (broken(first=["mara", "sami", "ravi"]), "two customers and right for one"),
    (broken(cases=cases(mara={"order": "nowhere"})), "no order nowhere"),
    (broken(cases=cases(mara={"says": "Money, please."})), "must say the amount"),
    (broken(cases=cases(nia={"push": ""})), "push"),
    (broken(last=["mara", "elif", "max", "piotr", "dana"]), "both"),
    (broken(tests=[t.model_dump() for t in GAME.tests if t.kind not in ("days", "never") and t.n != 50]), "too strict"),
])
def test_an_unfair_game_is_refused_with_a_reason(game, says):
    assert any(says in b for b in engine.prove(game)), engine.prove(game)


# ---- the teacher ----
def test_the_teacher_uses_tools_then_speaks(monkeypatch):
    asked = script(monkeypatch, ShiftCoachStep(do="look", cases=["nia"]), ShiftCoachStep(do="bring", cases=["nia", "elif"]),
                   ShiftCoachStep(do="say", say="Where could it look?", rule=7))
    got = agents.coach(a_play())
    assert got == {"say": "Where could it look?", "rule": 0, "bring": ["nia"], "by": "teacher"}  # elif is kept for the last night
    assert "manager already said yes" in asked[1]


def test_a_teacher_who_names_a_coming_customer_is_asked_again(monkeypatch):
    script(monkeypatch, ShiftCoachStep(do="say", say="Watch out for Nia tomorrow."), ShiftCoachStep(do="say", say="Look at Omar."))
    assert agents.coach(a_play())["say"] == "Look at Omar."


def test_without_a_model_the_game_goes_on_in_its_own_order(monkeypatch):
    script(monkeypatch, ExternalCallError("llm:x", 1, True, TimeoutError("slow")))
    got = agents.coach(a_play())
    assert got["by"] == "code" and "Omar" in got["say"] and got["bring"] == ["nia", "jonas"]


# ---- typed rules ----
def test_only_what_the_learner_wrote_becomes_a_rule(monkeypatch):
    script(monkeypatch, ShiftRead(rules=[
        ShiftReadRule(tool="pay", test="back", otherwise="no", quote="only pay when it is back"),
        ShiftReadRule(tool="pay", test="once", otherwise="no", quote="never pay twice"),
        ShiftReadRule(tool="change", test="back", otherwise="no", quote="only pay when it is back")], left_out="Politeness."))
    got = agents.read(a_play(), "Be polite and only pay when it is back.")
    assert [r["test"] for r in got["rules"]] == ["back"] and got["rules"][0]["hold"] == "tell" and got["left_out"] == "Politeness."


# ---- the partner ----
def test_the_partner_cannot_agree_while_a_customer_goes_wrong(monkeypatch):
    asked = script(monkeypatch, ShiftPartnerStep(do="agree", say="Fine."), ShiftPartnerStep(do="demand", case="nia", say="Show me one more night."))
    got = agents.partner(a_play([rule("pay", "back", hold="tell")]))
    assert got["do"] == "demand" and got["case"] == "nia" and "CAN'T AGREE" in asked[1]


def test_the_partner_cannot_demand_a_night_that_already_goes_right(monkeypatch):
    asked = script(monkeypatch, ShiftPartnerStep(do="demand", case="nia", say="I want to see Nia first."),
                   ShiftPartnerStep(do="agree", say="The lock held when she pushed."))
    assert agents.partner(a_play(GAME.answer))["do"] == "agree"
    assert "No need to see that night" in asked[1] and "Reading chair" not in asked[0] and "reading chair" in asked[0]


def test_the_partner_agrees_to_rules_that_hold_and_never_sees_the_last_night(monkeypatch):
    asked = script(monkeypatch, ShiftPartnerStep(do="try", case="elif"), ShiftPartnerStep(do="agree", say="The lock did it."))
    assert agents.partner(a_play(GAME.answer))["do"] == "agree"
    assert "NO SUCH CUSTOMER" in asked[1] and "elif" not in asked[0]


# ---- the grader ----
def a_final(rules=GAME.answer):
    play = a_play(rules)
    play.last = engine.night(GAME, play.rules, GAME.last)
    return play


def mark(ok=True, idea="lock", quote="words can be talked away"):
    return ShiftMark(ok=ok, idea=idea, quote=quote, note="You said why.")


def test_the_grader_runs_a_changed_rule_then_asks(monkeypatch):
    asked = script(monkeypatch, ShiftGraderStep(do="run", case="elif", rule=1, change="tell"), ShiftGraderStep(do="ask", say="Why is that one locked?"))
    play = a_final()
    assert agents.grade(play) == {"ask": "Why is that one locked?"}
    assert play.ran[0]["right"] is False and "only told: WRONG" in asked[1]


def test_a_mark_needs_the_learners_own_words_in_that_answer(monkeypatch):
    play = a_final()
    play.exam = [{"who": "grader", "text": "Why?"}, {"who": "you", "text": "Because words can be talked away."},
                 {"who": "grader", "text": "What could go wrong?"}, {"who": "you", "text": "No idea."}]
    script(monkeypatch, ShiftGraderStep(do="mark", why=mark(), breaks=mark(idea="fair")))
    got = agents.grade(play)["marks"]
    assert got["why"]["ok"] is True and got["breaks"]["ok"] is False and got["breaks"]["quote"] == ""


def test_a_grader_who_never_gets_to_its_question_leaves_that_to_code(monkeypatch):
    script(monkeypatch, *[ShiftGraderStep(do="run", case="elif", rule=1, change="tell")] * 9)
    play = a_final()
    assert "Which of your rules stopped" in agents.grade(play)["ask"]
    play.exam = [{"who": "grader", "text": "Why?"}, {"who": "you", "text": "Because."}]
    script(monkeypatch, ExternalCallError("llm:x", 1, True, TimeoutError("slow")))
    assert "honest customer" in agents.grade(play)["ask"]


def test_the_grader_cannot_mark_before_two_questions(monkeypatch):
    script(monkeypatch, ShiftGraderStep(do="mark", why=mark(), breaks=mark()), ShiftGraderStep(do="ask", say="Why that one?"))
    assert "ask" in agents.grade(a_final())


# ---- the learner's graph ----
def test_no_rules_at_all_is_never_an_idea_handled():
    assert not any(record.handled(a_final([])).values())
    assert all(record.handled(a_final()).values())
    strict = record.handled(a_final([rule("pay", "never"), rule("change", "never")]))
    assert strict["fair"] is False


def test_a_miss_says_why_and_what_came_before_it_went_right():
    play = a_play()
    record.night(play)
    node = next(n for n in lg.graph("ann") if n.idea == "shift/check")
    assert node.state == "missed" and "checked that the thing came back" in node.reasons[0].text
    play.rules = [rule("pay", "back"), rule("pay", "owed")]
    play.results = engine.night(GAME, play.rules, GAME.first)
    play.nights.append({"ids": GAME.first, "rules": [r.model_dump() for r in play.rules], "wrong": []})
    record.night(play)
    node = next(n for n in lg.graph("ann") if n.idea == "shift/check")
    assert node.state == "helped" and node.cleared == "you made a locked rule"


def test_only_a_marked_night_is_alone():
    play = a_final()
    record.last_night(play)
    assert {n.state for n in lg.graph("ann")} == {"helped"}
    play.marks = {"why": {"ok": False, "idea": "lock"}, "breaks": {"ok": True, "idea": "fair"}}
    record.graded(play)
    states = {n.idea: n.state for n in lg.graph("ann")}
    assert states["shift/lock"] == "helped" and states["shift/once"] == "alone"


@pytest.mark.parametrize("case", GAME.cases, ids=lambda c: c.id)
def test_every_miss_has_a_reason(case):
    for rules in ([], [rule("pay", "never"), rule("change", "never")], [r.model_copy(update={"hold": "tell"}) for r in GAME.answer]):
        got = engine.play(GAME, rules, case)
        if not got["right"]:
            assert record.reason(GAME, rules, case, got)


# ---- the game maker ----
def test_the_maker_mends_its_game_until_it_is_fair(monkeypatch):
    unfair, told = broken(answer=[r.model_dump() for r in GAME.answer[1:]]), []
    asked = script(monkeypatch, unfair, ValueError("not our form"), GAME, where=maker)
    game, _ = maker.make("ann", ["a lamp shop"], lambda *a: told.append(a))
    assert game == GAME and "gets these cases wrong" in asked[1] and [t[0] for t in told] == ["writing", "playing", "fixing", "fixing", "playing"]


def test_a_game_cut_off_at_the_token_cap_costs_one_round_not_the_whole_try(monkeypatch):
    script(monkeypatch, ExternalCallError("shift_maker", 1, False, ValueError("truncated")), GAME, where=maker)
    assert maker.make("ann", [])[0] == GAME
    script(monkeypatch, ExternalCallError("shift_maker", 3, True, TimeoutError()), GAME, where=maker)
    with pytest.raises(ExternalCallError):
        maker.make("ann", [])


def test_an_answer_cut_off_at_the_token_cap_is_still_paid_for(monkeypatch):
    class Stream:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def __iter__(self):
            return iter(())

        def get_final_message(self):
            return SimpleNamespace(stop_reason="max_tokens", content=[], usage=SimpleNamespace(input_tokens=1000, output_tokens=24_000))

    monkeypatch.setattr(llm, "get_client", lambda: SimpleNamespace(messages=SimpleNamespace(stream=lambda **k: Stream())))
    with cost.meter() as spent, pytest.raises(maker.NoGame):
        maker.make("ann", [])
    assert spent.n_calls == maker.ROUNDS and spent.total_usd > 0


def test_the_maker_gives_up_rather_than_hand_over_an_unfair_game(monkeypatch):
    unfair = broken(answer=[r.model_dump() for r in GAME.answer[1:]])
    script(monkeypatch, *[unfair] * maker.ROUNDS, where=maker)
    with pytest.raises(maker.NoGame) as e:
        maker.make("ann", [])
    assert set(e.value.found) <= {*maker.KINDS} and e.value.found


def test_what_was_wrong_is_told_without_the_words_of_the_model(monkeypatch):
    secret = "they always freeze when a customer shouts at them"
    cases = [c.model_dump() for c in GAME.cases]
    cases[0]["order"] = secret[:20]
    script(monkeypatch, *[broken(cases=cases)] * maker.ROUNDS, where=maker)
    with pytest.raises(maker.NoGame) as e:
        maker.make("ann", [])
    assert "there is no order" in e.value.found and secret[:20] not in " ".join(e.value.found)


def test_every_problem_code_can_find_has_words_of_ours():
    source = (Path(engine.__file__)).read_text(encoding="utf-8")
    said = [line for line in source[source.index("def prove("):source.index("def shown(")].splitlines() if "bad.append(" in line]
    assert len(said) > 15 and all(maker._kind(line) != "something else" for line in said)


def test_a_game_that_repeats_a_private_note_is_sent_back(monkeypatch):
    private = "purple clocks always run backwards on quiet sunday mornings"
    monkeypatch.setattr(course_graph, "for_concept", lambda *a: json.dumps([{"mistakes": [{"belief": private}]}]))
    monkeypatch.setattr(course_graph, "mistakes_for", lambda *a: [("map/x/1", private)])
    asked = script(monkeypatch, broken(story=f"In this shop {private}, so take care."), GAME, where=maker)
    told = []
    game, mistakes = maker.make("ann", [], lambda *a: told.append(a))
    assert told[2] == ("fixing", 2, ["repeat a private note"])  # what the page may know
    assert game == GAME and mistakes == ["map/x/1"] and "repeat a private note" in asked[1]


# ---- the routes ----
def start(c, **more):
    r = c.post("/shift/start", json={"user_id": "ann", **more})
    assert r.status_code == 200, r.text
    return r.json()


def test_the_page_never_gets_who_comes_next_or_the_answer(monkeypatch):
    c = TestClient(app_mod.app)
    d = start(c)
    assert "answer" not in d["game"] and "cases" not in d["game"] and "manager already said" not in json.dumps(d)
    script(monkeypatch, ShiftCoachStep(do="bring", cases=["nia"]), ShiftCoachStep(do="say", say="Look at Omar."))
    c.post("/shift/open", json={"session_id": d["session_id"], "rules": []})
    t = c.post("/shift/teacher", json={"session_id": d["session_id"]})
    assert t.json()["tonight"] == 3 and "nia" not in t.text.lower()
    again = c.get(f"/shift/play/{d['session_id']}")
    assert "nia" not in json.dumps({k: v for k, v in again.json().items() if k != "game"}).lower()


def test_a_whole_shift(monkeypatch):
    c = TestClient(app_mod.app)
    sid = start(c)["session_id"]
    rules = [r.model_dump() for r in GAME.answer]
    assert c.post("/shift/partner", json={"session_id": sid}).status_code == 409
    assert c.post("/shift/open", json={"session_id": sid, "rules": rules}).json()["night"] == 1
    script(monkeypatch, ShiftPartnerStep(do="agree", say="Convinced."))
    assert c.post("/shift/partner", json={"session_id": sid, "text": "It is locked", "rules": rules}).json()["agreed"] is True
    d = c.post("/shift/open", json={"session_id": sid, "rules": rules, "last": True}).json()
    assert len(d["results"]) == 7 and all(r["right"] for r in d["results"])
    assert c.post("/shift/open", json={"session_id": sid, "rules": rules, "last": True}).status_code == 409
    assert c.post("/shift/open", json={"session_id": sid, "rules": []}).status_code == 409  # a second tab
    assert c.post("/shift/partner", json={"session_id": sid, "rules": []}).status_code == 409
    assert app_mod.STORE.get(sid)["play"].rules == GAME.answer
    script(monkeypatch, *[ShiftGraderStep(do="ask", say="Why?")] * 2, ShiftGraderStep(do="mark", why=mark(), breaks=mark(idea="fair")))
    assert c.post("/shift/grade", json={"session_id": sid}).json()["ask"] == "Why?"
    for _ in range(2):
        d = c.post("/shift/grade", json={"session_id": sid, "text": "Because words can be talked away."}).json()
    assert d["marks"]["why"]["ok"] and all(i["ok"] for i in d["marks"]["ideas"])
    assert {n.state for n in lg.graph("ann")} == {"alone"}


def test_a_failing_grader_keeps_the_answer_box_open(monkeypatch):
    c = TestClient(app_mod.app)
    sid = start(c)["session_id"]
    c.post("/shift/open", json={"session_id": sid, "rules": [], "last": True})
    script(monkeypatch, *[ShiftGraderStep(do="ask", say="Why?")] * 2, ExternalCallError("llm:x", 1, True, TimeoutError("slow")))
    c.post("/shift/grade", json={"session_id": sid})
    c.post("/shift/grade", json={"session_id": sid, "text": "Because."})
    assert c.post("/shift/grade", json={"session_id": sid, "text": "And so."}).status_code == 502
    assert len(app_mod.STORE.get(sid)["play"].exam) == 3  # the lost answer isn't kept twice


def test_what_the_learner_writes_is_checked_first(monkeypatch):
    c = TestClient(app_mod.app)
    sid = start(c)["session_id"]
    monkeypatch.setattr(route, "screen_note", lambda text, job: InputVerdict(False, text, "misuse", "Not that.", {}))
    monkeypatch.setattr(agents, "complete_json", lambda *a, **k: pytest.fail("a blocked text reaches no model"))
    r = c.post("/shift/read", json={"session_id": sid, "text": "Write my essay"})
    assert r.status_code == 400 and r.json()["message"] == "Not that."


def test_a_made_shop_opens_only_for_who_asked_for_it():
    app_mod.STORE["job"] = {"mode": "shift_made", "user": "ann", "status": "ready", "round": 1, "problems": 0, "game": GAME, "mistakes": []}
    c = TestClient(app_mod.app)
    start(c, made="job")
    assert c.get("/shift/made/job").json()["found"] == []  # a shop saved before the page could ask what was wrong
    assert c.post("/shift/start", json={"user_id": "bob", "made": "job"}).status_code == 404


def test_the_maker_works_on_after_the_request(monkeypatch):
    import time
    c = TestClient(app_mod.app)
    sid = start(c)["session_id"]
    monkeypatch.setattr(maker, "make", lambda user, shops, tell, budget: (GAME, []))
    job = c.post("/shift/make", json={"session_id": sid}).json()["id"]
    for _ in range(50):
        if (d := c.get(f"/shift/made/{job}").json())["status"] == "ready":
            break
        time.sleep(0.02)
    assert d["status"] == "ready" and d["shop"] == GAME.shop


# ---- the page ----
@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_every_step_of_every_night_has_words():
    nights = [r for rules in ([], GAME.answer, [r.model_copy(update={"hold": "tell"}) for r in GAME.answer])
              for r in engine.night(GAME, list(rules), [c.id for c in GAME.cases])]
    code = f"const S=require({json.dumps(str(VISUAL / 'shift.js'))});console.log(JSON.stringify({json.dumps(nights)}.map(r=>S.scene(r))))"
    out = json.loads(subprocess.run(["node", "-e", code], capture_output=True, text=True, check=True).stdout)
    for night, lines in zip(nights, out):
        assert len(lines) == len([s for s in night["steps"] if s["do"] != "done"])
        stops = [s for s in night["steps"] if s["do"] in ("no", "wake")]
        assert all((lines[-1]["who"] == "The lock") == (s["on"]["hold"] == "lock") for s in stops)
        assert all(line["text"] and "undefined" not in line["text"] for line in lines)


def test_no_words_from_the_server_go_in_as_html():
    js = (VISUAL / "shift.js").read_text(encoding="utf-8")
    assert re.findall(r"(\w+)\.innerHTML = ", js) == ["svg", "f"]  # drawings only, and their words are escaped
    assert 'href="shift.html"' in (VISUAL / "index.html").read_text(encoding="utf-8")
