"""Run a milestone's tests against a learner's code, in a throwaway folder.

Her code is untrusted: each check gets a fresh temp dir (deleted after), a
minimal environment with no API keys, and its own process group so a timeout
kills everything it started. Results come from pytest's junit XML, not stdout.
"""

from __future__ import annotations

import ast
import os
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

from src.schemas import TestFailure
from src.server import run_tokens


def _first_line(text: str | None) -> str:
    lines = (text or "").strip().splitlines()
    return lines[0].strip() if lines else "(no message)"


def _env(tmp: Path) -> dict[str, str]:
    return {"PATH": os.environ.get("PATH", os.defpath), "LANG": os.environ.get("LANG", "C.UTF-8"),
            "HOME": str(tmp), "PYTHONPATH": str(tmp), "CI": "1", "COLUMNS": "200",
            "PYTHONDONTWRITEBYTECODE": "1"}


def _gateway_url() -> str:
    url = os.environ.get("ADAPTIVE_LEARNING_GATEWAY_URL", "").strip()
    if not url:
        app = os.environ.get("FLY_APP_NAME", "").strip()
        if not app:
            raise RunUnavailable("Run unavailable: the model gateway address is not set")
        url = f"https://{app}.fly.dev"
    return url.rstrip("/")


def _gateway_env(token: str) -> dict[str, str]:
    """The only variables a model-calling box gets: the gateway and this Run's token."""
    url = _gateway_url() + "/gateway/v1"
    return {"LF_GATEWAY_URL": url, "LF_RUN_TOKEN": token,
            "OPENAI_BASE_URL": url, "OPENAI_API_KEY": token}


def _parse_junit(xml_path: Path, stems: set[str]) -> list[tuple[str, str | None]]:
    """One (test id, error message or None) per test case in the junit file."""
    return _cases(ET.parse(xml_path).getroot(), stems)


def _cases(root: ET.Element, stems: set[str],
           unknown: list[str] | None = None) -> list[tuple[str, str | None]]:
    """Test cases of a junit tree. Passing cases from foreign modules go to `unknown`."""
    out: list[tuple[str, str | None]] = []
    for case in root.iter("testcase"):
        cls, name = case.get("classname", ""), case.get("name", "")
        bad = case.find("failure")
        if bad is None:
            bad = case.find("error")
        msg = _first_line(bad.get("message") or bad.text) if bad is not None else None
        if msg is None:
            # A skipped or xfailed test ran no assertions, so it never counts as passed.
            skip = case.find("skipped")
            if skip is not None:
                msg = "skipped: " + _first_line(skip.get("message") or skip.text)
        parts = cls.split(".") if cls else []
        if not parts or parts[0] not in stems:
            # Collection or import error: pytest reports it against the module.
            if msg is not None:
                out.append(("(collection)", msg))
            elif unknown is not None:
                unknown.append(f"{cls}::{name}")
            continue
        out.append((f"{parts[0]}.py::" + "::".join(parts[1:] + [name]), msg))
    return out


