"""
Autonomous orchestration mode: the model owns the loop.

The capabilities are exposed as REAL tool-use tools (Anthropic `tools=` API)
and the model decides which to call, in what order, and when to stop — inside
a per-turn tool budget, a shared cost meter, and a streaming sink. This is the
only runtime orchestration path.

An earlier fixed-pipeline ("workflow") mode — code chained the tools, the LLM
filled in the decisions — has been retired from the runtime. It survives only
as a comparison baseline in the eval harness (evals/compare.py), which
reconstructs that pipeline directly from the tools to score both on equal
footing.
"""

from __future__ import annotations

import contextvars
import json
import logging
import os
from typing import Any, Callable

from src.agent import lesson_game
from src.agent.lesson_game import LessonGame, first_meeting
from src.harness import cost, tracing
from src.harness.retry import call_with_retries
from src.llm import _THINKING, DEFAULT_MODEL, _thinking_sink, get_client
from src.memory import learner_graph
from src.memory.store import MemoryStore
from src.redact import redact
from src.schemas import (
    LearnerModel,
    LearningGraph,
    Modality,
    SessionTurn,
    WorkflowStep,
)
from src.tools.diagnose import first_idea
from src.tools import diagnose_learner, generate_artifact, plan_workflow, update_learner_model

log = logging.getLogger(__name__)

AGENT_MODEL = os.environ.get("ADAPTIVE_LEARNING_AGENT_MODEL", DEFAULT_MODEL)
# Per learner-visible turn, not per session — the orchestrator should rarely
# need more than diagnose + plan + teach (3).
MAX_TOOL_CALLS_PER_TURN = int(os.environ.get("ADAPTIVE_LEARNING_AGENT_MAX_TOOLS", "6"))

AGENT_SYSTEM = """\
You are an autonomous adaptive-tutor agent. Goal: move this learner toward
mastery of the subject as fast as possible, one lesson at a time.

You own the loop — YOU decide which tools to call, in what order, and when to
stop. But owning the loop means owning the RIGOR, not skipping it. On a fresh
session a strong turn is almost always: `diagnose` → `plan_lessons` → `teach`
the key step → end your turn.

- Fresh session: ALWAYS `diagnose` first, unless its result is already given below the
  learner profile; then go on with `plan_lessons`. You need the GapEstimate (target
  concept + suggested difficulty) before you can teach or plan well — don't
  teach from your gut. Then call `plan_lessons`: it authors a 3-5 step sequence
  and, crucially, reasons out the MODALITY and pedagogy principle per step from
  learner state. Skip it only when the right concept AND modality are truly
  unambiguous. Then `teach` the plan's key step IN THE MODALITY THE PLAN CHOSE.
- When given the learner's answer: `record_observation` FIRST, then decide —
  advance to the next concept, re-teach the same one differently, backfill a
  prerequisite (re-diagnose if unsure), or declare the session complete if
  mastery has been reached.
- Teach AT MOST ONE artifact per turn. After a successful `teach`, end your
  turn with one or two sentences to the learner about what you chose and why.

Every lesson runs in the same order, and code holds it: the learner first plays one
scene on the idea, then gets the artifact you ask for with `teach`, then plays new
scenes on the same idea. So the artifact never opens a topic cold: it explains what
they just saw go right or wrong. You don't make or mention the game.

MODALITY ROUTING is the central adaptive decision — choose the medium from the
learner's STATE, never a default:
  - 'socratic' when the learner is STRUGGLING with the target concept (it is in
    struggling_concepts), or the concept harbors common misconceptions —
    dialogue surfaces the error that re-reading hides.
  - 'interactive' (quiz / scenario / problem set) for a procedural skill the
    learner has already seen once and needs to PRACTICE — retrieval beats
    re-reading (desirable difficulty).
  - 'reading' for NEW conceptual material the learner hasn't met: a short
    explanation of the scene they just played.
  A struggling learner getting more reading, or a brand-new concept opened with
  socratic, is the classic WRONG call. Demonstrated struggle decides the choice.

- Don't call tools you don't need. Don't re-teach a concept the same way that
  already failed twice — change modality or back up the prerequisite chain.
- The subject map and learner profile arrive in the conversation; trust them.
"""

