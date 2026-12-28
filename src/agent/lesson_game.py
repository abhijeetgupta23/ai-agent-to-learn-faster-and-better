"""A lesson's game, made beside the lesson and played around it: a first scene, the explanation, then new scenes (#242, #321).

Code holds that order, because a prompt is only a request: the page keeps the explanation back until the first scene
has been played, and it is told here when there won't be one. The game starts as soon as the tutor knows the idea,
before the lesson is planned, because the learner is waiting for it.
"""

from __future__ import annotations

import contextvars
import logging
import threading
import time
from collections.abc import Callable

from src import course_graph
from src.graph.retriever import ground_context
from src.harness import cost, events
from src.llm import _thinking_sink
from src.schemas import ConceptNode, LearnerModel, Modality, PlayPlan, WorkflowStep, movement
from src.tools import kept_scenes, make_play, play_memory, play_review
from src.tools import play as play_tool

log = logging.getLogger(__name__)

FIRST, NEXT = 1, 2  # the parts (src/tools/play.py PARTS)
# Once the explanation is out, how long the turn stays open for a part that isn't ready. The learner is playing meanwhile.
PLAY_WAIT_SECONDS = 60
PLAN_WAIT_SECONDS = 25  # the explanation is about the first scene, so it waits this long for the plan


def first_meeting(concept_id: str, state: dict) -> bool:
    learner, last = state["learner"], state.get("current_step")
    met = {*learner.mastered_concepts, *learner.struggling_concepts, *(t.concept_id for t in learner.session_history)}
    return concept_id not in met and not (last is not None and last.concept_id == concept_id)


def nothing_known(state: dict) -> bool:
    """A first session, before its first lesson, of someone who never answered anything on this subject."""
    learner = state.get("learner")
    return learner is not None and not (state.get("game") or state.get("current_step") or learner.mastered_concepts or learner.struggling_concepts or learner.session_history)


class _Part:
    def __init__(self, number: int):
        self.number, self.why, self.running = number, [], play_review.Running()
        self.lock = threading.Lock()  # taken once, by whoever tells the page first: its thread or `finish`
        self.told, self.missing = threading.Event(), False
        self.thread: threading.Thread | None = None


