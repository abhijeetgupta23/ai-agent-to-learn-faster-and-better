"""The private course map: only the owner can add one, the tutor reads one room of it, and no page gets its words.

Every map here is invented. The real one is never in this public repo."""
# ruff: noqa: F811  (fixtures imported from other tests are named again as arguments)

import json
import re

import pytest

import src.agent.lab_tutor as lab
import src.server.app as app_mod
from src.memory.store import MemoryStore
from src import course_graph
from src.schemas import LabTurn

from test_admin_panel_198 import (  # noqa: F401
    _admin_env, _env, _no_tracing_env, client as site, events, hdr, jev, log, mod, model, panel, signed_in, store, traces, tracing,
)
from test_admin_panel_198_page import api, node, overview, play, served  # noqa: F401
from test_lab import body

SECRET = "Purple teapots always roll uphill when nobody is counting them"
HOW = "Count the teapots twice and roll one back down yourself"
MAP = {
    "id": "reinforcement-learning", "name": "Teapots", "made": "2026-01-01", "private": "an extra field is dropped",
    "topics": [
        {"id": "teapot", "name": "Teapots", "idea": "A teapot is round.", "rooms": ["pay"], "icon": "x",
         "why_it_matters": {"text": "Teapots cost a small fortune to replace each spring.", "source": "x", "status": "seen"},
         "how": {"teach": "Hide one teapot and let them look for it slowly.", "build": "A shelf.", "status": "guess"}, "needs": ["kettle"],
         "mistakes": [{"id": "uphill", "belief": SECRET, "goes_wrong": "They roll down.", "ask": "Which way?", "caught_by": HOW, "source": None}]},
        {"id": "kettle", "name": "Kettles", "idea": "A kettle is loud.", "rooms": ["edge"], "mistakes": []},
    ],
}


@pytest.fixture(autouse=True)
def _own_disk(monkeypatch, tmp_path):
    monkeypatch.setenv("ADAPTIVE_LEARNING_STORE_DIR", str(tmp_path))


def tutor_says(monkeypatch, *replies):
    sent, left = [], list(replies)

    def fake(system, user, schema, **kw):
        sent.append(user)
        return LabTurn.model_validate(left.pop(0) if len(left) > 1 else left[0])

    monkeypatch.setattr(lab, "complete_json", fake)
    return sent


def ask_tutor(room="pay"):
    return lab.answer(lab.LabRequest.model_validate(body("run", room=room)))


def test_a_rooms_tutor_reads_only_its_own_part(monkeypatch):
    course_graph.save(json.dumps(MAP).encode())
    sent = tutor_says(monkeypatch, {"say": "Look at the dust."})
    ask_tutor("pay"), ask_tutor("edge"), ask_tutor("explore")
    assert SECRET in sent[0] and "kettle" not in sent[0]
    assert SECRET not in sent[1] and "A kettle is loud." in sent[1]
    assert "PRIVATE NOTES:" not in sent[2]


def test_the_lesson_works_without_a_map_or_with_a_broken_one(monkeypatch, tmp_path):
    sent = tutor_says(monkeypatch, {"say": "Look at the dust."})
    assert ask_tutor().say == "Look at the dust."
    (tmp_path / "course_maps").mkdir()
    (tmp_path / "course_maps" / "reinforcement-learning.json").write_text("{half a fi")
    assert ask_tutor().say == "Look at the dust." and "PRIVATE NOTES:" not in "".join(sent)
    assert course_graph.saved() == []


def test_a_copied_line_is_written_again_and_never_shown(monkeypatch):
    course_graph.save(json.dumps(MAP).encode())
    copy = {"say": f"Remember: {SECRET.upper()}!"}
    sent = tutor_says(monkeypatch, copy, {"say": "Look at the dust."})
    assert ask_tutor().say == "Look at the dust." and len(sent) == 2
    sent = tutor_says(monkeypatch, copy)
    assert "teapots" not in ask_tutor().say.lower() and len(sent) == 2


@pytest.mark.parametrize("say", [
    f"Remember: {SECRET.replace('always', 'always (1, 1)')}.",  # the clean-up takes the tile out and joins the words again
    "Read about the great big book of teapots.",  # a topic's name
    "I will hide one teapot and let them look, teapots and all.",  # how to teach it
    "These teapots cost a small fortune to replace.",  # why it matters
])
def test_the_finished_reply_is_checked_too(monkeypatch, say):
    course_graph.save(json.dumps({**MAP, "topics": [{**MAP["topics"][0], "name": "The great big book of teapots"}]}).encode())
    tutor_says(monkeypatch, {"say": say})
    assert "teapots" not in ask_tutor().say.lower()


