"""Course loader: read a course folder, validate it, run its reference solution.

`Course` itself lives in `src/schemas.py` (pure data). The loader returns a
`LoadedCourse`, a `Course` that also remembers its folder, so it can run the
milestone tests without adding file or subprocess code to the schema module.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

from pydantic import PrivateAttr, ValidationError

import src.llm as llm
from src.harness import tracing
from src.harness.timing import timed
from src.checks import run_tests
from src.redact import redact
from src.schemas import Course, JudgeIssue, JudgeReview, Milestone, Submission, TestResult

COURSE_FILE = "course.json"
TEST_TIMEOUT_SECONDS = 60


class CourseError(Exception):
    """A course folder is missing, malformed or incomplete. The message names the field."""


class LoadedCourse(Course):
    _root: Path = PrivateAttr()

    def public_view(self) -> dict:
        """What a learner may see: brief, starter code, test names. Built from an allow-list,
        so reference solutions, test bodies, paths, method questions and the rubric never leave."""
        out = []
        for m in sorted(self.milestones, key=lambda m: m.order):
            b = m.task.brief
            out.append({
                "id": m.id, "order": m.order, "title": m.title,
                "brief": {"why": b.why, "done_looks_like": b.done_looks_like,
                          "you_start_with": b.you_start_with},
                "submission_file": m.submission_file,
                "starter_code": m.starter_code,
                "test_names": _test_names(self._root, m),
                "scene": m.scene.model_dump(exclude={"cast": {"__all__": {"right"}}}, exclude_none=True),
            })
        return {"id": self.id, "title": self.title, "milestones": out}

    def scene_right(self, milestone_id: str) -> dict[str, int]:
        """The right choice for each cast member, sent only with a Run's result (#233)."""
        return {c.test: c.right for c in self._milestone(milestone_id).scene.cast}

    def run_reference_solution(self) -> list[TestResult]:
        """Run each milestone's tests against its reference solution (one result each)."""
        return [self._run_reference(m) for m in sorted(self.milestones, key=lambda m: m.order)]

    def _milestone(self, milestone_id: str):
        for m in self.milestones:
            if m.id == milestone_id:
                return m
        raise CourseError(f"unknown milestone: {milestone_id}")

    def _run(self, m, content: str, sid: str, runs: int, timeout: int, *,
             calls_model: bool = False) -> TestResult:
        with tracing.span("sandbox") as span:
            passed, total, failures = run_tests([self._root / t for t in m.tests],
                                                m.submission_file, content,
                                                runs=runs, timeout=timeout,
                                                **({"calls_model": True} if calls_model else {}))
            span.set(outcome="ok")
        return TestResult(submission_id=sid, passed=passed, total=total, failures=failures)

    def _run_reference(self, m) -> TestResult:
        ref = self._root / m.reference_solution
        src = ref / m.submission_file if ref.is_dir() else ref
        if not src.is_file():
            raise CourseError(f"milestones.{m.id}.reference_solution: "
                              f"{m.submission_file} not found in {m.reference_solution}")
        return self._run(m, src.read_text(), f"reference:{m.id}", 1, TEST_TIMEOUT_SECONDS)  # never a token

    def check_submission(self, submission: Submission, milestone_id: str, *,
                         runs: int = 3, timeout: int = TEST_TIMEOUT_SECONDS) -> TestResult:
        """Run the milestone's tests against her code, `runs` times, in a throwaway folder."""
        m = self._milestone(milestone_id)
        return self._run(m, submission.content, submission.id, runs, timeout,
                         calls_model=m.calls_model)

    def check_method(self, submission: Submission, milestone_id: str, *,
                     threshold: float = 0.5) -> JudgeReview:
        """Ask Jev the milestone's method questions about her code (never runs it).

        A question is an issue when P(wrong answer) >= threshold. Any Jev failure or
        unusable answer raises `llm.JevError`; it never reports method_ok by default.
        """
        m = self._milestone(milestone_id)
        try:
            with timed("method_check", llm.JEV_MODEL):
                answers = llm.ask_jev(redact(submission.content).text, m.method_questions)
        except Exception as exc:
            raise llm.JevError(f"Jev call failed: {type(exc).__name__}: {exc}") from exc
        issues = []
        for q in m.method_questions:
            p_yes = answers.get(q.id) if isinstance(answers, dict) else None
            if (isinstance(p_yes, bool) or not isinstance(p_yes, (int, float))
                    or math.isnan(p_yes) or not 0 <= p_yes <= 1):
                raise llm.JevError(f"Jev gave no usable answer for question: {q.id}")
            p_wrong = p_yes if q.wrong_answer == "yes" else 1 - p_yes
            if p_wrong >= threshold:
                issues.append(JudgeIssue(question_id=q.id, probability=p_wrong))
        return JudgeReview(submission_id=submission.id, method_ok=not issues,
                           issues=issues, model=llm.JEV_MODEL)


def _test_names(root: Path, milestone: Milestone) -> list[str]:
    return [name for t in milestone.tests
            for name in re.findall(r"^def (test_\w+)", (root / t).read_text(), flags=re.M)]


def _check_scene(root: Path, milestone: Milestone) -> None:
    """Every hidden test is played by exactly one cast member (#233)."""
    where = f"milestones.{milestone.id}.scene"
    if milestone.scene is None:
        raise CourseError(f"{where}: no scene; every milestone needs one")
    names, cast = _test_names(root, milestone), [c.test for c in milestone.scene.cast]
    for test in cast:
        if test not in names:
            raise CourseError(f"{where}: {test} is not one of this milestone's tests")
    for test in names:
        if cast.count(test) != 1:
            raise CourseError(f"{where}: {test} needs exactly one cast member, found {cast.count(test)}")


def load_course(path: str | Path) -> LoadedCourse:
    """Load and validate `<path>/course.json`; raise CourseError naming what is wrong."""
    root = Path(path)
    file = root / COURSE_FILE
    if not file.is_file():
        raise CourseError(f"{COURSE_FILE} not found in {root}")
    try:
        data = json.loads(file.read_text())
    except json.JSONDecodeError as e:
        raise CourseError(f"{COURSE_FILE} is not valid JSON: {e}") from e
    try:
        course = LoadedCourse.model_validate(data)
    except ValidationError as e:
        problems = [f"{'.'.join(str(p) for p in err['loc']) or 'course'}: {err['msg']}"
                    for err in e.errors()]
        raise CourseError("; ".join(problems)) from e
    for m in course.milestones:
        for t in m.tests:
            if not (root / t).exists():
                raise CourseError(f"milestones.{m.id}.tests: file not found: {t}")
        if not (root / m.reference_solution).exists():
            raise CourseError(
                f"milestones.{m.id}.reference_solution: path not found: {m.reference_solution}")
        _check_scene(root, m)
    course._root = root
    return course
