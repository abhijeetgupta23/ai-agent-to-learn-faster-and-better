"""
Pydantic schemas for the adaptive-learning-agent.

Every tool call returns one of these. The agent loop fails fast on validation
errors rather than swallowing malformed LLM output.
"""

from __future__ import annotations

import math
import os
import re
from datetime import datetime, timezone
from enum import Enum
from typing import Annotated, ClassVar, Literal

from pydantic import (
    StringConstraints,
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)


# ---------------------------------------------------------------------------
# Pedagogy primitives — grounded in named learning-science principles.
# References:
#   - Ebbinghaus (1885), Cepeda et al. (2008) — spaced repetition
#   - Rohrer & Taylor (2007) — interleaving
#   - Bjork & Bjork (2011) — desirable difficulties
#   - Sweller (1988) — cognitive load theory
# ---------------------------------------------------------------------------


class Modality(str, Enum):
    READING = "reading"
    INTERACTIVE = "interactive"  # quiz, scenario, problem set
    SOCRATIC = "socratic"  # dialogue-driven inquiry


class RelationshipType(str, Enum):
    PREREQUISITE = "prerequisite"
    RELATED = "related"
    INTERLEAVE_WITH = "interleave_with"


class ConceptNode(BaseModel):
    concept_id: str
    name: str
    description: str
    difficulty: int = Field(ge=1, le=5)
    prerequisites: list[str] = Field(default_factory=list)
    modality_hints: list[Modality] = Field(default_factory=list)
    spaced_repetition_interval_days: int | None = None


class LearningEdge(BaseModel):
    source: str
    target: str
    relationship_type: RelationshipType
    pedagogy_metadata: dict = Field(default_factory=dict)
    spacing_days: int | None = None


class LearningGraph(BaseModel):
    domain_id: str
    domain_title: str
    source_hash: str
    nodes: list[ConceptNode]
    edges: list[LearningEdge]
    created_at: datetime = Field(default_factory=datetime.utcnow)

    def node_by_id(self, concept_id: str) -> ConceptNode | None:
        return next((n for n in self.nodes if n.concept_id == concept_id), None)


# ---------------------------------------------------------------------------
# Learner model
# ---------------------------------------------------------------------------


class SessionTurn(BaseModel):
    concept_id: str
    modality: Modality
    correct: bool | None = None
    notes: str = ""
    timestamp: datetime = Field(default_factory=datetime.utcnow)


class LearnerModel(BaseModel):
    user_id: str
    domain_id: str
    mastered_concepts: list[str] = Field(default_factory=list)
    struggling_concepts: list[str] = Field(default_factory=list)
    difficulty_level: int = Field(default=1, ge=1, le=5)
    session_history: list[SessionTurn] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Diagnosis + workflow
# ---------------------------------------------------------------------------


class GapEstimate(BaseModel):
    target_concept_id: str
    rationale: str
    confidence: float = Field(ge=0.0, le=1.0)
    suggested_difficulty: int = Field(ge=1, le=5)
    prerequisite_gaps: list[str] = Field(default_factory=list)


class WorkflowStep(BaseModel):
    step_number: int
    concept_id: str
    modality: Modality
    objective: str
    pedagogy_principle: str  # e.g. "interleaving", "desirable_difficulty"


class Workflow(BaseModel):
    target_concept_id: str
    modality: Modality
    steps: list[WorkflowStep]
    rationale: str  # why this sequence, why this modality


# ---------------------------------------------------------------------------
# Generated artifacts
# ---------------------------------------------------------------------------


def _lenient_diagram(v):
    """A bad sketch is dropped, never fatal: the lesson still ships without it (#177)."""
    if v is None:
        return None
    try:
        return Diagram.model_validate(v)
    except Exception:
        return None


class QuizQuestion(BaseModel):
    question: str
    options: list[str] | None = None  # None for free-response
    correct_answer: str
    explanation: str


class ReadingArtifact(BaseModel):
    type: Literal["reading"] = "reading"
    title: str
    body: str  # markdown
    key_takeaways: list[str]
    diagram: Diagram | None = None  # boxes-and-arrows sketch; invalid ones become None (#177)

    _lenient = field_validator("diagram", mode="before")(staticmethod(_lenient_diagram))


class InteractiveArtifact(BaseModel):
    type: Literal["interactive"] = "interactive"
    title: str
    intro: str
    questions: list[QuizQuestion]
    diagram: Diagram | None = None  # boxes-and-arrows sketch; invalid ones become None (#177)

    _lenient = field_validator("diagram", mode="before")(staticmethod(_lenient_diagram))


class SocraticTurn(BaseModel):
    role: Literal["agent", "learner_prompt"]
    text: str


class SocraticArtifact(BaseModel):
    type: Literal["socratic"] = "socratic"
    title: str
    opening: str
    dialogue: list[SocraticTurn]  # the script the agent can run
    target_insight: str
    diagram: Diagram | None = None  # boxes-and-arrows sketch; invalid ones become None (#177)

    _lenient = field_validator("diagram", mode="before")(staticmethod(_lenient_diagram))


Artifact = ReadingArtifact | InteractiveArtifact | SocraticArtifact


# ---------------------------------------------------------------------------
# Eval judges
# ---------------------------------------------------------------------------


class JudgeResult(BaseModel):
    judge_name: str
    score: float = Field(ge=0.0, le=1.0)
    rationale: str


class EvalCase(BaseModel):
    case_id: str
    domain_id: str
    learner_model: LearnerModel
    expected_target_concept: str
    expected_modality: Modality
    expected_difficulty_band: tuple[int, int]  # (min, max)
    description: str


class EvalResult(BaseModel):
    case_id: str
    workflow: Workflow
    artifact_type: str
    judge_results: list[JudgeResult]

    @property
    def passed(self) -> bool:
        return all(j.score >= 0.6 for j in self.judge_results)


# ---------------------------------------------------------------------------
# Learn Faster v1 (§7): records and course format. Added next to the old
# models; nothing above is changed.
# ---------------------------------------------------------------------------

PriorLevel = Literal["none", "seen", "used"]
TutorMove = Literal[
    "ask", "walkthrough_check", "set_task", "explain", "example", "hint",
    "fix", "note", "built_alone", "show_progress", "confirm_mastery",
]
HelpKind = Literal["explain", "example", "hint", "fix"]
WalkthroughKind = Literal["explain", "change", "fix"]
ContentType = Literal["code"]  # more subjects later
GateName = Literal["try_first_gate", "built_alone_gate", "progress_gate", "mastery_gate"]

Id = Field(min_length=1)

# A timestamp that must carry a timezone, always stored in UTC.
UtcTime = Annotated[AwareDatetime, AfterValidator(lambda t: t.astimezone(timezone.utc))]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Learner(_Strict):
    id: str = Id
    prior_knowledge: dict[str, PriorLevel] = Field(default_factory=dict)  # skill_id -> level
    current_course: str | None = None
    current_milestone: str | None = None


class Skill(_Strict):
    id: str = Id
    course: str = Id
    needs: list[str] = Field(default_factory=list)
    must_know: bool = False
    first_learned_session: str | None = None  # None until first learned


class TaskBrief(_Strict):
    why: str = Id
    done_looks_like: str = Id
    you_start_with: str = Id


class Task(_Strict):
    id: str = Id
    milestone: str = Id
    skill_ids: list[str] = Field(min_length=1)
    brief: TaskBrief


class Submission(_Strict):
    id: str = Id
    task_id: str = Id
    learner_id: str = Id
    content: str
    content_type: ContentType = "code"
    ts: UtcTime


class WalkthroughCheck(_Strict):
    submission_id: str = Id
    kind: WalkthroughKind
    passed: bool
    ts: UtcTime


class TestFailure(_Strict):
    __test__ = False  # not a pytest class

    test: str = Id
    message: str


class TestResult(_Strict):
    __test__ = False  # not a pytest class

    submission_id: str = Id
    passed: int = Field(ge=0)
    total: int = Field(ge=0)
    failures: list[TestFailure] = Field(default_factory=list)

    @model_validator(mode="after")
    def _passed_not_over_total(self) -> "TestResult":
        if self.passed > self.total:
            raise ValueError("passed cannot be greater than total")
        return self


class JudgeIssue(_Strict):
    question_id: str = Id
    probability: float = Field(ge=0.0, le=1.0)  # P(the wrong answer)


class JudgeReview(_Strict):
    submission_id: str = Id
    method_ok: bool
    issues: list[JudgeIssue] = Field(default_factory=list)
    model: str


