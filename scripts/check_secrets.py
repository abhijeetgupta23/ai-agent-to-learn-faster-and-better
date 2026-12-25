"""Are the site's keys set on Fly? Run by the deploy job before `fly deploy` (#236).

    flyctl secrets list --json | python scripts/check_secrets.py

Reads names only. Fly never shows a value, and the digests are not printed. A missing required
key exits 1, so the deploy stops; a missing optional one prints a warning. A key that is set but
wrong is caught by the uptime job's model check (scripts/llm_check_live.py).
Code that reads a new secret must add its name here: tests/test_key_check_236.py fails until it does.
Standard library only.
"""

from __future__ import annotations

import json
import sys

# name -> what breaks without it
REQUIRED = {
    "ANTHROPIC_API_KEY": "the tutor and the reviewer cannot answer",
    "OPENROUTER_API_KEY": "the safety check fails, so every learner reply is refused",
    "DEEPSEEK_API_KEY": "a new subject's map cannot be built",
    "MODAL_TOKEN_ID": "learners cannot run their code",
    "MODAL_TOKEN_SECRET": "learners cannot run their code",
}
OPTIONAL = {
    "DISCORD_WEBHOOK_URL": "you get no Discord message when a learner hits an error",
    "OPS_CHECK_TOKEN": "the 6-hourly model check fails",
    "ADMIN_TOKEN": "the private panel is off",
    "LOGFIRE_TOKEN": "no traces in Logfire",
    "LANGSMITH_API_KEY": "no agent runs in LangSmith",
}
# Read by the code, left unset here on purpose.
NOT_ON_THIS_SITE = {
    "TYPESAFE_API_KEY": "Jev goes through OpenRouter",
    "DEMO_TOKEN": "the site is open to everyone",
}


def names(text: str) -> set[str]:
    """The secret names in flyctl's JSON, or an empty set when it isn't that."""
    try:
        return {row["name"] for row in json.loads(text)}
    except (ValueError, TypeError, KeyError):
        return set()


def main() -> int:
    found = names(sys.stdin.read())
    if not found:
        print("::error::Could not read the list of secrets from Fly, so nothing was deployed. Run the job again.")
        return 1
    for name, breaks in OPTIONAL.items():
        if name not in found:
            print(f"::warning::{name} is not set on Fly: {breaks}.")
    missing = [name for name in REQUIRED if name not in found]
    for name in missing:
        print(f"::error::{name} is not set on Fly: {REQUIRED[name]}. Nothing was deployed. "
              f"Set it on Fly, then run this job again.")
    if not missing:
        print(f"All {len(REQUIRED)} required keys are set on Fly.")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