def _kill_group(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


class RunUnavailable(Exception):
    """The box can't be created or failed at the provider. Never falls back to local."""


Result = tuple[int, int, list[TestFailure]]


class LocalRunner:
    """Today's subprocess runner. Offline tests only; refused in production."""

    def run(self, test_files: list[Path], submission_file: str, content: str, *,
            runs: int, timeout: int, calls_model: bool = False) -> Result:
        if not calls_model:
            return _run_local(test_files, submission_file, content, runs=runs, timeout=timeout)
        run_id = secrets.token_hex(8)
        token = run_tokens.issue(run_id, timeout * runs + 30)
        try:
            return _run_local(test_files, submission_file, content, runs=runs, timeout=timeout,
                              extra_env=_gateway_env(token))
        finally:
            run_tokens.finish(run_id)


BOX_MEMORY_MB = 512
BOX_CPU = 1
BOX_SETUP_S = 60  # spare time on the box beyond the runs themselves
BOX_DIR = "/work"
BOX_STOP_GRACE_S = 5  # a box can still be shutting down when an exec fails; wait this long
MAX_REPORT_BYTES = 1_000_000
PYTEST_PIN = "pytest==8.3.4"


def _expected_ids(test_files: list[Path]) -> set[str] | None:
    """Test ids the files define, read by trusted code here (None if a file won't parse)."""
    ids: set[str] = set()

    def walk(body, prefix: str) -> None:
        for node in body:
            if isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
                walk(node.body, f"{prefix}::{node.name}")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
                ids.add(f"{prefix}::{node.name}")

    for f in test_files:
        try:
            tree = ast.parse(Path(f).read_text())
        except (OSError, SyntaxError, ValueError):
            return None
        walk(tree.body, f"{Path(f).stem}.py")
    return ids


def _timeout_types(modal) -> tuple[type, ...]:
    exc = getattr(modal, "exception", None)
    found = [getattr(exc, n, None) for n in ("TimeoutError", "SandboxTimeoutError", "ExecTimeoutError")]
    return tuple(t for t in found if isinstance(t, type) and issubclass(t, BaseException))


def _stop_types(modal) -> tuple[type, ...]:
    exc = getattr(modal, "exception", None)
    found = [getattr(exc, n, None) for n in ("SandboxTerminatedError", "ConflictError")]
    return tuple(t for t in found if isinstance(t, type) and issubclass(t, BaseException))


def _timeout(timeout: int, i: int) -> TestFailure:
    return TestFailure(test="(timeout)", message=f"timeout after {timeout}s (run {i + 1})")


def _stopped() -> TestFailure:
    return TestFailure(test="(stopped)",
                       message="the sandbox stopped the code: memory, process or time limit")


class ModalRunner:
    """One throwaway Modal box per call: no network (or the gateway only), no secrets, capped,
    always terminated."""

    def run(self, test_files: list[Path], submission_file: str, content: str, *,
            runs: int, timeout: int, calls_model: bool = False) -> Result:
        if not calls_model:
            return self._run(test_files, submission_file, content, runs=runs, timeout=timeout)
        run_id = secrets.token_hex(8)
        token = run_tokens.issue(run_id, runs * timeout + BOX_SETUP_S)  # as long as the box lives
        try:
            return self._run(test_files, submission_file, content, runs=runs, timeout=timeout,
                             gateway_env=_gateway_env(token))
        finally:
            run_tokens.finish(run_id)

    def _run(self, test_files: list[Path], submission_file: str, content: str, *,
             runs: int, timeout: int, gateway_env: dict[str, str] | None = None) -> Result:
        try:
            import modal
        except ImportError as e:
            raise RunUnavailable("Run unavailable: sandbox provider is not installed") from e
        timeouts = _timeout_types(modal)
        self._stop_types = _stop_types(modal)
        box = None
        try:
            try:
                app = modal.App.lookup("learn-faster-sandbox", create_if_missing=True)
                image = modal.Image.debian_slim().pip_install(PYTEST_PIN)
                net: dict = {"block_network": True}
                if gateway_env is not None:  # the gateway host only; everything else blocked
                    host = urllib.parse.urlparse(gateway_env["LF_GATEWAY_URL"]).hostname
                    net = {"outbound_policy": modal.OutboundPolicy(routes=[
                        modal.OutboundRoute.tls(domains=[host]),
                        modal.OutboundRoute.any().block()])}
                box = modal.Sandbox.create(app=app, image=image, **net,
                                           memory=(BOX_MEMORY_MB, BOX_MEMORY_MB), cpu=(BOX_CPU, BOX_CPU),
                                           timeout=runs * timeout + BOX_SETUP_S)  # (request, hard limit)
            except Exception as e:
                raise RunUnavailable("Run unavailable: could not start the sandbox") from e
            return self._run_in_box(box, timeouts, test_files, submission_file, content,
                                    runs=runs, timeout=timeout, env=gateway_env)
        except RunUnavailable:
            raise
        except Exception as e:
            raise RunUnavailable("Run unavailable: the sandbox failed") from e
        finally:
            if box is not None:
                try:
                    box.terminate()
                except Exception:
                    pass

    def _run_in_box(self, box, timeouts, test_files, submission_file, content, *,
                    runs: int, timeout: int, env: dict[str, str] | None = None) -> Result:
        names = []
        for f in test_files:
            self._write(box, f"{BOX_DIR}/{Path(f).name}", Path(f).read_text())
            names.append(Path(f).name)
        self._write(box, f"{BOX_DIR}/{submission_file}", content)
        stems = {Path(n).stem for n in names}
        expected = _expected_ids(test_files)
        token = secrets.token_hex(8)
        outcomes: dict[str, list[str | None]] = {}
        failures: list[TestFailure] = []
        for i in range(runs):
            report = f"{BOX_DIR}/run{token}-{i}.xml"
            try:
                proc = box.exec("python", "-m", "pytest", "-q", "-p", "no:cacheprovider",
                                f"--junitxml={report}", *names,
                                workdir=BOX_DIR, timeout=timeout, **({"env": env} if env else {}))
                code = proc.wait()
            except timeouts as e:
                if self._box_stopped(box, e):
                    failures.append(_stopped())
                else:
                    failures.append(_timeout(timeout, i))
                break
            except Exception as e:
                if self._box_stopped(box, e):
                    failures.append(_stopped())
                    break
                raise
            if code == -1:  # modal reports an exec timeout as -1, it does not raise
                failures.append(_timeout(timeout, i))
                break
            try:
                raw = self._read(box, report)
            except Exception as e:
                if self._box_stopped(box, e):
                    failures.append(_stopped())
                    break
                raw = None
            unknown: list[str] = []
            try:
                if raw is None or len(raw) > MAX_REPORT_BYTES:
                    raise ValueError("no usable report")
                cases = _cases(ET.fromstring(raw), stems, unknown)
            except (ET.ParseError, ValueError):
                outcomes.setdefault("(collection)", []).append("pytest produced no readable report")
                continue
            seen: set[str] = set()
            for tid, msg in cases:
                outcomes.setdefault(tid, []).append(msg)
                seen.add(tid.split("[", 1)[0])
            if expected is not None:
                seen.discard("(collection)")
                extra = sorted(seen - expected) + sorted(unknown)
                missing = sorted(expected - seen)
                if extra or missing:
                    note = ("unexpected " + ", ".join(extra[:3]) if extra else
                            "missing " + ", ".join(missing[:3]))
                    outcomes.setdefault("(report)", []).append(
                        f"report does not match the tests sent: {note}")
        passed, total = _aggregate(outcomes, failures)
        return passed, total, failures

    def _box_stopped(self, box, err: Exception) -> bool:
        """True if the box itself is gone (killed or past its own limit), not just one exec."""
        if isinstance(err, self._stop_types):
            return True
        deadline = time.monotonic() + BOX_STOP_GRACE_S
        while True:
            try:
                if box.poll() is not None:
                    return True
            except Exception:
                return False
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.5)

    # modal >= 1.6 removed Sandbox.open(); files go through Sandbox.filesystem.
    @staticmethod
    def _write(box, path: str, text: str) -> None:
        box.filesystem.write_text(text, path)

    @staticmethod
    def _read(box, path: str) -> str | None:
        """Read a report; None if it is over MAX_REPORT_BYTES (checked before reading)."""
        if box.filesystem.stat(path).size > MAX_REPORT_BYTES:
            return None
        return box.filesystem.read_bytes(path).decode("utf-8", "replace")