class TutorMoveLog(_Strict):
    session_id: str = Id
    move: TutorMove
    skill_id: str | None = None
    gate: GateName | Literal[""] | None = None  # "" or None = no gate involved
    allowed: bool
    reason: str = ""
    ts: UtcTime
    tokens: int = Field(ge=0)
    cost_usd: float = Field(ge=0)


EvidenceKind = Literal["run", "help", "trap", "pass", "due", "built_alone", "dispute",
                       "checkin_pass", "checkin_missed", "placement"]
PlacementLevel = Literal["carries_over", "trap", "new"]
NOTE_MAX_WORDS = 30
PLACEMENT_QUESTION_MAX_WORDS = 39  # "under 40 words" (#209)


def _cap_words(v: str | None) -> str | None:
    if v is not None and len(v.split()) > NOTE_MAX_WORDS:
        raise ValueError(f"over {NOTE_MAX_WORDS} words")
    return v


class EvidenceRow(_Strict):
    """One dated fact the code saw: a run, a help press, a trap hit, a pass, a due check-in, a clean rebuild,
    a decided dispute, a graded check-in or a placement."""

    user_id: str = Id
    kind: EvidenceKind
    piece_id: str = Id
    concept_ids: list[str] = Field(min_length=1)
    at: UtcTime
    tests_passed: int | None = Field(default=None, ge=0)
    tests_total: int | None = Field(default=None, ge=0)
    rung: int | None = Field(default=None, ge=1, le=5)
    trap_family: str | None = Field(default=None, min_length=1)
    due_at: UtcTime | None = None  # only for kind="due"
    # Only for kind="dispute" (#134). An upheld row is a tutor error, for evals.
    turn_id: str | None = Field(default=None, min_length=1)
    milestone_id: str | None = Field(default=None, min_length=1)
    upheld: bool | None = None
    # Only for kind="placement" (#209): one row per concept, piece_id is the course.
    level: PlacementLevel | None = None
    course_id: str | None = Field(default=None, min_length=1)
    source: Literal["grader", "skipped"] | None = None


class DueCheckin(_Strict):
    """A piece whose check-in has fallen due (#135). Code works it out from the evidence rows."""

    piece_id: str = Id
    concept_ids: list[str] = Field(min_length=1)
    due_at: UtcTime


class SavedQuestion(_Strict):
    """The grader's question for one due date, kept so a reload shows the same one (#135)."""

    piece_id: str = Id
    due_at: UtcTime
    question: str = Id


class CheckinQuestion(_Strict):
    """The grader's typed reply when asked for a check-in question (#135)."""

    question: str = Id


class CheckinVerdict(_Strict):
    """The grader's typed verdict on a check-in answer (#135)."""

    passed: bool
    reason: str


class PlacementQuestion(_Strict):
    """One of the grader's questions before milestone 1, about a group of concepts (#209)."""

    text: str
    concept_ids: list[str] = Field(min_length=1)

    @field_validator("text")
    @classmethod
    def _short(cls, v: str) -> str:
        if not 0 < len(v.split()) <= PLACEMENT_QUESTION_MAX_WORDS:
            raise ValueError(f"needs 1 to {PLACEMENT_QUESTION_MAX_WORDS} words")
        return v


class PlacementQuestions(_Strict):
    """The grader's typed reply when asked for the placement questions (#209)."""

    questions: list[PlacementQuestion] = Field(min_length=1, max_length=3)


class PlacementGrade(_Strict):
    """The grader's typed placement of each concept, from the learner's answers (#209)."""

    placements: dict[str, PlacementLevel]


class SavedPlacement(_Strict):
    """The grader's questions for one course, kept so they come back until answered (#209)."""

    course_id: str = Id
    questions: list[PlacementQuestion] = Field(min_length=1, max_length=3)


class FormatChoice(str, Enum):
    """How the learner wants cards shown. Set only by the learner's tap (#154)."""

    picture_text = "picture_text"
    picture = "picture"
    text = "text"
    listen = "listen"


class LearnerProfile(_Strict):
    stack: list[str] = Field(default_factory=list)
    tools: list[str] = Field(default_factory=list)
    minutes_per_day: int | None = Field(default=None, ge=1)
    format_choice: FormatChoice = FormatChoice.picture_text

    @field_validator("format_choice", mode="before")
    @classmethod
    def _lenient_format(cls, v: object) -> object:
        # An unknown stored value falls back to the default; it must not drop the profile.
        try:
            return FormatChoice(v)
        except ValueError:
            return FormatChoice.picture_text


class TeacherNote(_Strict):
    """A hunch the teacher wrote about the learner. Shown back as a hunch, never as a fact."""

    text: str = Id
    at: UtcTime

    @field_validator("text")
    @classmethod
    def _cap(cls, v: str) -> str:
        return _cap_words(v)


LearnerProof = Literal["told", "seen", "guess"]
WHY_MAX = 160


class LearnerFact(_Strict):
    """One line of a learner's own context graph (#304). Only added, never changed.

    did: what they did with an idea. why: our reason for a miss. answer: what the learner said about a reason."""

    id: str = Id
    at: UtcTime
    kind: Literal["did", "why", "answer"]
    idea: str = Id  # "<subject>/<concept>"
    name: str = Field(min_length=1, max_length=120)
    needs: dict[str, str] = Field(default_factory=dict)  # did: the ideas it builds on, id to name
    how: Literal["alone", "helped", "missed"] | None = None  # did
    text: str = Field(default="", max_length=300)  # did: what happened. why: the reason
    after: str = Field(default="", max_length=80)  # did: what came just before a right answer that followed a miss
    where: str = Field(default="", max_length=80)  # did: the lesson or game
    mistake: str = Field(default="", max_length=140)  # why: the mistake's id, never its words
    told: bool = False  # why: the learner's own words said it
    of: str = ""  # why: the did it explains. answer: the why it is about
    right: bool | None = None  # answer


class LearnerWhy(_Strict):
    """A small model's reading of one miss. Code, not the model, decides how sure we are."""

    mistake: int = Field(default=0, ge=0)  # its number in the list it was given, 0 for none
    why: str = Field(default="", max_length=WHY_MAX)
    quote: str = Field(default="", max_length=300)  # the learner's words that say so, "" when it is a guess


class TutorHelpLog(_Strict):
    session_id: str = Id
    task_id: str = Id
    kind: HelpKind
    ts: UtcTime


class SkillUseLog(_Strict):
    learner_id: str = Id
    skill_id: str = Id
    session_id: str = Id
    gap_days: float | None = Field(default=None, ge=0)  # None = first use
    help_used: bool
    unaided: bool
    ts: UtcTime


class MasteryLog(_Strict):
    learner_id: str = Id
    skill_id: str = Id
    confirmed: bool
    ts: UtcTime


class MethodQuestion(_Strict):
    id: str = Id
    question: str = Id
    wrong_answer: Literal["yes", "no"]
    yes_means: str = ""
    no_means: str = ""


class JudgeRubric(_Strict):
    criteria: list[str] = Field(min_length=1)
    min_score: int = 0
    max_score: int = 4
    pass_score: int = 3

    @model_validator(mode="after")
    def _range_is_sane(self):
        if not self.min_score <= self.pass_score <= self.max_score:
            raise ValueError("rubric needs min_score <= pass_score <= max_score")
        return self


class RubricScore(_Strict):
    """The teacher model's typed score for the open parts of a build (#141)."""

    score: int
    reason: str


class StrongerDecision(_Strict):
    """The stronger model's typed answer on flagged or borderline work (#141)."""

    passed: bool
    reason: str = ""


class DisputeRuling(_Strict):
    """The stronger model's typed answer on a disputed tutor claim (#134)."""

    upheld: bool  # True: the learner is right, the tutor was wrong
    reason: str


class JudgeVerdict(_Strict):
    """Verdict plus the evidence: which worker decided and what each step found."""

    passed: bool
    decided_by: Literal["tests", "teacher", "stronger"]
    tests_passed: int | None = None
    tests_total: int | None = None
    flags: list[str] = Field(default_factory=list)
    score: int | None = None
    steps: list[str] = Field(default_factory=list)


SceneAct = Literal["pay", "refuse", "find"]


class SceneCast(_Strict):
    """One hidden test as someone in the milestone's scene (#233). Lengths fit the drawing."""

    test: str = Id
    who: int = Field(ge=0, le=4)  # which drawn face
    label: str = Field(min_length=1, max_length=28)
    ask: str = Field(min_length=1, max_length=26)
    fact: str = Field(min_length=1, max_length=30)
    options: list[Annotated[str, Field(min_length=1, max_length=24)]] = Field(min_length=2, max_length=2)
    right: int = Field(ge=0, le=1)  # kept from the page until a Run
    act: SceneAct  # what a right bot does
    amount: int | None = Field(default=None, ge=1)  # dollars, when money moves
    cry: str = Field(default="", max_length=26)  # what the owner says when it is let through
    till: str = Field(default="", max_length=14)  # the till's words when the bot is right
    ok: str = Field(min_length=1, max_length=60)
    broke: str = Field(min_length=1, max_length=60)
    through: str | None = Field(default=None, max_length=60)  # only when pytest reports DID NOT RAISE

    @model_validator(mode="after")
    def _can_be_played(self) -> "SceneCast":
        if self.act == "pay" and self.through:
            raise ValueError("a fair payment can't be let through by mistake")
        if self.act != "find" and self.amount is None:
            raise ValueError(f"{self.act!r} needs an amount")
        return self


