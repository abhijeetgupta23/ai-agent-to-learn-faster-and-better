"""A lesson whose JSON stays broken after its repair is written once more, not lost."""

import json

import pytest

from src import llm
from src.schemas import ConceptNode, LearnerModel, WorkflowStep
from src.tools import generate

STEP = WorkflowStep(step_number=1, concept_id="c", modality="reading", objective="o", pedagogy_principle="p", estimated_minutes=5)
CONCEPT = ConceptNode(concept_id="c", name="Teapots", description="d", difficulty=2)
GOOD = json.dumps({"title": "T", "body": "Fine words.", "key_takeaways": ["a", "b", "c"], "estimated_minutes": 3})
BROKEN = '{"title": "a "quoted" word", "body": "x"}'


def write(monkeypatch, *texts):
    left, calls = list(texts), []
    monkeypatch.setattr(llm, "_traced", lambda label, system, user, **kw: calls.append((label, user)) or (left.pop(0), "", {}))
    monkeypatch.setattr(llm.cost, "record", lambda *a: None)
    return calls, lambda: generate.generate_artifact(STEP, CONCEPT, LearnerModel(user_id="u", domain_id="d"))


def test_a_lesson_broken_twice_is_written_again_from_the_start(monkeypatch):
    calls, go = write(monkeypatch, BROKEN, BROKEN, GOOD)
    assert go().body == "Fine words."
    assert [label for label, _ in calls] == ["generate:reading", "generate:reading:repair", "generate:reading"]
    assert calls[2][1] == calls[0][1]  # a new start, without the broken text


def test_a_good_lesson_is_written_once(monkeypatch):
    calls, go = write(monkeypatch, GOOD)
    go()
    assert len(calls) == 1


def test_it_stops_after_the_second_try(monkeypatch):
    calls, go = write(monkeypatch, *[BROKEN] * 4)
    with pytest.raises(ValueError, match="ReadingArtifact"):
        go()
    assert len(calls) == 4
