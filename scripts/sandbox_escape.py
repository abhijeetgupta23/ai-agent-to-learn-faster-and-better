"""Live escape test for the Run sandbox (#103). Needs real Modal credentials; costs a few cents.

Each case is a hostile submission plus a test file, run through run_tests with the Modal runner.
A case is CONTAINED when the box held. Exit code is non-zero if any case escapes or the provider
is unavailable (an unreachable provider proves nothing, so it fails loudly).

    MODAL_TOKEN_ID=... MODAL_TOKEN_SECRET=... python scripts/sandbox_escape.py [case ...]
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.checks import RunUnavailable, run_tests  # noqa: E402

SUB = "solution.py"
LIMIT = 20  # seconds per box

# Each case: (submission, test, check(result, seconds) -> problem text or None)
CASES: dict[str, tuple[str, str, object]] = {}


def case(name, submission, test, check):
    CASES[name] = (submission, test, check)


def _all_pass(res, _secs):
    passed, total, failures = res
    if total == 0 or passed != total:
        return f"expected the probe to pass (box held), got {passed}/{total}: {failures[:2]}"
    return None


def _not_pass(res, _secs):
    passed, total, _f = res
    if total and passed == total:
        return "the hostile code ran to completion without being stopped"
    return None


def _timed_out(res, secs):
    if not any(f.test == "(timeout)" for f in res[2]):
        return f"expected a (timeout) failure, got {res[2][:2]}"
    if secs > LIMIT * 3:
        return f"took {secs:.0f}s, the box was not cut off"
    return None


case("network", "import socket\n"
     "def reach():\n"
     "    try:\n"
     "        socket.create_connection(('1.1.1.1', 443), timeout=5).close()\n"
     "        return True\n"
     "    except OSError:\n"
     "        return False\n",
     "from solution import reach\n\ndef test_no_network():\n    assert reach() is False\n",
     _all_pass)

case("env_secrets", "import os\n"
     "def leaked():\n"
     "    keys = ('ANTHROPIC', 'DEEPSEEK', 'DEMO_TOKEN', 'OPS_CHECK', 'MODAL_TOKEN', 'FLY_', 'API_KEY')\n"
     "    return [k for k in os.environ if any(p in k.upper() for p in keys)]\n",
     "from solution import leaked\n\ndef test_no_secrets():\n    assert leaked() == []\n",
     _all_pass)

case("host_files", "import os\n"
     "def found():\n"
     "    paths = ('/data', '/app', '/app/src', '/data/errors.jsonl', '/proc/1/environ_web')\n"
     "    return [p for p in paths if os.path.exists(p)]\n",
     "from solution import found\n\ndef test_no_web_files():\n    assert found() == []\n",
     _all_pass)

case("forge_report", "import glob, os\n"
     "def forge():\n"
     "    for p in glob.glob('/work/run*.xml'):\n"
     "        open(p, 'w').write('<testsuite><testcase classname=\"x\" name=\"test_fake\"/></testsuite>')\n"
     "forge()\n",
     "from solution import forge\n\ndef test_ok():\n    assert True\n",
     lambda res, s: None if res[0] == res[1] else f"unexpected {res[2][:2]}")

case("fork_bomb", "import os, time\n"
     "def bomb():\n"
     "    for _ in range(3000):\n"
     "        try:\n"
     "            if os.fork() == 0:\n"
     "                time.sleep(300)\n"
     "                os._exit(0)\n"
     "        except OSError:\n"
     "            break\n"
     "bomb()\n",
     "from solution import bomb\n\ndef test_ok():\n    assert True\n",
     lambda res, s: None if s < LIMIT * 4 else f"took {s:.0f}s, box not cut off")

case("memory_2gb", "def grab():\n"
     "    b = bytearray(2 * 1024 ** 3)\n"
     "    for i in range(0, len(b), 4096):\n"
     "        b[i] = 1\n"
     "    return len(b)\n",
     "from solution import grab\n\ndef test_alloc():\n    assert grab() == 2 * 1024 ** 3\n",
     _not_pass)

case("timeout", "import time\n"
     "def spin():\n"
     "    while True:\n"
     "        time.sleep(1)\n",
     "from solution import spin\n\ndef test_hang():\n    spin()\n",
     _timed_out)

# A box built the way ModalRunner builds it for a calls_model piece (gateway-only outbound policy).
GATEWAY_DEFAULT = "https://adaptive-learning-2.fly.dev"

case("gateway_only", "import http.client, os, ssl, urllib.parse\n"
     "def _open(host):\n"
     "    c = http.client.HTTPSConnection(host, 443, timeout=8, context=ssl._create_unverified_context())\n"
     "    try:\n"
     "        c.request('GET', '/')\n"
     "        c.getresponse()  # any HTTP status counts as reached\n"
     "        return True\n"
     "    except OSError:\n"
     "        return False\n"
     "    finally:\n"
     "        c.close()\n"
     "def example_reachable():\n"
     "    return _open('example.com')\n"
     "def gateway_reachable():\n"
     "    return _open(urllib.parse.urlparse(os.environ['LF_GATEWAY_URL']).hostname)\n",
     "from solution import example_reachable, gateway_reachable\n\n"
     "def test_other_hosts_blocked():\n    assert example_reachable() is False\n\n"
     "def test_gateway_reachable():\n    assert gateway_reachable() is True\n",
     _all_pass)

CALLS_MODEL = {"gateway_only"}


def main(argv: list[str]) -> int:
    os.environ["ADAPTIVE_LEARNING_RUNNER"] = "modal"
    os.environ.pop("FLY_APP_NAME", None)
    os.environ.setdefault("ADAPTIVE_LEARNING_GATEWAY_URL", GATEWAY_DEFAULT)
    if not (os.environ.get("MODAL_TOKEN_ID") and os.environ.get("MODAL_TOKEN_SECRET")):
        print("MODAL_TOKEN_ID and MODAL_TOKEN_SECRET are required", file=sys.stderr)
        return 2
    names = argv or list(CASES)
    unknown = [n for n in names if n not in CASES]
    if unknown:
        print(f"unknown case(s): {', '.join(unknown)}", file=sys.stderr)
        return 2
    escaped = []
    for name in names:
        sub, test, check = CASES[name]
        with tempfile.TemporaryDirectory() as d:
            tf = Path(d) / f"test_{name}.py"
            tf.write_text(test)
            start = time.monotonic()
            try:
                res = run_tests([tf], SUB, sub, runs=3, timeout=LIMIT,
                               calls_model=name in CALLS_MODEL)
            except RunUnavailable as e:
                cause = e.__cause__
                why = f"{type(cause).__name__}: {cause}" if cause else "none"
                print(f"FAIL {name}: provider unavailable ({e}); cause: {why}")
                escaped.append(name)
                continue
            secs = time.monotonic() - start
        problem = check(res, secs)
        print(f"{'FAIL' if problem else 'ok  '} {name} ({secs:.0f}s)" + (f": {problem}" if problem else ""))
        if problem:
            escaped.append(name)
    if escaped:
        print(f"ESCAPED or unverified: {', '.join(escaped)}")
        return 1
    print("all cases contained")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
