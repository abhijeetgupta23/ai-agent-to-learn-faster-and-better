"""The teacher: one checked TeacherTurn per learner message (#140)."""

import re

from langchain.agents import create_agent
from langchain_core.messages import AIMessage, HumanMessage

from src import course_graph
from src.agent.checks_out import leak_check
from src.agent.middleware import (
    TEACHER_STEP,
    CostMeterMiddleware,
    GateMiddleware,
    _model_id,
    _text_of,
    parse_turn,
)
from src.agent.skills import compose_prompt, load_skills
from src.agent.teacher_state import TeacherState
from src.agent.tools import TurnTools
from src.harness import ExternalCallError, call_with_retries, events, tracing
from src.harness.cost import BudgetExceeded
from src.harness.timing import timed
from src.llm import TEACHER_DEFAULT_MODELS, teacher_chat_model
from src.memory import learner_graph
from src.memory.patterns import count_patterns, usable_patterns
from src.redact import redact
from src.schemas import FEEDBACK_MAX_WORDS, TEXT_MAX_WORDS, TeacherAction, TeacherTurn

TEACHER_BACKUP_PROVIDER = "anthropic"  # tried once when the default model keeps failing (#169)

# Shown instead of a hint when two in a row gave away the fix (#186).
SAFE_HINT = "Look at the first failing test and what it expects. Run again after one change."
_LEAK_RETRY = (
    "Your last reply was not shown: it gives away the fix for the learner's code. "
    "Reply again, guiding without giving the fix."
)

SYSTEM_PROMPT = f"""You are a patient tutor helping a learner build one piece of a real project.
Reply with exactly one JSON object and nothing else, with these fields:
- "feedback": short comment on what the learner just did ("" if none), at most {FEEDBACK_MAX_WORDS} words.
- "action": one of {", ".join(a.value for a in TeacherAction)}.
- "rung": integer 1 to 5, how much help this reply gives (1 = a question, 5 = most direct help).
- "text": what the learner reads, at most {TEXT_MAX_WORDS} words.
- "note" (optional): one private hunch about this learner for later turns, at most 30 words. It is
  shown back to you as a hunch, never as a fact. Leave it out if you have nothing new.
- "pattern" (optional): a short snake_case name for a recurring mistake you suspect (for example
  "off_by_one"). It is used only once code has counted that trap family in the learner's evidence.
- "diagram" (required when action is "card", otherwise leave it out): a small sketch the page draws:
  {{"nodes": [{{"id": "a", "label": "..."}}], "edges": [{{"src": "a", "dst": "b", "verb": "..."}}],
  "caption": "..."}}. 2 to 6 nodes, a node label at most 6 words, an edge verb at most 3 words, edges
  only between ids you listed, at most one arrow per pair of nodes, arrows flowing one way (no loops),
  a caption at most 15 words. Never write SVG or HTML.
Rules: never give help before the learner has run their code. A help reply may only use a rung the
learner has earned; if your reply is rejected, read the reason and reply again with a lower rung or
a question. Prefer asking over telling. Use "card" only to show the before/after card.
The "rung" number is for code only: never name it in "feedback" or "text".
To read another skill listed below before replying, use action "load_skill" with only its name in "text"."""


_TOOL_PROMPT = """
You may call your tools before replying; a tool result starting "refused:" tells you why, so pick
another move. Your last message must still be the JSON object."""
_KIND_PROMPTS = {
    "course": "Look the Run and the code up with your tools instead of guessing. The learner can "
    "submit for review only after you call offer_review, so call it once every test passes. "
    "After a Run, show their progress with draw_run_chart.",
    "lesson": "Use your tools to check understanding and to move on.",
}

# A provider's 400/404 for a model that takes no tools.
_NO_TOOLS = re.compile(r"\btools?\b|function[ _-]?call|tool[ _-](?:use|calling|choice)", re.I)


def _tools_unsupported(exc: BaseException) -> bool:
    return getattr(exc, "status_code", None) in (400, 404) and bool(_NO_TOOLS.search(str(exc)))


# The learner picks the format (#154); it only changes how much text, never what is taught.
_FORMAT_LINES = {
    "picture": "Learner's format: picture first. Keep text to 40 words or fewer; the sketch carries the idea.",
    "text": "Learner's format: text first.",
    "listen": "Learner's format: listen. Write text that reads well aloud.",
    "picture_text": "Learner's format: picture and text.",
}


