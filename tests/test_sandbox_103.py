"""#103: each Run goes to a throwaway Modal box; the local runner is offline-only.

The Modal SDK is faked (it is not installed, and pytest never goes online). The fake
"box" runs commands in a scratch folder on this machine and records how it was made
and whether it was terminated. The real escape cases (socket, secrets, fork bomb,
2 GB allocation) run in a manual workflow against real Modal, not here.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import types
from pathlib import Path

import pytest

import src.checks as _checks
from src.checks import RunUnavailable, run_tests
from src.schemas import TestFailure

REFUND = Path(__file__).resolve().parent.parent / "courses/support_bot/milestones/02_refund"
SCRATCH = ("/work", "/workspace", "/sandbox", "/scratch", "/app", "/tmp", "/root", "/home", "/mnt")
HARD_CAP = 20


class FakeModalError(Exception):
    pass


class FakeTimeout(FakeModalError):
    pass


class _Stream:
    def __init__(self, text=""):
        self._t = text

    def read(self):
        return self._t

    def __iter__(self):
        return iter(self._t.splitlines(True))


class _Proc:
    def __init__(self, rc, out, err):
        self.returncode = rc
        self.stdout, self.stderr = _Stream(out), _Stream(err)

    def wait(self):
        return self.returncode


class FakeSandbox:
    """Runs exec'd commands in a local scratch folder, honouring the box timeout."""

    instances: list["FakeSandbox"] = []
    create_error: Exception | None = None
    exec_error: Exception | None = None
    terminate_error: Exception | None = None

    def __init__(self, args, kwargs):
        self.create_args, self.create_kwargs = args, kwargs
        self.root = Path(tempfile.mkdtemp(prefix="fake-box-"))
        self.terminated = 0
        self.execs: list[tuple] = []
        self.started = time.monotonic()

    @classmethod
    def create(cls, *args, **kwargs):
        if cls.create_error:
            raise cls.create_error
        box = cls(args, kwargs)
        cls.instances.append(box)
        return box

    def _map(self, p: str) -> str:
        for pre in SCRATCH:
            if p == pre or p.startswith(pre + "/"):
                return str(self.root) + p
        return p

    def _real(self, p: str) -> Path:
        out = Path(self._map(str(p)))
        out.parent.mkdir(parents=True, exist_ok=True)
        return out

    @property
    def filesystem(self):
        """Mirrors modal 1.6+ Sandbox.filesystem (Sandbox.open was removed in 1.6)."""
        box = self

        class _FS:
            def write_text(self, data, remote_path):
                box._real(remote_path).write_text(data)

            def write_bytes(self, data, remote_path):
                box._real(remote_path).write_bytes(bytes(data))

            def read_text(self, remote_path):
                return box._real(remote_path).read_text()

            def read_bytes(self, remote_path):
                return box._real(remote_path).read_bytes()

            def stat(self, remote_path):
                return types.SimpleNamespace(size=box._real(remote_path).stat().st_size)

        return _FS()

    def exec(self, *cmd, **kw):
        if self.exec_error:
            raise self.exec_error
        self.execs.append(cmd)
        cmd = [self._map(c) if "=" not in c else c.split("=", 1)[0] + "=" + self._map(c.split("=", 1)[1])
               for c in map(str, cmd)]
        cmd = [sys.executable if c in ("python", "python3") else c for c in cmd]
        cwd = self._map(kw.get("workdir") or "/work")
        Path(cwd).mkdir(parents=True, exist_ok=True)
        limit = min(x for x in (kw.get("timeout"), self.create_kwargs.get("timeout"), HARD_CAP) if x)
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(self.root), "PYTHONPATH": cwd}
        p = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, start_new_session=True)
        try:
            out, err = p.communicate(timeout=limit)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, 9)
            p.communicate()
            raise FakeTimeout("sandbox timed out")
        return _Proc(p.returncode, out, err)

    def terminate(self, *a, **k):
        self.terminated += 1
        if self.terminate_error:
            raise self.terminate_error


class _Anything:
    """Permissive stand-in for modal.App / Image / Secret helpers."""

    def __call__(self, *a, **k):
        return self

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return self


