"""LangChain middleware that keeps model calls under the existing spend caps (#138)."""

import contextvars
import json
import re
from contextlib import contextmanager

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ModelResponse
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from pydantic import ValidationError

from src.agent.gate import check_turn
from src.agent.skills import STAGE_SKILL, SkillRefused, compose_prompt, load_skills, request_skill
from src.agent.teacher_state import TeacherState
from src.harness import cost, events, tracing
from src.harness.timing import timed
from src.schemas import TEXT_MAX_WORDS, GateLog, TeacherAction, TeacherTurn

MAX_ATTEMPTS = 3

# The label of the teacher's timing lines; run_teacher_turn sets it for the backup.
TEACHER_STEP = contextvars.ContextVar("teacher_step", default="teacher")


def _model_id(model) -> str:
    return getattr(model, "model_name", None) or getattr(model, "model", None) or "unknown"

_SAFE_TEXT = "Run your code and tell me what you see first."

# Built under the configured word cap, so a small TEXT_MAX_WORDS can't stop the
# server from importing this module (Codex on PR 147).
def safe_turn(cap: int = TEXT_MAX_WORDS) -> TeacherTurn:
    """The fixed fallback turn, cut to `cap` words."""
    text = " ".join(_SAFE_TEXT.split()[: max(1, cap)])
    return TeacherTurn.model_construct(feedback="", action=TeacherAction.ask, rung=1, text=text)


SAFE_TURN = safe_turn()


def _usage_dict(msg: AIMessage) -> dict:
    """Map LangChain usage_metadata onto the keys cost.usd_for reads."""
    meta = getattr(msg, "usage_metadata", None) or {}
    details = meta.get("input_token_details") or {}
    cache_read = details.get("cache_read", 0) or 0
    cache_write = details.get("cache_creation", 0) or 0
    # LangChain's input_tokens already includes cached tokens; cost.usd_for
    # expects the uncached part only, so subtract them (Codex, PR 146).
    uncached = max(0, (meta.get("input_tokens", 0) or 0) - cache_read - cache_write)
    return {
        "input_tokens": uncached,
        "output_tokens": meta.get("output_tokens", 0),
        "cache_read_input_tokens": cache_read,
        "cache_creation_input_tokens": cache_write,
    }


class CostMeterMiddleware(AgentMiddleware):
    """Refuse a model call once the daily cap is reached; record tokens and dollars after it."""

    def __init__(self, cap_usd: float | None = None, model_name: str | None = None) -> None:
        super().__init__()
        self._cap_usd = cap_usd
        self._model_name = model_name

    def _cap(self) -> float:
        if self._cap_usd is not None:
            return self._cap_usd
        from src.server import guards  # late: read the live cap

        return guards.DAILY_USD_CAP

    def _name(self, request) -> str:
        if self._model_name:
            return self._model_name
        return _model_id(getattr(request, "model", None))

    def _record(self, request, response) -> None:
        msgs = response.result if hasattr(response, "result") else [response]
        for msg in msgs:
            if isinstance(msg, AIMessage):
                cost.record(self._name(request), _usage_dict(msg))
                if msg.usage_metadata:  # the teacher attempt's span; never guessed
                    tracing.current().usage(self._name(request), _usage_dict(msg))
                return

    def wrap_model_call(self, request, handler):
        cost.check_daily_cap(self._cap())
        response = handler(request)
        self._record(request, response)
        return response

    async def awrap_model_call(self, request, handler):
        cost.check_daily_cap(self._cap())
        response = await handler(request)
        self._record(request, response)
        return response


def _text_of(msg: AIMessage) -> str:
    c = msg.content
    if isinstance(c, list):
        c = "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in c)
    return str(c).strip()


def parse_turn(text: str) -> TeacherTurn:
    """Parse the model's JSON text (optionally fenced) into a TeacherTurn; raises ValueError."""
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    try:
        return TeacherTurn.model_validate(json.loads(t))
    except (json.JSONDecodeError, ValidationError) as e:
        raise ValueError(str(e)) from e


def _gate_name(reason: str) -> str:
    if reason.startswith("tool call"):
        return "tool"
    if reason.startswith("try first"):
        return "try_first"
    return "rung"


