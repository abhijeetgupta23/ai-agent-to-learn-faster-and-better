"""Codex P2 on PR 176: a correct quiz's auto note ("quiz 2/2") is not a typed answer, so it still advances."""

import re

import src.server.app as app_mod
from test_answer_the_tutor_175 import HTML, _client, _env, _fake_teach, _session, _teacher  # noqa: F401


def test_quiz_score_note_still_advances(monkeypatch):
    taught, ctx = [], []
    monkeypatch.setattr(app_mod, "_execute_tool", _fake_teach(taught))
    monkeypatch.setattr(app_mod, "run_teacher_turn", _teacher(ctx))
    c, store = _client(monkeypatch, _session())
    r = c.post("/agent/sessions/s1/respond_stream", json={"correct": True, "notes": "quiz 2/2"})
    assert [a["concept_id"] for a in taught] == ["c2"] and ctx == []
    assert "event: artifact" in r.text
    assert store["s1"]["state"]["steps_taught"] == 2


def test_typed_answer_with_typed_flag_goes_to_the_teacher(monkeypatch):
    taught, ctx = [], []
    monkeypatch.setattr(app_mod, "_execute_tool", _fake_teach(taught))
    monkeypatch.setattr(app_mod, "run_teacher_turn", _teacher(ctx))
    c, _ = _client(monkeypatch, _session())
    c.post("/agent/sessions/s1/respond_stream", json={"correct": True, "notes": "quiz 2/2", "typed": True})
    assert taught == [] and len(ctx) == 1


def test_page_quiz_continue_does_not_mark_its_note_as_typed():
    call = re.search(r"cont\.onclick = \(\) => \{[^}]*submitResponse\(([^;]*)\);", HTML).group(1)
    assert call.count(",") == 1, call  # (correct, note) only: typed defaults to false
    assert "typed: Boolean(typed && notes)" in HTML


def test_typed_text_is_read_before_the_answer_box_is_removed():
    """Codex P2 round 2: removing .respond first took #resp-notes with it, so notes were always empty."""
    body = re.search(r"function respondWith\(btn, correct\) \{(.*?)\n\}", HTML, re.S).group(1)
    assert body.index("getNotes()") < body.index(".remove()") < body.index("submitResponse(")
    assert "getNotes()" not in re.search(r'class="btns">(.*?)</div>', HTML, re.S).group(1)