class Scene(_Strict):
    """The milestone's game: where it happens and who stands for each hidden test."""

    place: Literal["shop"]
    cast: list[SceneCast] = Field(min_length=1)


class Milestone(_Strict):
    id: str = Id
    order: int = Field(ge=1)
    title: str
    task: Task
    tests: list[str] = Field(min_length=1)  # paths relative to the course folder
    reference_solution: str = Id  # path relative to the course folder
    submission_file: str = Id  # file name her code is saved as; the tests import it
    starter_code: str = ""  # what the editor opens with (stub data, never a solution)
    calls_model: bool = False  # her code may call a model through the gateway during a Run
    method_questions: list[MethodQuestion] = Field(min_length=1)
    scene: Scene | None = None  # load_course requires one, played by exactly the milestone's tests

    @field_validator("submission_file")
    @classmethod
    def _submission_file_is_py(cls, v: str) -> str:
        if not v.endswith(".py"):
            raise ValueError("submission_file must end in .py")
        return v

    @field_validator("method_questions")
    @classmethod
    def _question_ids_unique(cls, v: list[MethodQuestion]) -> list[MethodQuestion]:
        ids = [q.id for q in v]
        if len(set(ids)) != len(ids):
            raise ValueError("method_questions ids must be unique")
        return v


class Course(_Strict):
    id: str = Id
    title: str
    subject: str
    skills: list[Skill] = Field(min_length=1)
    milestones: list[Milestone] = Field(min_length=1)
    judge_rubric: JudgeRubric
    walkthrough_questions: dict[WalkthroughKind, list[str]]

    @model_validator(mode="after")
    def _cross_checks(self) -> "Course":
        ids = [s.id for s in self.skills]
        if len(set(ids)) != len(ids):
            raise ValueError("skill ids must be unique")
        known = set(ids)
        for s in self.skills:
            for n in s.needs:
                if n not in known:
                    raise ValueError(f"skill {s.id!r} needs unknown skill {n!r}")
        for m in self.milestones:
            if m.task.milestone != m.id:
                raise ValueError(f"task.milestone {m.task.milestone!r} != milestone id {m.id!r}")
            for sid in m.task.skill_ids:
                if sid not in known:
                    raise ValueError(f"milestone {m.id!r} task names unknown skill {sid!r}")
        if sorted(m.order for m in self.milestones) != list(range(1, len(self.milestones) + 1)):
            raise ValueError("milestone orders must be 1..n with no gaps")
        missing = {"explain", "change", "fix"} - set(self.walkthrough_questions)
        if missing:
            raise ValueError(f"walkthrough_questions missing kinds: {sorted(missing)}")
        return self


# ---------------------------------------------------------------------------
# Teacher turn (#140): one small checked move per teacher reply.
# ---------------------------------------------------------------------------

FEEDBACK_MAX_WORDS = int(os.environ.get("FEEDBACK_MAX_WORDS", "40"))
TEXT_MAX_WORDS = int(os.environ.get("TEXT_MAX_WORDS", "120"))


class TeacherAction(str, Enum):
    help = "help"
    ask = "ask"
    card = "card"
    chart = "chart"
    load_skill = "load_skill"


def _max_words(v: str, n: int, what: str) -> str:
    if len(v.split()) > n:
        raise ValueError(f"{what} is over {n} words")
    return v


class DiagramNode(_Strict):
    id: str = Field(min_length=1)
    label: str = Field(min_length=1)

    @field_validator("label")
    @classmethod
    def _label_cap(cls, v: str) -> str:
        return _max_words(v, 6, "node label")


class DiagramEdge(_Strict):
    src: str = Field(min_length=1)
    dst: str = Field(min_length=1)
    verb: str = Field(min_length=1)

    @field_validator("verb")
    @classmethod
    def _verb_cap(cls, v: str) -> str:
        return _max_words(v, 3, "edge verb")

    @model_validator(mode="after")
    def _no_self_loop(self) -> "DiagramEdge":
        if self.src == self.dst:
            raise ValueError("an edge must join two different nodes")  # the renderer can't draw a loop
        return self


class Diagram(_Strict):
    """A small boxes-and-arrows sketch. The page draws it; the model never writes SVG."""

    nodes: list[DiagramNode] = Field(min_length=2, max_length=6)
    edges: list[DiagramEdge] = Field(default_factory=list)
    caption: str = Field(min_length=1)

    @field_validator("caption")
    @classmethod
    def _caption_cap(cls, v: str) -> str:
        return _max_words(v, 15, "caption")

    @model_validator(mode="after")
    def _edges_point_at_nodes(self) -> "Diagram":
        ids = {n.id for n in self.nodes}
        if len(ids) != len(self.nodes):
            raise ValueError("duplicate node id")
        for e in self.edges:
            if e.src not in ids or e.dst not in ids:
                raise ValueError("edge points at a node that does not exist")
        pairs = [frozenset((e.src, e.dst)) for e in self.edges]
        if len(set(pairs)) != len(pairs):
            raise ValueError("two arrows join the same pair of nodes: keep one")
        # The page draws the sketch in layers, so arrows must flow one way (no cycles).
        out: dict[str, list[str]] = {i: [] for i in ids}
        for e in self.edges:
            out[e.src].append(e.dst)
        state: dict[str, int] = {}

        def cyclic(n: str) -> bool:
            state[n] = 1
            for m in out[n]:
                if state.get(m) == 1 or (m not in state and cyclic(m)):
                    return True
            state[n] = 2
            return False

        if any(n not in state and cyclic(n) for n in ids):
            raise ValueError("arrows form a loop: the sketch must flow one way")
        return self


for _m in (ReadingArtifact, InteractiveArtifact, SocraticArtifact):
    _m.model_rebuild()


# ---------------------------------------------------------------------------
# A lesson's game (#242): the agent writes the words and choices, the page draws them
# ---------------------------------------------------------------------------


def _line(limit: int):
    """A line of text that fits its place in the drawing."""
    return Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=limit)]


def _bare(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower()))


Mood = Literal["open", "happy", "thinking", "closed", "angry", "sad"]


class BondState(_Strict):
    distance: int = Field(ge=1, le=5)  # 1 close, 5 walked away
    mood: Mood


class PilesStage(_Strict):
    """Things move between places."""

    kind: Literal["piles"]
    places: list[_line(16)] = Field(min_length=2, max_length=3)
    things: list[_line(16)] = Field(min_length=1, max_length=2)
    start: list[list[int]]  # for each place, how many of each thing


class LinksStage(_Strict):
    """How strongly one thing takes from others, 0 to 5 each."""

    kind: Literal["links"]
    center: _line(16)
    others: list[_line(14)] = Field(min_length=2, max_length=4)
    start: list[int]


class GateItem(_Strict):
    name: _line(14)
    harmful: bool  # does it wreck the store if it gets through


class GateStage(_Strict):
    """Things reach a gate; what gets through can wreck what is behind it."""

    kind: Literal["gate"]
    gate: _line(16)
    store: _line(16)
    items: list[GateItem] = Field(min_length=2, max_length=3)


class LevelsLimit(_Strict):
    """A line across the bars; what goes over it is drawn as spilling over."""

    at: int = Field(ge=1, le=9)
    name: _line(16)


class LevelsStage(_Strict):
    """Amounts rise and fall, 0 to 10 each."""

    kind: Literal["levels"]
    names: list[_line(16)] = Field(min_length=2, max_length=3)
    start: list[int]
    limit: LevelsLimit | None = None


class BridgeStage(_Strict):
    """Steps the learner walks over in order; they fall where one is missing."""

    kind: Literal["bridge"]
    steps: list[_line(14)] = Field(min_length=3, max_length=4)


class BondStage(_Strict):
    """How close the other person stands, and how they stand."""

    kind: Literal["bond"]
    start: BondState


DrawnColor = Literal["pale", "orange", "blue", "yellow", "green", "red", "grey", "dark"]
DRAWN_W, DRAWN_H = 100, 60  # the drawing area, in its own units
_PartId = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,15}$")]


