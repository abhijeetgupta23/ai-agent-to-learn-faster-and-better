# ruff: noqa: F811
"""Gates for Codex findings on PR 222 (#135)."""
from datetime import datetime, timedelta, timezone

from src.memory.evidence import EvidenceStore, due_days


def test_a_missed_checkin_comes_back_later(tmp_path):
    store = EvidenceStore(str(tmp_path))
    t0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
    store.add_pass("u", "m1", ["retries"], at=t0)
    due_at = t0 + timedelta(days=due_days())
    assert [c.piece_id for c in store.checkins("u", due_at)] == ["m1"]
    missed_at = due_at + timedelta(hours=1)
    store.add_checkin("u", "m1", ["retries"], passed=False, at=missed_at)
    assert store.checkins("u", missed_at) == []  # closed for now
    again = store.checkins("u", missed_at + timedelta(days=due_days()))
    assert [c.piece_id for c in again] == ["m1"]
    assert again[0].concept_ids == ["retries"]


def test_a_passed_checkin_does_not_come_back(tmp_path):
    store = EvidenceStore(str(tmp_path))
    t0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
    store.add_pass("u", "m1", ["retries"], at=t0)
    passed_at = t0 + timedelta(days=due_days(), hours=1)
    store.add_checkin("u", "m1", ["retries"], passed=True, at=passed_at)
    assert store.checkins("u", passed_at + timedelta(days=10 * due_days())) == []
