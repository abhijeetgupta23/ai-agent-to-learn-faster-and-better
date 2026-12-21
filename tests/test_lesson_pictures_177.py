"""Story #177: lesson cards carry a sketch. Offline; no model calls."""

import re
from pathlib import Path

import pytest

PAGE = Path(__file__).resolve().parent.parent / "docs" / "visual" / "index.html"

GOOD = {
    "nodes": [{"id": "a", "label": "Request"}, {"id": "b", "label": "Handler"}],
    "edges": [{"src": "a", "dst": "b", "verb": "calls"}],
    "caption": "A request reaches the handler.",
}

BAD = {
    "too_many_nodes": {"nodes": [{"id": str(i), "label": f"n{i}"} for i in range(7)], "edges": [], "caption": "c"},
    "one_node": {"nodes": [{"id": "a", "label": "x"}], "edges": [], "caption": "c"},
    "unknown_edge_id": {**GOOD, "edges": [{"src": "a", "dst": "zzz", "verb": "calls"}]},
    "loop": {**GOOD, "edges": [{"src": "a", "dst": "b", "verb": "x"}, {"src": "b", "dst": "a", "verb": "y"}]},
    "self_loop": {**GOOD, "edges": [{"src": "a", "dst": "a", "verb": "x"}]},
    "long_label": {**GOOD, "nodes": [{"id": "a", "label": "one two three four five six seven"}, GOOD["nodes"][1]]},
    "long_verb": {**GOOD, "edges": [{"src": "a", "dst": "b", "verb": "one two three four"}]},
    "long_caption": {**GOOD, "caption": " ".join(["w"] * 16)},
    "string": "a picture of a cat",
    "list": [1, 2],
    "number": 7,
}

BASE = {
    "reading": {"type": "reading", "title": "T", "body": "b", "key_takeaways": ["k"]},
    "interactive": {"type": "interactive", "title": "T", "intro": "i", "questions": []},
    "socratic": {"type": "socratic", "title": "T", "opening": "o", "dialogue": [], "target_insight": "t"},
}


def _model(kind):
    from src import schemas

    return {"reading": schemas.ReadingArtifact, "interactive": schemas.InteractiveArtifact,
            "socratic": schemas.SocraticArtifact}[kind]


@pytest.mark.parametrize("kind", list(BASE))
def test_artifact_accepts_a_valid_diagram(kind):
    a = _model(kind).model_validate({**BASE[kind], "diagram": GOOD})
    assert a.diagram is not None and len(a.diagram.nodes) == 2


@pytest.mark.parametrize("kind", list(BASE))
def test_artifact_diagram_defaults_to_none(kind):
    assert _model(kind).model_validate(BASE[kind]).diagram is None


@pytest.mark.parametrize("kind", list(BASE))
@pytest.mark.parametrize("name", list(BAD))
def test_invalid_diagram_never_fails_the_artifact(kind, name):
    a = _model(kind).model_validate({**BASE[kind], "diagram": BAD[name]})
    assert a.diagram is None
    assert a.title == "T"


@pytest.mark.parametrize("kind", list(BASE))
def test_explicit_null_diagram_is_none(kind):
    assert _model(kind).model_validate({**BASE[kind], "diagram": None}).diagram is None


def test_invalid_diagram_does_not_hide_other_errors():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        _model("reading").model_validate({"type": "reading", "diagram": GOOD})  # title missing


def test_valid_diagram_survives_json_round_trip():
    from src.schemas import ReadingArtifact

    a = ReadingArtifact.model_validate({**BASE["reading"], "diagram": GOOD})
    b = ReadingArtifact.model_validate_json(a.model_dump_json())
    assert b.diagram is not None and b.diagram.caption == GOOD["caption"]


@pytest.mark.parametrize("name", ["READING_SYSTEM", "INTERACTIVE_SYSTEM", "SOCRATIC_SYSTEM"])
def test_lesson_prompt_asks_for_a_diagram_with_the_limits(name):
    from src.tools import generate

    text = getattr(generate, name).lower()
    assert "diagram" in text
    assert re.search(r"2\s*(to|-|–)\s*6", text), "node count rule missing"
    assert re.search(r"6\s*words", text), "node label cap missing"
    assert re.search(r"3\s*words", text), "edge verb cap missing"
    assert re.search(r"15\s*words", text), "caption cap missing"
    assert "svg" in text and "html" in text, "must forbid SVG/HTML"


def _lesson_fn() -> str:
    src = PAGE.read_text()
    start = src.index("function renderLesson(")
    return src[start:src.index("// ---- playable quiz", start)]


def test_page_lesson_card_draws_the_diagram_in_the_shared_sketch_element():
    fn = _lesson_fn()
    assert "a.diagram" in fn
    assert "sketchEl(a.diagram)" in fn
    assert "sketch-wrap sketch-fold" in fn


def test_page_lesson_sketch_is_open_unless_format_is_text():
    fn = _lesson_fn()
    assert re.search(r"\.open\s*=\s*currentFormat\s*!==\s*\"text\"", fn)


def test_page_lesson_card_keeps_tt_card_class_and_sketch_goes_inside_it():
    fn = _lesson_fn()
    assert 'classList.add("tt-card")' in fn
    # the sketch is added before the format is applied, so ordering rules see it
    assert fn.index("sketchEl(a.diagram)") < fn.index("applyFormat(currentFormat)")


def test_page_lesson_without_diagram_adds_no_sketch():
    fn = _lesson_fn()
    assert re.search(r"if\s*\(\s*a\.diagram\s*\)", fn), "sketch must be guarded by the diagram check"
