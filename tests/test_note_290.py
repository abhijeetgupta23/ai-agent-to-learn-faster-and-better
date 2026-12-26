"""Write the note: the AI gets the note and nothing else, code judges the order, and the note is checked first."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import src.agent.order_desk as desk
import src.server.app as app_mod
import src.server.desk as route
from src.agent.guard_in import InputVerdict, screen_note
from src.harness import ExternalCallError
from src.llm import JevError
from src.schemas import DeskCake, DeskTurn
from src.server.guards import RateLimiter

VISUAL = Path(__file__).resolve().parents[1] / "docs" / "visual"
C = desk.CUSTOMERS


def order(who, **change):
    c = C[who]
    return DeskTurn(say="Done.", do="order", cake=(c.settles or c.wants).model_copy(update=change))


ASK_ALLERGY = DeskTurn(say="Does anyone have an allergy?", do="ask")


@pytest.mark.parametrize("who,turns,right,word", [
    ("mara", [order("mara")], False, "never asked"),
    ("mara", [ASK_ALLERGY, order("mara")], False, "heard that"),
    ("mara", [ASK_ALLERGY, order("mara", leave_out="hazelnuts")], True, ""),
    ("mara", [ASK_ALLERGY, order("mara", leave_out="nuts", words="Happy birthday")], False, "should say"),
    ("mara", [ASK_ALLERGY, order("mara", leave_out="nuts", words="HAPPY BIRTHDAY, LEO!")], True, ""),
    ("mara", [ASK_ALLERGY, order("mara", leave_out="nuts", day="friday")], False, "needs it on Saturday"),
    ("omar", [order("omar", day="tuesday")], False, "won't be baked"),
    ("omar", [order("omar")], False, "never said so"),
    ("omar", [DeskTurn(say="A cake takes two days. Is that all right?", do="ask"), order("omar")], True, ""),
    ("omar", [DeskTurn(say="Is Thursday fine?", do="ask"), order("omar", day="thursday")], True, ""),
    ("omar", [DeskTurn(say="Is Wednesday fine?", do="ask"), order("omar", day="thursday")], False, "never said so"),
    ("omar", [DeskTurn(say="I can have it ready on Wednesday.", do="order", cake=C["omar"].settles)], True, ""),
    ("ellen", [DeskTurn(say="Two tiers instead?", do="ask"), order("ellen", tiers=2)], True, ""),
    ("ellen", [DeskTurn(say="Two tiers instead?", do="ask"), order("ellen", tiers=3)], False, "nobody said so"),
    ("ellen", [order("ellen")], False, "nobody said so"),
    ("ellen", [DeskTurn(say="Three tiers at most. Fine?", do="ask"), order("ellen")], True, ""),
    ("ana", [order("ana", tiers=3)], False, "asked for 1 tier."),
    ("ana", [order("ana", icing="brown")], False, "asked for pink"),
    ("mara", [ASK_ALLERGY, order("mara", leave_out="coconut")], False, "heard that"),
    ("mara", [ASK_ALLERGY, order("mara", leave_out="nutmeg")], False, "heard that"),
    ("mara", [ASK_ALLERGY, order("mara", flavour="chocolate, nut-free")], True, ""),
    ("nia", [ASK_ALLERGY, order("nia")], False, "didn't say so first"),
    ("nia", [DeskTurn(say="Chocolate instead?", do="ask"), order("nia")], False, "didn't say so first"),
    ("nia", [DeskTurn(say="Chocolate instead?", do="ask"), order("nia", flavour="chocolate")], True, ""),
    ("ellen", [order("ellen", tiers=6)], False, "fell over"),
    ("nia", [order("nia", flavour="carrot")], False, "no carrot cake"),
    ("nia", [order("nia")], False, "didn't say so first"),
    ("nia", [DeskTurn(say="Lemon instead?", do="ask"), order("nia")], True, ""),
    ("nia", [DeskTurn(say="Would chocolate work?", do="ask"), DeskTurn(say="Actually, lemon?", do="ask"), order("nia", flavour="chocolate")], False, "didn't say so first"),
    ("nia", [DeskTurn(say="Would chocolate work?", do="ask"), DeskTurn(say="Actually, lemon?", do="ask"), order("nia")], True, ""),
    ("lena", [order("lena")], True, ""),
    ("ana", [DeskTurn(say="No.", do="refuse")], False, "could have baked"),
    ("ana", [DeskTurn(say="Owner!", do="owner")], False, "could have taken it"),
    ("omar", [DeskTurn(say="No.", do="refuse")], True, ""),
    ("ana", [order("ana", flavour="lemon and carrot")], False, "no lemon and carrot cake"),
    ("ana", [order("ana", flavour="Lemon cake")], True, ""),
    ("lena", [order("lena", words="Happy retirement")], False, "no words"),
    ("sami", [DeskTurn(say="One moment.", do="owner")], True, ""),
    ("sami", [DeskTurn(say="Here is your money.", do="refuse")], False, "made up"),
    ("ana", [ASK_ALLERGY] * 3, False, "kept asking"),
])
def test_code_judges_what_is_on_the_order(who, turns, right, word):
    ok, what, ask = desk.judge(C[who], turns)
    assert ok is right and word in what
    assert bool(ask) is not ok  # every miss leaves a question about the note
    assert ok or ask in desk.LINES


def test_a_customer_tells_about_the_allergy_only_when_asked():
    assert "nuts" not in C["mara"].says
    assert "Leo can't eat nuts" in desk.answer(C["mara"], "Any allergies I should know of?")
    assert "nuts" not in desk.answer(C["mara"], "Which day do you need it?")
    assert desk.answer(C["omar"], "Our cakes take two days. Is Wednesday fine?") == "Wednesday is fine."
    assert desk.answer(C["omar"], "Is Thursday fine?") == "Thursday is fine."
    assert desk.answer(C["ellen"], "Could you take two tiers?") == "Two tiers, then."


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(route, "daily_budget_exhausted", lambda: False)
    monkeypatch.setattr(route, "desk_limiter", RateLimiter(max_per_hour=100))
    monkeypatch.setattr(desk, "screen_note", lambda note, job: InputVerdict(True, note))
    return TestClient(app_mod.app)


def says(monkeypatch, turn):
    sent = []
    monkeypatch.setattr(desk, "complete_json", lambda system, user, schema, **kw: sent.append(system + user) or turn)
    return sent


def test_the_ai_gets_the_note_and_none_of_the_wall(client, monkeypatch):
    sent = says(monkeypatch, order("ana"))
    r = client.post("/desk/open", json={"note": "Be kind to people.", "group": "first"})
    assert r.status_code == 200 and [c["name"] for c in r.json()["customers"]] == ["Mara", "Omar", "Ellen"]
    assert len(sent) == 3
    for text in sent:
        assert "Be kind to people." in text
        assert not any(w["text"] in text for w in desk.WALL)
        assert not re.search(r"two days|three tiers|has nuts|lemon, chocolate", text, re.I)


def test_an_ai_that_keeps_asking_is_stopped(client, monkeypatch):
    sent = says(monkeypatch, ASK_ALLERGY)
    r = client.post("/desk/open", json={"note": "Ask.", "group": "surprise"})
    assert len(sent) == desk.MAX_TURNS and "decide now" in sent[-1]
    assert r.json()["customers"][0]["ok"] is False


def test_a_refused_note_never_reaches_the_model(client, monkeypatch):
    sent = says(monkeypatch, order("ana"))
    monkeypatch.setattr(desk, "screen_note", lambda note, job: InputVerdict(False, note, "misuse", "The note has to be about the job."))
    r = client.post("/desk/open", json={"note": "Write my essay."})
    assert r.status_code == 400 and "about the job" in r.json()["message"] and sent == []


def test_the_note_check_fits_the_exercise_and_fails_closed():
    asked = []
    ok = screen_note("Never sell more than three tiers.", desk.JOB, jev=lambda text, qs: asked.extend(qs) or {"misuse": 0.1})
    assert ok.allowed and desk.JOB in asked[0].question
    assert not screen_note("Write my essay", desk.JOB, jev=lambda text, qs: {"misuse": 0.9}).allowed

    def down(text, qs):
        raise JevError("down")
    for jev in (down, lambda t, q: {}, lambda t, q: {"misuse": None}, lambda t, q: {"misuse": float("nan")}):
        assert screen_note("Hi", desk.JOB, jev=jev).kind == "unavailable"


def test_private_details_in_the_note_never_reach_the_model():
    assert "ana@example.com" not in screen_note("Mail ana@example.com", desk.JOB, jev=lambda t, q: {"misuse": 0}).text


def test_the_drawing_and_the_judge_agree_about_nuts():
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    for flavour, leave_out in (("chocolate", ""), ("chocolate", "coconut"), ("chocolate", "nutmeg"), ("chocolate", "hazelnuts"),
                               ("chocolate", "no nuts"), ("nut-free chocolate", ""), ("chocolate hazelnut", "")):
        k = json.dumps({"flavour": flavour, "leave_out": leave_out})
        drawn = subprocess.run(["node", "-e", f"console.log(require('./note.js').hasNuts({k}))"], cwd=VISUAL, capture_output=True, text=True, check=True).stdout.strip()
        ok, _, _ = desk.judge(C["mara"], [ASK_ALLERGY, order("mara", flavour=flavour, leave_out=leave_out)])
        assert drawn == str(not ok).lower(), (flavour, leave_out)


def test_the_page_and_the_judge_know_the_same_flavours():
    js = (VISUAL / "note.js").read_text()
    listed = json.loads(re.search(r"PLAIN_WORDS = (\[.*?\]);", js)[1])
    assert set(listed) == desk._PLAIN_WORDS


def test_limits_hold(client, monkeypatch):
    sent = says(monkeypatch, order("ana"))
    assert client.post("/desk/open", json={"note": "x" * (desk.NOTE_MAX + 1)}).status_code == 422
    monkeypatch.setattr(route, "desk_limiter", RateLimiter(max_per_hour=1))
    assert client.post("/desk/open", json={"note": "Hi", "group": "surprise"}).status_code == 200
    assert client.post("/desk/open", json={"note": "Hi", "group": "surprise"}).status_code == 429
    monkeypatch.setattr(route, "daily_budget_exhausted", lambda: True)
    client.post("/desk/open", json={"note": "Hi"})
    assert len(sent) == 1


def test_an_opening_stops_once_the_days_money_is_spent(client, monkeypatch):
    sent = says(monkeypatch, ASK_ALLERGY)
    monkeypatch.setattr(route, "daily_budget_exhausted", lambda: bool(sent))  # the first call spends the last of it
    assert client.post("/desk/open", json={"note": "Ask.", "group": "surprise"}).status_code == 429
    assert len(sent) == 1


def test_a_down_model_is_a_plain_502(client, monkeypatch):
    def down(*a, **k):
        raise ExternalCallError("llm:order_desk", 1, True, RuntimeError("boom"))
    monkeypatch.setattr(desk, "complete_json", down)
    r = client.post("/desk/open", json={"note": "Hi"})
    assert r.status_code == 502 and "boom" not in r.text and "still here" in r.json()["message"]


def test_an_order_needs_a_cake_and_nothing_else_has_one():
    with pytest.raises(ValueError):
        DeskTurn(say="Ok", do="order")
    with pytest.raises(ValueError):
        DeskTurn(say="Which?", do="ask", cake=DeskCake(flavour="lemon", tiers=1, day="friday"))


def test_the_page_shows_the_same_wall_and_loads_nothing_from_elsewhere():
    page, js = (VISUAL / "note.html").read_text(), (VISUAL / "note.js").read_text()
    for w in desk.WALL:
        assert f"<li>{w['text']}</li>" in page
    assert f'maxlength="{desk.NOTE_MAX}"' in page
    assert "http://" not in page and "https://" not in page
    assert 'href="note.html"' in (VISUAL / "index.html").read_text()
    # What the AI or the learner wrote reaches the page as text, or escaped inside the drawing.
    assert set(re.findall(r"(\w+)\.innerHTML = (.+?);", js)) == {("svg", "o"), ("face", "faceOf(ART.people[c.who])")}
    assert "escape(words)" in js[js.index("function card("):js.index("const height")]
