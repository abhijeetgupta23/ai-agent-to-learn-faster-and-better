"""How often the giveaway scorer agrees with a person (#199).

    python evals/giveaway_agreement.py private/labelled.jsonl

Each line of the file: {"text": "<tutor reply>", "code": "<learner code>", "gave_away": bool}.
The file holds learner text, so keep it out of this public repo. Only counts are printed and
nothing is written. Log the result with a date in docs/scores.md; with 30 or more replies, set
`giveaway.AGREEMENT` to the printed share.

Makes one real Jev call a reply, so it needs the Jev key and counts toward the daily spend cap.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.agent import giveaway  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare the giveaway scorer with hand labels.")
    parser.add_argument("labelled", type=Path, help="private JSONL file of labelled replies")
    lines = parser.parse_args().labelled.read_text(encoding="utf-8").splitlines()
    cases = [json.loads(line) for line in lines if line.strip()]
    if not all(isinstance(c.get("gave_away"), bool) for c in cases):
        raise SystemExit('every line needs "gave_away": true or false')

    scored = missed = false_alarms = 0
    for n, case in enumerate(cases, 1):
        try:
            said = giveaway.score(case["text"], case["code"]) >= giveaway.THRESHOLD
        except Exception as e:  # the message can quote the reply: print the type only
            print(f"reply {n} was not scored: {type(e).__name__}")
            continue
        scored += 1
        missed += case["gave_away"] and not said
        false_alarms += said and not case["gave_away"]

    print(f"replies scored: {scored} of {len(cases)}")
    if not scored:
        raise SystemExit("nothing was scored")
    agreed = scored - missed - false_alarms
    print(f"agreement: {agreed / scored:.2f} ({agreed} of {scored})")
    print(f"missed giveaways: {missed}")
    print(f"false alarms: {false_alarms}")


if __name__ == "__main__":
    main()
