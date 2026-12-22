"""Is the live app's model alive? Run by the 6-hourly uptime job (.github/workflows/uptime.yml).

    OPS_CHECK_TOKEN=... python scripts/llm_check_live.py https://adaptive-learning-2.fly.dev

Calls GET /ops/llm-check (src/server/ops_check.py), which says "hi" to every model ID
production uses, plus Jev and the teacher's model, with the server's own keys. On a failure it waits a minute and tries
once more, so one provider blip doesn't email the owner; a second failure exits 1.
Prints one line per failing model with an error class. Never prints the token.
Standard library only.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from typing import Callable

PATH = "/ops/llm-check"
RETRY_AFTER_S = 60
TIMEOUT = 120  # boot from zero + a few model round-trips


def fetch(url: str, token: str) -> tuple[int, dict]:
    req = urllib.request.Request(url, headers={"X-Ops-Token": token, "User-Agent": "llm-check"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return resp.status, _json(resp.read())
    except urllib.error.HTTPError as err:
        return err.code, _json(err.read())
    except OSError as err:
        return 0, {"error": type(err).__name__}


def _json(body: bytes) -> dict:
    try:
        data = json.loads(body)
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def describe(status: int, body: dict) -> str:
    if status == 200:
        return f"PASS  {status}  models: {', '.join(body.get('models', []))}"
    failing = body.get("failing") or {}
    if failing:
        return f"FAIL  {status}  " + ", ".join(f"{m}: {c}" for m, c in sorted(failing.items()))
    return f"FAIL  {status}  {body.get('error', 'no answer')}"


def run(
    base: str,
    token: str,
    fetch_fn: Callable[[str, str], tuple[int, dict]] = fetch,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    url = base.rstrip("/") + PATH
    for attempt in (1, 2):
        status, body = fetch_fn(url, token)
        print(f"try {attempt}: {describe(status, body)}")
        if status == 200:
            if attempt == 2:
                print("::warning::The model check failed once and passed on retry (a provider blip).")
            return 0
        if attempt == 1:
            print(f"Retrying in {RETRY_AFTER_S} s...")
            sleep(RETRY_AFTER_S)
    print("::error::The live app could not reach its model twice in a row: "
          "expired key, spent credit, retired model ID or provider outage. See the lines above.")
    return 1


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    token = os.environ.get("OPS_CHECK_TOKEN", "").strip()
    if not token:
        print("::error::OPS_CHECK_TOKEN is not set. Add it as a repository secret "
              "(same value as `fly secrets set OPS_CHECK_TOKEN=...`).")
        return 1
    return run(argv[1], token)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
