"""The teacher: one checked TeacherTurn per learner message (#140)."""

from langchain.agents import create_agent
from langchain_core.messages import AIMessage, HumanMessage

from src.agent.middleware import CostMeterMiddleware, GateMiddleware, _text_of, parse_turn
from src.agent.teacher_state import TeacherState
from src.redact import redact
from src.schemas import FEEDBACK_MAX_WORDS, TEXT_MAX_WORDS, TeacherAction, TeacherTurn

SYSTEM_PROMPT = f"""You are a patient tutor helping a learner build one piece of a real project.
Reply with exactly one JSON object and nothing else, with these fields:
- "feedback": short comment on what the learner just did ("" if none), at most {FEEDBACK_MAX_WORDS} words.
- "action": one of {", ".join(a.value for a in TeacherAction)}.
- "rung": integer 1 to 5, how much help this reply gives (1 = a question, 5 = most direct help).
- "text": what the learner reads, at most {TEXT_MAX_WORDS} words.
Rules: never give help before the learner has run their code. A help reply may only use a rung the
learner has earned; if your reply is rejected, read the reason and reply again with a lower rung or
a question. Prefer asking over telling. Use "card" only to show the before/after card."""


def build_teacher(state: TeacherState, model=None):
    """Build the agent: no tools, no response_format; the gate vets the JSON text."""
    if model is None:
        from src.llm import teacher_chat_model

        model = teacher_chat_model()
    return create_agent(
        model,
        tools=[],
        system_prompt=SYSTEM_PROMPT,
        middleware=[GateMiddleware(state), CostMeterMiddleware()],
    )


def _messages(state: TeacherState, message: str) -> list:
    """Lesson context, then the kept conversation, then the new learner message."""
    msgs: list = []
    if state.context:
        msgs.append(HumanMessage(content=f"Lesson context:\n{state.context}"))
        msgs.append(AIMessage(content='{"feedback": "", "action": "ask", "rung": 1, "text": "Ready."}'))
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
    agent = build_teacher(state, model)
    result = agent.invoke({"messages": _messages(state, message)})
    last = next(m for m in reversed(result["messages"]) if isinstance(m, AIMessage))
    turn = parse_turn(_text_of(last))
    if turn.action == TeacherAction.card:
        state.before_after_shown = True
    if turn.action == TeacherAction.help:
        state.hints.append(turn.text)  # kept so judging can flag a submission that copies it
    state.remember("learner", message)
    state.remember("teacher", turn.model_dump_json())
    return turn