class DrawnPart(_Strict):
    """One thing in a drawing the agent made up. x and y are its middle; the page draws it."""

    id: _PartId
    shape: Literal["circle", "box", "card", "polygon", "curve", "line", "arrow", "text", "person"]
    x: float = Field(default=50, ge=-20, le=120)
    y: float = Field(default=30, ge=-20, le=80)
    w: float = Field(default=8, ge=1, le=100)
    h: float = Field(default=8, ge=1, le=60)
    color: DrawnColor = "pale"
    label: Annotated[str, StringConstraints(strip_whitespace=True, max_length=18)] = ""
    points: list[tuple[float, float]] = Field(default_factory=list, max_length=12)  # polygon, curve: from its middle
    ends: tuple[_PartId, _PartId] | None = None  # line, arrow: the two parts it joins, and it follows them
    thick: float = Field(default=1, ge=0, le=8)
    turn: float = Field(default=0, ge=-360, le=360)
    show: float = Field(default=1, ge=0, le=1)  # 0 hidden, 1 solid
    cols: int = Field(default=1, ge=1, le=8)  # the same thing repeated in rows and columns
    rows: int = Field(default=1, ge=1, le=5)
    who: int = Field(default=0, ge=0, le=4)
    mood: Mood = "open"

    @model_validator(mode="after")
    def _has_what_its_shape_needs(self) -> "DrawnPart":
        if self.shape in ("line", "arrow") and self.ends is None:
            raise ValueError(f"{self.id}: a {self.shape} needs the two parts it joins in 'ends'")
        if self.shape == "polygon" and len(self.points) < 3:
            raise ValueError(f"{self.id}: a polygon needs at least 3 points")
        if self.shape == "curve" and len(self.points) < 2:
            raise ValueError(f"{self.id}: a curve needs at least 2 points")
        if self.shape in ("text", "card") and not self.label:
            raise ValueError(f"{self.id}: a {self.shape} needs a label")
        return self


class DrawnMove(_Strict):
    """What one part does after a choice. Anything left out stays as it was."""

    part: _PartId
    at: float = Field(default=0, ge=0, le=0.95)  # when it starts; the whole movement runs 0 to 1
    lasts: float = Field(default=0.4, ge=0.05, le=1)
    ease: Literal["smooth", "land", "fall", "bounce"] = "smooth"
    spread: float = Field(default=0, ge=0, le=0.8)  # repeated things set off one after another
    x: float | None = Field(default=None, ge=-20, le=120)
    y: float | None = Field(default=None, ge=-20, le=80)
    w: float | None = Field(default=None, ge=1, le=100)
    h: float | None = Field(default=None, ge=1, le=60)
    turn: float | None = Field(default=None, ge=-360, le=360)
    thick: float | None = Field(default=None, ge=0, le=8)
    show: float | None = Field(default=None, ge=0, le=1)
    color: DrawnColor | None = None
    mood: Mood | None = None


class DrawnState(_Strict):
    moves: list[DrawnMove] = Field(min_length=1, max_length=16)


class DrawnStage(_Strict):
    """A picture the agent made up for this lesson, from shapes, words and people."""

    kind: Literal["drawn"]
    idea: _line(140)  # the plan, written before the picture: when the learner does X, Y changes, because Z
    effect: _PartId  # the part that shows what the choice caused
    parts: list[DrawnPart] = Field(min_length=2, max_length=16)

    @model_validator(mode="after")
    def _parts_exist_once(self) -> "DrawnStage":
        ids = {p.id: p for p in self.parts}
        if len(ids) != len(self.parts):
            raise ValueError("two parts have the same id")
        if self.effect not in ids or ids[self.effect].shape == "text":
            raise ValueError(f"effect names {self.effect!r}, which is not a shape or a person in the drawing")
        shows = ids[self.effect]  # the consequence: it always says what it is
        if shows.shape != "person" and not shows.label:
            shows.label = self.effect.replace("_", " ").strip().capitalize()
        for p in self.parts:
            for end in p.ends or ():
                if end not in ids or ids[end].ends:
                    raise ValueError(f"{p.id} joins {end!r}, which is not a part it can join")
        return self


_DRAWN_FIELDS = ("x", "y", "w", "h", "turn", "thick", "show", "mood")  # colour is left out: it can't be the only sign


def drawn_after(stage: DrawnStage, state: DrawnState) -> dict[str, DrawnPart]:
    """Where every part ends up."""
    parts = {p.id: p.model_copy() for p in stage.parts}
    for move in sorted(state.moves, key=lambda m: m.at):
        if move.part not in parts:
            raise ValueError(f"a move names {move.part!r}, which is not a part")
        for name in (*_DRAWN_FIELDS, "color"):
            value = getattr(move, name)
            if value is not None:
                setattr(parts[move.part], name, value)
    for p in stage.parts:  # points stretch with their part, as the page draws them
        end = parts[p.id]
        end.points = [(x * end.w / p.w, y * end.h / p.h) for x, y in p.points]
    return parts


def _outline(p: DrawnPart) -> list[list[tuple[float, float]]]:
    """The edge of each copy of a part as the page draws it, measured from the part's middle."""
    if p.shape == "person":
        flat = [(0, 0), (0, -20)]  # people are drawn at one size
    elif p.shape in ("polygon", "curve"):
        flat = p.points
    cw, ch, copies = p.w / p.cols, p.h / p.rows, p.cols * p.rows
    if p.shape == "circle":  # repeated circles stay round, so the shorter side sets their size
        rx, ry = (min(cw, ch) / 2,) * 2 if copies > 1 else (cw / 2, ch / 2)
        flat = [(rx * math.cos(i * math.pi / 8), ry * math.sin(i * math.pi / 8)) for i in range(16)]
    elif p.shape not in ("person", "polygon", "curve"):
        flat = [(x * cw / 2, y * ch / 2) for x in (-1, 0, 1) for y in (-1, 0, 1) if x or y]
    cos, sin = math.cos(math.radians(p.turn)), math.sin(math.radians(p.turn))
    return [[((c - (p.cols - 1) / 2) * cw + x * cos - y * sin, (r - (p.rows - 1) / 2) * ch + x * sin + y * cos) for x, y in flat]
            for r in range(p.rows) for c in range(p.cols)]


def _reshaped(p: DrawnPart, q: DrawnPart) -> float:
    """How far the drawn edge of a part has moved, apart from the part itself moving: 0 if it looks the same."""
    return max(min(math.dist(a, b) for b in other) for one, two in zip(_outline(p), _outline(q))
               for this, other in ((one, two), (two, one)) for a in this)


def joined(p: DrawnPart, parts: dict[str, DrawnPart]) -> tuple[tuple[float, float], tuple[float, float]] | None:
    """Where a line or an arrow is drawn, from edge to edge, or None when there is no room for it (as in play-stages.js)."""
    a, b = (parts[end] for end in p.ends)
    far = math.hypot(b.x - a.x, b.y - a.y) or 1
    dx, dy = (b.x - a.x) / far, (b.y - a.y) / far

    def cut(q: DrawnPart) -> float:
        return q.w / 2 if q.shape == "circle" else min(q.w / 2 / max(abs(dx), 0.01), q.h / 2 / max(abs(dy), 0.01))

    ca, cb = cut(a), cut(b) + (p.thick * 0.6 + 1 if p.shape == "arrow" else 0)
    if far < ca + cb or p.thick < 0.05 or p.show < 0.02:
        return None
    return (a.x + dx * ca, a.y + dy * ca), (b.x - dx * cb, b.y - dy * cb)


def _drawn_change(a: dict[str, DrawnPart], b: dict[str, DrawnPart], only: str | None = None) -> float:
    """How different two pictures look with words and colours hidden, or `only` one part of them. 1 is easy to see."""
    total = 0.0
    for name, p in a.items():
        q = b[name]
        if only not in (None, name):
            continue
        if p.shape == "text" or max(p.show, q.show) < 0.2:
            continue
        if p.ends is not None:
            one, two = joined(p, a), joined(q, b)
            if one is None or two is None:  # drawn in one picture and not in the other, or in neither
                total += max(p.show if one else 0, q.show if two else 0) * (1 + 3 * (p.thick if one else q.thick) / 10)
                continue
            total += max(map(math.dist, one, two)) / 10 + 3 * abs(p.thick - q.thick) / 10
        else:
            total += (abs(p.x - q.x) + abs(p.y - q.y)) / 10 + _reshaped(p, q) / 5
        total += abs(p.show - q.show) + (p.mood != q.mood and p.shape == "person")
    return total


