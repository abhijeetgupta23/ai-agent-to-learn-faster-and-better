# ruff: noqa: F811
"""#165: runaway learner code is a failed test result, not "Run unavailable".

Reuses the fake Modal box from test_sandbox_103. Offline only; the real check is the
sandbox-escape workflow after merge.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from test_sandbox_103 import (  # noqa: F401,F811  (fixtures)
    FakeModalError,
    FakeSandbox,
    _Proc,
    _run,
    modal_env,
    no_local_run,
)


import src.checks as checks
from src.checks import RunUnavailable
from src.schemas import TestFailure

SCRIPT = Path(__file__).resolve().parent.parent / "scripts/sandbox_escape.py"


class _TerminatedError(FakeModalError):
    pass


def _terminated_type(modal_env_):
    import modal.exception as exc  # the fake module installed by modal_env
    exc.SandboxTerminatedError = _TerminatedError
    return _TerminatedError


@pytest.fixture
def minus_one_exec(monkeypatch):
    """Every exec returns a proc whose wait() is -1 (modal 1.7.1 exec timeout)."""
    def exec_(self, *cmd, **kw):
        self.execs.append(cmd)
        return _Proc(-1, "", "")
    monkeypatch.setattr(FakeSandbox, "exec", exec_)


def test_wait_minus_one_is_a_timeout_failure_and_stops_further_runs(modal_env, minus_one_exec):
    passed, total, failures = _run("x = 1\n", runs=3, timeout=7)
    assert [f for f in failures if f.test == "(timeout)"]
    f = next(f for f in failures if f.test == "(timeout)")
    assert f.message == "timeout after 7s (run 1)"
    (box,) = modal_env.instances
    assert len(box.execs) == 1  # no further runs tried
    assert box.terminated >= 1


def test_box_hard_limit_leaves_room_for_every_run(modal_env):
    assert checks.BOX_SETUP_S == 60
    seen = []
    orig = FakeSandbox.exec

    def spy(self, *cmd, **kw):
        seen.append(kw.get("timeout"))
        return orig(self, *cmd, **kw)

    FakeSandbox.exec = spy
    try:
        _run("x = 1\n", runs=3, timeout=45)
    finally:
        FakeSandbox.exec = orig
    (box,) = modal_env.instances
    assert box.create_kwargs["timeout"] == 3 * 45 + checks.BOX_SETUP_S
    assert seen and all(t == 45 for t in seen)


def test_box_killed_by_terminated_error_is_a_stopped_failure(modal_env):
    modal_env.exec_error = _terminated_type(modal_env)("oom")
    passed, total, failures = _run("x = 1\n")
    stopped = [f for f in failures if f.test == "(stopped)"]
    assert stopped and isinstance(stopped[0], TestFailure)
    assert "memory, process or time limit" in stopped[0].message
    assert modal_env.instances[0].terminated >= 1


def test_unknown_error_with_exited_box_is_a_stopped_failure(modal_env, monkeypatch):
    modal_env.exec_error = FakeModalError("read on dead box")
    monkeypatch.setattr(FakeSandbox, "poll", lambda self: 137, raising=False)
    _, _, failures = _run("x = 1\n")
    stopped = [f for f in failures if f.test == "(stopped)"]
    assert stopped and "memory, process or time limit" in stopped[0].message


def test_provider_failure_with_running_box_is_run_unavailable(modal_env, monkeypatch, no_local_run):
    modal_env.exec_error = FakeModalError("provider fell over")
    monkeypatch.setattr(FakeSandbox, "poll", lambda self: None, raising=False)
    with pytest.raises(RunUnavailable):
        _run("x = 1\n")
    assert no_local_run == []


def test_provider_failure_when_poll_raises_is_run_unavailable(modal_env, monkeypatch, no_local_run):
    modal_env.exec_error = FakeModalError("provider fell over")

    def boom(self):
        raise FakeModalError("poll failed")

    monkeypatch.setattr(FakeSandbox, "poll", boom, raising=False)
    with pytest.raises(RunUnavailable):
        _run("x = 1\n")
    assert no_local_run == []


def test_provider_failure_when_poll_is_missing_is_run_unavailable(modal_env, no_local_run):
    assert not hasattr(FakeSandbox, "poll")
    modal_env.exec_error = FakeModalError("provider fell over")
    with pytest.raises(RunUnavailable):
        _run("x = 1\n")
    assert no_local_run == []


def test_box_that_cannot_start_is_still_run_unavailable(modal_env):
    modal_env.create_error = FakeModalError("503")
    with pytest.raises(RunUnavailable, match="could not start the sandbox"):
        _run("x = 1\n")


def test_escape_script_prints_the_underlying_cause(monkeypatch, capsys):
    spec = importlib.util.spec_from_file_location("sandbox_escape_165", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    def fake_run(*a, **k):
        try:
            raise ValueError("modal said no-such-thing")
        except ValueError as inner:
            raise RunUnavailable("Run unavailable: the sandbox failed") from inner

    monkeypatch.setattr(mod, "run_tests", fake_run)
    monkeypatch.setenv("MODAL_TOKEN_ID", "x")
    monkeypatch.setenv("MODAL_TOKEN_SECRET", "y")
    assert mod.main(["timeout"]) == 1
    out = capsys.readouterr().out
    assert "ValueError" in out and "modal said no-such-thing" in out


# ---- #167: "box is shutting down" counts as the box having stopped ----

class _ConflictError(FakeModalError):
    pass


def _conflict_type():
    import modal.exception as exc
    exc.ConflictError = _ConflictError
    return _ConflictError


@pytest.fixture
def clock(monkeypatch):
    """Fake time: sleep advances monotonic; nothing really sleeps."""
    state = {"now": 0.0, "sleeps": []}

    def sleep(s):
        state["sleeps"].append(s)
        state["now"] += s

    monkeypatch.setattr(checks.time, "sleep", sleep, raising=False)
    monkeypatch.setattr(checks.time, "monotonic", lambda: state["now"], raising=False)
    return state


def test_conflict_error_is_a_stopped_failure_and_box_is_terminated(modal_env, monkeypatch, clock):
    modal_env.exec_error = _conflict_type()("Modal Sandbox is shutting down.")
    real_exec = FakeSandbox.exec

    def counting_exec(self, *cmd, **kw):
        self.execs.append(cmd)  # the fake raises exec_error before recording, so count here
        return real_exec(self, *cmd, **kw)

    monkeypatch.setattr(FakeSandbox, "exec", counting_exec)
    _, _, failures = _run("x = 1\n", runs=3)
    stopped = [f for f in failures if f.test == "(stopped)"]
    assert stopped and isinstance(stopped[0], TestFailure)
    (box,) = modal_env.instances
    assert len(box.execs) == 1  # no further runs
    assert box.terminated >= 1


def test_grace_constant_is_five_seconds():
    assert checks.BOX_STOP_GRACE_S == 5


def test_poll_exit_within_grace_window_is_stopped(modal_env, monkeypatch, clock):
    modal_env.exec_error = FakeModalError("read on dying box")
    calls = {"n": 0}

    def poll(self):
        calls["n"] += 1
        return None if calls["n"] < 3 else 137

    monkeypatch.setattr(FakeSandbox, "poll", poll, raising=False)
    _, _, failures = _run("x = 1\n")
    assert [f for f in failures if f.test == "(stopped)"]
    assert calls["n"] >= 3
    assert clock["now"] <= checks.BOX_STOP_GRACE_S


def test_poll_never_exiting_is_run_unavailable_after_grace(modal_env, monkeypatch, no_local_run, clock):
    modal_env.exec_error = FakeModalError("provider fell over")
    calls = {"n": 0}

    def poll(self):
        calls["n"] += 1
        return None

    monkeypatch.setattr(FakeSandbox, "poll", poll, raising=False)
    with pytest.raises(RunUnavailable):
        _run("x = 1\n")
    assert calls["n"] >= 2  # polled again, not just once
    assert clock["sleeps"]  # waited through the patchable clock
    assert clock["now"] <= checks.BOX_STOP_GRACE_S + 1
    assert no_local_run == []


def test_poll_raising_or_missing_stays_run_unavailable_with_grace(modal_env, monkeypatch, no_local_run, clock):
    modal_env.exec_error = FakeModalError("provider fell over")

    def boom(self):
        raise FakeModalError("poll failed")

    monkeypatch.setattr(FakeSandbox, "poll", boom, raising=False)
    with pytest.raises(RunUnavailable):
        _run("x = 1\n")
    assert no_local_run == []
