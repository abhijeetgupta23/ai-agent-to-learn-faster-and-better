"""Smoke test for the live site. Run after every deploy (see .github/workflows/deploy.yml).

    python scripts/smoke_live.py https://adaptive-learning-2.fly.dev

Checks what a visitor gets without calling the model (no API cost): the health
endpoint, the home page and its fonts, the JSON endpoints the page reads, and
that the lesson route is mounted (an empty body must come back 422, not 404).
When DEMO_TOKEN is set on the server, /graphs and the lesson route answer 401
without it; that also passes, since it proves the route and its guard are live.
The token is never sent, so the deploy job doesn't need it.
With --errors (the 6-hourly uptime run), also fails when /health reports server errors in the
last 6 hours (src/server/errors.py). Deploy runs leave it off, so an old error can't fail a
fresh deploy. Exits 1 and prints every failed check. Standard library only.
"""

from __future__ import annotations

import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

TIMEOUT = 30
SLOW_SECONDS = 5.0


def fetch(url: str, data: bytes | None = None) -> tuple[int, bytes, float, str]:
    req = urllib.request.Request(url, data=data, headers={"User-Agent": "smoke-live"})
    if data is not None:
        req.add_header("Content-Type", "application/json")
    start = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return resp.status, resp.read(), time.monotonic() - start, resp.geturl()
    except urllib.error.HTTPError as err:
        return err.code, err.read(), time.monotonic() - start, url


def wait_until_up(base: str, tries: int = 6) -> None:
    # The app scales to zero, so the first request may wait for a machine to boot.
    for i in range(tries):
        try:
            if fetch(f"{base}/health")[0] == 200:
                return
        except OSError:
            pass
        print(f"Not up yet (try {i + 1}), waiting...")
        time.sleep(10)


def run(base: str, errors: bool = False) -> list[str]:
    failures: list[str] = []
    final_path = "/"

    def check(name: str, ok: bool, detail: str = "") -> None:
        print(f"{'PASS' if ok else 'FAIL'}  {name}{'  ' + detail if detail and not ok else ''}")
        if not ok:
            failures.append(f"{name}: {detail}")

    def get(path: str, data: bytes | None = None) -> tuple[int, bytes]:
        nonlocal final_path
        for attempt in (1, 2):  # one retry, so a single network blip doesn't fail a deploy
            try:
                status, body, secs, final_url = fetch(base + path, data)
                break
            except OSError as err:
                if attempt == 2:
                    print(f"ERR   {path}: {err}")
                    return 0, str(err).encode()
                time.sleep(3)
        if secs > SLOW_SECONDS:
            print(f"WARN  {path} took {secs:.1f}s")
        final_path = urllib.parse.urlsplit(final_url).path or "/"
        return status, body

    status, body = get("/health")
    check("/health says ok", status == 200 and b'"ok"' in body, f"status {status}")
    if errors:
        try:
            n = json.loads(body).get("errors_6h")
        except ValueError:
            n = None
        if n is None:
            print("SKIP  server errors (this deploy's /health doesn't report them yet)")
        else:
            check("no server errors in the last 6 hours", n == 0, f"{n} error(s); see errors.jsonl on the Fly volume")

    for path in ("/", "/visual/"):
        status, body = get(path)
        page_path = final_path
        html = body.decode("utf-8", "replace")
        check(f"{path} loads", status == 200, f"status {status}")
        check(f"{path} has the home heading", 'id="hero-h"' in html and "<title>Learn Faster</title>" in html)
        check(f"{path} has the Start button", 'id="start"' in html)
        # Fonts resolve relative to the URL the browser ends up on (after any redirect).
        fonts = sorted(set(re.findall(r'url\("(fonts/[^"]+)"\)', html)))
        check(f"{path} references its fonts", bool(fonts))
        for font in fonts:
            font_path = urllib.parse.urljoin(page_path, font)
            fstatus, _ = get(font_path)
            check(f"{path} font {font_path}", fstatus == 200, f"status {fstatus}")

    status, body = get("/graphs")
    try:
        ok = status == 401 or (status == 200 and isinstance(json.loads(body).get("graphs"), list))
    except ValueError:
        ok = False
    check("/graphs returns a list (or 401 if token-gated)", ok, f"status {status}")

    status, body = get("/evals")
    try:
        ok = status == 200 and bool(json.loads(body))
    except ValueError:
        ok = False
    check("/evals returns results", ok, f"status {status}")

    status, _ = get("/agent/sessions/start_stream", data=b"{}")
    check("lesson route is mounted (empty body -> 422, or 401 if token-gated)", status in (401, 422), f"status {status}")

    return failures


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    base = (args[0] if args else "https://adaptive-learning-2.fly.dev").rstrip("/")
    print(f"Smoke test: {base}")
    wait_until_up(base)
    failures = run(base, errors="--errors" in sys.argv[1:])
    if failures:
        print(f"\n{len(failures)} check(s) failed:")
        for f in failures:
            print(f"  - {f}")
        return 1
    print("\nAll checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