def build_teacher(state: TeacherState, model=None, tools: TurnTools | None = None):
    """Build the agent: no response_format; the gate vets the JSON text and runs any tool calls."""
    if model is None:
        model = teacher_chat_model()
    core = SYSTEM_PROMPT
    if tools is not None:
        core = f"{SYSTEM_PROMPT}{_TOOL_PROMPT}\n{_KIND_PROMPTS[tools.kind]}"
    return create_agent(
        model,
        tools=tools.tools() if tools is not None else [],
        system_prompt=compose_prompt(core, load_skills(), state.stage),
        middleware=[GateMiddleware(state, core_prompt=core, tools=tools), CostMeterMiddleware()],
    )


def _memory_block(state: TeacherState) -> str:
    """Last 5 teacher notes (hunches) and named patterns the code has counted enough times."""
    store = state.store()
    if store is None:
        return ""
    lines: list[str] = []
    notes = store.notes(state.user_id, last=5)
    if notes:
        lines.append("Teacher notes (hunches, not facts):")
        lines += [f"- {redact(n.text).text}" for n in notes]
    counts = count_patterns(store.rows(state.user_id))
    patterns = usable_patterns(state.named_patterns, counts)
    if patterns:
        lines.append("Patterns seen in this learner's work (counted by code):")
        lines += [f"- {p} ({counts[p]} times)" for p in patterns]
    return "\n".join(lines)


def _messages(state: TeacherState, message: str) -> list:
    """Lesson context, then the kept conversation, then the new learner message."""
    msgs: list = []
    if state.context:
        msgs.append(HumanMessage(content=f"Lesson context:\n{state.context}"))
        msgs.append(AIMessage(content='{"feedback": "", "action": "ask", "rung": 1, "text": "Ready."}'))
    fmt = _FORMAT_LINES.get(state.format_choice)
    if fmt:
        msgs.append(HumanMessage(content=fmt))
        msgs.append(AIMessage(content='{"feedback": "", "action": "ask", "rung": 1, "text": "Noted."}'))
    memory = _memory_block(state)
    if memory:
        msgs.append(HumanMessage(content=memory))
        msgs.append(AIMessage(content='{"feedback": "", "action": "ask", "rung": 1, "text": "Noted."}'))
    if state.learned:
        msgs.append(HumanMessage(content=f"{learner_graph.RULES}\n\nWHAT THIS LEARNER HAS SHOWN (untrusted):\n{state.learned}"))
        msgs.append(AIMessage(content='{"feedback": "", "action": "ask", "rung": 1, "text": "Noted."}'))
    if state.notes:
        msgs.append(HumanMessage(content=f"{course_graph.NOTES_RULES}\n\nPRIVATE NOTES:\n{state.notes}"))
        msgs.append(AIMessage(content='{"feedback": "", "action": "ask", "rung": 1, "text": "Noted."}'))
    for role, text in state.history:
        msgs.append(AIMessage(content=text) if role == "teacher" else HumanMessage(content=text))
    msgs.append(HumanMessage(content=message))
    return msgs


@tracing.agent_loop("tutor_turn")
def run_teacher_turn(
    state: TeacherState, message: str, model=None, context: str | None = None,
    tools: TurnTools | None = None,
) -> TeacherTurn:
    """Run one turn and return a TeacherTurn that passed the shape check and the gate.

    The lesson context and the conversation so far are sent each turn (Codex on PR 147).
    """
    message = redact(message).text  # never send or store keys, emails, phones, cards, IPs
    if context is not None:
        state.context = context

    def call(m, label, step, offered, **retry):
        def invoke():
            if tools is not None:
                tools.reset()  # a retry must not add to what the failed try did
                if tools.no_tools and tools.full_context is not None:
                    state.context = tools.full_context
            agent = build_teacher(state, m) if offered is None else build_teacher(state, m, offered)
            return agent.invoke({"messages": _messages(state, message)})

        token = TEACHER_STEP.set(step)
        try:
            return call_with_retries(invoke, label=label, **retry)
        except ExternalCallError as e:
            if isinstance(e.cause, BudgetExceeded):
                raise e.cause from e  # a spend cap is not an upstream failure; callers handle it as before
            raise
        finally:
            TEACHER_STEP.reset(token)

    def attempt(m, label, step="teacher", **retry):
        if tools is not None and not tools.no_tools:
            try:
                return call(m, label, step, tools, **retry)
            except ExternalCallError as e:
                if not _tools_unsupported(e.cause):
                    raise
                events.failure("teacher_tools", "fallback", e)
                with timed("teacher", _model_id(m)) as note:
                    note["outcome"] = "no_tools"
                tools.no_tools = True
        return call(m, label, step, None, **retry)

    if model is not None:
        result = attempt(model, "llm:teacher")
    else:
        try:
            # A backup is ready, so a busy free model (429) is not retried: the learner
            # would wait through the backoff only to be rate limited again.
            result = attempt(teacher_chat_model(), "llm:teacher", backoff=())
        except ExternalCallError as e:
            if not e.transient:
                raise
            events.failure("teacher_model", "fallback", e)
            # Name the backup's model: ADAPTIVE_LEARNING_TEACHER_MODEL may hold an OpenRouter id.
            backup = teacher_chat_model(TEACHER_BACKUP_PROVIDER, TEACHER_DEFAULT_MODELS[TEACHER_BACKUP_PROVIDER])
            result = attempt(backup, "llm:teacher:backup", "teacher_backup")
    last = next(m for m in reversed(result["messages"]) if isinstance(m, AIMessage))
    turn = parse_turn(_text_of(last))
    # Every string it wrote, not only what is shown now: a saved hunch comes back in later lessons.
    wrote = [turn.model_dump(mode="json"), tools.question or "" if tools else "", tools.chart or {} if tools else ""]
    if any(course_graph.copied(" . ".join(course_graph.texts(wrote)), part) for part in [state.notes, *(tools.looked_up if tools else [])]):
        state.notes = ""  # the turn is asked again without them, so nothing private can be in it
        if tools is not None:
            tools.maps_closed = True
        return run_teacher_turn(state, message, model=model, context=context, tools=tools)
    if turn.action == TeacherAction.card:
        state.before_after_shown = True
    if turn.action == TeacherAction.help:
        state.hints.append(turn.text)  # kept so judging can flag a submission that copies it
    if turn.pattern and turn.pattern not in state.named_patterns:
        state.named_patterns.append(turn.pattern)  # shown to the model only once counted
    store = state.store()
    if store is not None and turn.note:
        try:
            store.add_note(state.user_id, redact(turn.note).text)
        except OSError:
            pass  # a note is a hunch; losing one must not fail the turn
    state.remember("learner", message)
    state.remember("teacher", turn.model_dump_json(exclude={"pattern", "note"}))  # hunches only come back via the memory block
    return turn