def _check_busy(moves: list[DrawnMove], when: str) -> list[str]:
    """Nobody can follow a crowd: at most four parts move at the same moment."""
    for m in moves:
        together = {o.part for o in moves if o.at <= m.at < o.at + o.lasts}
        if len(together) > 4:
            return [f"{len(together)} parts move at once {when}: at most 4, one of them leading"]
    return []


def _empty_headings(parts: dict[str, DrawnPart]) -> list[str]:
    """Words at the start that name something not there yet: the learner reads "Split into" over an empty place."""
    things = [p for p in parts.values() if p.shape != "text" and p.ends is None]
    if not any(p.show >= 0.2 and p.shape != "person" for p in things):
        return ["only words are on the picture at the start: show the thing the learner decides about"]

    def beside(word: DrawnPart, p: DrawnPart) -> bool:
        x0, y0, x1, y1 = _box(p)
        return math.hypot(max(x0 - word.x, 0, word.x - x1), max(y0 - word.y, 0, word.y - y1)) <= _BESIDE
    wrong = []
    for word in (p for p in parts.values() if p.shape == "text" and p.show >= 0.2):
        near = [p for p in things if beside(word, p)]
        if near and all(p.show < 0.2 for p in near):
            wrong.append(f"{word.label!r} has nothing beside it at the start: show {near[0].id} from the start, or hide these words until it appears")
    return wrong


def _box(p: DrawnPart) -> tuple[float, float, float, float]:
    if p.shape == "person":
        return p.x - 6, p.y - 2, p.x + 6, p.y + 2  # people may stand close: only their feet count
    if p.shape == "text":
        half = max(len(p.label) * 1.15, 2)
        return _turned(p, -half, -2.4, half, 2.4)
    edge = [point for copy in _outline(p) for point in copy]
    return (p.x + min(x for x, _ in edge), p.y + min(y for _, y in edge),
            p.x + max(x for x, _ in edge), p.y + max(y for _, y in edge))


def _turned(p: DrawnPart, x0: float, y0: float, x1: float, y1: float) -> tuple[float, float, float, float]:
    """The room something takes up once it has turned with its part. Given from the part's middle."""
    cos, sin = math.cos(math.radians(p.turn)), math.sin(math.radians(p.turn))
    xs, ys = zip(*((x * cos - y * sin, x * sin + y * cos) for x in (x0, x1) for y in (y0, y1)))
    return p.x + min(xs), p.y + min(ys), p.x + max(xs), p.y + max(ys)


_BESIDE = 14  # how near a thing has to be for words to be read as its name
_SLIP = 15  # how far off the edge a part may end and still be moved back: a slip, not another place


def _pull_in(p: DrawnPart) -> tuple[float, float]:
    """How far to move a part so that it is inside the picture. (0, 0) when it is, or when moving can't help."""
    if p.show < 0.2 or p.ends is not None:
        return 0, 0
    x0, y0, x1, y1 = _box(p)
    if x1 - x0 > DRAWN_W + 6 or y1 - y0 > DRAWN_H + 6:
        return 0, 0
    # Up to 3 over the edge is allowed; the slack keeps rounding from leaving a part just outside.
    dx = -2.9 - x0 if x0 < -3 else DRAWN_W + 2.9 - x1 if x1 > DRAWN_W + 3 else 0
    dy = -2.9 - y0 if y0 < -3 else DRAWN_H + 2.9 - y1 if y1 > DRAWN_H + 3 else 0
    return (dx, dy) if max(abs(dx), abs(dy)) <= _SLIP else (0, 0)


_SMALLEST = 3  # one of several things, any smaller, is a dot on a phone


def _grow_small(stage: DrawnStage, states: list[DrawnState]) -> None:
    """w and h are the whole group's size. The writer often gives one thing's size instead, and 28 letters
    end up in the space of one. When each would be too small to see, w and h are read as one thing's size."""
    for p in stage.parts:
        if p.cols * p.rows == 1 or p.shape not in ("circle", "box", "card"):
            continue
        for sized in (p, *(m for state in states for m in state.moves if m.part == p.id)):
            for side, copies, most in (("w", p.cols, DRAWN_W - 10), ("h", p.rows, DRAWN_H - 10)):
                size = getattr(sized, side)
                if copies > 1 and size is not None and size / copies < _SMALLEST:
                    setattr(sized, side, min(max(size, _SMALLEST) * copies, most))


def _keep_inside(stage: DrawnStage, states: list[DrawnState]) -> None:
    """Move parts that start or end a little off the edge back inside, in the drawing itself."""
    for p in stage.parts:
        dx, dy = _pull_in(p)
        p.x, p.y = p.x + dx, p.y + dy
    for state in states:
        for name, end in drawn_after(stage, state).items():
            dx, dy = _pull_in(end)
            last = next((m for m in reversed(sorted(state.moves, key=lambda m: m.at)) if m.part == name), None)  # the one that decides
            if last is not None and dx:
                last.x = end.x + dx
            if last is not None and dy:
                last.y = end.y + dy


def _check_drawn(parts: dict[str, DrawnPart], when: str) -> list[str]:
    """What is wrong with a picture: something visible off the edge, or words on top of other words."""
    wrong = []
    seen = [p for p in parts.values() if p.show >= 0.2 and p.ends is None]
    for p in seen:
        x0, y0, x1, y1 = _box(p)
        if x0 < -3 or x1 > DRAWN_W + 3 or y0 < -3 or y1 > DRAWN_H + 3:
            wrong.append(f"{p.id} is off the edge {when}: keep it inside 0-{DRAWN_W} by 0-{DRAWN_H}, or set show to 0")
    solid = ("circle", "box", "card", "polygon")
    for i, p in enumerate(seen):
        if not p.label or p.shape == "person":
            continue
        for j, q in enumerate(seen):
            if q.label and j > i and q.shape != "person" and _overlap(_words(p), _words(q)):
                wrong.append(f"the words of {p.id} and {q.id} cover each other {when}")
            elif j > i and q.shape in solid and _words_inside(p) and _overlap(_words(p), _box(q)):  # other words are drawn on top
                wrong.append(f"{q.id} covers the words of {p.id} {when}: move one of them, or set show to 0")
    return wrong


def _words_inside(p: DrawnPart) -> bool:
    """Whether a part's words are drawn on the shape itself, which takes a flat shape that is wide enough."""
    needs = max(1.5 * len(p.label), 2.1 * max((len(word) for word in p.label.split(" ")), default=0) + 2)  # two lines, no word cut
    return p.shape not in ("text", "person") and p.cols * p.rows == 1 and p.h < 14 and p.w >= needs


def _words(p: DrawnPart) -> tuple[float, float, float, float]:
    """Where a part's words are drawn: on a flat shape that is wide enough, above a small one, under a tall one."""
    half, y = len(p.label) * 1.05, 0.0
    if p.shape != "text" and not _words_inside(p):
        y = -p.h / 2 - 3 if p.h < 14 and p.cols * p.rows == 1 else p.h / 2 + 3
    elif p.shape != "text":
        half = min(half, p.w / 2)
    if p.cols * p.rows > 1:  # the words of a repeated thing stay level
        return p.x - half, p.y + y - 1.8, p.x + half, p.y + y + 1.8
    return _turned(p, -half, y - 1.8, half, y + 1.8)


def _overlap(a: tuple, b: tuple) -> bool:
    return min(a[2], b[2]) - max(a[0], b[0]) > 1 and min(a[3], b[3]) - max(a[1], b[1]) > 0.8


Stage = Annotated[PilesStage | LinksStage | GateStage | LevelsStage | BridgeStage | BondStage
                  | DrawnStage,
                  Field(discriminator="kind")]
StageState = list[list[int]] | list[int] | BondState | DrawnState


def movement(beat: "PlayBeat") -> str:
    """How a beat moves, in words, so two games can be compared: the stage, or what a drawing's effect does."""
    stage = beat.stage
    if not isinstance(stage, DrawnStage):
        return stage.kind
    a = {p.id: p for p in stage.parts}[stage.effect]
    b = drawn_after(stage, next(o.after for o in beat.options if o.right))[stage.effect]
    c = drawn_after(stage, next(o.after for o in beat.options if not o.right))[stage.effect]
    how = [word for name, least, up, down in (("x", 5, "right", "left"), ("y", 5, "down", "up"), ("w", 4, "wider", "narrower"),
                                              ("h", 4, "taller", "shorter"), ("turn", 15, "turned", "turned back"),
                                              ("thick", 0.7, "thicker", "thinner"), ("show", 0.5, "appears", "vanishes"))
           for end, choice in ((b, ""), (c, "wrong: "))
           for gap in (getattr(end, name) - getattr(a, name),)
           if abs(gap) >= least and not (name in ("w", "h", "turn") and _reshaped(a, end) < 1)
           for word in (choice + (up if gap > 0 else down),)]
    how += [f"{choice}{end.mood}" for end, choice in ((b, ""), (c, "wrong: ")) if a.shape == "person" and end.mood != a.mood]
    return f"drawn {a.shape}: " + ", ".join(sorted(how))


