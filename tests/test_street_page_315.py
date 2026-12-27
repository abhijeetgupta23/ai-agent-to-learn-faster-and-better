"""The street over HTTP (#315): it stays, it hides what is coming, and the learner's graph grows from it."""

import pytest
from fastapi.testclient import TestClient

import src.server.app as app_mod
import src.server.street as route
from src.agent.guard_in import InputVerdict
from src.harness import ExternalCallError
from src.memory import learner_graph
from src.schemas import StreetSay
from src.server.guards import RateLimiter
from src.server.session_store import MemorySessionStore
from src.street import engine, teacher

ANN = {"user_id": "ann"}
ALL_THREE = [{"id": p} for p in ("house", "greta", "omar")]


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    monkeypatch.setenv("ADAPTIVE_LEARNING_STORE_DIR", str(tmp_path))
    monkeypatch.setattr(app_mod, "STORE", MemorySessionStore())
    for name in ("walk_limiter", "talk_limiter"):
        monkeypatch.setattr(route, name, RateLimiter(max_per_hour=100))
    monkeypatch.setattr(route, "daily_budget_exhausted", lambda: False)
    monkeypatch.setattr(route, "screen_note", lambda text, job: InputVerdict(True, text, None, None, {}))
    monkeypatch.setattr(teacher, "complete_json", lambda *a, **k: StreetSay(say="What does Pip see of Greta?"))


@pytest.fixture
def web():
    return TestClient(app_mod.app)


def day(web, place, desk, want=200, **sets):
    r = web.post("/street/day", json={**ANN, "place": place, "desk": desk, "sets": sets})
    assert r.status_code == want, r.text
    return r.json()


def test_the_street_is_the_same_one_after_leaving_the_page(web):
    web.post("/street/walk", json=ANN)
    day(web, "counter", ALL_THREE)
    seen = web.post("/street/walk", json=ANN).json()
    assert [p["id"] for p in seen["desk"]] == ["house", "greta", "omar"] and seen["days"] == 1 and seen["results"]
    on = web.post("/street/walk", json={**ANN, "place": "backroom"}).json()
    assert [p["id"] for p in on["desk"]] == ["house", "greta", "omar", "nia", "sami"] and not on["results"] and on["days"] == 1


def test_no_place_is_locked(web):
    assert web.post("/street/walk", json={**ANN, "place": "post"}).json()["place"] == "post"
    assert web.post("/street/walk", json={**ANN, "place": "moon"}).status_code == 404


def test_who_looks_in_and_goes_elsewhere_first_starts_with_that_places_own_desk(web):
    web.post("/street/walk", json=ANN)
    seen = web.post("/street/walk", json={**ANN, "place": "backroom"}).json()
    assert [p["id"] for p in seen["desk"]] == ["house", "greta", "omar", "nia", "sami"]


def test_only_the_guest_from_another_place_is_marked(web):
    web.post("/street/walk", json=ANN)
    day(web, "counter", [])
    web.post("/street/walk", json={**ANN, "place": "bank"})
    assert [r["owed"] for r in day(web, "bank", [{"id": "till"}])["results"]] == [True, False, False]


def test_the_page_never_gets_who_is_coming_or_the_idea_before_its_place_is_done(web):
    text = web.post("/street/walk", json=ANN).text
    for c in engine.world().chapters:
        assert c.line not in text and c.name not in text and c.next not in text
        assert not any(engine.moment(m).says in text for m in c.moments)
    done = day(web, "counter", ALL_THREE)
    assert [("line" in p) for p in done["places"]] == [True, False, False, False, False]


def test_a_customer_left_unhappy_turns_up_in_the_next_place(web):
    web.post("/street/walk", json=ANN)
    day(web, "counter", [])
    on = web.post("/street/walk", json={**ANN, "place": "bank"}).json()
    assert on["back"] == ["Greta"]
    first = day(web, "bank", [{"id": "till"}])["results"][0]
    assert first["who"] == "Greta" and first["steps"][0]["text"] == engine.moment("greta-1").back


@pytest.mark.parametrize("desk, sets", [([{"id": "letter"}], {}), ([{"id": "house"}] * 2, {}), ([{"id": "greta", "short": True}], {}), ([], {"guard": "lock"})])
def test_what_this_place_does_not_have_is_refused_and_nothing_changes(web, desk, sets):
    web.post("/street/walk", json=ANN)
    day(web, "counter", desk, 422, **sets)
    assert web.post("/street/walk", json=ANN).json()["days"] == 0


def test_a_day_from_a_tab_that_stayed_behind_is_refused(web):
    web.post("/street/walk", json=ANN)
    web.post("/street/walk", json={**ANN, "place": "bank"})
    day(web, "counter", [], 409)


def test_nobody_without_a_street_can_open_the_shop(web):
    day(web, "counter", [], 404)


def test_the_learners_graph_keeps_what_went_wrong_and_what_cleared_it(web):
    web.post("/street/walk", json=ANN)
    day(web, "counter", [{"id": "house"}])
    wrong = learner_graph.told("ann")
    assert engine.chapter("counter").name in wrong
    day(web, "counter", ALL_THREE)
    assert learner_graph.told("ann") != wrong


def test_the_teacher_speaks_and_the_talk_stays(web):
    web.post("/street/walk", json=ANN)
    assert web.post("/street/teacher", json=ANN).status_code == 409
    day(web, "counter", [])
    assert web.post("/street/teacher", json=ANN).json()["say"] == "What does Pip see of Greta?"
    web.post("/street/teacher", json={**ANN, "text": "nothing at all"})
    assert [t["who"] for t in web.post("/street/walk", json=ANN).json()["talk"]] == ["teacher", "you", "teacher"]


def test_without_a_model_the_story_still_has_a_question(web, monkeypatch):
    def slow(*a, **k):
        raise ExternalCallError("llm:x", 1, True, TimeoutError("slow"))
    monkeypatch.setattr(teacher, "complete_json", slow)
    web.post("/street/walk", json=ANN)
    day(web, "counter", [])
    got = web.post("/street/teacher", json=ANN).json()
    assert got["by"] == "code" and got["say"] == engine.chapter("counter").ask


def test_the_teacher_is_told_what_fell_off_the_desk(web, monkeypatch):
    asked = []
    monkeypatch.setattr(teacher, "complete_json", lambda system, user, *a, **k: asked.append(user) or StreetSay(say="Hm, look again."))
    web.post("/street/walk", json={**ANN, "place": "backroom"})
    day(web, "backroom", [{"id": i} for i in ("house", "greta", "omar", "nia", "sami")])
    web.post("/street/teacher", json=ANN)
    assert "House rules: FELL OFF" in asked[0]


def test_after_a_good_day_the_teacher_is_told_to_close_and_what_is_out_of_date(web, monkeypatch):
    asked = []
    monkeypatch.setattr(teacher, "complete_json", lambda system, user, *a, **k: asked.append(user) or StreetSay(say="Hm, look again."))
    web.post("/street/walk", json=ANN)
    day(web, "counter", [{"id": "house"}])
    web.post("/street/teacher", json=ANN)
    day(web, "counter", ALL_THREE)
    web.post("/street/teacher", json=ANN)
    web.post("/street/teacher", json={**ANN, "text": "Pip can read the talks again"})
    assert ["TODAY WENT RIGHT" in a for a in asked] == [False, False, True]
    assert "YOU, about an earlier day: Hm" in asked[2] and "on the desk):" in asked[2] and "have we met?" not in asked[2]
