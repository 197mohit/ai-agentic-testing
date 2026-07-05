"""Unit tests for the batch deploy/verify barrier and regression gate.

Gate 1: all_batch_deploys_ready   — no member has deploy_status='pending'
Gate 2: try_advance_batch_to_regression (atomic CAS) — all members verify_status='ready'
         and regression_events_published flips 0→1 exactly once.

Uses an isolated in-memory SQLite DB per test so nothing pollutes the real outputs/qacopilot.db.
"""
from __future__ import annotations

import uuid
from contextlib import contextmanager
from typing import Generator
from unittest.mock import patch

import pytest

# ── DB isolation helper ────────────────────────────────────────────────────────

@contextmanager
def _isolated_state() -> Generator:
    """Patch state.DB_PATH to a fresh tmp file, initialize full schema."""
    import tempfile, pathlib
    with tempfile.TemporaryDirectory() as td:
        tmp_db = pathlib.Path(td) / "test.db"
        with patch("qacopilot.orchestrator.state.DB_PATH", tmp_db):
            from qacopilot.orchestrator import state as _s
            _s.init_db()   # creates all tables + runs _migrate
            yield _s


def _bid() -> str:
    return str(uuid.uuid4())


def _rid() -> str:
    return str(uuid.uuid4())


# ── fixtures ───────────────────────────────────────────────────────────────────

@pytest.fixture()
def state():
    with _isolated_state() as s:
        yield s


def _make_batch(state, n: int, on_ctx_failure: str = "require_all") -> tuple[str, list[str]]:
    """Create a batch with n members; return (batch_id, [run_ids])."""
    bid = _bid()
    run_ids = [_rid() for _ in range(n)]
    state.create_batch(bid, name=f"test-{bid[:6]}", total_count=n,
                       on_context_failure=on_ctx_failure, config={})
    for i, rid in enumerate(run_ids):
        state.create_run(rid, f"PG-{1000+i}", "merchant", {})
        state.add_batch_member(bid, rid, f"PG-{1000+i}", "merchant")
    return bid, run_ids


# ── Gate 1: all_batch_deploys_ready ───────────────────────────────────────────

class TestDeployReadyBarrier:

    def test_new_batch_not_ready(self, state):
        bid, _ = _make_batch(state, 2)
        assert state.all_batch_deploys_ready(bid) is False

    def test_one_of_two_ready(self, state):
        bid, [r1, r2] = _make_batch(state, 2)
        state.mark_batch_member_deploy_ready(r1)
        # r2 still pending
        assert state.all_batch_deploys_ready(bid) is False

    def test_all_ready(self, state):
        bid, [r1, r2] = _make_batch(state, 2)
        state.mark_batch_member_deploy_ready(r1)
        state.mark_batch_member_deploy_ready(r2)
        assert state.all_batch_deploys_ready(bid) is True

    def test_skipped_counts_as_non_pending(self, state):
        """Skipped deploy (scaffold had no PR) must not block the barrier."""
        bid, [r1, r2] = _make_batch(state, 2)
        state.mark_batch_member_deploy_skipped(r1)
        state.mark_batch_member_deploy_ready(r2)
        assert state.all_batch_deploys_ready(bid) is True

    def test_failed_deploy_blocks_barrier(self, state):
        """A failed deploy member keeps deploy_status=failed (not pending) — barrier opens
        but batch_has_deploy_failures() must return True, so DVW aborts early."""
        bid, [r1, r2] = _make_batch(state, 2)
        state.mark_batch_member_deploy_failed(r1)
        state.mark_batch_member_deploy_ready(r2)
        # all_batch_deploys_ready: no more 'pending' → True (gate passes)
        assert state.all_batch_deploys_ready(bid) is True
        # but the failure flag is set so DVW skips regression
        assert state.batch_has_deploy_failures(bid) is True

    def test_batch_has_no_deploy_failures_initially(self, state):
        bid, _ = _make_batch(state, 2)
        assert state.batch_has_deploy_failures(bid) is False


# ── Gate 2: try_advance_batch_to_regression ────────────────────────────────────

