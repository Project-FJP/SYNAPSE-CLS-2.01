from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from synapse_cls.config import QuantumMathConfig, SynapseConfig
from synapse_cls.core.engine import SynapseEngine
from synapse_cls.core.extensions import resolve_conflict
from synapse_cls.core.sleep_pipeline import SLEEP_OUTPUT_SCHEMA, SleepEpisodeInput
from synapse_cls.models import ContextMetadata, RecordType, SemanticTriple
from synapse_cls.ops import CURRENT_SCHEMA_VERSION, run_schema_migrations


def test_unlearn_tag_removes_conflict_links_neighbors_hypotheses_anchors_and_margin_guard(
    tmp_path: Path,
) -> None:
    """unlearn_tag must leave zero traces across conflict_links, neighbor chains, anchors, hypotheses, and margin guard."""
    cfg = SynapseConfig(
        quantum=QuantumMathConfig(use_sdr_margin_guard=True, margin_guard_threshold=-0.5)
    )
    engine = SynapseEngine(tmp_path / "synapse.db", config=cfg)
    engine.initialize(hydrate=True)
    try:
        # 1. Store target episode with secret text + chain predecessor
        engine.encode_episode(
            agent_id="hermes",
            episode_id="ep_secret_base",
            text="SecretService runs on port:7777 token:supersecret42",
            symbols=["service:secretservice", "port:7777"],
            triples=[SemanticTriple(subject="SecretService", predicate="uses_port", object="7777")],
            tags=["gdpr_erase"],
        )
        engine.encode_episode(
            agent_id="hermes",
            episode_id="ep_neighbor_next",
            text="Gateway depends on port:8443",
            symbols=["service:gateway", "port:8443"],
            triples=[SemanticTriple(subject="Gateway", predicate="uses_port", object="8443")],
            prev_episode_id="ep_secret_base",
            tags=["keep_me"],
        )
        # 2. Create conflict where ep_secret_base is the EXISTING target (not new_episode_id)
        engine.set_memory_preset("synapse_cls", auto_supersede_functional=False)
        cfl_res = engine.encode_episode(
            agent_id="chatgpt",
            episode_id="ep_challenger_keep",
            text="SecretService runs on port:9999",
            symbols=["service:secretservice", "port:9999"],
            triples=[SemanticTriple(subject="SecretService", predicate="uses_port", object="9999")],
            tags=["keep_me"],
        )
        assert len(cfl_res.conflict_ids) == 1

        # 3. Register validation anchor and train margin guard on the secret episode
        engine.register_validation_anchor(
            anchor_id="anc_secret",
            query_text="SecretService",
            query_symbols=["service:secretservice"],
            expected_target_id="ep_secret_base",
        )
        assert engine.margin_guard is not None
        secret_bits = engine.index.get_active_bits(RecordType.EPISODIC, "ep_secret_base")
        assert secret_bits is not None
        engine.margin_guard.update(secret_bits, -1)
        engine.margin_guard.update([10, 20, 30], 1)
        assert engine.margin_guard.is_ready is True

        # 4. Create REM hypothesis referencing ep_secret_base in tags_json while owned by another episode
        class _HypLLM:
            model_name = "mock-hyp"
            prompt_version = "v1"

            def extract_batch(
                self,
                episodes: list[SleepEpisodeInput],
                schema: dict[str, Any] = SLEEP_OUTPUT_SCHEMA,
            ) -> dict[str, Any]:
                _ = (episodes, schema)
                return {
                    "episodes": [],
                    "hypotheses": [
                        {
                            "subject": "SecretService",
                            "predicate": "depends_on",
                            "object": "Gateway",
                            "supporting_episode_ids": [
                                "ep_secret_base",
                                "ep_neighbor_next",
                                "ep_challenger_keep",
                            ],
                            "confidence": 0.72,
                        }
                    ],
                }

        engine.consolidate_and_replay(batch_size=10, cycles=1, sleep_llm=_HypLLM())  # type: ignore[arg-type]

        # 5. Unlearn gdpr_erase
        res = engine.unlearn_tag(agent_id="system_admin", tag="gdpr_erase")
        assert res.deleted_episodes == 1

        # Verify margin guard reset
        assert engine.margin_guard.pos_updates == 0
        assert engine.margin_guard.neg_updates == 0
        assert engine.margin_guard.is_ready is False

        with engine.storage.read_connection() as rconn:
            # No dangling conflict_links referencing ep_secret_base
            cfl_cnt = rconn.execute(
                "SELECT COUNT(*) FROM conflict_links WHERE existing_target_id = 'ep_secret_base' OR new_episode_id = 'ep_secret_base'"
            ).fetchone()[0]
            assert cfl_cnt == 0

            # Neighbor episode must not retain dangling prev_episode_id
            prev_row = rconn.execute(
                "SELECT prev_episode_id FROM hippocampal_indices WHERE episode_id = 'ep_neighbor_next'"
            ).fetchone()
            assert prev_row is not None and prev_row[0] is None

            # Validation anchor for deleted episode must be removed
            anc_cnt = rconn.execute(
                "SELECT COUNT(*) FROM validation_anchors WHERE expected_target_id = 'ep_secret_base'"
            ).fetchone()[0]
            assert anc_cnt == 0

            # REM hypotheses referencing deleted episode must be removed
            hyp_rows = rconn.execute("SELECT tags_json FROM temporal_triples").fetchall()
            for hr in hyp_rows:
                assert "ep_secret_base" not in json.loads(hr["tags_json"])
    finally:
        engine.close()


