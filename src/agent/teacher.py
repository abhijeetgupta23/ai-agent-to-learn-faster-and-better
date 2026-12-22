"""The teacher: one checked TeacherTurn per learner message (#140)."""

from langchain.agents import create_agent
from langchain_core.messages import AIMessage, HumanMessage

from src.agent.checks_out import leak_check
from src.agent.middleware import (
    TEACHER_STEP,
    CostMeterMiddleware,
    GateMiddleware,
    _text_of,
    parse_turn,
)
from src.agent.skills import compose_prompt, load_skills
from src.agent.teacher_state import TeacherState
from src.harness import ExternalCallError, call_with_retries, events, tracing
from src.harness.cost import BudgetExceeded
from src.llm import TEACHER_DEFAULT_MODELS, teacher_chat_model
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
To read another skill listed below before replying, use action "load_skill" with only its name in "text"."""


# The learner picks the format (#154); it only changes how much text, never what is taught.
_FORMAT_LINES = {
    "picture": "Learner's format: picture first. Keep text to 40 words or fewer; the sketch carries the idea.",
    "text": "Learner's format: text first.",
    "listen": "Learner's format: listen. Write text that reads well aloud.",
    "picture_text": "Learner's format: picture and text.",
}


def build_teacher(state: TeacherState, model=None):
    """Build the agent: no tools, no response_format; the gate vets the JSON text."""
    if model is None:
        model = teacher_chat_model()
    return create_agent(
        model,
        tools=[],
        system_prompt=compose_prompt(SYSTEM_PROMPT, load_skills(), state.stage),
        middleware=[GateMiddleware(state, core_prompt=SYSTEM_PROMPT), CostMeterMiddleware()],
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
    for role, text in state.history:
        msgs.append(AIMessage(content=text) if role == "teacher" else HumanMessage(content=text))
    msgs.append(HumanMessage(content=message))
    return msgs


@tracing.agent_loop("tutor_turn")
def run_teacher_turn(
    state: TeacherState, message: str, model=None, context: str | None = None
) -> TeacherTurn:
    """Run one turn and return a TeacherTurn that passed the shape check and the gate.

    The lesson context and the conversation so far are sent each turn (Codex on PR 147).
    """
    message = redact(message).text  # never send or store keys, emails, phones, cards, IPs
    if context is not None:
        state.context = context
    msgs = _messages(state, message)

    def invoke(m):
        return build_teacher(state, m).invoke({"messages": msgs})

    def attempt(m, label, step="teacher", **retry):
        token = TEACHER_STEP.set(step)
        try:
            return call_with_retries(lambda: invoke(m), label=label, **retry)
        except ExternalCallError as e:
            if isinstance(e.cause, BudgetExceeded):
                raise e.cause from e  # a spend cap is not an upstream failure; callers handle it as before
            raise
        finally:
            TEACHER_STEP.reset(token)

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


@tracing.agent_loop("tutor_turn")  # both tries under one parent
def teach_with_leak_check(
    state: TeacherState, message: str, code: str, context: str | None = None, model=None, jev=None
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
        turn = run_teacher_turn(state, asked, model=model, context=context)
        if turn.action != TeacherAction.help:
            break
        passed = False
        try:
            verdict = leak_check(_shown_text(turn), code, turn.rung, jev=jev)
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
            state.remember("learner", redact(message).text)
            state.remember("teacher", turn.model_dump_json(exclude={"pattern", "note"}))
            return turn
        rung = turn.rung  # the safe line, if needed, is given at this rung
        asked = f"{message}\n\n{_LEAK_RETRY}"
    if rung is not None:
        state.history[-2] = ("learner", redact(message).text)  # the retry note is not the learner's
    state.unscored = (_shown_text(turn), code, turn.rung, turn.action.value, live)  # for #199
    return turn