def test_an_experiments_title_cannot_carry_the_map_out(monkeypatch):
    course_graph.save(json.dumps(MAP).encode())
    monkeypatch.setattr(lab, "OUR_IDEAS", {"why?"})
    tutor_says(monkeypatch, {"say": "Watch.", "experiment": {"title": "count the teapots twice and roll one", "rules": {"wet": 0.1}}})
    turn = lab.answer(lab.LabRequest.model_validate(body("ask", text="why?")))
    assert "teapots" not in turn.model_dump_json().lower()


def test_ordinary_words_are_not_a_copy():
    course_graph.save(json.dumps(MAP).encode())
    private = course_graph.for_room(MAP["id"], "pay")
    assert not course_graph.copied("The robot swept the dust again and again, and teapots always roll.", private)
    assert course_graph.copied("So: count the teapots twice and roll one back.", private)


def test_only_the_signed_in_owner_can_add_a_map(panel):
    raw = json.dumps(MAP)
    assert site().post("/admin/api/graphs", content=raw, headers=hdr()).status_code == 401
    assert site().get("/admin/api/graphs", headers=hdr()).status_code == 401
    assert course_graph.saved() == []
    cookie = signed_in()
    added = site().post("/admin/api/graphs", content=raw, headers={**hdr(), **cookie})
    listed = site().get("/admin/api/graphs", headers={**hdr(), **cookie})
    assert added.status_code == 200 and (added.json()["topics"], added.json()["mistakes"]) == (2, 1)
    assert "teapots" not in (added.text + listed.text).lower().replace('"teapots"', "")  # its name and counts only


def test_no_admin_token_means_no_upload_route(panel, monkeypatch):
    monkeypatch.delenv("ADMIN_TOKEN")
    assert site().post("/admin/api/graphs", content=json.dumps(MAP), headers=hdr()).status_code == 404


@pytest.mark.parametrize("raw, status", [
    (b"not json", 422), (b'{"id": "x"}', 422), (json.dumps({**MAP, "id": "../../etc"}).encode(), 422),
    (b" " * (course_graph.MAX_BYTES + 1), 413),
])
def test_a_bad_file_is_refused_and_the_old_map_stays(panel, raw, status):
    course_graph.save(json.dumps(MAP).encode())
    r = site().post("/admin/api/graphs", content=raw, headers={**hdr(), **signed_in()})
    assert r.status_code == status and len(course_graph.saved()) == 1


def test_a_refusal_never_repeats_the_file():
    bad = {**MAP, "topics": [{**MAP["topics"][0], "mistakes": [{"belief": SECRET * 9}]}]}
    with pytest.raises(ValueError) as e:
        course_graph.save(json.dumps(bad).encode())
    assert "teapots" not in str(e.value).lower() and "topics.0.mistakes.0.belief" in str(e.value)


@node
def test_the_panel_says_which_maps_the_tutor_has(log):
    got = {"graphs": [{"id": "x", "name": "Map 198", "made": "", "topics": 24, "mistakes": 34, "saved": "2026-12-26T11:00:00+00:00"}]}
    text = str(play(served().text, "await page.tick(); await page.tick(); return page.visible();",
                    [*api(overview()), ["GET", "/admin/api/graphs$", 200, got]]))
    assert "Map 198: 24 topics, 34 usual mistakes" in text


def test_no_public_route_reads_or_serves_a_map(log, monkeypatch):
    """GET /graphs serves its own folder to anyone: a map kept there broke it and could have been read."""
    monkeypatch.setattr(app_mod, "store", MemoryStore())  # the app picks its folder when it starts
    course_graph.save(json.dumps(MAP).encode())
    paths = [r.path for r in app_mod.app.routes if "GET" in (getattr(r, "methods", None) or ())]
    public = [p for p in paths if "graph" in p and not p.startswith("/admin")]
    assert "/graphs" in public
    for path in public:
        r = site().get(re.sub(r"{[^}]+}", MAP["id"], path), headers=hdr())
        assert r.status_code < 500 and "teapots always" not in r.text, path
    assert site().get("/graphs", headers=hdr()).status_code == 200