def test_purge_expired_soft_deletes_cleans_semantic_and_procedural_derived_state(
    tmp_path: Path,
) -> None:
    """Purging expired consolidated episodes must clean semantic nodes/edges and procedural policies."""
    clock = [1_700_000_000.0]
    engine = SynapseEngine(tmp_path / "synapse.db", time_fn=lambda: clock[0])
    engine.initialize(hydrate=True)
    try:
        engine.encode_episode(
            agent_id="hermes",
            episode_id="ep_ttl_1",
            text="EphemeralNode uses port:6001",
            symbols=["service:ephemeral", "port:6001"],
            triples=[SemanticTriple(subject="EphemeralNode", predicate="uses_port", object="6001")],
            ttl_seconds=30.0,
        )
        engine.encode_episode(
            agent_id="hermes",
            episode_id="ep_ttl_2",
            text="EphemeralNode scales to replicas:3",
            symbols=["service:ephemeral", "replicas:3"],
            triples=[SemanticTriple(subject="EphemeralNode", predicate="has_value", object="3")],
            prev_episode_id="ep_ttl_1",
            ttl_seconds=30.0,
            context=ContextMetadata(
                timestamp=int(clock[0]),
                agent_id="hermes",
                extra={"action": "scale_ephemeral", "reward": 1.0},
            ),
        )
        engine.consolidate_and_replay(batch_size=10, cycles=2)
        assert len(engine.semantic_memory.list_nodes()) >= 2
        assert len(engine.procedural_memory) == 1

        clock[0] += 120.0
        purged = engine.purge_expired_soft_deletes()
        assert purged["purged_episodes"] == 2

        assert engine.semantic_memory.list_nodes() == []
        assert engine.semantic_memory.list_edges() == []
        assert len(engine.procedural_memory) == 0

        with engine.storage.read_connection() as rconn:
            assert rconn.execute("SELECT COUNT(*) FROM semantic_nodes").fetchone()[0] == 0
            assert rconn.execute("SELECT COUNT(*) FROM semantic_edges").fetchone()[0] == 0
            assert rconn.execute("SELECT COUNT(*) FROM procedural_policies").fetchone()[0] == 0
    finally:
        engine.close()


def test_resolve_conflict_accept_new_writes_no_duplicate_temporal_triples(tmp_path: Path) -> None:
    """accept_new_reconsolidate must not leave duplicate immediately-superseded temporal triples."""
    engine = SynapseEngine(tmp_path / "synapse.db")
    engine.initialize(hydrate=True)
    try:
        engine.set_memory_preset("synapse_cls", auto_supersede_functional=False)
        engine.encode_episode(
            agent_id="hermes",
            episode_id="ep_res_old",
            text="AuthProxy uses port:8080",
            symbols=["service:authproxy", "port:8080"],
            triples=[SemanticTriple(subject="AuthProxy", predicate="uses_port", object="8080")],
        )
        cfl_res = engine.encode_episode(
            agent_id="hermes",
            episode_id="ep_res_new",
            text="AuthProxy uses port:9443",
            symbols=["service:authproxy", "port:9443"],
            triples=[SemanticTriple(subject="AuthProxy", predicate="uses_port", object="9443")],
        )
        assert len(cfl_res.conflict_ids) == 1

        resolved = resolve_conflict(
            engine,
            agent_id="system_admin",
            conflict_id=cfl_res.conflict_ids[0],
            decision="accept_new_reconsolidate",
        )
        assert resolved.reconsolidated_target_id == "ep_res_old"

        with engine.storage.read_connection() as rconn:
            rows = rconn.execute(
                """
                SELECT object, status FROM temporal_triples
                WHERE source_episode_id = 'ep_res_old'
                ORDER BY created_at_iso ASC
                """
            ).fetchall()
            active_rows = [r for r in rows if r["status"] == "active"]
            superseded_rows = [r for r in rows if r["status"] == "superseded"]
            assert len(active_rows) == 1
            assert active_rows[0]["object"] == "9443"
            # Only the original 8080 triple should be superseded, never a duplicate 9443 row
            assert all(r["object"] == "8080" for r in superseded_rows)
    finally:
        engine.close()


def test_run_schema_migrations_pre_migration_checkpoint_works_before_initialize(
    tmp_path: Path,
) -> None:
    """run_schema_migrations must successfully checkpoint an existing WAL DB even before storage.initialize()."""
    db_path = tmp_path / "pre_mig.db"
    backup_dir = tmp_path / "backups"
    engine1 = SynapseEngine(db_path)
    engine1.initialize(hydrate=True)
    engine1.encode_episode(
        agent_id="hermes",
        episode_id="ep_pre_1",
        text="Pre-migration fact",
        triples=[SemanticTriple(subject="PreMig", predicate="has_status", object="ok")],
    )
    engine1.close()

    # Downgrade user_version so migration runs
    import sqlite3

    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("PRAGMA user_version = 5")
        conn.commit()
    finally:
        conn.close()

    engine2 = SynapseEngine(db_path)
    try:
        pages = engine2.storage.checkpoint_before_migration("TRUNCATE")
        assert isinstance(pages, tuple) and len(pages) == 3
        ver = run_schema_migrations(engine2.storage, backup_dir=backup_dir)
        assert ver == CURRENT_SCHEMA_VERSION
    finally:
        engine2.close()