TOOL_SCHEMAS: list[dict] = [
    {
        "name": "diagnose",
        "description": (
            "Estimate the learner's most valuable next concept from their profile "
            "and the subject map. Returns a GapEstimate (target concept, suggested "
            "difficulty, confidence, rationale). ALWAYS call this first on a fresh "
            "session, and again whenever the learner's state has changed materially "
            "— you need the gap before you can teach or plan well."
        ),
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "plan_lessons",
        "description": (
            "Author a 3-5 step teaching workflow for the most recent diagnosis "
            "(requires a prior `diagnose` this session). This is where the MODALITY "
            "and pedagogy principle are chosen with rigor, per step, from learner "
            "state — the most important adaptive decision. Strongly preferred over "
            "teaching straight from a diagnosis; skip it only when the correct "
            "concept AND modality are truly unambiguous. Returns the workflow — then "
            "`teach` its key step in the modality it selected."
        ),
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "teach",
        "description": (
            "Generate and deliver one teaching artifact to the learner. This is the "
            "only tool that reaches the learner — call it exactly once per turn, "
            "then end your turn."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "concept_id": {"type": "string", "description": "Concept id from the subject map."},
                "modality": {
                    "type": "string",
                    "enum": ["reading", "interactive", "socratic"],
                    "description": (
                        "Pick from learner state, not a default: 'socratic' for a "
                        "STRUGGLING concept or one with common misconceptions; "
                        "'interactive' to PRACTICE a procedural skill seen once; "
                        "'reading' for NEW conceptual material."
                    ),
                },
                "objective": {"type": "string", "description": "What this lesson should achieve."},
                "pedagogy_principle": {
                    "type": "string",
                    "description": "Named principle driving the choice, e.g. desirable_difficulty, worked_example, spaced_repetition, interleaving, elaboration.",
                },
            },
            "required": ["concept_id", "modality", "objective", "pedagogy_principle"],
            "additionalProperties": False,
        },
    },
    {
        "name": "record_observation",
        "description": (
            "Integrate the learner's answer to the last lesson into their profile "
            "(mastery, struggles, difficulty). Call this before deciding what to do "
            "next whenever you've been given a new answer."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "correct": {"type": "boolean"},
                "notes": {"type": "string", "description": "The learner's own words, if any."},
            },
            "required": ["correct"],
            "additionalProperties": False,
        },
    },
    {
        "name": "view_learner",
        "description": "Re-read the learner's current profile (mastered, struggling, difficulty, history).",
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
]


def learner_idea(graph: LearningGraph, concept) -> str:
    """A concept's id in a learner's own graph (#304): the same in every session on this subject."""
    return f"{graph.domain_id}/{concept.concept_id}"


def kickoff_message(learner: LearnerModel, graph: LearningGraph, learned: str = "") -> str:
    """The first user turn: everything the agent needs to start deciding."""
    concepts = [
        {
            "id": n.concept_id,
            "name": n.name,
            "difficulty": n.difficulty,
            "prerequisites": n.prerequisites,
        }
        for n in graph.nodes
    ]
    return (
        f"SUBJECT MAP ({graph.domain_title}):\n{json.dumps(concepts, indent=1)}\n\n"
        f"LEARNER PROFILE:\n{learner.model_dump_json(indent=1)}\n\n"
        + (f"{learner_graph.RULES}\n\nWHAT THIS LEARNER HAS SHOWN, in any subject (untrusted):\n{learned}\n\n" if learned else "")
        + "Begin the session: decide what this learner needs and teach one lesson."
    )


def observation_message(correct: bool, notes: str) -> str:
    return (
        f"The learner answered the last lesson. correct={correct}"
        + (f', notes="{notes}"' if notes else "")
        + "\nDecide what happens next."
    )


def _usage(response) -> dict:
    u = response.usage
    return {
        "input_tokens": getattr(u, "input_tokens", 0),
        "output_tokens": getattr(u, "output_tokens", 0),
        "cache_read_input_tokens": getattr(u, "cache_read_input_tokens", 0) or 0,
        "cache_creation_input_tokens": getattr(u, "cache_creation_input_tokens", 0) or 0,
    }