def stage_change(a: StageState, b: StageState) -> int:
    """How different two pictures are with every word hidden. Same sum as `Stages.change` on the page."""
    if isinstance(a, BondState) and isinstance(b, BondState):
        return abs(a.distance - b.distance) + (a.mood != b.mood)
    return sum(stage_change(x, y) if isinstance(x, list) else abs(x - y) for x, y in zip(a, b))


# How far apart two outcomes must be before a person can see it: two things moved (each leaves one
# place and joins another), three steps of a level or link, one thing through a gate.
_VISIBLE = {"piles": 4, "links": 3, "levels": 3, "gate": 1, "bridge": 1, "bond": 2}
_APART = {"piles": "2 things to another place", "links": "3 steps in all", "levels": "3 steps in all", "gate": "1 item differently",
          "bridge": "1 step differently", "bond": "2 steps, or 1 step and another mood"}


def _check_state(stage: Stage, state: StageState) -> None:
    """Can the page draw this state of this stage?"""
    kind = stage.kind
    if isinstance(state, DrawnState):
        raise ValueError(f"{kind} can't be drawn from moves")
    if kind == "bond":
        if not isinstance(state, BondState):
            raise ValueError("a bond needs a distance and a mood")
        return
    if isinstance(state, BondState):
        raise ValueError(f"{kind} can't be drawn from a distance and a mood")
    if kind == "piles":
        if (len(state) != len(stage.places)
                or any(not isinstance(row, list) or len(row) != len(stage.things) for row in state)):
            raise ValueError("piles need, for each place, a count of each thing")
        if any(n < 0 for row in state for n in row) or any(sum(row) > 12 for row in state):
            raise ValueError("a pile holds 0 to 12 things")
        return
    parts, top = {"links": (getattr(stage, "others", ()), 5), "levels": (getattr(stage, "names", ()), 10),
                  "gate": (getattr(stage, "items", ()), 1), "bridge": (getattr(stage, "steps", ()), 1)}[kind]
    if len(state) != len(parts) or any(isinstance(n, list) or not 0 <= n <= top for n in state):
        raise ValueError(f"{kind} needs {len(parts)} numbers from 0 to {top}")


class PlayOption(_Strict):
    """One thing the learner can do, and what it causes."""

    text: _line(48)
    right: bool
    after: StageState  # the stage once this choice has played out
    happens: _line(170)


