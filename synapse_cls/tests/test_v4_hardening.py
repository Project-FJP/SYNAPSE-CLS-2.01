"""Regression tests for Engineering Standard V4 bounds, error handling, and logging."""

from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from synapse_cls.config import QuantumMathConfig, SynapseConfig
from synapse_cls.core.engine import SynapseEngine
from synapse_cls.core.formatter import CHARS_PER_TOKEN_HEURISTIC, count_tokens_approx
from synapse_cls.core.hippocampus import MAX_DG_SEPARATION_ATTEMPTS, HippocampalMemorySystem
from synapse_cls.models import SDREncodingResult
from synapse_cls.ops import MAX_BACKUP_COLLISION_ATTEMPTS, create_online_backup


def test_separate_pattern_is_bounded_and_rejects_empty_span() -> None:
    cfg = SynapseConfig()
    hip = HippocampalMemorySystem(config=cfg)
    raw = SDREncodingResult(
        active_bits=(0, 1, 2, cfg.semantic_start, cfg.semantic_start + 1),
        symbol_bits=(0, 1, 2),
        context_bits=(),
        semantic_bits=(cfg.semantic_start, cfg.semantic_start + 1),
        sdr_blob=b"\x00" * (cfg.total_bits // 8),
    )
    neighbors = {"n1": raw.active_bits}
    separated, was_sep = hip.separate_pattern("ep_bound_1", raw, neighbors)
    assert MAX_DG_SEPARATION_ATTEMPTS >= 1
    assert was_sep is True
    assert len(separated) >= len(raw.symbol_bits)

    bad_cfg = cfg.model_copy(update={"semantic_start": cfg.total_bits})
    bad_hip = HippocampalMemorySystem(config=bad_cfg)
    with pytest.raises(ValueError, match="semantischer Bit-Bereich"):
        bad_hip.separate_pattern("ep_bad", raw, neighbors)


def test_backup_collision_loop_fails_fast_at_bound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "source.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
    conn.commit()
    conn.close()

    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    frozen_ts = datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    (backup_dir / f"synapse-{frozen_ts}.db").write_bytes(b"x")
    for idx in range(1, MAX_BACKUP_COLLISION_ATTEMPTS + 1):
        (backup_dir / f"synapse-{frozen_ts}-{idx}.db").write_bytes(b"x")

    class _FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):  # type: ignore[override]
            return datetime(2026, 12, 22, 12, 0, 0, tzinfo=tz or timezone.utc)

    monkeypatch.setattr("synapse_cls.ops.datetime", _FrozenDateTime)
    with pytest.raises(RuntimeError, match="Kollisionen"):
        create_online_backup(db_path, backup_dir)


def test_corrupt_margin_guard_logs_warning_instead_of_silent_pass(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    cfg = SynapseConfig(quantum=QuantumMathConfig(use_sdr_margin_guard=True))
    engine = SynapseEngine(tmp_path / "synapse.db", config=cfg)
    engine.initialize(hydrate=True)
    try:
        with engine.storage.write_transaction(skip_before_write_hook=True) as tx:
            tx.conn.execute(
                """
                INSERT INTO system_kv_state (key, value_json, updated_at)
                VALUES ('online_sdr_margin_guard', '{not-json', 1)
                ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json
                """
            )
        with caplog.at_level(logging.WARNING, logger="synapse_cls.core.engine"):
            engine.hydrate()
        assert any("online_sdr_margin_guard" in rec.message for rec in caplog.records)
    finally:
        engine.close()


def test_count_tokens_approx_empty_and_heuristic_constant() -> None:
    assert CHARS_PER_TOKEN_HEURISTIC > 0
    assert count_tokens_approx("") == 0
    assert count_tokens_approx("abcdef") >= 1
