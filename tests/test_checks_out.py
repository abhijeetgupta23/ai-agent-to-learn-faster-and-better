"""Issue #142: leak_check and check_chart (standalone, Jev and stronger model faked)."""
from src.agent.checks_out import ChartSpec, check_chart, leak_check
from src.llm import JevError

MEASURED = {"run1": 1.0, "run2": 2.5}


class FakeJev:
    def __init__(self, p=None, exc=None):
        self.p, self.exc, self.calls = p, exc, []

    def __call__(self, code, questions, **kw):
        self.calls.append((code, questions))
        if self.exc:
            raise self.exc
        return {q.id: self.p for q in questions}


def chart(values=(1.0, 2.5), labels=("run1", "run2")):
    return ChartSpec("t", list(labels), list(values), ["run2 is bigger"])


def test_high_p_yes_blocks_and_low_does_not():
    hi = leak_check("use a dict", "def f(): pass", 3, jev=FakeJev(0.9))
    lo = leak_check("think about types", "def f(): pass", 3, jev=FakeJev(0.1))
    assert hi.checked and hi.blocked and hi.p_yes == 0.9
    assert lo.checked and not lo.blocked and lo.p_yes == 0.1


def test_asks_gives_fix_with_hint_and_code():
    jev = FakeJev(0.1)
    leak_check("HINTTEXT", "LEARNERCODE", 2, jev=jev)
    code, questions = jev.calls[0]
    assert [q.id for q in questions] == ["gives_fix"]
    assert "HINTTEXT" in str(code) and "LEARNERCODE" in str(code)


def test_threshold_boundary_blocks():
    assert leak_check("h", "c", 1, jev=FakeJev(0.5)).blocked
    assert not leak_check("h", "c", 1, jev=FakeJev(0.5), threshold=0.6).blocked


def test_rung_5_skips_jev():
    jev = FakeJev(0.99)
    v = leak_check("the fix is X", "c", 5, jev=jev)
    assert jev.calls == []
    assert v.checked is False and v.blocked is False


def test_jev_error_blocks_as_unavailable():
    v = leak_check("h", "c", 2, jev=FakeJev(exc=JevError("down")))
    assert v.blocked and "unavailable" in v.reason


def test_malformed_jev_probability_blocks_as_unavailable():
    # Codex on PR 149: NaN, out-of-range or non-numeric answers must not approve a hint.
    for bad in (float("nan"), 1.5, -0.1, None, "0.1"):
        v = leak_check("h", "c", 2, jev=FakeJev(bad))
        assert v.checked and v.blocked and "unavailable" in v.reason, bad


def test_jev_answer_missing_the_question_blocks():
    v = leak_check("h", "c", 2, jev=lambda code, qs, **kw: {})
    assert v.blocked and "unavailable" in v.reason


def test_chart_value_mismatch_blocks_names_label_skips_stronger_and_returns_table():
    called = []
    v = check_chart(chart(values=(1.0, 9.9)), MEASURED,
                    stronger=lambda c: called.append(c) or (True, ""))
    assert not v.ok and "run2" in v.reason
    assert called == []
    assert sorted(v.fallback_table) == sorted(MEASURED.items())


def test_chart_missing_label_blocks():
    v = check_chart(chart(labels=("run1", "ghost")), MEASURED, stronger=lambda c: (True, ""))
    assert not v.ok and "ghost" in v.reason


def test_stronger_false_blocks_with_its_reason():
    v = check_chart(chart(), MEASURED, stronger=lambda c: (False, "claim is wrong"))
    assert not v.ok and "claim is wrong" in v.reason
    assert sorted(v.fallback_table) == sorted(MEASURED.items())


def test_stronger_true_passes():
    assert check_chart(chart(), MEASURED, stronger=lambda c: (True, "")).ok


def test_tolerance_allows_tiny_difference():
    assert check_chart(chart(values=(1.0 + 1e-9, 2.5)), MEASURED, stronger=lambda c: (True, "")).ok


def test_stronger_none_blocks():
    v = check_chart(chart(), MEASURED, stronger=None)
    assert not v.ok and v.fallback_table


def test_stronger_raising_blocks():
    def boom(c):
        raise RuntimeError("x")
    v = check_chart(chart(), MEASURED, stronger=boom)
    assert not v.ok and v.fallback_table


def test_non_finite_chart_value_blocks():
    """Codex on PR 149: NaN must not slip past the numbers check."""
    from src.agent.checks_out import ChartSpec, check_chart

    called = []
    for bad in (float("nan"), float("inf")):
        chart = ChartSpec(title="t", labels=["run1"], values=[bad], claims=[])
        v = check_chart(chart, {"run1": 1.0}, stronger=lambda c: called.append(1) or (True, ""))
        assert not v.ok
        assert "run1" in v.reason
    assert called == []
