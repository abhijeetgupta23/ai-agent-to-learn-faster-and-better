"""Story #144: the teacher remembers evidence, not style. Offline, fake models only."""

import json
from datetime import datetime, timedelta, timezone

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from pydantic import ValidationError

from src.harness import cost

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    for k in ("ANTHROPIC_API_KEY", "OPENROUTER_API_KEY", "EVIDENCE_DUE_DAYS", "PATTERN_MIN_COUNT"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(cost, "DAILY", cost.DailySpend(tmp_path / "daily_spend.json"))
    # Code that builds its own store (TeacherState) must find the test's tmp store.
    monkeypatch.setenv("ADAPTIVE_LEARNING_STORE_DIR", str(tmp_path))


@pytest.fixture
def store(tmp_path):
    from src.memory.evidence import EvidenceStore

    return EvidenceStore(root=str(tmp_path))


class _Fake(GenericFakeChatModel):
    seen: list = []

    def bind_tools(self, tools, **kw):
        return self

    def _generate(self, messages, *a, **kw):
        self.seen.append(" ".join(str(m.content) for m in messages))
        return super()._generate(messages, *a, **kw)


def _fake(*contents):
    return _Fake(messages=iter([AIMessage(content=c) for c in contents]), seen=[])


def _turn(**extra):
    d = {"feedback": "ok", "action": "ask", "rung": 1, "text": "What did you try?"}
    d.update(extra)
    return json.dumps(d)


def _row(kind="run", concepts=("c1",), **kw):
    from src.schemas import EvidenceRow

    return EvidenceRow(user_id="u", kind=kind, piece_id="p1", concept_ids=list(concepts), at=NOW, **kw)


# --- criterion 1: a run, a help press and a trap hit each add one dated row ---


def test_run_help_and_trap_each_add_one_evidence_row_with_a_date(store):
    store.add_run("u", "p1", ["c1"], passed=1, total=3)
    assert [r.kind for r in store.rows("u")] == ["run"]
    store.add_help("u", "p1", ["c1"], rung=2)
    store.add_trap("u", "p1", ["c1"], family="off_by_one")
    rows = store.rows("u")
    assert [r.kind for r in rows] == ["run", "help", "trap"]
    assert all(r.at is not None for r in rows)
    assert (rows[0].tests_passed, rows[0].tests_total) == (1, 3)
    assert rows[1].rung == 2 and rows[2].trap_family == "off_by_one"


def test_evidence_survives_a_new_store_object_and_is_per_user(store, tmp_path):
    from src.memory.evidence import EvidenceStore

    store.add_run("u", "p1", ["c1"], 3, 3, at=NOW)
    again = EvidenceStore(root=str(tmp_path))
    assert len(again.rows("u")) == 1
    assert again.rows("someone_else") == []


def test_a_corrupt_line_is_skipped_not_fatal(store, tmp_path):
    store.add_run("u", "p1", ["c1"], 3, 3, at=NOW)
    path = next(tmp_path.rglob("u-*.jsonl"))
    with open(path, "a") as f:
        f.write("{this is not json\n")
    store.add_help("u", "p1", ["c1"], rung=1, at=NOW)
    assert [r.kind for r in store.rows("u")] == ["run", "help"]


def test_evidence_row_needs_concepts_and_a_valid_rung():
    from src.schemas import EvidenceRow

    with pytest.raises(ValidationError):
        EvidenceRow(user_id="u", kind="run", piece_id="p", concept_ids=[], at=NOW)
    with pytest.raises(ValidationError):
        EvidenceRow(user_id="u", kind="help", piece_id="p", concept_ids=["c"], at=NOW, rung=6)
    with pytest.raises(ValidationError):
        EvidenceRow(user_id="u", kind="bogus", piece_id="p", concept_ids=["c"], at=NOW)


# --- criterion 2: passing sets a due date 14 days later per concept ---


def test_passing_a_piece_sets_due_date_14_days_later_for_each_concept(store):
    store.add_pass("u", "p1", ["c1", "c2"], at=NOW)
    assert store.due("u", NOW + timedelta(days=13)) == []
    assert sorted(store.due("u", NOW + timedelta(days=14))) == ["c1", "c2"]
    dues = [r for r in store.rows("u") if r.kind == "due"]
    assert dues and all(r.due_at == NOW + timedelta(days=14) for r in dues)


def test_due_days_come_from_config(store, monkeypatch):
    monkeypatch.setenv("EVIDENCE_DUE_DAYS", "3")
    store.add_pass("u", "p1", ["c1"], at=NOW)
    assert store.due("u", NOW + timedelta(days=3)) == ["c1"]
    assert store.due("u", NOW + timedelta(days=2)) == []


# --- criterion 3: modality_preference is gone ---


def test_modality_preference_is_gone_from_the_schema():
    from src.schemas import LearnerModel

    assert "modality_preference" not in LearnerModel.model_fields
    m = LearnerModel(user_id="u", domain_id="d")
    assert not hasattr(m, "modality_preference")


def test_nothing_in_src_reads_modality_preference():
    import pathlib

    src = pathlib.Path(__file__).resolve().parent.parent / "src"
    hits = [
        str(p)
        for p in src.rglob("*.py")
        if "modality_preference" in p.read_text()
        and p.name != "schemas.py"  # schemas may mention it only to ignore old data
    ]
    assert hits == []


# --- criterion 4: a named pattern with zero counted evidence is not used ---


def test_pattern_named_by_model_with_zero_evidence_is_not_used():
    from src.memory.patterns import count_patterns, usable_patterns

    rows = [_row("trap", trap_family="off_by_one"), _row("trap", trap_family="off_by_one")]
    counts = count_patterns(rows)
    assert counts == {"off_by_one": 2}
    assert usable_patterns(["off_by_one", "invented"], counts) == ["off_by_one"]
    assert usable_patterns(["invented"], {}) == []
    assert usable_patterns(["invented"], {"invented": 0}) == []


def test_pattern_below_min_count_is_not_usable_and_min_is_configurable(monkeypatch):
    from src.memory.patterns import usable_patterns

    assert usable_patterns(["a"], {"a": 1}) == []
    monkeypatch.setenv("PATTERN_MIN_COUNT", "1")
    assert usable_patterns(["a"], {"a": 1}) == ["a"]
    assert usable_patterns(["a"], {"a": 0}) == []


def test_teacher_prompt_shows_only_usable_patterns(store):
    from src.agent.teacher import run_teacher_turn
    from src.agent.teacher_state import TeacherState

    store.add_trap("u", "p1", ["c1"], "off_by_one", at=NOW)
    store.add_trap("u", "p1", ["c1"], "off_by_one", at=NOW)
    state = TeacherState(piece_id="p2", user_id="u", concept_ids=["c1"])
    state.record_run()
    m1 = _fake(_turn(pattern="off_by_one"))
    run_teacher_turn(state, "hi", model=m1)
    m2 = _fake(_turn())
    run_teacher_turn(state, "again", model=m2)
    assert "off_by_one" in m2.seen[0]

    state2 = TeacherState(piece_id="p2", user_id="nobody", concept_ids=["c1"])
    state2.record_run()
    m3 = _fake(_turn(pattern="invented_habit"))
    run_teacher_turn(state2, "hi", model=m3)
    m4 = _fake(_turn())
    run_teacher_turn(state2, "again", model=m4)
    assert "invented_habit" not in m4.seen[0]


# --- criterion 5: the teacher cannot write skill state ---


def test_teacher_tool_call_that_writes_skill_state_is_refused_as_grader_only():
    from src.agent.gate import check_turn
    from src.agent.teacher_state import TeacherState
    from src.schemas import TeacherTurn

    turn = TeacherTurn(feedback="ok", action="ask", rung=1, text="x")
    state = TeacherState(piece_id="p1")
    for name in ("update_skill_state", "write_skill_state"):
        reasons = check_turn(turn, state, tool_calls=[{"name": name, "args": {}}])
        assert reasons and "grader-only" in reasons[0]
        assert reasons[0].startswith("tool call")  # logged under gate "tool"


def test_evidence_store_has_no_skill_state_write_method(store):
    assert not [n for n in dir(store) if "skill" in n.lower()]


# --- criterion 6 (failure): old saved profiles still load ---


def test_old_saved_learner_with_modality_preference_still_loads(tmp_path):
    from src.schemas import LearnerModel

    old = {"user_id": "u", "domain_id": "d", "modality_preference": "socratic", "difficulty_level": 2}
    m = LearnerModel.model_validate_json(json.dumps(old))
    assert m.user_id == "u" and m.difficulty_level == 2


def test_old_learner_file_loads_through_the_memory_store(tmp_path):
    from src.memory.store import MemoryStore

    store = MemoryStore(root=str(tmp_path))
    store.save_learner(__import__("src.schemas", fromlist=["LearnerModel"]).LearnerModel(user_id="u", domain_id="d"))
    path = next(p for p in tmp_path.rglob("*.json") if "u" in p.name and "d" in p.name)
    data = json.loads(path.read_text())
    data["modality_preference"] = "reading"
    path.write_text(json.dumps(data))
    assert store.get_learner("u", "d").user_id == "u"


# --- profile, notes ---


def test_profile_round_trips_and_is_strict(store):
    from src.schemas import LearnerProfile

    p = LearnerProfile(stack=["python"], tools=["pytest"], minutes_per_day=30)
    store.save_profile("u", p)
    assert store.load_profile("u") == p
    with pytest.raises(ValidationError):
        LearnerProfile(stack=["python"], tools=[], minutes_per_day=30, modality_preference="reading")


def test_teacher_note_is_capped_at_30_words():
    from src.schemas import TeacherNote, TeacherTurn

    TeacherNote(text=" ".join(["w"] * 30), at=NOW)
    with pytest.raises(ValidationError):
        TeacherNote(text=" ".join(["w"] * 31), at=NOW)
    with pytest.raises(ValidationError):
        TeacherTurn(feedback="ok", action="ask", rung=1, text="x", note=" ".join(["w"] * 31))


def test_notes_are_stored_last_five_shown_to_teacher_as_hunches(store):
    from src.agent.teacher import run_teacher_turn
    from src.agent.teacher_state import TeacherState

    for i in range(7):
        store.add_note("u", f"hunch-number-{i}", at=NOW + timedelta(minutes=i))
    assert [n.text for n in store.notes("u", last=5)][-1] == "hunch-number-6"
    assert len(store.notes("u", last=5)) == 5
    state = TeacherState(piece_id="p1", user_id="u", concept_ids=["c1"])
    model = _fake(_turn())
    run_teacher_turn(state, "hello", model=model)
    seen = model.seen[0]
    assert "hunches" in seen.lower()
    assert "hunch-number-6" in seen and "hunch-number-2" in seen
    assert "hunch-number-1" not in seen and "hunch-number-0" not in seen


# --- starting rung from measured prior knowledge ---


def test_prior_level_none_seen_used():
    from src.memory.patterns import prior_level

    assert prior_level([], "c1") == "none"
    assert prior_level([_row("trap", trap_family="x")], "c1") == "seen"
    assert prior_level([_row("run", tests_passed=1, tests_total=3)], "c1") == "seen"
    assert prior_level([_row("run", tests_passed=3, tests_total=3)], "c1") == "used"
    assert prior_level([_row("pass")], "c1") == "used"
    assert prior_level([_row("pass", concepts=("other",))], "c1") == "none"


def test_starting_rung_is_the_lowest_level_over_concepts():
    from src.memory.patterns import starting_rung

    used = [_row("pass", concepts=("a",))]
    seen = [_row("trap", concepts=("b",), trap_family="x")]
    assert starting_rung([], ["a"]) == 2
    assert starting_rung(seen, ["b"]) == 1
    assert starting_rung(used, ["a"]) == 0
    assert starting_rung(used + seen, ["a", "b"]) == 0
    assert starting_rung(used, ["a", "new"]) == 0


def test_starting_a_piece_sets_rung_allowed_from_evidence_and_help_still_needs_a_run(store):
    from src.agent.gate import check_turn
    from src.agent.teacher_state import TeacherState
    from src.schemas import TeacherTurn

    store.add_pass("u", "p0", ["c1"], at=NOW)
    state = TeacherState(piece_id="p1", user_id="u", concept_ids=["c1"])
    state.new_piece("p2")
    assert state.rung_allowed == 0
    fresh = TeacherState(piece_id="p1", user_id="nobody", concept_ids=["zzz"])
    fresh.new_piece("p2")
    assert fresh.rung_allowed == 2
    turn = TeacherTurn(feedback="ok", action="help", rung=1, text="hint")
    assert check_turn(turn, fresh)  # no run yet, still refused


# Codex review on PR 153.
def test_similar_user_ids_never_share_notes_or_profiles(store):
    store.add_note("alice+demo", "struggles with slicing")
    assert store.notes("alice_demo") == []


def test_self_reported_answer_is_a_run_without_test_counts(tmp_path):
    from src.agent.teacher_state import TeacherState
    from src.memory.evidence import EvidenceStore
    from src.memory.patterns import prior_level

    state = TeacherState(piece_id="p1", user_id="u", concept_ids=["c1"])
    state.record_answer(True)
    rows = EvidenceStore().rows("u")
    assert [r.kind for r in rows] == ["run"]
    assert rows[0].tests_passed is None and rows[0].tests_total is None
    assert prior_level(rows, "c1") == "seen"


def test_teacher_prompt_tells_the_model_about_note_and_pattern():
    from src.agent.teacher import SYSTEM_PROMPT

    assert '"note"' in SYSTEM_PROMPT and '"pattern"' in SYSTEM_PROMPT
    assert "hunch" in SYSTEM_PROMPT