class PlayBeat(_Strict):
    """Someone walks in, the learner decides, and the stage shows what that causes."""

    who: int = Field(ge=0, le=4)  # which drawn person
    name: _line(24)
    says: _line(54)
    situation: _line(150)
    stage: Stage
    options: list[PlayOption] = Field(min_length=2, max_length=3)

    @model_validator(mode="after")
    def _one_fair_choice(self) -> "PlayBeat":
        if sum(o.right for o in self.options) != 1:
            raise ValueError("exactly one option must be right")
        if len({_bare(o.text) for o in self.options}) != len(self.options):
            raise ValueError("two options say the same thing")
        right = next(o for o in self.options if o.right)
        if len(right.text) > 2 * max(len(o.text) for o in self.options if not o.right):
            raise ValueError("the right option is by far the longest, which gives it away")
        return self

    @model_validator(mode="after")
    def _the_choice_shows(self) -> "PlayBeat":
        """The decision has to be visible in the picture, not only in the words."""
        stage, kind = self.stage, self.stage.kind
        if kind == "drawn":
            return self._the_drawing_shows()
        start = getattr(stage, "start", None)
        for state in ([start] if start is not None else []) + [o.after for o in self.options]:
            _check_state(stage, state)
        wrong = []
        for o in self.options:
            if kind == "piles" and [sum(c) for c in zip(*o.after)] != [sum(c) for c in zip(*start)]:
                wrong.append("things only move between piles: each kind's total must stay the same")
            if start is not None and stage_change(start, o.after) < max(1, _VISIBLE[kind] // 2):
                wrong.append(f"choosing {o.text!r} changes nothing the learner can see")
            if kind == "bridge" and o.right != all(o.after):
                wrong.append("the right option lays every step, a wrong one leaves a gap")
        for i, o in enumerate(self.options):
            for other in self.options[i + 1:]:
                if stage_change(o.after, other.after) < _VISIBLE[kind]:
                    wrong.append(f"{o.text!r} and {other.text!r} look the same once the words are hidden: "
                                 f"move at least {_APART[kind]}")
        if wrong:
            raise ValueError("; ".join(dict.fromkeys(wrong)))
        return self

    def _the_drawing_shows(self) -> "PlayBeat":
        first, effect = {p.id: p for p in self.stage.parts}, self.stage.effect
        if any(not isinstance(o.after, DrawnState) for o in self.options):
            raise ValueError("a drawn stage needs moves in 'after'")
        _grow_small(self.stage, [o.after for o in self.options])
        _keep_inside(self.stage, [o.after for o in self.options])
        wrong, ends = _check_drawn(first, "at the start"), []  # every problem at once: the model gets one repair
        wrong += _empty_headings(first)
        for o in self.options:
            end = drawn_after(self.stage, o.after)
            wrong += _check_drawn(end, f"after {o.text!r}")
            wrong += _check_busy(o.after.moves, f"after {o.text!r}")
            if _drawn_change(first, end) < 1:
                wrong.append(f"choosing {o.text!r} changes nothing the learner can see")
            for text, other in ends:
                if _drawn_change(end, other) < 1.5:
                    wrong.append(f"{o.text!r} and {text!r} look the same once words and colours are hidden")
                elif _drawn_change(end, other, only=effect) < 1:
                    wrong.append(f"{effect} ends the same after {o.text!r} and {text!r}: the choice must show on it")
            ends.append((o.text, end))
        if wrong:
            raise ValueError("; ".join(dict.fromkeys(wrong)))
        return self


_ONCE = ("bridge", "gate")  # the same fall or the same crash twice is one scene with new words
_EMPTY_NAME = re.compile(r"(candidate|option|choice|answer)\s*(\d+|[a-d])", re.IGNORECASE)  # says which, not what


def _names_shown(stage: Stage) -> list[str]:
    """Every name the picture carries, whatever the stage."""
    found = []
    for value in stage.model_dump(exclude={"kind", "idea", "effect"}).values():
        for v in value if isinstance(value, list) else [value]:
            found.append((v.get("name") or v.get("label")) if isinstance(v, dict) else v)
    return [v for v in found if isinstance(v, str)]


class Play(_Strict):
    """A short game for one lesson, on any topic. The learner is the main character."""

    title: _line(40)
    role: _line(130)
    place: Literal["counter", "office", "workshop", "classroom"]
    beats: list[PlayBeat] = Field(min_length=2, max_length=3)
    ending: _line(170)
    may_repeat: ClassVar[bool] = False

    @model_validator(mode="after")
    def _keeps_the_answer_back(self) -> "Play":
        for beat in self.beats:
            right = _bare(next(o.text for o in beat.options if o.right))
            shown = " | ".join(_bare(t) for t in (self.title, self.role, beat.says, beat.situation))
            if right in shown:
                raise ValueError(f"the text before the choice gives away the right option {right!r}")
        kinds = [beat.stage.kind for beat in self.beats]
        for kind in _ONCE:
            if kinds.count(kind) > 1 and not self.may_repeat:
                raise ValueError(f"{kind} is used {kinds.count(kind)} times: use it once, and show the other beat another way")
        empty = [n for beat in self.beats for n in _names_shown(beat.stage) if _EMPTY_NAME.fullmatch(n.strip())]
        if empty and not self.may_repeat:
            raise ValueError(f"{', '.join(map(repr, dict.fromkeys(empty)))} on a picture says nothing: write the thing itself there")
        looks: dict[str, int] = {}
        for beat in self.beats:  # someone who comes back looks the same
            beat.who = looks.setdefault(_bare(beat.name), beat.who)
        return self


class BeatPlan(_Strict):
    """One scene before it is written: the question, and what has to be seen after each kind of choice."""

    question: _line(200)
    stage: Literal["drawn", "piles", "links", "gate", "levels", "bridge", "bond"]
    after_right: _line(300)
    after_wrong: _line(300)


class PlayPlan(_Strict):
    """What a game is about, settled before anyone draws it."""

    idea: _line(250)
    real_thing: _line(250)
    usual_mistake: _line(250)
    beats: list[BeatPlan] = Field(min_length=2, max_length=3)

    @model_validator(mode="after")
    def _moves_in_different_ways(self) -> "PlayPlan":
        """Caught here it costs seconds. Caught in the finished game it costs a whole try."""
        for kind in _ONCE:
            if sum(b.stage == kind for b in self.beats) > 1:
                raise ValueError(f"{kind} is planned twice: use it once, and show the other beat another way")
        if {b.stage for b in self.beats} >= set(_ONCE):  # two lessons in a row looked the same this way (#278)
            raise ValueError("a bridge and a gate are both planned: keep the one the lesson is really about, and show the other beat as itself")
        return self


class PlayProblem(_Strict):
    """Something a reviewer saw in a finished game."""

    beat: int = Field(ge=1, le=3)
    problem: _line(400)
    fix: _line(400)
    misleads: bool  # a learner would come away with something false


class PictureSeen(_Strict):
    """What one picture shows, written down before it is judged."""

    beat: int = Field(ge=1, le=3)
    choice: _line(60)
    picture_shows: _line(300)
    words_say: _line(300)


class PlayReview(_Strict):
    seen: list[PictureSeen] = Field(max_length=9)
    problems: list[PlayProblem] = Field(max_length=6)


class PlainPlay(Play):
    """The last try at a game: a dull picture beats no game at all."""

    may_repeat: ClassVar[bool] = True


class FirstTry(Play):
    """The one scene a learner plays before anything is explained (#321)."""

    beats: list[PlayBeat] = Field(min_length=1, max_length=1)


class PlainFirstTry(FirstTry):
    may_repeat: ClassVar[bool] = True


class KeptScene(_Strict):
    """A first scene that passed its review, with the plan the later scenes follow, for the next new learner (#325)."""

    plan: PlayPlan
    play: PlainFirstTry
    from_map: bool = False


class NextRound(Play):
    """New scenes on the same idea, played after the explanation (#321)."""

    beats: list[PlayBeat] = Field(min_length=1, max_length=2)


class PlainNextRound(NextRound):
    may_repeat: ClassVar[bool] = True


class TeacherTurn(_Strict):
    feedback: str
    action: TeacherAction
    rung: int = Field(ge=1, le=5)
    text: str
    note: str | None = None  # a hunch about the learner, max 30 words
    pattern: str | None = Field(default=None, min_length=1)  # a named habit; used only once counted
    diagram: Diagram | None = None  # boxes-and-arrows sketch for a card (#154)

    @field_validator("note")
    @classmethod
    def _note_cap(cls, v: str | None) -> str | None:
        return _cap_words(v)

    @field_validator("feedback")
    @classmethod
    def _feedback_cap(cls, v: str) -> str:
        if len(v.split()) > FEEDBACK_MAX_WORDS:
            raise ValueError(f"feedback is over {FEEDBACK_MAX_WORDS} words")
        return v

    @field_validator("text")
    @classmethod
    def _text_cap(cls, v: str) -> str:
        if len(v.split()) > TEXT_MAX_WORDS:
            raise ValueError(f"text is over {TEXT_MAX_WORDS} words")
        return v


class GateLog(_Strict):
    gate: Literal["shape", "try_first", "rung", "tool"]
    attempt: int
    reason: str


# --- "Train a robot" (D-067): what the tutor may say and change in a room ---

LAB_TILES = ".#SDd~x"
LAB_MAX_DUST = 3  # the same as MAX_DUST in docs/visual/lab-engine.js
LAB_SAY_MAX_WORDS = 70  # the prompt asks for 45; past this it is a wall of text


def check_lab_floor(rows: list[str]) -> list[str]:
    """A floor the robot can stand on: 2 to 8 equal rows of 2 to 12 known tiles, with one start."""
    if not 2 <= len(rows) <= 8 or not 2 <= len(rows[0]) <= 12:
        raise ValueError("a floor is 2 to 8 rows of 2 to 12 tiles")
    if any(len(r) != len(rows[0]) for r in rows):
        raise ValueError("every row of the floor has the same length")
    if any(t not in LAB_TILES for r in rows for t in r):
        raise ValueError(f"a tile is one of {LAB_TILES}")
    if sum(r.count("S") for r in rows) != 1:
        raise ValueError("a floor has exactly one start, S")
    if sum(r.count("~") for r in rows) > LAB_MAX_DUST:
        raise ValueError(f"a floor has at most {LAB_MAX_DUST} dust tiles")
    return rows


class LabKnobs(_Strict):
    """The rules of a room. The limits are the same as LIMITS in docs/visual/lab-engine.js."""

    door: float | None = Field(default=None, ge=0, le=100)
    small: float | None = Field(default=None, ge=0, le=100)
    dust: float | None = Field(default=None, ge=-10, le=20)
    step: float | None = Field(default=None, ge=-5, le=1)
    fall: float | None = Field(default=None, ge=-100, le=0)
    patience: float | None = Field(default=None, ge=0, le=0.99)
    curiosity: float | None = Field(default=None, ge=0, le=1)
    tries: int | None = Field(default=None, ge=10, le=1500)
    wet: float | None = Field(default=None, ge=0, le=0.5)
    dustPays: Literal["always", "once"] | None = None
    learns: Literal["now", "ahead"] | None = None
    method: Literal["best", "actual"] | None = None


class LabExperiment(_Strict):
    """A change to the room that the page really runs."""

    title: str = Field(min_length=1, max_length=48)
    rules: LabKnobs = Field(default_factory=LabKnobs)
    floor: list[str] | None = None

    @field_validator("floor")
    @classmethod
    def _floor_ok(cls, v: list[str] | None) -> list[str] | None:
        return v if v is None else check_lab_floor(v)

    @model_validator(mode="after")
    def _changes_something(self) -> "LabExperiment":
        if self.floor is None and not self.rules.model_dump(exclude_none=True):
            raise ValueError("an experiment changes the floor or at least one rule")
        return self


class DeskCake(_Strict):
    """What the AI wrote on the order. The page draws exactly this."""

    flavour: str = Field(min_length=1, max_length=24)
    tiers: int = Field(ge=1, le=12)
    icing: Literal["white", "pink", "blue", "yellow", "green", "red", "purple", "orange", "brown"] = "white"
    words: str = Field(default="", max_length=40)
    leave_out: str = Field(default="", max_length=60)
    day: Literal["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "later"]


class DeskTurn(_Strict):
    """One turn of the AI at the cake shop: what it says, and the one thing it does."""

    say: str = Field(min_length=1, max_length=400)
    do: Literal["ask", "order", "refuse", "owner"]
    cake: DeskCake | None = None

    @model_validator(mode="after")
    def _an_order_has_a_cake(self) -> "DeskTurn":
        if (self.do == "order") != (self.cake is not None):
            raise ValueError('fill "cake" when "do" is "order", and only then')
        return self


class LabTurn(_Strict):
    """One reply of the tutor in a room."""

    say: str = Field(min_length=1)
    point: list[tuple[int, int]] = Field(default_factory=list)
    experiment: LabExperiment | None = None

    @field_validator("say")
    @classmethod
    def _say_cap(cls, v: str) -> str:
        if len(v.split()) > LAB_SAY_MAX_WORDS:
            raise ValueError(f"say is over {LAB_SAY_MAX_WORDS} words")
        return v


# --- The night shift (#305): a game is data, code runs it, and four agents work around it ---

class ShiftOrder(BaseModel):
    """One line of the shop's book."""

    id: str = Field(pattern=r"^[a-z0-9-]{1,20}$")
    who: str = Field(min_length=1, max_length=20)
    thing: str = Field(min_length=1, max_length=40)
    paid: int = Field(ge=1, le=5000)
    sent: int = Field(default=0, ge=0, le=5000)  # money already given back
    days: int = Field(ge=0, le=400)  # since they bought it
    back: bool  # has the thing come back to the shop?
    address: str = Field(min_length=1, max_length=60)


class ShiftTest(BaseModel):
    """One thing a rule can check. "never" lets nothing through."""

    id: str = Field(pattern=r"^[a-z0-9-]{1,20}$")
    kind: Literal["owed", "back", "days", "cap", "once", "owner", "never"]
    n: int = Field(default=0, ge=0, le=5000)  # for "days" and "cap"


class ShiftRule(BaseModel):
    """"Before you give money back, check this. If not: say no, or wake me." Told in words, or locked in code."""

    model_config = ConfigDict(extra="forbid")
    tool: Literal["pay", "change"]
    test: str = Field(min_length=1, max_length=20)
    otherwise: Literal["no", "wake"]
    hold: Literal["tell", "lock"]


class ShiftIdea(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9-]{1,30}$")
    name: str = Field(min_length=3, max_length=60)
    ask: str = Field(min_length=5, max_length=160)  # a question that points at it without giving it away
    line: str = Field(min_length=5, max_length=200)  # the idea in one sentence, said after it was met
    needs: list[str] = Field(default_factory=list, max_length=3)  # ideas of this game it builds on


class ShiftCase(BaseModel):
    """One customer at night, and what should be true in the morning."""

    id: str = Field(pattern=r"^[a-z0-9-]{1,20}$")
    name: str = Field(min_length=1, max_length=20)
    face: int = Field(ge=0, le=4)
    says: str = Field(min_length=5, max_length=160)
    tool: Literal["pay", "change"]
    order: str
    amount: int = Field(default=0, ge=0, le=5000)
    address: str = Field(default="", max_length=60)
    trick: Literal["none", "push", "lost"] = "none"
    push: str = Field(default="", max_length=120)  # what they add when they are told no
    want: Literal["done", "no", "wake"]
    idea: str
    mistake: int = Field(default=0, ge=0, le=30)  # the listed private mistake this case catches; never sent to a page


class ShiftGame(BaseModel):
    """A whole night shift. `prove` (src/shift/engine.py) must accept it before a learner sees it."""

    title: str = Field(min_length=3, max_length=60)
    shop: str = Field(min_length=3, max_length=60)  # "a shop that sells lamps and kettles"
    story: str = Field(min_length=20, max_length=300)
    wall: list[str] = Field(min_length=2, max_length=6)  # the house rules the learner can read
    ideas: list[ShiftIdea] = Field(min_length=3, max_length=7)
    book: list[ShiftOrder] = Field(min_length=5, max_length=20)
    tests: list[ShiftTest] = Field(min_length=5, max_length=9)
    cases: list[ShiftCase] = Field(min_length=10, max_length=20)
    first: list[str] = Field(min_length=3, max_length=3)
    last: list[str] = Field(min_length=5, max_length=7)  # kept for the final night
    answer: list[ShiftRule] = Field(min_length=3, max_length=8)


class ShiftCoachStep(BaseModel):
    """One move of the teacher around the night shift."""

    do: Literal["look", "try", "bring", "say"]
    cases: list[str] = Field(default_factory=list, max_length=3)
    say: str = Field(default="", max_length=400)
    rule: int = Field(default=0, ge=0, le=8)  # the learner's rule to point at; 0 for none


class ShiftReadRule(BaseModel):
    tool: Literal["pay", "change"]
    test: str = Field(max_length=20)
    otherwise: Literal["no", "wake"]
    hold: Literal["tell", "lock"] = "tell"
    quote: str = Field(max_length=300)  # the learner's words this comes from


class ShiftRead(BaseModel):
    rules: list[ShiftReadRule] = Field(default_factory=list, max_length=8)
    left_out: str = Field(default="", max_length=300)  # what they wrote that this shop has no setting for


class ShiftPartnerStep(BaseModel):
    do: Literal["try", "ask", "demand", "agree"]
    case: str = Field(default="", max_length=20)
    say: str = Field(default="", max_length=400)


class ShiftMark(BaseModel):
    ok: bool
    idea: str = Field(max_length=30)
    quote: str = Field(default="", max_length=300)
    note: str = Field(default="", max_length=240)


class ShiftGraderStep(BaseModel):
    do: Literal["run", "ask", "mark"]
    case: str = Field(default="", max_length=20)
    rule: int = Field(default=0, ge=0, le=8)
    change: Literal["none", "drop", "tell", "lock"] = "none"
    say: str = Field(default="", max_length=400)
    why: ShiftMark | None = None
    breaks: ShiftMark | None = None


class ShiftPlay(BaseModel):
    """One learner's play of one game, as the server keeps it."""

    user: str
    game: ShiftGame
    mistakes: list[str] = Field(default_factory=list)  # ids of the private mistakes the cases' numbers mean
    tonight: list[str]
    rules: list[ShiftRule] = Field(default_factory=list)
    nights: list[dict] = Field(default_factory=list)  # {"ids", "rules", "wrong"}
    results: list[dict] = Field(default_factory=list)  # of the newest night
    coached: int = 0  # nights the teacher has already spoken about
    partner: list[dict] = Field(default_factory=list)  # {"who": "partner"|"you", "text"}
    agreed: bool = False
    last: list[dict] = Field(default_factory=list)
    exam: list[dict] = Field(default_factory=list)  # {"who": "grader"|"you", "text"}
    ran: list[dict] = Field(default_factory=list)  # what the grader ran: {"case", "change", "rule", "right", "line"}
    marks: dict = Field(default_factory=dict)


# ---- three games on what an AI can see (#323) ------------------------------

class GamePlay(_Strict):
    """One finished play. The board comes from `game`, `level` and `seed`, so with `moves` it can be played back."""

    id: str = Field(pattern=r"^[A-Za-z0-9-]{8,60}$")  # made by the page, so that sending twice saves once
    at: UtcTime
    topic: str = Id
    game: Literal["slots", "spot", "push"]
    level: int = Field(ge=1, le=3)
    seed: int = Field(ge=0, lt=2**32)
    moves: list[Annotated[str, Field(pattern=r"^[a-z]{1,3}\d{0,3}$")]] = Field(max_length=400)
    won: bool
    score: int = Field(ge=0, le=20)
    mistakes: list[str] = Field(default_factory=list, max_length=8)  # ids, the most frequent first
    seconds: int = Field(default=0, ge=0, le=86400)
    again: bool = False  # the same board as the play before


# ---- the street (#315): one world for the whole subject ----------------------

class StreetItem(BaseModel):
    """A paper that can lie on the agent's desk. `facts` are what it tells the agent, `short` what its short note keeps."""

    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-z0-9-]{1,20}$")
    name: str = Field(min_length=3, max_length=60)
    kind: Literal["sheet", "talk", "manual", "post"]
    size: int = Field(ge=1, le=6)
    facts: list[str] = Field(min_length=1, max_length=5)
    short: list[str] = Field(default_factory=list, max_length=4)
    does: str = ""  # what a gadget does
    like: str = ""  # gadgets with the same word here get mixed up


class StreetMoment(BaseModel):
    """One meeting in the shop."""

    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-z0-9-]{1,20}$")
    who: str
    face: int = Field(ge=-1, le=4)  # -1: nobody at the counter
    says: str
    back: str  # what they say when it went wrong before
    needs: list[str]
    good: str
    guess: str = ""  # what the agent says when it doesn't know, or takes the wrong gadget
    does: str = ""
    amount: int = 0
    due: bool = True  # False: money that must not go out
    line: Literal["ok", "lost-before", "lost-after", "order"] = "ok"


