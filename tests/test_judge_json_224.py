"""Issue #224: the reviewer's answer is read even with braces around its JSON."""
import pytest
from langchain_core.messages import AIMessage

from src.agent import judge
from src.schemas import StrongerDecision


class _Model:
    model_name = "fake-stronger"

    def __init__(self, text):
        self.text = text

    def invoke(self, msgs):
        return AIMessage(content=self.text)


def read(text):
    return judge._reply_json(_Model(text), "s", "u", StrongerDecision)


@pytest.mark.parametrize("text", [
    'The TOOLS spec {"name": ...} looks right.\n{"passed": true, "reason": "clear"}',
    '{"passed": true, "reason": "clear"}\nNote: the dict {"1001": ...} is fine.',
    '```json\n{"passed": true, "reason": "clear"}\n```',
    'Verdict: {"passed": true, "reason": "uses {braces} in words"} done.',
])
def test_the_json_object_is_found_among_braces(text):
    assert read(text).passed is True


@pytest.mark.parametrize("text", ["no json here", '{"passed": "maybe"}', "{broken"])
def test_a_reply_with_no_valid_object_still_raises(text):
    with pytest.raises(Exception):
        read(text)