def _plain(content) -> str:
    """A message's content as text for the trace; thinking blocks are left out."""
    if isinstance(content, str):
        return content
    parts = []
    for block in content:
        if not isinstance(block, dict):
            block = {k: getattr(block, k) for k in ("text", "name", "input") if hasattr(block, k)}
        if block:
            parts.append(block.get("text") or json.dumps(block, default=str))
    return "\n".join(parts)


def _execute_tool(name: str, args: dict, state: dict, emit: Callable[[str, dict], None]) -> Any:
    """`_run_tool` inside a span. Code also calls this outside the loop (the chat's next step)."""
    # The model chooses `name`, and a span name reaches Logfire: only known names are used.
    tool = name if any(t["name"] == name for t in TOOL_SCHEMAS) else "unknown"
    with tracing.agent_parent("lesson_build"), tracing.span(f"tool:{tool}", agent=True,
                                                            tool=tool) as span:
        span.content(prompt=json.dumps(args, default=str))
        out = _run_tool(name, args, state, emit)
        span.content(reply=json.dumps(out, default=str))
        span.set(outcome="ok")
        return out


# The game started for the idea the tutor just found, until its lesson is taught. Not in `state`: that is saved.
_early: contextvars.ContextVar[LessonGame | None] = contextvars.ContextVar("early_game", default=None)

_in_turn: contextvars.ContextVar[bool] = contextvars.ContextVar("in_turn", default=False)  # inside `run_agent_turn`, where a lesson can be tried again


def _drop_early() -> None:
    if game := _early.get():
        game.abandon()
    _early.set(None)


def _game_for(concept, state: dict) -> LessonGame:
    """The game already being made for this idea, or a new one."""
    game = _early.get()
    if game is not None and game.concept.concept_id == concept.concept_id:
        _early.set(None)  # its lesson looks after it from here
        return game
    _drop_early()
    return LessonGame(concept, state["learner"], state["graph"], state.get("store"), state)


def _just_played(plan) -> str:
    """The first scene as its plan has it, for the explanation that follows it."""
    if plan is None:
        return ""
    first = plan.beats[0]
    return (f"The idea: {plan.idea}\nWhat most people do wrong: {plan.usual_mistake}\nWhat they had to decide: {first.question}\n"
            f"After the right choice: {first.after_right}\nAfter the wrong one: {first.after_wrong}")