def _runner():
    """Pick the runner from ADAPTIVE_LEARNING_RUNNER (modal by default, local for offline)."""
    name = os.environ.get("ADAPTIVE_LEARNING_RUNNER", "modal").strip().lower() or "modal"
    if name == "local":
        if os.environ.get("FLY_APP_NAME"):
            raise RunUnavailable("Run unavailable: the local runner is refused in production")
        return LocalRunner()
    if name == "modal":
        return ModalRunner()
    raise RunUnavailable(f"Run unavailable: unknown runner {name!r}")


def run_tests(test_files: list[Path], submission_file: str, content: str, *,
              runs: int = 3, timeout: int = 60, calls_model: bool = False) -> Result:
    """Run `test_files` against `content` saved as `submission_file`, `runs` times.

    Returns (passed test-runs, total test-runs, one TestFailure per failing test).
    """
    return _runner().run(test_files, submission_file, content, runs=runs, timeout=timeout,
                         calls_model=calls_model)


def _aggregate(outcomes: dict[str, list[str | None]], failures: list[TestFailure]) -> tuple[int, int]:
    """Count passes and add one TestFailure per failing (or flaky) test id."""
    passed = total = 0
    for tid, results in outcomes.items():
        total += len(results)
        passed += sum(1 for r in results if r is None)
        errors = [r for r in results if r is not None]
        if not errors:
            continue
        if len(errors) == len(results):
            failures.append(TestFailure(test=tid, message=errors[0]))
        else:
            failures.append(TestFailure(
                test=tid, message=f"flaky: passed {len(results) - len(errors)} of "
                                  f"{len(results)} runs; last error: {errors[-1]}"))
    return passed, total


def _run_local(test_files: list[Path], submission_file: str, content: str, *,
               runs: int, timeout: int, extra_env: dict[str, str] | None = None) -> Result:
    tmp = Path(tempfile.mkdtemp(prefix="lf-check-"))
    try:
        names = []
        for f in test_files:
            shutil.copy(f, tmp / Path(f).name)
            names.append(Path(f).name)
        (tmp / submission_file).write_text(content)
        stems = {Path(n).stem for n in names}
        outcomes: dict[str, list[str | None]] = {}
        failures: list[TestFailure] = []
        for i in range(runs):
            xml_path = tmp / f"run{i}.xml"
            cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                   f"--junitxml={xml_path}", *names]
            proc = subprocess.Popen(cmd, cwd=tmp, env={**_env(tmp), **(extra_env or {})}, start_new_session=True,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                _kill_group(proc)
                proc.wait()
                failures.append(TestFailure(test="(timeout)",
                                            message=f"timeout after {timeout}s (run {i + 1})"))
                break
            _kill_group(proc)  # anything her code left running
            try:
                cases = _parse_junit(xml_path, stems)
            except (OSError, ET.ParseError):
                outcomes.setdefault("(collection)", []).append("pytest produced no readable report")
                continue
            for tid, msg in cases:
                outcomes.setdefault(tid, []).append(msg)
        passed, total = _aggregate(outcomes, failures)
        return passed, total, failures
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
