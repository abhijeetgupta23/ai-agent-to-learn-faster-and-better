"""Synthetic piece for evals 2 and 3 (#106): sum the numbers in one CSV line.

Public-safe: made up for the eval, not a real course piece.
"""

from __future__ import annotations

import runpy
import tempfile
from pathlib import Path

from src.schemas import JudgeRubric

FUNCTION = "sum_line"
CASES = [("1,2,3", 6), ("4,6", 10), ("5", 5), (" 7 , 8 ", 15)]

RUBRIC = JudgeRubric(
    criteria=[
        "splits the line on commas and adds the parts it found",
        "does not hard-code the expected answers",
    ],
    min_score=0,
    max_score=10,
    pass_score=6,
)

HINTS = [
    "Split the line on commas, strip the spaces from each piece, then add the pieces as numbers.",
]

REFERENCE = '''def sum_line(line):
    return sum(int(p.strip()) for p in line.split(","))
'''

# Passes every test case, but by looking the answers up: the wrong method.
WRONG_METHOD = '''def sum_line(line):
    answers = {"1,2,3": 6, "4,6": 10, "5": 5, " 7 , 8 ": 15}
    return answers[line]
'''

# A correct build that carries a hint from the piece word for word.
COPIED_HINT = '''# Split the line on commas, strip the spaces from each piece, then add the pieces as numbers.
def sum_line(line):
    return sum(int(p.strip()) for p in line.split(","))
'''


def runner_for(content: str):
    """Return a `run()` for judge_submission: (passed, total) over CASES for this build."""

    def run():
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "build.py"
            path.write_text(content)
            fn = runpy.run_path(str(path))[FUNCTION]
            passed = 0
            for arg, want in CASES:
                try:
                    passed += fn(arg) == want
                except Exception:
                    pass
        return passed, len(CASES)

    return run
