from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

from synapse_cls.cli import main as cli_main
from synapse_cls.config import SynapseConfig
from synapse_cls.core.engine import SynapseEngine
from synapse_cls.core.hippocampus import HippocampalMemorySystem
from synapse_cls.core.sdr import SDREncoder
from synapse_cls.models import (
    ConfidenceVerdict,
    ContextMetadata,
    SemanticTriple,
    TrustBucket,
    canonical_json,
    compute_episode_content_hash,
)
from synapse_cls.ops import (
    CURRENT_SCHEMA_VERSION,
    dry_run_schema_migration,
    run_schema_migrations,
)


def _create_legacy_v7_db(db_path: Path) -> tuple[bytes, tuple[int, ...]]:
    """Builds a real v7 SQLite database (2-col ca3_weights PK, un-salted v5 SDR blob)."""
    cfg = SynapseConfig()
    encoder = SDREncoder(cfg)
    triples = (
        SemanticTriple(
            subject="Auth-Service",
            predicate="uses_port",
            object="9443",
            source_episode_ids=("ep_v7_legacy",),
        ),
    )
    ctx = ContextMetadata(timestamp=1750000000, location="prod/eu", agent_id="hermes")
    sdr = encoder.encode(
        text="Auth-Service uses_port 9443 in prod/eu",
        symbols=["service:auth-service", "port:9443"],
        triples=triples,
        context=ctx,
    )
    created_at = 1750000000
    triples_json = [t.model_dump(mode="json") for t in triples]
    ctx_json = ctx.model_dump(mode="json")
    c_hash = compute_episode_content_hash(
        episode_id="ep_v7_legacy",
        sdr_blob=sdr.sdr_blob,
        canonical_triples=triples_json,
        agent_id="hermes",
        trust_bucket=TrustBucket.TRUSTED_INTERNAL,
        created_at=created_at,
        context_meta=ctx_json,
    )

    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(
            """
            PRAGMA journal_mode = WAL;
            CREATE TABLE episodic_traces (
                episode_id           TEXT PRIMARY KEY,
                agent_id             TEXT NOT NULL,
                sdr_blob             BLOB NOT NULL,
                active_bits_json     TEXT NOT NULL,
                context_meta_json    TEXT NOT NULL,
                canonical_triples    TEXT NOT NULL,
                raw_summary_ref      TEXT,
                trust_bucket         TEXT NOT NULL,
                consolidation_stage  REAL NOT NULL DEFAULT 0.0,
                is_labilized         INTEGER NOT NULL DEFAULT 0,
                status               TEXT NOT NULL DEFAULT 'ACTIVE',
                tags_json            TEXT NOT NULL DEFAULT '[]',
                content_hash         TEXT NOT NULL,
                created_at           INTEGER NOT NULL,
                updated_at           INTEGER NOT NULL,
                version              INTEGER NOT NULL DEFAULT 1,
                expires_at_iso       TEXT,
                soft_deleted_at_iso  TEXT,
                role_preset          TEXT DEFAULT 'worker',
                phasor_angles_blob   BLOB,
                event_ts             INTEGER
            );
            CREATE TABLE temporal_triples (
                triple_id            TEXT PRIMARY KEY,
                subject              TEXT NOT NULL,
                predicate            TEXT NOT NULL,
                object               TEXT NOT NULL,
                tags_json            TEXT NOT NULL DEFAULT '[]',
                functional           INTEGER NOT NULL DEFAULT 0,
                negated              INTEGER NOT NULL DEFAULT 0,
                created_at_iso       TEXT NOT NULL,
                last_verified_iso    TEXT NOT NULL,
                valid_from_iso       TEXT NOT NULL,
                valid_to_iso         TEXT,
                expires_at_iso       TEXT,
                soft_deleted_at_iso  TEXT,
                trust_tier           REAL NOT NULL DEFAULT 0.75,
                provenance           TEXT NOT NULL DEFAULT 'system1:deterministic',
                source_episode_id    TEXT NOT NULL,
                superseded_by_id     TEXT,
                status               TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','superseded','hypothesis','quarantined','rejected'))
            );
            CREATE TABLE hippocampal_indices (
                episode_id           TEXT PRIMARY KEY,
                dg_separated_bits    TEXT NOT NULL,
                ca3_attractor_seed   TEXT NOT NULL,
                prev_episode_id      TEXT,
                next_episode_id      TEXT,
                replay_priority      REAL NOT NULL DEFAULT 0.5,
                retention_score      REAL NOT NULL DEFAULT 1.0,
                is_protected         INTEGER NOT NULL DEFAULT 0,
                last_replayed_at     INTEGER
            );
            CREATE TABLE ca3_weights (
                bit_low              INTEGER NOT NULL,
                bit_high             INTEGER NOT NULL CHECK(bit_low < bit_high),
                weight_sum           REAL NOT NULL DEFAULT 0.0,
                ref_count            INTEGER NOT NULL DEFAULT 0,
                effective_weight     REAL NOT NULL DEFAULT 0.0,
                PRIMARY KEY (bit_low, bit_high)
            ) WITHOUT ROWID;
            CREATE TABLE semantic_nodes (
                node_id              TEXT PRIMARY KEY,
                label                TEXT NOT NULL,
                prototype_sdr_blob   BLOB NOT NULL,
                canonical_triples    TEXT NOT NULL,
                trust_bucket         TEXT NOT NULL,
                support_count        INTEGER NOT NULL DEFAULT 1,
                support_episode_ids  TEXT NOT NULL DEFAULT '[]',
                is_protected         INTEGER NOT NULL DEFAULT 0,
                retention_score      REAL NOT NULL DEFAULT 1.0,
                updated_at           INTEGER NOT NULL
            );
            CREATE TABLE semantic_edges (
                edge_id              TEXT PRIMARY KEY,
                source_node_id       TEXT NOT NULL,
                target_node_id       TEXT NOT NULL,
                relation_type        TEXT NOT NULL,
                weight               REAL NOT NULL DEFAULT 0.5,
                trust_bucket         TEXT NOT NULL,
                support_episode_ids  TEXT NOT NULL DEFAULT '[]',
                retention_score      REAL NOT NULL DEFAULT 1.0,
                is_protected         INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE procedural_policies (
                policy_id            TEXT PRIMARY KEY,
                trigger_sdr_blob     BLOB NOT NULL,
                action_plan_json     TEXT NOT NULL,
                q_value              REAL NOT NULL DEFAULT 0.0,
                success_rate         REAL NOT NULL DEFAULT 0.0,
                execution_count      INTEGER NOT NULL DEFAULT 0,
                stiffness            REAL NOT NULL DEFAULT 0.1,
                source_episode_ids   TEXT NOT NULL DEFAULT '[]',
                updated_at           INTEGER NOT NULL
            );
            CREATE TABLE agent_policies (
                agent_id             TEXT PRIMARY KEY,
                max_trust_bucket     TEXT NOT NULL,
                can_write            INTEGER NOT NULL DEFAULT 1,
                can_reconsolidate    INTEGER NOT NULL DEFAULT 0,
                can_unlearn          INTEGER NOT NULL DEFAULT 0,
                is_quarantined       INTEGER NOT NULL DEFAULT 0,
                rate_limit_per_min   INTEGER NOT NULL DEFAULT 120,
                updated_at           INTEGER NOT NULL
            );
            """
        )
        conn.execute(
            """
            INSERT INTO episodic_traces (
                episode_id, agent_id, sdr_blob, active_bits_json, context_meta_json,
                canonical_triples, raw_summary_ref, trust_bucket, consolidation_stage,
                is_labilized, status, tags_json, content_hash, created_at, updated_at,
                version, role_preset, event_ts
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0.5, 0, 'ACTIVE', '["infra:prod"]', ?, ?, ?, 1, 'supervisor', ?)
            """,
            (
                "ep_v7_legacy",
                "hermes",
                sdr.sdr_blob,
                json.dumps(list(sdr.active_bits)),
                canonical_json(ctx_json),
                canonical_json(triples_json),
                "Auth-Service uses_port 9443 in prod/eu",
                TrustBucket.TRUSTED_INTERNAL.value,
                c_hash,
                created_at,
                created_at,
                created_at,
            ),
        )
        conn.execute(
            """
            INSERT INTO hippocampal_indices (
                episode_id, dg_separated_bits, ca3_attractor_seed, replay_priority, retention_score, is_protected
            ) VALUES (?, ?, ?, 0.9, 1.0, 0)
            """,
            ("ep_v7_legacy", json.dumps(list(sdr.active_bits)), json.dumps(list(sdr.active_bits))),
        )

        # Populate legacy 2-col ca3_weights
        bits = sorted(sdr.active_bits)
        ca3_pairs = [
            (bits[i], bits[j], 1.0, 1, 1.0)
            for i in range(min(8, len(bits)))
            for j in range(i + 1, min(8, len(bits)))
        ]
        conn.executemany(
            "INSERT INTO ca3_weights (bit_low, bit_high, weight_sum, ref_count, effective_weight) VALUES (?, ?, ?, ?, ?)",
            ca3_pairs,
        )

        # Populate active + superseded temporal_triples
        conn.execute(
            """
            INSERT INTO temporal_triples (
                triple_id, subject, predicate, object, tags_json, functional, negated,
                created_at_iso, last_verified_iso, valid_from_iso, valid_to_iso,
                trust_tier, provenance, source_episode_id, status
            ) VALUES
            ('tr_old', 'Auth-Service', 'uses_port', '8080', '["infra:prod"]', 1, 0,
             '2025-06-01T10:00:00Z', '2025-06-10T10:00:00Z', '2025-06-01T10:00:00Z', '2025-06-15T10:00:00Z',
             1.0, 'system1:hermes', 'ep_v7_legacy', 'superseded'),
            ('tr_cur', 'Auth-Service', 'uses_port', '9443', '["infra:prod"]', 1, 0,
             '2025-06-15T10:00:00Z', '2025-06-15T10:00:00Z', '2025-06-15T10:00:00Z', NULL,
             1.0, 'system1:hermes', 'ep_v7_legacy', 'active')
            """
        )

        node_id = f"node_{hashlib.sha256(b'auth-service').hexdigest()[:16]}"
        conn.execute(
            """
            INSERT INTO semantic_nodes (
                node_id, label, prototype_sdr_blob, canonical_triples,
                trust_bucket, support_count, support_episode_ids, is_protected, retention_score, updated_at
            ) VALUES (?, 'Auth-Service', ?, ?, 'TRUSTED_INTERNAL', 1, '["ep_v7_legacy"]', 0, 1.0, ?)
            """,
            (node_id, sdr.sdr_blob, canonical_json(triples_json), created_at),
        )
        conn.execute(
            """
            INSERT INTO agent_policies (
                agent_id, max_trust_bucket, can_write, can_reconsolidate,
                can_unlearn, is_quarantined, rate_limit_per_min, updated_at
            ) VALUES ('custom_worker', 'VERIFIED_AGENT', 1, 0, 0, 0, 150, ?)
            """,
            (created_at,),
        )
        conn.execute("PRAGMA user_version = 7")
        conn.commit()
    finally:
        conn.close()
    return sdr.sdr_blob, tuple(sdr.active_bits)