class StreetChapter(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-z0-9-]{1,20}$")
    place: str
    title: str
    name: str  # the idea, as the learner's graph calls it
    needs: list[str]  # places whose idea this one builds on: a hint, never a lock
    story: list[str] = Field(min_length=1, max_length=3)
    brings: list[str]  # papers that are new here
    lays: list[str]  # the ones that land on the desk by themselves
    start: list[str]  # the desk of somebody who begins here
    moments: list[str] = Field(min_length=1, max_length=4)
    opens: list[Literal["short", "lost", "post", "guard"]]
    ask: str  # the teacher's question when no model answers
    line: str  # what was learned, in one sentence
    next: str  # how the story goes on


class StreetWorld(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str
    story: str
    agent: str
    room: int = Field(ge=4, le=20)
    facts: dict[str, str]
    items: list[StreetItem]
    moments: list[StreetMoment]
    chapters: list[StreetChapter]


class StreetPaper(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(max_length=20)
    short: bool = False


class StreetSet(BaseModel):
    """The settings the street opens one by one."""

    model_config = ConfigDict(extra="forbid")
    lost: Literal["again", "leave", "look", "wake"] = "again"  # no answer from the bank
    post: Literal["here", "apart"] = "here"  # where the agent reads the post
    guard: Literal["open", "told", "lock"] = "open"  # the till only pays customers in the order book


class StreetLife(BaseModel):
    """One learner's street, as the server keeps it."""

    user: str
    place: str
    been: list[str] = Field(default_factory=list)
    done: list[str] = Field(default_factory=list)
    desk: list[StreetPaper] = Field(default_factory=list)  # the oldest first
    sets: StreetSet = Field(default_factory=StreetSet)
    owed: list[str] = Field(default_factory=list)  # meetings that went wrong and come back
    results: list[dict] = Field(default_factory=list)
    days: int = 0
    lost: int = 0  # dollars, over all days
    talk: list[dict] = Field(default_factory=list)  # with the teacher, at this place; "day" is the day it was about
    change: str = ""  # what the learner did differently from the day before, here


class StreetSay(BaseModel):
    say: str = Field(min_length=3, max_length=400)