class LessonGame:
    """One lesson's game. Nothing reaches the page before `claim`, so one made for another idea is never seen."""

    def __init__(self, concept: ConceptNode, learner: LearnerModel, graph, store, state: dict):
        self.concept, self.learner = concept, learner
        self._state, self._emit, self._number = state, None, 0
        self._stop, self._claimed, self._planned = threading.Event(), threading.Event(), threading.Event()
        self._parts, self._planning = [_Part(FIRST), _Part(NEXT)], play_review.Running()
        self._ground, self._plan, self.source, self.notes = (graph, store), None, None, ""
        self._kept = self._kept_from_map = False
        self._last, self._seen = play_memory.told(state.get("game")), tuple(state.get("play_stages", ()))
        # Nothing known about them, so nothing of them in a first scene: what they mastered would be in the material it is written from.
        self._new = nothing_known(state)
        if self._new:
            self._parts[0].running.when_clean = self._keep
        self._go(self._begin)

    @staticmethod
    def _go(work, *args) -> threading.Thread:
        thread = threading.Thread(target=contextvars.copy_context().run, args=(work, *args), daemon=True)
        thread.start()
        return thread

    def _begin(self) -> None:
        _thinking_sink.set(None)  # its reasoning would mix with the lesson's in the learner's stream, private notes included
        step = WorkflowStep(step_number=1, concept_id=self.concept.concept_id, modality=Modality.READING, pedagogy_principle="desirable_difficulty",
                            objective=f"Understand {self.concept.name} well enough to decide with it in a new situation")
        graph, store = self._ground
        kept = kept_scenes.find(graph.source_hash, self.concept, self.learner.difficulty_level) if self._new else None
        if kept:  # it passed its review for an earlier learner: this one doesn't wait
            self._plan, self._kept, self._kept_from_map = kept.plan, True, kept.from_map
            self._parts[0].thread = self._go(self._hand_over, self._parts[0], kept.play)
        try:
            self.source = ground_context(self.concept, graph, store, learner=self.learner)
            with self._planning.step(course_graph.PICK_MODEL, course_graph.worst_pick(), "topic"):
                self.notes = course_graph.for_concept(self.concept.name, self.concept.description)  # private: for prompts only
            if not kept and not self._stop.is_set():
                about = play_tool.brief(step, self.concept, self.learner, self.source)
                self._plan = play_review.make_plan(about, self.notes, self._last, self._stop, self._planning)
        except Exception as e:  # a game can still be written without a plan, and a lesson without a game
            log.warning("a game's plan failed: %s: %s", type(e).__name__, str(e)[-300:])
        finally:
            for part in self._parts[1 if kept else 0:]:
                part.thread = self._go(self._write, step, part)
            self._planned.set()

    def _write(self, step: WorkflowStep, part: _Part) -> None:
        play = None
        try:
            if not self._stop.is_set():
                play = make_play(step, self.concept, self.learner, self.source, self._seen, self._stop, part.why, part.running,
                                 plan=self._plan, part=part.number)
        except Exception as e:
            log.warning("a part of a game failed: %s: %s", type(e).__name__, str(e)[-300:])
            part.why.append(f"failed: {type(e).__name__}")
        if part.number == NEXT and play is None and self._kept:
            kept_scenes.drop(self._ground[0].source_hash, self.concept, self.learner.difficulty_level)
        self._hand_over(part, play)

    def _keep(self, play) -> None:
        if self._plan and not play_review.copies(play, self.notes):
            kept_scenes.keep(self._ground[0].source_hash, self.concept, self.learner.difficulty_level, self._plan, play, bool(self.notes))

    def _hand_over(self, part: _Part, play) -> None:
        while not self._claimed.wait(0.2):
            if self._stop.is_set():
                return
        if part.number == NEXT:
            self._parts[0].told.wait()  # the first scene is always told first
        if not self._stop.is_set():
            self._tell(part, play)

    def _tell(self, part: _Part, play) -> None:
        if not part.lock.acquire(blocking=False):
            return
        try:
            state, number = self._state, self._number
            part.why[:] = [w for w in part.why if not course_graph.copied(w, self.notes)]
            if play is not None and play_review.copies(play, self.notes):  # the last gate before the page
                part.why.append("refused: too close to the private notes")
                play = None
            took = self._planning.took() + part.running.took()
            if play is None:
                part.missing = True
                self._emit("no_play", {"step_number": number, "part": part.number, "why": list(part.why), "took": took})
                return
            game = state.get("game")
            before = len(game["scenes"]) if game and game["step"] == number else 0
            state["play_stages"] = sorted({*(state.get("play_stages", ()) if before else ()), *(movement(b) for b in play.beats)})  # the next game moves differently
            state["game"] = play_memory.added(game, play, number)  # for the tutor, and for the next game's plan
            self._emit("play", {"step_number": number, "part": part.number, "first_scene": before, "play": play.model_dump(mode="json"), "took": took,
                                **({"refused": list(part.why)} if part.why else {}), **({"from_map": True} if self.notes or self._kept_from_map else {}), **({"kept": True} if self._kept and part.number == FIRST else {})})
        finally:
            part.told.set()

    def claim(self, step_number: int, emit: Callable[[str, dict], None]) -> None:
        """The next lesson is on this idea: from here on, a finished part goes to the page."""
        self._state["game"] = None  # until this lesson's own game is ready, the tutor is told of none
        self._number, self._emit = step_number, emit
        self._claimed.set()

    @property
    def claimed(self) -> bool:
        return self._claimed.is_set()

    def plan(self) -> PlayPlan | None:
        """What the first scene will be about, for whoever writes the explanation. None after a while, or without a plan."""
        self._planned.wait(PLAN_WAIT_SECONDS)
        return self._plan

    def comes_first(self) -> bool:
        """Is there, or can there still be, a scene to play before the explanation?"""
        return not self._parts[0].missing

    def finish(self, wait: float) -> None:
        """Call once before the turn closes. A part whose review is still running then is shown as it is, unless the
        review already called it false. One still being written is given up, and the session is charged the most it can
        still cost, because its real bill comes too late. No wait means the lesson itself failed."""
        until = time.monotonic() + wait
        self._planned.wait(wait)
        late = []
        for part in self._parts:
            if part.told.wait(max(0.0, until - time.monotonic())):
                continue
            late.append(part)
        self._stop.set()
        for part in late:
            play = part.running.ready if wait else None
            if not part.told.is_set():
                part.why.append(f"{'shown before its review ended' if play else 'not ready'} {wait} s after the lesson")
                log.warning("part %d of this lesson's game: %s", part.number, part.why[-1])
            self._tell(part, play)
        first = self._parts[0]
        if first.missing and wait:  # a lesson that failed itself has its own row
            events.record("game", "fallback", "NoGame", "; ".join(first.why))
        self._pay()

    def abandon(self) -> None:
        """The turn ended without a lesson on this idea. Nothing was shown, and what is still open is paid for."""
        self._stop.set()
        self._pay()

    def _pay(self) -> None:
        for steps in (self._planning.close(), *(p.running.open() for p in self._parts)):  # a part's writers look at `stop` themselves
            for model, most in steps:  # also the writer that lost to a game already on the page
                cost.reserve(model, most)
