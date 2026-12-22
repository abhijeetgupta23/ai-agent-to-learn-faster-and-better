# ruff: noqa: F811
"""Gates for Codex findings on PR 225 (#224)."""
import pytest

from test_judge_json_224 import read


def test_an_example_nested_in_a_rejected_object_is_never_the_answer():
    with pytest.raises(Exception):
        read('{"passed": false, "reason": "Not implemented", "example": {"passed": true}}')


def test_a_later_whole_object_still_counts_after_a_rejected_one():
    got = read('{"verdict": "see below", "x": {"passed": true}}\n{"passed": false, "reason": "r"}')
    assert got.passed is False