def test_dry_run_migration_v7_to_v8_leaves_source_untouched_and_cli_succeeds(
    tmp_path: Path, capsys: object
) -> None:
    db_path = tmp_path / "legacy_v7.db"
    _create_legacy_v7_db(db_path)

    report = dry_run_schema_migration(db_path)
    assert report["ok"] is True
    assert report["pre_version"] == 7
    assert report["target_version"] == CURRENT_SCHEMA_VERSION == 8
    assert report["secure_delete"] == 1
    assert report["ca3_weights_pk"] == ["tenant_id", "project_id", "bit_low", "bit_high"]
    assert report["row_counts_before"] == report["row_counts_after"]
    assert report["row_counts_before"]["ca3_weights"] == 28

    # Confirm original DB was NOT mutated by dry run
    conn = sqlite3.connect(str(db_path))
    try:
        uv = int(conn.execute("PRAGMA user_version").fetchone()[0])
        ca3_cols = [str(r[1]) for r in conn.execute("PRAGMA table_info(ca3_weights)").fetchall()]
    finally:
        conn.close()
    assert uv == 7
    assert "tenant_id" not in ca3_cols

    rc = cli_main(["migrate", "--dry-run", "--db-path", str(db_path), "--backup-dir", str(tmp_path / "bak")])
    assert rc == 0