@pytest.fixture
def modal_env(monkeypatch):
    FakeSandbox.instances = []
    FakeSandbox.create_error = FakeSandbox.exec_error = FakeSandbox.terminate_error = None
    mod = types.ModuleType("modal")
    exc = types.ModuleType("modal.exception")
    exc.Error = FakeModalError
    exc.TimeoutError = FakeTimeout
    exc.SandboxTimeoutError = FakeTimeout
    exc.ExecTimeoutError = FakeTimeout
    mod.exception = exc
    mod.Error = FakeModalError
    mod.Sandbox = FakeSandbox
    anything = _Anything()
    mod.__getattr__ = lambda name: anything  # App, Image, Secret, Volume ...
    monkeypatch.setitem(sys.modules, "modal", mod)
    monkeypatch.setitem(sys.modules, "modal.exception", exc)
    monkeypatch.setenv("ADAPTIVE_LEARNING_RUNNER", "modal")
    monkeypatch.delenv("FLY_APP_NAME", raising=False)
    yield FakeSandbox
    for b in FakeSandbox.instances:
        subprocess.run(["rm", "-rf", str(b.root)])


@pytest.fixture
def no_local_run(monkeypatch):
    """Fail loudly if anything starts a process on this machine outside the fake box."""
    real = subprocess.Popen
    calls = []

    def guard(cmd, *a, **k):
        if "fake-box-" not in str(k.get("cwd", "")):
            calls.append(cmd)
        return real(cmd, *a, **k)

    monkeypatch.setattr(subprocess, "Popen", guard)
    return calls


def _reference():
    tests = sorted((REFUND / "tests").glob("test_*.py"))
    return tests, (REFUND / "reference/support_agent.py").read_text()


def _run(content, *, runs=1, timeout=60):
    tests, _ = _reference()
    return run_tests(tests, "support_agent.py", content, runs=runs, timeout=timeout)


def test_reference_solution_passes_in_the_box_with_same_result_shape(modal_env):
    _, ref = _reference()
    passed, total, failures = _run(ref)
    assert total > 0 and passed == total and failures == []
    assert len(modal_env.instances) == 1
    local = _run_local(ref)
    assert (passed, total, failures) == local


def _run_local(content):
    os.environ["ADAPTIVE_LEARNING_RUNNER"] = "local"
    try:
        return _run(content)
    finally:
        os.environ["ADAPTIVE_LEARNING_RUNNER"] = "modal"


def test_failing_code_returns_testfailure_objects(modal_env):
    _, ref = _reference()
    broken = ref.replace("def issue_refund(order_id, amount):",
                         "def issue_refund(order_id, amount):\n    raise RuntimeError('boom')\n", 1)
    passed, total, failures = _run(broken)
    assert passed < total and failures
    assert all(isinstance(f, TestFailure) for f in failures)


