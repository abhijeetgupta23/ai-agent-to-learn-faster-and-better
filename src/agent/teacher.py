"""The teacher: one checked TeacherTurn per learner message (#140)."""

from langchain.agents import create_agent
from langchain_core.messages import AIMessage, HumanMessage

from src.agent.middleware import CostMeterMiddleware, GateMiddleware, _text_of, parse_turn
from src.agent.teacher_state import TeacherState
from src.harness import ExternalCallError, call_with_retries
from src.harness.cost import BudgetExceeded
from src.llm import TEACHER_DEFAULT_MODELS, teacher_chat_model
from src.memory.patterns import count_patterns, usable_patterns
from src.redact import redact
from src.schemas import FEEDBACK_MAX_WORDS, TEXT_MAX_WORDS, TeacherAction, TeacherTurn

TEACHER_BACKUP_PROVIDER = "anthropic"  # tried once when the default model keeps failing (#169)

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
a question. Prefer asking over telling. Use "card" only to show the before/after card."""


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
        system_prompt=SYSTEM_PROMPT,
        middleware=[GateMiddleware(state), CostMeterMiddleware()],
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

    def attempt(m, label):
        try:
            return call_with_retries(lambda: invoke(m), label=label)
        except ExternalCallError as e:
            if isinstance(e.cause, BudgetExceeded):
                raise e.cause from e  # a spend cap is not an upstream failure; callers handle it as before
            raise

    if model is not None:
        result = attempt(model, "llm:teacher")
    else:
        try:
            result = attempt(teacher_chat_model(), "llm:teacher")
        except ExternalCallError as e:
            if not e.transient:
                raise
            # Name the backup's model: ADAPTIVE_LEARNING_TEACHER_MODEL may hold an OpenRouter id.
            backup = teacher_chat_model(TEACHER_BACKUP_PROVIDER, TEACHER_DEFAULT_MODELS[TEACHER_BACKUP_PROVIDER])
            result = attempt(backup, "llm:teacher:backup")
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
