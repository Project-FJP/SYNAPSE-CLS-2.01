from __future__ import annotations

import json
import logging
import sqlite3
import threading
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any

import numpy as np

from synapse_cls.core.partition_manager import ScopePartition
from synapse_cls.core.scope import ScopeContext, resolve_scope
from synapse_cls.core.sdr import pack_bits, unpack_bits
from synapse_cls.core.semantic import (
    SemanticEdgeRecord,
    SemanticNodeRecord,
    compute_consensus_prototype,
)
from synapse_cls.core.sleep_pipeline import (
    SLEEP_OUTPUT_SCHEMA,
    SafeMultiPhaseSleepPipeline,
    SleepCycleResult,
    SleepEpisodeInput,
    SleepLLMClient,
    create_sleep_llm_from_env,
)
from synapse_cls.core.storage import WriteTransactionContext
from synapse_cls.experimental.quantum_math import qubo_select_diverse_replay_batch
from synapse_cls.models import (
    AuditOperation,
    ConsolidationResult,
    RecordType,
    SemanticTriple,
    TrustBucket,
    canonical_json,
)

if TYPE_CHECKING:
    from synapse_cls.core.engine import SynapseEngine

logger = logging.getLogger(__name__)
MIN_IDLE_PURGE_INTERVAL_SECONDS = 60.0  # BOUND: avoids excessive soft-delete sweeps during short idle polls


class BackgroundSleepScheduler:
    """Automatischer Hintergrund-Scheduler für Schlaf-Konsolidierung nach `idle_sleep_seconds`."""

    def __init__(self, engine: SynapseEngine, poll_interval_seconds: float = 1.0) -> None:
        self._engine = engine
        self._poll_interval = max(0.05, float(poll_interval_seconds))
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_consolidated_activity_ts: float = -1.0
        self._last_purge_ts: float = 0.0

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.is_running:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop, name="synapse-sleep-scheduler", daemon=True
        )
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)
        self._thread = None

    def check_once(self) -> ConsolidationResult | None:
        now = self._engine.now_ts()
        last_activity = self._engine.last_activity_ts
        idle_elapsed = now - last_activity
        result: ConsolidationResult | None = None
        if (
            last_activity > self._last_consolidated_activity_ts
            and idle_elapsed >= float(self._engine.config.idle_sleep_seconds)
        ):
            self._last_consolidated_activity_ts = last_activity
            sleep_llm = create_sleep_llm_from_env(self._engine.config)
            result = self._engine.consolidate_and_replay(sleep_llm=sleep_llm)
            try:
                self._engine.purge_expired_soft_deletes()
                self._last_purge_ts = now
            except Exception as exc:
                logger.warning("Background soft-delete purge after sleep cycle failed: %s", exc)
        elif (
            idle_elapsed >= float(self._engine.config.idle_sleep_seconds)
            and (now - self._last_purge_ts)
            >= max(MIN_IDLE_PURGE_INTERVAL_SECONDS, float(self._engine.config.idle_sleep_seconds))
        ):
            self._last_purge_ts = now
            try:
                self._engine.purge_expired_soft_deletes()
            except Exception as exc:
                logger.warning("Periodic background soft-delete purge failed: %s", exc)
        return result

    def _run_loop(self) -> None:
        while not self._stop_event.wait(timeout=self._poll_interval):
            try:
                self.check_once()
            except Exception:
                logger.exception("Background sleep scheduler iteration failed")
                continue