class GateMiddleware(AgentMiddleware):
    """Vet each teacher reply: shape, then the teaching rules; re-ask up to 3 attempts, else SAFE_TURN.

    A `load_skill` reply (skill name in `text`) adds that skill to `core_prompt` and asks again;
    that is not a failed attempt. A refused request is one (#186).

    Put it before CostMeterMiddleware in the middleware list: the first entry is the outermost, so
    every inner model attempt passes through the cost meter.
    """

    def __init__(self, state: TeacherState, core_prompt: str = "") -> None:
        super().__init__()
        self._state = state
        self._core = core_prompt

    def _vet(self, msg: AIMessage, attempt: int) -> tuple[TeacherTurn | None, str]:
        try:
            turn = parse_turn(_text_of(msg))
        except ValueError as e:
            reason = f"reply is not a valid TeacherTurn JSON object: {e}"
            self._state.gate_log.append(GateLog(gate="shape", attempt=attempt, reason=reason))
            return None, reason
        reasons = check_turn(turn, self._state, getattr(msg, "tool_calls", None) or ())
        if reasons:
            self._state.gate_log.append(
                GateLog(gate=_gate_name(reasons[0]), attempt=attempt, reason="; ".join(reasons))
            )
            return None, "; ".join(reasons)
        return turn, ""

    @staticmethod
    def _retry_request(request, msg: AIMessage, note: str):
        return request.override(messages=[*request.messages, msg, HumanMessage(content=note)])

    @staticmethod
    def _final(turn: TeacherTurn) -> ModelResponse:
        return ModelResponse(result=[AIMessage(content=turn.model_dump_json())])

    def _add_skill(self, name: str, loaded: list[str]) -> str:
        """Add the named skill to `loaded`; return why it was refused, or "" when added."""
        skills = load_skills()
        try:
            request_skill(name, skills, loaded)
        except SkillRefused as e:
            return str(e)
        # Asking again for what the prompt already holds would loop without using an attempt.
        if name in loaded or name == STAGE_SKILL[self._state.stage]:
            return f"skill {name} is already loaded"
        loaded.append(name)
        return ""

    def _step(self, request, msg: AIMessage, attempt: int, loaded: list[str]):
        """Handle one reply: (turn, request, attempt). `turn` is None when the model is asked again."""
        turn, reason = self._vet(msg, attempt)
        if turn and turn.action == TeacherAction.load_skill:
            name = turn.text.strip()
            reason = self._add_skill(name, loaded)
            if not reason:
                prompt = compose_prompt(self._core, load_skills(), self._state.stage, loaded)
                request = self._retry_request(
                    request, msg, f"Skill {name} is now in your instructions. Reply with one TeacherTurn JSON object."
                )
                return None, request.override(system_message=SystemMessage(content=prompt)), attempt
            self._state.gate_log.append(GateLog(gate="tool", attempt=attempt, reason=reason))
        elif turn:
            return turn, request, attempt
        note = f"Your last reply was rejected: {reason}. Reply again with one valid TeacherTurn JSON object."
        return None, self._retry_request(request, msg, note), attempt + 1

    @contextmanager
    def _timed(self, request):
        """One attempt: a timing line and an agent span holding what the model was sent."""
        model = _model_id(getattr(request, "model", None))
        with timed(TEACHER_STEP.get(), model, agent=True) as note:
            system = getattr(request, "system_message", None)
            sent = ([system] if system else []) + list(request.messages)
            tracing.current().content(
                prompt=tracing.transcript([(m.type, str(m.content)) for m in sent]))
            yield note

    def _answer(self, note: dict, request, resp, attempt: int, loaded: list[str]):
        """_step on a handler's response; a reply that costs an attempt is logged as rejected."""
        msg = next((m for m in resp.result if isinstance(m, AIMessage)), AIMessage(content=""))
        span = tracing.current()
        span.content(reply=_text_of(msg))
        span.set(attempt=attempt)
        turn, request, after = self._step(request, msg, attempt, loaded)
        if turn is None and after > attempt:
            note["outcome"] = "rejected"
            span.set(reason=self._state.gate_log[-1].gate)  # the gate's code, never its text
        return turn, request, after
    def _give_up(self, start: int) -> ModelResponse:
        """SAFE_TURN, recorded with the gate that rejected each attempt of this call."""
        gates = ", ".join(g.gate for g in self._state.gate_log[start:])
        events.record("teacher_gate", "fallback", "AttemptsExhausted", gates)
        return self._final(SAFE_TURN)

    def wrap_model_call(self, request, handler):
        attempt, loaded, start = 1, [], len(self._state.gate_log)
        while attempt <= MAX_ATTEMPTS:
            with self._timed(request) as note:
                turn, request, attempt = self._answer(note, request, handler(request), attempt, loaded)
            if turn:
                return self._final(turn)
        return self._give_up(start)

    async def awrap_model_call(self, request, handler):
        attempt, loaded, start = 1, [], len(self._state.gate_log)
        while attempt <= MAX_ATTEMPTS:
            with self._timed(request) as note:
                resp = await handler(request)
                turn, request, attempt = self._answer(note, request, resp, attempt, loaded)
            if turn:
                return self._final(turn)
        return self._give_up(start)