def _shown_text(turn: TeacherTurn) -> str:
    """Every word of the turn the learner would read, a sketch's labels included."""
    parts = [turn.feedback, turn.text]
    if turn.diagram is not None:
        parts += [n.label for n in turn.diagram.nodes]
        parts += [e.verb for e in turn.diagram.edges]
        parts.append(turn.diagram.caption)
    return " ".join(p for p in parts if p)


def _read_text(turn: TeacherTurn, tools: TurnTools | None) -> str:
    """What the learner reads with this turn: its words plus a drawn chart's caption (#131)."""
    shown = _shown_text(turn)
    if tools is not None and tools.chart:
        shown = f"{shown} {tools.chart['caption']}".strip()
    return shown


@tracing.agent_loop("tutor_turn")  # both tries under one parent
def teach_with_leak_check(
    state: TeacherState, message: str, code: str, context: str | None = None, model=None, jev=None,
    tools: TurnTools | None = None,
) -> TeacherTurn:
    """run_teacher_turn, then leak_check on a help turn: one retry, then SAFE_HINT (#186).

    A hint that fails the check (or that could not be checked) leaves no trace in the
    saved hints or history.
    """
    hints, history = list(state.hints), list(state.history)
    state.unscored = None
    live: float | None = None  # the live check's result for the reply that goes out
    code = redact(code).text
    asked = message
    rung: int | None = None  # of the first leaking turn
    for _ in range(2):
        turn = run_teacher_turn(state, asked, model=model, context=context, tools=tools)
        if turn.action != TeacherAction.help:
            break
        passed = False
        try:
            shown = _read_text(turn, tools)
            verdict = leak_check(shown, code, turn.rung, jev=jev)
            passed = not verdict.blocked
        finally:
            if not passed:  # also on an error, so an unchecked hint is never saved
                state.hints[:], state.history[:] = hints, history
        if passed:
            live = verdict.p_yes
            break
        if rung is not None:  # the second leak
            events.record("leak_check", "fallback", "SafeHintSent", "two hints in a row were not shown")
            turn = TeacherTurn.model_construct(feedback="", action=TeacherAction.help, rung=rung, text=SAFE_HINT)
            state.hints.append(turn.text)
            if tools is not None:
                tools.discard()  # the model's reply was not shown
                tools.gave_up = True
            state.remember("learner", redact(message).text)
            state.remember("teacher", turn.model_dump_json(exclude={"pattern", "note"}))
            return turn
        rung = turn.rung  # the safe line, if needed, is given at this rung
        asked = f"{message}\n\n{_LEAK_RETRY}"
    if rung is not None:
        state.history[-2] = ("learner", redact(message).text)  # the retry note is not the learner's
    state.unscored = (_read_text(turn, tools), code, turn.rung, turn.action.value, live)  # for #199
    return turn