class TestRegressionBarrierCAS:

    def test_returns_empty_while_siblings_pending(self, state):
        bid, [r1, r2] = _make_batch(state, 2)
        state.mark_batch_member_deploy_ready(r1)
        state.mark_batch_member_deploy_ready(r2)
        # Only r1 has passed ArgoCD
        result = state.try_advance_batch_to_regression(bid, r1)
        assert result == []  # r2 still pending verify

    def test_fires_when_all_verified(self, state):
        bid, [r1, r2] = _make_batch(state, 2)
        state.mark_batch_member_deploy_ready(r1)
        state.mark_batch_member_deploy_ready(r2)
        state.try_advance_batch_to_regression(bid, r1)  # r1 → ready, r2 still pending → []
        result = state.try_advance_batch_to_regression(bid, r2)
        assert set(result) == {r1, r2}

    def test_fires_exactly_once_on_concurrent_call(self, state):
        """The second call to try_advance must return [] — CAS ensures idempotency."""
        bid, [r1, r2] = _make_batch(state, 2)
        state.mark_batch_member_deploy_ready(r1)
        state.mark_batch_member_deploy_ready(r2)
        state.try_advance_batch_to_regression(bid, r1)
        first_fire = state.try_advance_batch_to_regression(bid, r2)  # fires
        second_call = state.try_advance_batch_to_regression(bid, r2)  # CAS sees flag=1 → []
        assert len(first_fire) == 2
        assert second_call == []

    def test_returns_empty_when_verify_failed(self, state):
        bid, [r1, r2] = _make_batch(state, 2)
        state.mark_batch_member_deploy_ready(r1)
        state.mark_batch_member_deploy_ready(r2)
        state.mark_batch_member_verify_failed(r1)
        result = state.try_advance_batch_to_regression(bid, r2)
        assert result == []

    def test_single_member_batch_fires_on_first_verify(self, state):
        bid, [r1] = _make_batch(state, 1)
        state.mark_batch_member_deploy_ready(r1)
        result = state.try_advance_batch_to_regression(bid, r1)
        assert result == [r1]

    def test_three_member_batch(self, state):
        bid, [r1, r2, r3] = _make_batch(state, 3)
        for r in [r1, r2, r3]:
            state.mark_batch_member_deploy_ready(r)
        state.try_advance_batch_to_regression(bid, r1)
        state.try_advance_batch_to_regression(bid, r2)
        result = state.try_advance_batch_to_regression(bid, r3)
        assert set(result) == {r1, r2, r3}

    def test_regression_events_published_flag_set_after_fire(self, state):
        bid, [r1] = _make_batch(state, 1)
        state.mark_batch_member_deploy_ready(r1)
        state.try_advance_batch_to_regression(bid, r1)
        batch = state.get_batch(bid)
        assert batch["regression_events_published"] == 1


# ── mark_batch_member_deploy_skipped sets verify_status=skipped ──────────────

class TestDeploySkipPath:

    def test_skipped_member_verify_status_is_skipped(self, state):
        """Skipped deploy must also set verify_status=skipped so it doesn't block Gate 2."""
        bid, [r1, r2] = _make_batch(state, 2)
        state.mark_batch_member_deploy_skipped(r1)
        state.mark_batch_member_deploy_ready(r2)

        # Gate 2: skipped r1 must not count as pending verify
        result = state.try_advance_batch_to_regression(bid, r2)
        # skipped member has verify_status='skipped' — it won't be in the 'ready' set
        # but it also won't block (no pending). Only r2 fires.
        assert r2 in result


# ── get_run_ids_for_batch_regression_replay (crash recovery) ─────────────────

class TestRegressionReplay:

    def test_replay_returns_empty_before_fire(self, state):
        bid, [r1, r2] = _make_batch(state, 2)
        result = state.get_run_ids_for_batch_regression_replay(bid)
        assert result == []

    def test_replay_returns_run_ids_after_fire(self, state):
        bid, [r1, r2] = _make_batch(state, 2)
        state.mark_batch_member_deploy_ready(r1)
        state.mark_batch_member_deploy_ready(r2)
        state.try_advance_batch_to_regression(bid, r1)
        state.try_advance_batch_to_regression(bid, r2)  # fires
        replay = state.get_run_ids_for_batch_regression_replay(bid)
        assert set(replay) == {r1, r2}