def test_migration_v7_to_v8_rebuilds_ca3_and_preserves_v5_unsalted_sdr_recall(tmp_path: Path) -> None:
    db_path = tmp_path / "synapse.db"
    backup_dir = tmp_path / "backups"
    legacy_blob, legacy_bits = _create_legacy_v7_db(db_path)

    engine = SynapseEngine(db_path)
    try:
        final_ver = run_schema_migrations(engine.storage, backup_dir=backup_dir)
        assert final_ver == 8
        backups = list(backup_dir.glob("synapse-*.db"))
        assert len(backups) == 1

        engine.initialize(hydrate=True)

        # Verify ca3_weights rebuilt cleanly with 4-col PK and preserved rows under default scope
        with engine.storage.read_connection() as rconn:
            pk_cols = [
                str(r["name"])
                for r in sorted(
                    rconn.execute("PRAGMA table_info(ca3_weights)").fetchall(),
                    key=lambda x: int(x["pk"]),
                )
                if int(r["pk"]) > 0
            ]
            assert pk_cols == ["tenant_id", "project_id", "bit_low", "bit_high"]
            ca3_count = rconn.execute(
                "SELECT COUNT(*) FROM ca3_weights WHERE tenant_id = 'default' AND project_id = 'default'"
            ).fetchone()[0]
            assert int(ca3_count) == 28

            # Verify bi-temporal backfill & seeded scope_acls
            ep_row = rconn.execute(
                "SELECT tenant_id, project_id, valid_from_iso, sdr_blob FROM episodic_traces WHERE episode_id = 'ep_v7_legacy'"
            ).fetchone()
            assert ep_row is not None
            assert str(ep_row["tenant_id"]) == "default"
            assert str(ep_row["project_id"]) == "default"
            assert ep_row["valid_from_iso"] is not None
            assert bytes(ep_row["sdr_blob"]) == legacy_blob

            sup_row = rconn.execute(
                "SELECT recorded_at_iso, superseded_at_iso FROM temporal_triples WHERE triple_id = 'tr_old'"
            ).fetchone()
            assert sup_row is not None
            assert sup_row["recorded_at_iso"] == "2025-06-01T10:00:00Z"
            assert sup_row["superseded_at_iso"] == "2025-06-15T10:00:00Z"

            acl_row = rconn.execute(
                "SELECT can_write FROM scope_acls WHERE tenant_id = 'default' AND project_id = 'default' AND agent_id = 'custom_worker'"
            ).fetchone()
            assert acl_row is not None and int(acl_row["can_write"]) == 1

            assert engine.storage._writer_conn is not None
            sd_val = int(engine.storage._writer_conn.execute("PRAGMA secure_delete").fetchone()[0])
            assert sd_val == 1

        # Verify default partition CA3 loaded and v5 un-salted recall succeeds seamlessly
        assert isinstance(engine.hippocampus, HippocampalMemorySystem)
        assert engine.hippocampus.ca3_pair_count() == 28
        assert engine.index.get_active_bits(engine.index.query(legacy_bits, top_k=1)[0].record_type, "ep_v7_legacy")

        rec = engine.retrieve_and_reconstruct(
            query_text="Which port does Auth-Service use?",
            symbols=["service:auth-service", "port:9443"],
            top_k=5,
        )
        assert rec.verdict is ConfidenceVerdict.GESICHERT
        assert any(
            t.subject == "Auth-Service" and t.predicate == "uses_port" and t.object == "9443"
            for t in rec.semantic_triples
        )
    finally:
        engine.close()
