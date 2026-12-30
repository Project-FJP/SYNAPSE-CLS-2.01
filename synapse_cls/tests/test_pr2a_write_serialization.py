"""Regression tests for PR 2A: BEGIN IMMEDIATE write serialization & TOCTOU-free WAL sync."""

from __future__ import annotations

from pathlib import Path

import pytest

from synapse_cls.core.engine import SynapseEngine
from synapse_cls.models import RecordType, SemanticTriple


def test_nested_write_transaction_fails_fast(tmp_path: Path) -> None:
    engine = SynapseEngine(tmp_path / "synapse.db")
    engine.initialize(hydrate=True)
    try:
        with (
            engine.storage.write_transaction(),
            pytest.raises(RuntimeError, match="savepoint"),
            engine.storage.write_transaction(),
        ):
            pass
    finally:
        engine.close()


def test_before_write_hook_failure_rolls_back_cleanly(tmp_path: Path) -> None:
    engine = SynapseEngine(tmp_path / "synapse.db")
    engine.initialize(hydrate=True)
    callback_called = False

    def _boom(_conn: object) -> None:
        raise RuntimeError("synthetic hook failure")

    try:
        engine.storage.set_before_write_hook(_boom)  # type: ignore[arg-type]
        with (
            pytest.raises(RuntimeError, match="synthetic hook failure"),
            engine.storage.write_transaction() as tx,
        ):
            callback_called = True
            tx.after_commit(lambda: None)
        assert callback_called is False
        assert engine.storage._writer_conn is not None
        assert engine.storage._writer_conn.in_transaction is False
    finally:
        engine.close()


def test_skip_before_write_hook_bypasses_hook(tmp_path: Path) -> None:
    engine = SynapseEngine(tmp_path / "synapse.db")
    engine.initialize(hydrate=True)
    calls: list[int] = []
    try:
        engine.storage.set_before_write_hook(lambda _conn: calls.append(1))
        with engine.storage.write_transaction(skip_before_write_hook=True):
            pass
        assert calls == []
        with engine.storage.write_transaction():
            pass
        assert calls == [1]
    finally:
        engine.close()


def test_write_transaction_resyncs_external_commit_inside_begin_immediate(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "synapse.db"
    writer = SynapseEngine(db_path)
    peer = SynapseEngine(db_path)
    writer.initialize(hydrate=True)
    peer.initialize(hydrate=True)
    try:
        # Both engines start synchronized.
        assert peer.sync_if_stale() is False

        # External process/connection commits *after* peer's pre-check.
        res = writer.remember(
            agent_id="hermes",
            episode_id="ep_ext_toctou_1",
            text="Cache-Service nutzt port:6380",
            symbols=["service:cache", "port:6380"],
            triples=[
                SemanticTriple(
                    subject="Cache-Service", predicate="uses_port", object="6380"
                )
            ],
            tags=["pr2a_toctou"],
        )
        assert res.accepted is True

        # Without calling peer.sync_if_stale() first, entering write_transaction() must
        # detect the bumped PRAGMA data_version inside BEGIN IMMEDIATE and re-hydrate.
        seen_in_index = False
        with peer.storage.write_transaction():
            seen_in_index = (
                peer.index.get_active_bits(RecordType.EPISODIC, "ep_ext_toctou_1")
                is not None
            )
        assert seen_in_index is True
    finally:
        peer.close()
        writer.close()


def test_log_governance_denial_skips_before_write_hook(tmp_path: Path) -> None:
    engine = SynapseEngine(tmp_path / "synapse.db")
    engine.initialize(hydrate=True)
    calls: list[int] = []
    try:
        engine.storage.set_before_write_hook(lambda _conn: calls.append(1))
        engine.log_governance_denial("claude", "TEST_ACTION", "POLICY_BLOCK", target_id="t1")
        assert calls == []
    finally:
        engine.close()