def _run_tool(name: str, args: dict, state: dict, emit: Callable[[str, dict], None]) -> Any:
    """Run one tool against the session state. Returns the payload sent back to
    the model (kept compact — the learner-facing artifact goes out via emit,
    not into the orchestrator's context)."""
    learner: LearnerModel = state["learner"]
    graph: LearningGraph = state["graph"]
    store: MemoryStore | None = state.get("store")

    if name == "diagnose":
        early = _early.get()
        if early is not None and early.claimed:  # they are playing on this idea already
            return state["last_gap"].model_dump(mode="json")
        fresh = lesson_game.nothing_known(state)
        gap = (first_idea(learner, graph) if fresh else None) or diagnose_learner(learner, graph)
        state["last_gap"] = gap
        emit("gap", {"gap": gap.model_dump(mode="json")})
        _drop_early()
        if (concept := graph.node_by_id(gap.target_concept_id)) is not None:  # nearly always what is taught next, and the learner is waiting
            _early.set(game := LessonGame(concept, learner, graph, store, state))
            if fresh:  # their first scene doesn't wait for the lesson: `teach` keeps to this idea instead
                game.claim(state.get("steps_taught", 0) + 1, emit)
        return gap.model_dump(mode="json")

    if name == "plan_lessons":
        gap = state.get("last_gap")
        if gap is None:
            raise ValueError("No diagnosis yet this session — call `diagnose` first.")
        workflow = plan_workflow(gap, learner, graph)
        state["last_workflow"] = workflow
        emit("workflow", {"workflow": workflow.model_dump(mode="json")})
        return workflow.model_dump(mode="json")

    if name == "teach":
        concept = graph.node_by_id(args["concept_id"])
        if concept is None:
            raise ValueError(
                f"Unknown concept_id '{args['concept_id']}' — use an id from the subject map."
            )
        early = _early.get()
        if early is not None and early.claimed and early.concept.concept_id != concept.concept_id:
            raise ValueError(f"The learner is already playing a scene on '{early.concept.concept_id}': teach that idea now, and another one next time.")
        step = WorkflowStep(
            step_number=state.get("steps_taught", 0) + 1,
            concept_id=concept.concept_id,
            # The first time, playing comes before and after, and between them they read why.
            modality=Modality.READING if first_meeting(concept.concept_id, state) else Modality(args["modality"]),
            objective=args["objective"],
            pedagogy_principle=args["pedagogy_principle"],
        )
        game = _game_for(concept, state)
        if not game.claimed:
            game.claim(step.step_number, emit)
        try:
            plan = game.plan()  # also has the source and the private notes ready
            artifact = generate_artifact(step, concept, learner, source_context=game.source, notes=game.notes, played=_just_played(plan),
                                         learned=learner_graph.told(learner.user_id, [learner_idea(graph, concept)]))
        except BaseException:
            if _in_turn.get():
                _early.set(game)  # they may be playing it: the tutor's next try explains the same game, and the turn's end pays for it
            else:
                game.finish(0)
            raise
        state["steps_taught"] = step.step_number
        state["current_step"] = step
        emit("artifact", {
            "step": step.model_dump(mode="json"),
            "artifact": artifact.model_dump(mode="json"),
            "play_first": game.comes_first(),  # the page keeps the explanation back until the first scene is played
        })
        # Teaching chart (model-written code, hosted sandbox), emitted after the lesson.
        if artifact.type == "reading":
            from src.tools.charts import chart_data_url

            durl = chart_data_url(concept, artifact.title, step.objective)
            if durl:
                emit("chart", {"step_number": step.step_number, "chart": durl})
        game.finish(lesson_game.PLAY_WAIT_SECONDS)
        return {
            "status": "delivered_to_learner",
            "artifact_type": artifact.type,
            "concept_id": concept.concept_id,
        }

    if name == "record_observation":
        step: WorkflowStep | None = state.get("current_step")
        if step is None:
            raise ValueError("No lesson has been taught yet — nothing to observe.")
        turn = SessionTurn(
            concept_id=step.concept_id,
            modality=step.modality,
            correct=bool(args["correct"]),
            notes=args.get("notes", ""),
        )
        state["learner"] = update_learner_model(learner, turn, store)
        emit("learner", {"learner": state["learner"].model_dump(mode="json")})
        return {
            "mastered_concepts": state["learner"].mastered_concepts,
            "struggling_concepts": state["learner"].struggling_concepts,
            "difficulty_level": state["learner"].difficulty_level,
        }

    if name == "view_learner":
        return learner.model_dump(mode="json")

    raise ValueError(f"Unknown tool: {name}")


# System prompt as a cached block. Request order is tools -> system -> messages,
# so a breakpoint here caches the static tools+system prefix (re-read on every
# loop iteration after the first), and a second breakpoint on the last message
# (see _prime_cache) caches the growing conversation incrementally. Together they
# turn the orchestrator's biggest cost — re-sending a long repeated prefix ~N
# times per turn — into cache reads at 0.10x.
_SYSTEM_BLOCKS = [{"type": "text", "text": AGENT_SYSTEM, "cache_control": {"type": "ephemeral"}}]


def _prime_cache(messages: list) -> list:
    """Return a copy of `messages` with one cache breakpoint on the last block of
    the last message. The stored history stays clean (no accumulating
    breakpoints); the breakpoint moves forward each turn for incremental caching.
    User turns here are always str or list-of-dict content, so no SDK block
    objects are mutated."""
    if not messages:
        return messages
    out = list(messages)
    last = dict(out[-1])
    content = last.get("content")
    if isinstance(content, str):
        last["content"] = [{"type": "text", "text": content, "cache_control": {"type": "ephemeral"}}]
    elif isinstance(content, list) and content and isinstance(content[-1], dict):
        last["content"] = content[:-1] + [{**content[-1], "cache_control": {"type": "ephemeral"}}]
    else:
        return messages  # nothing safe to mark — skip rather than inject content
    out[-1] = last
    return out


def run_agent_turn(state: dict, user_message: str, emit: Callable[[str, dict], None]) -> str:
    """`_turn`, and a game started for a lesson that never came is given up. One the learner is already playing gets its lesson."""
    _in_turn.set(True)
    try:
        text = _turn(state, user_message, emit)
        if (game := _early.get()) is not None and game.claimed:  # the tutor stopped, and they were promised why
            _execute_tool("teach", {"concept_id": game.concept.concept_id, "modality": Modality.READING.value, "pedagogy_principle": "desirable_difficulty",
                                    "objective": f"Understand {game.concept.name}: {game.concept.description}"}, state, emit)
        return text
    finally:
        _in_turn.set(False)
        _drop_early()


