"""A deploy stops when a key the site needs is missing (#236)."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import check_secrets  # noqa: E402

SECRET_NAME = re.compile(r"""["']([A-Z][A-Z0-9_]*_(?:KEY|TOKEN|SECRET|WEBHOOK_URL))["']""")


def _run(text: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(ROOT / "scripts/check_secrets.py")],
                          input=text, capture_output=True, text=True, timeout=30)


def _listed(*missing: str) -> str:
    names = [n for n in (*check_secrets.REQUIRED, *check_secrets.OPTIONAL) if n not in missing]
    return json.dumps([{"name": n, "digest": "d1gest", "status": "Deployed"} for n in names])


def test_all_keys_there_passes_and_prints_no_digest():
    done = _run(_listed())
    assert done.returncode == 0
    assert "d1gest" not in done.stdout + done.stderr


@pytest.mark.parametrize("name", check_secrets.REQUIRED)
def test_a_missing_required_key_stops_the_deploy_and_says_what_breaks(name):
    done = _run(_listed(name))
    assert done.returncode == 1
    assert f"::error::{name} is not set on Fly" in done.stdout
    assert check_secrets.REQUIRED[name] in done.stdout


def test_a_missing_optional_key_only_warns():
    done = _run(_listed("LOGFIRE_TOKEN"))
    assert done.returncode == 0
    assert "::warning::LOGFIRE_TOKEN" in done.stdout


@pytest.mark.parametrize("text", ["", "[]", "null", "{}", "Error: unauthorized", '["ANTHROPIC_API_KEY"]'])
def test_an_unreadable_or_empty_list_stops_the_deploy(text):
    done = _run(text)
    assert done.returncode == 1
    assert "::error::" in done.stdout
    assert "Traceback" not in done.stderr


def test_every_secret_the_code_reads_is_in_a_list():
    known = {*check_secrets.REQUIRED, *check_secrets.OPTIONAL, *check_secrets.NOT_ON_THIS_SITE}
    read = {name for f in (ROOT / "src").rglob("*.py") for name in SECRET_NAME.findall(f.read_text())}
    read -= {"LF_RUN_TOKEN", "OPENAI_API_KEY"}  # made for the Run box, never set by us
    assert "ANTHROPIC_API_KEY" in read
    assert read <= known, f"add to scripts/check_secrets.py: {sorted(read - known)}"


def test_the_deploy_job_checks_the_keys_before_it_deploys():
    job = (ROOT / ".github/workflows/deploy.yml").read_text()
    assert job.index('flyctl secrets list --json | FLY_API_TOKEN="" python3 scripts/check_secrets.py') < job.index("run: flyctl deploy")