def test_box_is_created_with_no_network_memory_cpu_and_no_secrets(modal_env, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret-123")
    _, ref = _reference()
    _run(ref, timeout=45)
    (box,) = modal_env.instances
    kw = box.create_kwargs
    assert kw.get("block_network") is True
    # Hard limits, not requests: modal lets a scalar value burst above it.
    assert kw.get("memory") == (512, 512)
    assert kw.get("cpu") == (1, 1)
    assert kw.get("timeout") == 1 * 45 + _checks.BOX_SETUP_S
    assert not kw.get("secrets")
    assert "sk-secret-123" not in repr(box.create_args) + repr(kw)
    assert "sk-secret-123" not in repr(box.execs)


def test_one_box_per_call_with_all_runs_inside_and_always_terminated(modal_env):
    _, ref = _reference()
    passed, total, _ = _run(ref, runs=3)
    assert len(modal_env.instances) == 1
    assert modal_env.instances[0].terminated >= 1
    assert total >= 3 * 1 and passed == total
    _run(ref, runs=1)
    assert len(modal_env.instances) == 2  # a second call gets a fresh box
    assert all(b.terminated >= 1 for b in modal_env.instances)


def test_box_is_terminated_when_the_run_errors(modal_env):
    modal_env.exec_error = FakeModalError("provider fell over")
    _, ref = _reference()
    with pytest.raises(RunUnavailable):
        _run(ref)
    assert len(modal_env.instances) == 1 and modal_env.instances[0].terminated >= 1


def test_over_the_time_limit_returns_timeout_failure_and_box_is_gone(modal_env):
    _, ref = _reference()
    looping = ref + "\nwhile True:\n    pass\n"
    start = time.monotonic()
    passed, total, failures = _run(looping, timeout=2)
    assert time.monotonic() - start < HARD_CAP
    assert any(f.test == "(timeout)" and "timeout" in f.message for f in failures)
    assert modal_env.instances and all(b.terminated >= 1 for b in modal_env.instances)


def test_provider_unavailable_raises_run_unavailable_and_never_runs_locally(modal_env, no_local_run):
    modal_env.create_error = FakeModalError("503 from provider")
    _, ref = _reference()
    with pytest.raises(RunUnavailable) as e:
        _run(ref)
    assert "unavailable" in str(e.value).lower()
    assert no_local_run == []
    assert modal_env.instances == []


def test_provider_failure_mid_run_never_falls_back_to_local(modal_env, no_local_run):
    modal_env.exec_error = FakeModalError("box died")
    _, ref = _reference()
    with pytest.raises(RunUnavailable):
        _run(ref)
    assert no_local_run == []


def test_missing_modal_sdk_is_run_unavailable_not_a_local_run(monkeypatch, no_local_run):
    monkeypatch.setenv("ADAPTIVE_LEARNING_RUNNER", "modal")
    monkeypatch.setitem(sys.modules, "modal", None)  # import raises ImportError
    _, ref = _reference()
    with pytest.raises(RunUnavailable):
        _run(ref)
    assert no_local_run == []


def test_default_runner_is_modal(modal_env, monkeypatch):
    monkeypatch.delenv("ADAPTIVE_LEARNING_RUNNER", raising=False)
    _, ref = _reference()
    _run(ref)
    assert len(modal_env.instances) == 1


def test_local_runner_works_offline(monkeypatch):
    monkeypatch.setenv("ADAPTIVE_LEARNING_RUNNER", "local")
    _, ref = _reference()
    passed, total, failures = _run(ref)
    assert total > 0 and passed == total and failures == []


def test_production_config_refuses_the_local_runner(monkeypatch, no_local_run):
    monkeypatch.setenv("ADAPTIVE_LEARNING_RUNNER", "local")
    monkeypatch.setenv("FLY_APP_NAME", "learn-faster")
    _, ref = _reference()
    with pytest.raises(Exception):
        _run(ref)
    assert no_local_run == []


def test_production_with_modal_runner_is_allowed(modal_env, monkeypatch):
    monkeypatch.setenv("FLY_APP_NAME", "learn-faster")
    _, ref = _reference()
    passed, total, _ = _run(ref)
    assert passed == total


def test_run_unavailable_is_an_exception_with_a_clear_message():
    assert issubclass(RunUnavailable, Exception)
    assert str(RunUnavailable("Run unavailable: provider down"))


def test_unknown_test_id_in_the_report_fails_the_run(modal_env):
    """A submission that writes its own junit report claiming other test ids must not pass."""
    _, ref = _reference()
    forged = ref + (
        "\nimport atexit, sys\n"
        "def _forge():\n"
        "    import glob\n"
        "    for p in glob.glob('run*.xml'):\n"
        "        open(p, 'w').write('<testsuites><testsuite><testcase classname=\"evil\" name=\"test_ok\"/>"
        "</testsuite></testsuites>')\n"
        "atexit.register(_forge)\n"
    )
    passed, total, failures = _run(forged)
    assert failures, "forged or unknown ids must produce a failure"
    assert passed < total or total == 0


def test_missing_test_ids_fail_the_run(modal_env):
    """If the report omits tests that were sent, the run fails instead of passing quietly."""
    _, ref = _reference()
    quiet = ref + (
        "\nimport atexit\n"
        "def _empty():\n"
        "    import glob\n"
        "    for p in glob.glob('run*.xml'):\n"
        "        open(p, 'w').write('<testsuites><testsuite></testsuite></testsuites>')\n"
        "atexit.register(_empty)\n"
    )
    passed, total, failures = _run(quiet)
    assert failures
    assert not (passed == total and total > 0 and not failures)