class ConsolidationService:
    """Stufe 3: Interleaved Sleep-Konsolidierung, Semantik-Graph-Upserts & Prozedur-Destillation."""

    def __init__(self, engine: SynapseEngine) -> None:
        self._engine = engine

    @staticmethod
    def _normalize_str(value: str) -> str:
        return " ".join(value.strip().lower().split())

    def load_active_episode_sdr_map(
        self, conn: sqlite3.Connection, episode_ids: Sequence[str]
    ) -> dict[str, tuple[tuple[int, ...], float]]:
        if not episode_ids:
            return {}
        unique_ids = list(dict.fromkeys(episode_ids))
        placeholders = ",".join("?" for _ in unique_ids)
        rows = conn.execute(
            f"""
            SELECT episode_id, sdr_blob, trust_bucket
            FROM episodic_traces
            WHERE status = 'ACTIVE' AND episode_id IN ({placeholders})
            """,
            unique_ids,
        ).fetchall()
        result: dict[str, tuple[tuple[int, ...], float]] = {}
        total_bits = self._engine.config.total_bits
        for row in rows:
            bits = tuple(int(b) for b in unpack_bits(bytes(row["sdr_blob"]), total_bits))
            tb = TrustBucket(row["trust_bucket"])
            result[str(row["episode_id"])] = (bits, tb.default_ca3_weight)
        return result

    def upsert_semantic_node_from_episode(
        self,
        tx: WriteTransactionContext,
        node_label: str,
        ep_id: str,
        ep_trust: TrustBucket,
        ep_bits: tuple[int, ...],
        triple_to_attach: SemanticTriple | None,
        staged_nodes: dict[str, SemanticNodeRecord],
        now_int: int,
        *,
        scope: ScopeContext | None = None,
        partition: ScopePartition | None = None,
    ) -> tuple[SemanticNodeRecord | None, bool, bool]:
        eng = self._engine
        eff_scope = resolve_scope(scope)
        eff_part = partition or eng.get_partition(eff_scope)
        node_id = eng.semantic_node_id(
            node_label, tenant_id=eff_scope.tenant_id, project_id=eff_scope.project_id
        )
        existing = staged_nodes.get(node_id)

        if existing is None:
            triples_tuple = (
                (
                    SemanticTriple(
                        subject=triple_to_attach.subject,
                        predicate=triple_to_attach.predicate,
                        object=triple_to_attach.object,
                        source_episode_ids=(ep_id,),
                        confidence=triple_to_attach.confidence,
                    ),
                )
                if triple_to_attach is not None
                else ()
            )
            new_node = SemanticNodeRecord(
                node_id=node_id,
                label=node_label,
                prototype_bits=ep_bits,
                canonical_triples=triples_tuple,
                trust_bucket=ep_trust,
                support_count=1,
                support_episode_ids=(ep_id,),
                is_protected=False,
                retention_score=1.0,
                updated_at=now_int,
            )
            self.persist_semantic_node(
                tx, new_node, add_provenance_ep_ids=(ep_id,), scope=eff_scope, partition=eff_part
            )
            staged_nodes[node_id] = new_node
            return new_node, True, False

        if triple_to_attach is not None and ep_trust.rank < existing.trust_bucket.rank:
            sp_new = (
                self._normalize_str(triple_to_attach.subject),
                self._normalize_str(triple_to_attach.predicate),
            )
            obj_new = self._normalize_str(triple_to_attach.object)
            for ex_tr in existing.canonical_triples:
                sp_ex = (self._normalize_str(ex_tr.subject), self._normalize_str(ex_tr.predicate))
                if sp_ex == sp_new and self._normalize_str(ex_tr.object) != obj_new:
                    return existing, False, True

        new_trust = ep_trust if ep_trust.rank > existing.trust_bucket.rank else existing.trust_bucket
        merged_ep_ids = tuple(sorted(set(existing.support_episode_ids) | {ep_id}))

        merged_triples_map: dict[tuple[str, str, str], SemanticTriple] = {}
        for tr in existing.canonical_triples:
            key = (
                self._normalize_str(tr.subject),
                self._normalize_str(tr.predicate),
                self._normalize_str(tr.object),
            )
            merged_triples_map[key] = tr

        if triple_to_attach is not None:
            tr_key = (
                self._normalize_str(triple_to_attach.subject),
                self._normalize_str(triple_to_attach.predicate),
                self._normalize_str(triple_to_attach.object),
            )
            if tr_key in merged_triples_map:
                old_tr = merged_triples_map[tr_key]
                merged_triples_map[tr_key] = SemanticTriple(
                    subject=old_tr.subject,
                    predicate=old_tr.predicate,
                    object=old_tr.object,
                    source_episode_ids=tuple(sorted(set(old_tr.source_episode_ids) | {ep_id})),
                    confidence=max(old_tr.confidence, triple_to_attach.confidence),
                )
            else:
                merged_triples_map[tr_key] = SemanticTriple(
                    subject=triple_to_attach.subject,
                    predicate=triple_to_attach.predicate,
                    object=triple_to_attach.object,
                    source_episode_ids=(ep_id,),
                    confidence=triple_to_attach.confidence,
                )

        if ep_trust.rank >= existing.trust_bucket.rank:
            sdr_map = self.load_active_episode_sdr_map(tx.conn, merged_ep_ids)
            weighted_sdrs = [sdr_map[eid] for eid in merged_ep_ids if eid in sdr_map]
            proto_bits = (
                compute_consensus_prototype(weighted_sdrs, eng.config)
                if weighted_sdrs
                else existing.prototype_bits
            )
        else:
            proto_bits = existing.prototype_bits

        updated_node = SemanticNodeRecord(
            node_id=node_id,
            label=existing.label,
            prototype_bits=proto_bits,
            canonical_triples=tuple(merged_triples_map.values()),
            trust_bucket=new_trust,
            support_count=len(merged_ep_ids),
            support_episode_ids=merged_ep_ids,
            is_protected=existing.is_protected,
            retention_score=max(existing.retention_score, 1.0),
            updated_at=now_int,
        )
        self.persist_semantic_node(
            tx, updated_node, add_provenance_ep_ids=(ep_id,), scope=eff_scope, partition=eff_part
        )
        staged_nodes[node_id] = updated_node
        return updated_node, True, False

    def persist_semantic_node(
        self,
        tx: WriteTransactionContext,
        node: SemanticNodeRecord,
        add_provenance_ep_ids: Sequence[str] = (),
        scope: ScopeContext | None = None,
        partition: ScopePartition | None = None,
    ) -> None:
        eng = self._engine
        eff_scope = resolve_scope(scope)
        eff_part = partition or eng.get_partition(eff_scope)
        now_iso = eng.now_iso(float(node.updated_at))
        blob = pack_bits(node.prototype_bits, eng.config.total_bits)
        triples_json = canonical_json([t.model_dump(mode="json") for t in node.canonical_triples])
        sup_eps_json = canonical_json(list(node.support_episode_ids))
        tx.conn.execute(
            """
            INSERT INTO semantic_nodes (
                node_id, tenant_id, project_id, label, prototype_sdr_blob, canonical_triples,
                trust_bucket, support_count, support_episode_ids,
                is_protected, retention_score, valid_from_iso, recorded_at_iso, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(node_id) DO UPDATE SET
                label = excluded.label,
                prototype_sdr_blob = excluded.prototype_sdr_blob,
                canonical_triples = excluded.canonical_triples,
                trust_bucket = excluded.trust_bucket,
                support_count = excluded.support_count,
                support_episode_ids = excluded.support_episode_ids,
                is_protected = excluded.is_protected,
                retention_score = excluded.retention_score,
                updated_at = excluded.updated_at
            """,
            (
                node.node_id,
                eff_scope.tenant_id,
                eff_scope.project_id,
                node.label,
                blob,
                triples_json,
                node.trust_bucket.value,
                node.support_count,
                sup_eps_json,
                1 if node.is_protected else 0,
                node.retention_score,
                now_iso,
                now_iso,
                node.updated_at,
            ),
        )
        if add_provenance_ep_ids:
            tx.conn.executemany(
                "INSERT OR IGNORE INTO semantic_node_provenance (node_id, episode_id) VALUES (?, ?)",
                [(node.node_id, eid) for eid in add_provenance_ep_ids],
            )
        tx.after_commit(lambda p=eff_part, n=node: p.semantic_memory.upsert_node(n))
        tx.after_commit(lambda p=eff_part, n=node: p.index.add(RecordType.SEMANTIC, n.node_id, n.prototype_bits))

    def persist_semantic_edge(
        self,
        tx: WriteTransactionContext,
        edge: SemanticEdgeRecord,
        add_provenance_ep_ids: Sequence[str] = (),
        scope: ScopeContext | None = None,
        partition: ScopePartition | None = None,
    ) -> None:
        eng = self._engine
        eff_scope = resolve_scope(scope)
        eff_part = partition or eng.get_partition(eff_scope)
        now_iso = eng.now_iso()
        tx.conn.execute(
            """
            INSERT INTO semantic_edges (
                edge_id, tenant_id, project_id, source_node_id, target_node_id, relation_type,
                weight, trust_bucket, support_episode_ids, retention_score, is_protected,
                valid_from_iso, recorded_at_iso
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(edge_id) DO UPDATE SET
                weight = excluded.weight,
                trust_bucket = excluded.trust_bucket,
                support_episode_ids = excluded.support_episode_ids,
                retention_score = excluded.retention_score,
                is_protected = excluded.is_protected
            """,
            (
                edge.edge_id,
                eff_scope.tenant_id,
                eff_scope.project_id,
                edge.source_node_id,
                edge.target_node_id,
                edge.relation_type,
                edge.weight,
                edge.trust_bucket.value,
                canonical_json(list(edge.support_episode_ids)),
                edge.retention_score,
                1 if edge.is_protected else 0,
                now_iso,
                now_iso,
            ),
        )
        if add_provenance_ep_ids:
            tx.conn.executemany(
                "INSERT OR IGNORE INTO semantic_edge_provenance (edge_id, episode_id) VALUES (?, ?)",
                [(edge.edge_id, eid) for eid in add_provenance_ep_ids],
            )
        tx.after_commit(lambda p=eff_part, e=edge: p.semantic_memory.upsert_edge(e))

    def extract_active_sequence_chains(
        self,
        conn: sqlite3.Connection,
        *,
        tenant_id: str = "default",
        project_id: str = "default",
    ) -> list[list[dict[str, Any]]]:
        rows = conn.execute(
            """
            SELECT e.episode_id, e.sdr_blob, e.canonical_triples, e.context_meta_json,
                   h.prev_episode_id, h.next_episode_id
            FROM hippocampal_indices h
            JOIN episodic_traces e ON e.episode_id = h.episode_id
            WHERE e.status = 'ACTIVE'
              AND e.tenant_id = ?
              AND e.project_id = ?
              AND (h.prev_episode_id IS NOT NULL OR h.next_episode_id IS NOT NULL)
            ORDER BY e.created_at ASC
            """,
            (tenant_id, project_id),
        ).fetchall()
        if not rows:
            return []

        by_id: dict[str, dict[str, Any]] = {}
        total_bits = self._engine.config.total_bits
        for row in rows:
            ctx = json.loads(row["context_meta_json"])
            by_id[str(row["episode_id"])] = {
                "episode_id": str(row["episode_id"]),
                "active_bits": tuple(int(b) for b in unpack_bits(bytes(row["sdr_blob"]), total_bits)),
                "triples": [
                    SemanticTriple.model_validate(item) for item in json.loads(row["canonical_triples"])
                ],
                "context_extra": ctx.get("extra", {}),
                "prev_episode_id": row["prev_episode_id"],
                "next_episode_id": row["next_episode_id"],
            }

        chains: list[list[dict[str, Any]]] = []
        visited: set[str] = set()
        heads = [
            ep_id
            for ep_id, info in by_id.items()
            if info["prev_episode_id"] is None or info["prev_episode_id"] not in by_id
        ]
        for head in heads:
            if head in visited:
                continue
            chain: list[dict[str, Any]] = []
            curr: str | None = head
            while curr is not None and curr in by_id and curr not in visited:
                visited.add(curr)
                chain.append(by_id[curr])
                curr = by_id[curr]["next_episode_id"]
            if len(chain) >= 2:
                chains.append(chain)
        return chains

    def consolidate_and_replay(
        self,
        batch_size: int = 50,
        consolidation_step: float = 0.5,
        cycles: int = 1,
        sleep_llm: SleepLLMClient | None = None,
        measure_error_fn: Callable[[sqlite3.Connection], float] | None = None,
        scope: ScopeContext | None = None,
    ) -> ConsolidationResult:
        eng = self._engine
        eng.ensure_ready()
        eff_scope = resolve_scope(scope)
        partition = eng.get_partition(eff_scope)

        total_replayed = 0
        total_interleaved = 0
        total_nodes_upserted = 0
        total_edges_upserted = 0
        total_pol_created = 0
        total_pol_merged = 0
        total_downgrades_blocked = 0
        total_corrupted = 0
        last_sleep_res: SleepCycleResult | None = None

        for _cycle in range(max(1, cycles)):
            now_float = eng.now_ts()
            now_int = int(now_float)
            now_iso = eng.now_iso(now_float)
            candidate_limit = (
                max(batch_size, min(120, batch_size * 4))
                if eng.config.quantum.use_qubo_replay
                else batch_size
            )
            with eng.storage.read_connection(consistent_snapshot=True) as rconn:
                ep_rows = rconn.execute(
                    """
                    SELECT e.episode_id, e.agent_id, e.sdr_blob, e.context_meta_json,
                           e.canonical_triples, e.raw_summary_ref, e.trust_bucket,
                           e.consolidation_stage, e.status, e.content_hash, e.created_at,
                           e.tags_json, COALESCE(e.version, 1) AS version,
                           h.replay_priority,
                           COALESCE(h.ca3_attractor_seed, '[]') AS ca3_seed
                    FROM episodic_traces e
                    JOIN hippocampal_indices h ON h.episode_id = e.episode_id
                    WHERE e.tenant_id = ?
                      AND e.project_id = ?
                      AND e.status = 'ACTIVE'
                      AND e.soft_deleted_at_iso IS NULL
                      AND e.superseded_at_iso IS NULL
                      AND (e.expires_at_iso IS NULL OR e.expires_at_iso > ?)
                      AND e.consolidation_stage < 1.0
                    ORDER BY h.replay_priority DESC, e.created_at ASC
                    LIMIT ?
                    """,
                    (eff_scope.tenant_id, eff_scope.project_id, now_iso, candidate_limit),
                ).fetchall()
                chains = self.extract_active_sequence_chains(
                    rconn,
                    tenant_id=eff_scope.tenant_id,
                    project_id=eff_scope.project_id,
                )

            corrupted_items: list[tuple[str, str, str, str, TrustBucket]] = []
            valid_episodes: list[dict[str, Any]] = []
            sleep_inputs: list[SleepEpisodeInput] = []
            for row in ep_rows:
                ep_id = str(row["episode_id"])
                triples_raw = json.loads(row["canonical_triples"])
                ctx_raw = json.loads(row["context_meta_json"])
                tb = TrustBucket(row["trust_bucket"])
                sdr_bytes = bytes(row["sdr_blob"])
                stored_hash = str(row["content_hash"])
                hash_ok, expected_hash = eng.retrieval.verify_episode_hash(
                    episode_id=ep_id,
                    sdr_blob=sdr_bytes,
                    canonical_triples=triples_raw,
                    agent_id=str(row["agent_id"]),
                    trust_bucket=tb,
                    created_at=int(row["created_at"]),
                    context_meta=ctx_raw,
                    stored_hash=stored_hash,
                )
                if not hash_ok:
                    corrupted_items.append((ep_id, expected_hash, stored_hash, str(row["ca3_seed"]), tb))
                    continue
                valid_episodes.append(
                    {
                        "episode_id": ep_id,
                        "bits": tuple(int(b) for b in unpack_bits(sdr_bytes, eng.config.total_bits)),
                        "triples": tuple(SemanticTriple.model_validate(item) for item in triples_raw),
                        "trust_bucket": tb,
                        "stage": float(row["consolidation_stage"]),
                        "version": int(row["version"]),
                        "replay_priority": float(row["replay_priority"]),
                    }
                )
                raw_txt = row["raw_summary_ref"]
                if not raw_txt and triples_raw:
                    raw_txt = "; ".join(
                        f"{t.get('subject', '')} {t.get('predicate', '')} {t.get('object', '')}"
                        for t in triples_raw
                    )
                sleep_inputs.append(
                    SleepEpisodeInput(
                        episode_id=ep_id,
                        raw_text=str(raw_txt or ""),
                        trust_tier=tb.default_ca3_weight,
                        trust_bucket=tb.value,
                        version=int(row["version"]),
                        status=str(row["status"]),
                        created_at_iso=eng.now_iso(float(row["created_at"])),
                        tags=tuple(str(x) for x in json.loads(row["tags_json"])),
                    )
                )

            if corrupted_items:
                eng.retrieval.quarantine_corrupted_episodes(corrupted_items)
                total_corrupted += len(corrupted_items)

            if eng.config.quantum.use_qubo_replay and len(valid_episodes) > batch_size:
                n_cand = len(valid_episodes)
                relevances = np.asarray(
                    [max(0.05, float(ep["replay_priority"])) for ep in valid_episodes],
                    dtype=np.float64,
                )
                bit_sets = [set(ep["bits"]) for ep in valid_episodes]
                sim_matrix = np.zeros((n_cand, n_cand), dtype=np.float64)
                for i in range(n_cand):
                    sim_matrix[i, i] = 1.0
                    bi = bit_sets[i]
                    for j in range(i + 1, n_cand):
                        bj = bit_sets[j]
                        union_len = len(bi | bj)
                        jac = (len(bi & bj) / float(union_len)) if union_len else 0.0
                        sim_matrix[i, j] = jac
                        sim_matrix[j, i] = jac
                selected_idx = qubo_select_diverse_replay_batch(
                    relevances=relevances,
                    similarity_matrix=sim_matrix,
                    batch_size=min(batch_size, n_cand),
                    redundancy_weight=eng.config.quantum.qubo_redundancy_weight,
                    seed=42,
                )
                valid_episodes = [valid_episodes[i] for i in selected_idx]
                sleep_inputs = [sleep_inputs[i] for i in selected_idx]

            if not valid_episodes and not chains:
                continue

            precomputed_llm_out: dict[str, Any] | None = None
            if sleep_llm is not None and sleep_inputs:
                precomputed_llm_out = sleep_llm.extract_batch(sleep_inputs, SLEEP_OUTPUT_SCHEMA)

            class _SleepBatchRollback(Exception):
                """Internes Sentinel zum atomaren Savepoint-Rollback des gesamten Schlaf-Batches."""

            prev_counts = (
                total_replayed,
                total_interleaved,
                total_nodes_upserted,
                total_edges_upserted,
                total_pol_created,
                total_pol_merged,
                total_downgrades_blocked,
            )
            p_created = 0
            p_merged = 0
            rolled_back_batch = False

            with eng.storage.write_transaction() as tx:
                existing_active_ids: set[str] = set()
                live_episodes: list[dict[str, Any]] = []
                live_sleep_inputs: list[SleepEpisodeInput] = []
                for ep, s_in in zip(valid_episodes, sleep_inputs, strict=True):
                    chk = tx.conn.execute(
                        """
                        SELECT COALESCE(version, 1) AS version, status, soft_deleted_at_iso
                        FROM episodic_traces WHERE episode_id = ?
                        """,
                        (ep["episode_id"],),
                    ).fetchone()
                    if (
                        chk is not None
                        and str(chk["status"]) == "ACTIVE"
                        and chk["soft_deleted_at_iso"] is None
                    ):
                        existing_active_ids.add(ep["episode_id"])
                        live_sleep_inputs.append(s_in)
                        if int(chk["version"]) == int(ep["version"]):
                            live_episodes.append(ep)

                chains = self.extract_active_sequence_chains(
                    tx.conn,
                    tenant_id=eff_scope.tenant_id,
                    project_id=eff_scope.project_id,
                )
                if not live_episodes and not live_sleep_inputs and not chains:
                    continue

                if precomputed_llm_out is not None:
                    precomputed_llm_out = {
                        "episodes": [
                            item
                            for item in precomputed_llm_out.get("episodes", [])
                            if isinstance(item, dict)
                            and str(item.get("episode_id", "")) in existing_active_ids
                        ],
                        "hypotheses": [
                            hyp
                            for hyp in precomputed_llm_out.get("hypotheses", [])
                            if isinstance(hyp, dict)
                            and all(
                                str(sid) in existing_active_ids
                                for sid in (hyp.get("supporting_episode_ids") or ())
                            )
                        ],
                    }

                try:
                    with tx.savepoint("sleep_batch_cycle"):
                        staged_nodes = {n.node_id: n for n in partition.semantic_memory.list_nodes()}
                        established_pool = list(staged_nodes.values())
                        interleave_cursor = 0
                        m_new = eng.config.sleep_interleave_ratio_new
                        n_old = eng.config.sleep_interleave_ratio_old
                        staged_edges = {e.edge_id: e for e in partition.semantic_memory.list_edges()}

                        for idx, ep in enumerate(live_episodes):
                            ep_id = ep["episode_id"]
                            ep_bits: tuple[int, ...] = ep["bits"]
                            ep_trust: TrustBucket = ep["trust_bucket"]

                            if established_pool and (idx % m_new == 0):
                                for _ in range(min(n_old, len(established_pool))):
                                    anchor_node = established_pool[interleave_cursor % len(established_pool)]
                                    interleave_cursor += 1
                                    reaffirmed = SemanticNodeRecord(
                                        node_id=anchor_node.node_id,
                                        label=anchor_node.label,
                                        prototype_bits=anchor_node.prototype_bits,
                                        canonical_triples=anchor_node.canonical_triples,
                                        trust_bucket=anchor_node.trust_bucket,
                                        support_count=anchor_node.support_count,
                                        support_episode_ids=anchor_node.support_episode_ids,
                                        is_protected=anchor_node.is_protected,
                                        retention_score=min(
                                            1.0,
                                            anchor_node.retention_score + eng.config.sleep_learning_rate * 0.1,
                                        ),
                                        updated_at=now_int,
                                    )
                                    self.persist_semantic_node(
                                        tx, reaffirmed, scope=eff_scope, partition=partition
                                    )
                                    staged_nodes[reaffirmed.node_id] = reaffirmed
                                    total_interleaved += 1

                            for tr in ep["triples"]:
                                subj_node, s_upserted, blocked = self.upsert_semantic_node_from_episode(
                                    tx=tx,
                                    node_label=tr.subject,
                                    ep_id=ep_id,
                                    ep_trust=ep_trust,
                                    ep_bits=ep_bits,
                                    triple_to_attach=tr,
                                    staged_nodes=staged_nodes,
                                    now_int=now_int,
                                    scope=eff_scope,
                                    partition=partition,
                                )
                                if s_upserted:
                                    total_nodes_upserted += 1
                                if blocked:
                                    total_downgrades_blocked += 1
                                    continue

                                obj_node, o_upserted, obj_blocked = self.upsert_semantic_node_from_episode(
                                    tx=tx,
                                    node_label=tr.object,
                                    ep_id=ep_id,
                                    ep_trust=ep_trust,
                                    ep_bits=ep_bits,
                                    triple_to_attach=None,
                                    staged_nodes=staged_nodes,
                                    now_int=now_int,
                                    scope=eff_scope,
                                    partition=partition,
                                )
                                if o_upserted:
                                    total_nodes_upserted += 1
                                if obj_blocked or subj_node is None or obj_node is None:
                                    if obj_blocked:
                                        total_downgrades_blocked += 1
                                    continue

                                edge_id = eng.semantic_edge_id(
                                    subj_node.node_id,
                                    tr.predicate,
                                    obj_node.node_id,
                                    tenant_id=eff_scope.tenant_id,
                                    project_id=eff_scope.project_id,
                                )
                                old_edge = staged_edges.get(edge_id)
                                if old_edge is None:
                                    new_edge = SemanticEdgeRecord(
                                        edge_id=edge_id,
                                        source_node_id=subj_node.node_id,
                                        target_node_id=obj_node.node_id,
                                        relation_type=tr.predicate,
                                        weight=min(1.0, 0.5 + eng.config.sleep_learning_rate),
                                        trust_bucket=ep_trust,
                                        support_episode_ids=(ep_id,),
                                        retention_score=1.0,
                                        is_protected=False,
                                    )
                                else:
                                    e_trust = (
                                        old_edge.trust_bucket
                                        if ep_trust.rank < old_edge.trust_bucket.rank
                                        else ep_trust
                                    )
                                    merged_e_eps = tuple(sorted(set(old_edge.support_episode_ids) | {ep_id}))
                                    new_edge = SemanticEdgeRecord(
                                        edge_id=edge_id,
                                        source_node_id=old_edge.source_node_id,
                                        target_node_id=old_edge.target_node_id,
                                        relation_type=old_edge.relation_type,
                                        weight=min(
                                            1.0,
                                            old_edge.weight + eng.config.sleep_learning_rate * (1.0 - old_edge.weight),
                                        ),
                                        trust_bucket=e_trust,
                                        support_episode_ids=merged_e_eps,
                                        retention_score=min(1.0, old_edge.retention_score + 0.1),
                                        is_protected=old_edge.is_protected,
                                    )
                                self.persist_semantic_edge(
                                    tx,
                                    new_edge,
                                    add_provenance_ep_ids=(ep_id,),
                                    scope=eff_scope,
                                    partition=partition,
                                )
                                staged_edges[edge_id] = new_edge
                                total_edges_upserted += 1

                            new_stage = min(1.0, round(ep["stage"] + consolidation_step, 4))
                            tx.conn.execute(
                                "UPDATE episodic_traces SET consolidation_stage = ?, updated_at = ? WHERE episode_id = ?",
                                (new_stage, now_int, ep_id),
                            )
                            tx.conn.execute(
                                "UPDATE hippocampal_indices SET last_replayed_at = ? WHERE episode_id = ?",
                                (now_int, ep_id),
                            )
                            total_replayed += 1

                        p_created, p_merged = partition.procedural_memory.distill_sequences(
                            tx=tx, chains=chains, now_ts=now_int
                        )
                        total_pol_created += p_created
                        total_pol_merged += p_merged

                        if sleep_llm is not None and live_sleep_inputs:
                            raw_out = precomputed_llm_out if precomputed_llm_out is not None else {}

                            class _PrecomputedClient:
                                def __init__(self, payload: dict[str, Any], model: str, version: str) -> None:
                                    self._payload = payload
                                    self.model_name = model
                                    self.prompt_version = version

                                def extract_batch(
                                    self,
                                    _eps: Sequence[SleepEpisodeInput],
                                    _schema: dict[str, Any] = SLEEP_OUTPUT_SCHEMA,
                                ) -> dict[str, Any]:
                                    return self._payload

                            pipeline = SafeMultiPhaseSleepPipeline(
                                llm_client=_PrecomputedClient(
                                    raw_out, sleep_llm.model_name, sleep_llm.prompt_version
                                ),
                                config=eng.config,
                            )
                            err_fn = measure_error_fn or (
                                lambda c: eng.retention.evaluate_validation_anchors(c)[0]
                            )
                            with tx.savepoint("sleep_v4_cycle"):
                                last_sleep_res = pipeline.run_cycle(
                                    tx.conn,
                                    live_sleep_inputs,
                                    now_iso=now_iso,
                                    measure_error_fn=err_fn,
                                    savepoint_prefix="sleep_inner",
                                )
                                if last_sleep_res.rolled_back:
                                    raise _SleepBatchRollback()
                except _SleepBatchRollback:
                    (
                        total_replayed,
                        total_interleaved,
                        total_nodes_upserted,
                        total_edges_upserted,
                        total_pol_created,
                        total_pol_merged,
                        total_downgrades_blocked,
                    ) = prev_counts
                    p_created = 0
                    p_merged = 0
                    rolled_back_batch = True
                    assert last_sleep_res is not None
                    eng.storage.append_audit_log(
                        tx.conn,
                        agent_id="sleep_scheduler",
                        operation=AuditOperation.PRUNE_ROLLBACK,
                        target_id=last_sleep_res.cycle_id,
                        details=last_sleep_res.model_dump(mode="json"),
                        timestamp=now_int,
                    )
                    tx.after_commit(eng.hydrate)

                eng.storage.append_audit_log(
                    tx.conn,
                    agent_id="sleep_scheduler",
                    operation=AuditOperation.SLEEP,
                    target_id=last_sleep_res.cycle_id if last_sleep_res else None,
                    details={
                        "replayed": 0 if rolled_back_batch else len(live_episodes),
                        "interleaved": total_interleaved,
                        "policies_created": p_created,
                        "policies_merged": p_merged,
                        "rolled_back": rolled_back_batch,
                        "sleep_v4": last_sleep_res.model_dump(mode="json") if last_sleep_res else None,
                    },
                    timestamp=now_int,
                )

        eng.last_sleep_cycle_result = last_sleep_res
        return ConsolidationResult(
            cycles_run=max(1, cycles),
            episodes_replayed=total_replayed,
            interleaved_semantic_nodes=total_interleaved,
            nodes_upserted=total_nodes_upserted,
            edges_upserted=total_edges_upserted,
            policies_created=total_pol_created,
            policies_merged=total_pol_merged,
            trust_downgrades_blocked=total_downgrades_blocked,
            corrupted_detected=total_corrupted,
            sleep_cycle=last_sleep_res.model_dump(mode="json") if last_sleep_res else None,
        )