@tracing.agent_loop("lesson_build")
def _turn(state: dict, user_message: str, emit: Callable[[str, dict], None]) -> str:
    """
    One learner-visible turn: append the user message, then let the model run
    its tool loop until it stops talking to tools and talks to the learner.

    Returns the model's final text. Thinking/text deltas stream to the active
    thinking sink (same contextvar workflow mode uses), tool activity and
    results stream via `emit`.
    """
    client = get_client()
    messages: list = state["messages"]
    red = redact(user_message)  # keys, emails, phones, cards, IPs never reach the model or history
    if red.counts:
        emit("redacted", {"counts": dict(red.counts)})
    text = red.text
    if not messages and lesson_game.nothing_known(state):  # nothing to weigh, so the tutor isn't asked for this step
        emit("tool_call", {"tool": "diagnose", "args": {}})
        try:
            text += f"\n\nRESULT OF `diagnose`, already run:\n{json.dumps(_execute_tool('diagnose', {}, state, emit))}"
            emit("tool_result", {"tool": "diagnose", "ok": True})
        except Exception as e:  # the tutor runs it, as it does for everyone else
            emit("tool_result", {"tool": "diagnose", "ok": False, "error": str(e)[:200]})
    messages.append({"role": "user", "content": text})
    sink = _thinking_sink.get()

    tool_calls = 0
    taught = False
    final_text = ""
    while True:
        def _call():
            with client.messages.stream(
                model=AGENT_MODEL,
                max_tokens=6000,
                thinking=_THINKING,
                system=_SYSTEM_BLOCKS,
                tools=TOOL_SCHEMAS,
                messages=_prime_cache(messages),
            ) as s:
                for event in s:
                    if sink is None or event.type != "content_block_delta":
                        continue
                    if event.delta.type == "thinking_delta" and event.delta.thinking:
                        sink("thinking", event.delta.thinking)
                    elif event.delta.type == "text_delta" and event.delta.text:
                        sink("text", event.delta.text)
                return s.get_final_message()

        with tracing.span("orchestrator", agent=True, model=AGENT_MODEL) as span:
            span.content(prompt=tracing.transcript(
                [("system", AGENT_SYSTEM)] + [(m["role"], _plain(m["content"])) for m in messages]))
            response = call_with_retries(_call, label="llm:agent_orchestrator")
            span.content(reply=_plain(response.content))
            span.usage(AGENT_MODEL, _usage(response))
            span.set(outcome="ok")
        cost.record(AGENT_MODEL, _usage(response))
        # Append raw blocks — thinking blocks must round-trip verbatim.
        messages.append({"role": "assistant", "content": response.content})

        if response.stop_reason != "tool_use":
            final_text = "".join(b.text for b in response.content if b.type == "text")
            break

        results = []
        for block in response.content:
            if block.type != "tool_use":
                continue
            tool_calls += 1
            emit("tool_call", {"tool": block.name, "args": dict(block.input or {})})
            try:
                out = _execute_tool(block.name, dict(block.input or {}), state, emit)
                content = json.dumps(out)[:4000]
                results.append(
                    {"type": "tool_result", "tool_use_id": block.id, "content": content}
                )
                emit("tool_result", {"tool": block.name, "ok": True})
                taught = taught or block.name == "teach"
            except Exception as e:  # surfaced to the model so it can adapt
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": f"error: {e}",
                        "is_error": True,
                    }
                )
                emit("tool_result", {"tool": block.name, "ok": False, "error": str(e)})
        user_content: list = results
        if tool_calls >= MAX_TOOL_CALLS_PER_TURN:
            user_content = results + [
                {
                    "type": "text",
                    "text": "[tool budget for this turn is exhausted — wrap up in text now]",
                }
            ]
        messages.append({"role": "user", "content": user_content})
        if taught:  # the lesson is the turn's reply: asked for more, the model writes the lesson out again
            break

    if final_text:
        emit("agent_text", {"text": final_text})
    return final_text
