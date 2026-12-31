from __future__ import annotations

import datetime as dt
import hashlib
import json
import sqlite3
import uuid
from collections.abc import Sequence
from typing import TYPE_CHECKING

from synapse_cls.core.errors import GovernanceDeniedError, _PruningCircuitBreakerTripped
from synapse_cls.core.scope import ScopeContext, resolve_scope
from synapse_cls.core.semantic import (
    SemanticEdgeRecord,
    SemanticNodeRecord,
    compute_consensus_prototype,
)
from synapse_cls.core.storage import WriteTransactionContext
from synapse_cls.core.temporal_models import parse_iso_ms
from synapse_cls.experimental.quantum_math import OnlineSDRMarginGuard
from synapse_cls.models import (
    AuditOperation,
    DeletionCertificate,
    PruningResult,
    RecordType,
    SemanticTriple,
    TrustBucket,
    UnlearnResult,
    canonical_json,
    compute_deletion_certificate_hash,
)

if TYPE_CHECKING:
    from synapse_cls.core.engine import SynapseEngine


class RetentionService:
    """Stufe 5: Validierungsanker, 4%-Guarded-Pruning, Cascade-Unlearning & TTL-Bereinigung."""

    def __init__(self, engine: SynapseEngine) -> None:
        self._engine = engine

    def register_validation_anchor(
        self,
        anchor_id: str,
        query_text: str,
        expected_target_id: str,
        query_symbols: Sequence[str] = (),
        min_confidence: float = 0.75,
        is_protected_fact: bool = True,
    ) -> None:
        eng = self._engine
        eng.ensure_ready()
        now_int = int(eng.now_ts())
        with eng.storage.write_transaction(skip_before_write_hook=True) as tx:
            tx.conn.execute(
                """
                INSERT INTO validation_anchors (
                    anchor_id, query_text, query_symbols_json,
                    expected_target_id, min_confidence, is_protected_fact, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(anchor_id) DO UPDATE SET
                    query_text = excluded.query_text,
                    query_symbols_json = excluded.query_symbols_json,
                    expected_target_id = excluded.expected_target_id,
                    min_confidence = excluded.min_confidence,
                    is_protected_fact = excluded.is_protected_fact
                """,
                (
                    anchor_id,
                    query_text,
                    canonical_json(list(query_symbols)),
                    expected_target_id,
                    float(min_confidence),
                    1 if is_protected_fact else 0,
                    now_int,
                ),
            )

    def evaluate_validation_anchors(
        self,
        conn: sqlite3.Connection,
        pruned_hip_episodes: set[str] | None = None,
        pruned_edge_ids: set[str] | None = None,
        staged_ca3_overlay: dict[tuple[int, int], tuple[float, int]] | None = None,
    ) -> tuple[float, list[str]]:
        eng = self._engine
        anchors = conn.execute(
            """
            SELECT anchor_id, query_text, query_symbols_json,
                   expected_target_id, min_confidence, is_protected_fact
            FROM validation_anchors
            """
        ).fetchall()
        if not anchors:
            return 0.0, []

        pruned_eps = pruned_hip_episodes or set()
        pruned_edges = pruned_edge_ids or set()
        failures = 0
        protected_failures: list[str] = []

        for anc in anchors:
            anchor_id = str(anc["anchor_id"])
            expected_id = str(anc["expected_target_id"])
            min_conf = float(anc["min_confidence"])
            is_prot = bool(anc["is_protected_fact"])
            q_symbols = json.loads(anc["query_symbols_json"])
            q_sdr = eng.encoder.encode(text=str(anc["query_text"]), symbols=q_symbols)
            q_bits = q_sdr.active_bits
            if not q_bits:
                failures += 1
                if is_prot:
                    protected_failures.append(anchor_id)
                continue

            target_ok = False
            if expected_id.startswith("edge_"):
                if expected_id not in pruned_edges:
                    target_ok = (
                        conn.execute(
                            "SELECT 1 FROM semantic_edges WHERE edge_id = ?", (expected_id,)
                        ).fetchone()
                        is not None
                    )
            elif expected_id.startswith("node_"):
                n_row = conn.execute(
                    "SELECT 1 FROM semantic_nodes WHERE node_id = ?", (expected_id,)
                ).fetchone()
                if n_row is not None:
                    e_cnt = conn.execute(
                        "SELECT COUNT(*) FROM semantic_edges WHERE source_node_id = ? OR target_node_id = ?",
                        (expected_id, expected_id),
                    ).fetchone()[0]
                    target_ok = e_cnt > 0 or not pruned_edges
            else:
                if expected_id not in pruned_eps:
                    row_ep = conn.execute(
                        """
                        SELECT 1 FROM episodic_traces e
                        JOIN hippocampal_indices h ON h.episode_id = e.episode_id
                        WHERE e.episode_id = ?
                          AND e.status = 'ACTIVE'
                          AND e.soft_deleted_at_iso IS NULL
                        """,
                        (expected_id,),
                    ).fetchone()
                    if row_ep is not None:
                        tt_tot = conn.execute(
                            "SELECT COUNT(*) FROM temporal_triples WHERE source_episode_id = ?",
                            (expected_id,),
                        ).fetchone()[0]
                        if int(tt_tot) == 0:
                            target_ok = True
                        else:
                            tt_live = conn.execute(
                                """
                                SELECT COUNT(*) FROM temporal_triples
                                WHERE source_episode_id = ?
                                  AND status IN ('active', 'hypothesis')
                                  AND soft_deleted_at_iso IS NULL
                                """,
                                (expected_id,),
                            ).fetchone()[0]
                            target_ok = int(tt_live) > 0

            if not target_ok:
                failures += 1
                if is_prot:
                    protected_failures.append(anchor_id)
                continue

            completed = eng.hippocampus.complete_pattern(
                q_bits, staged_pairs_overlay=staged_ca3_overlay
            )
            min_ov = min(eng.config.min_candidate_overlap, max(1, len(completed) // 2))
            cands = eng.index.query(completed, top_k=10, min_overlap=min_ov)
            matched = False
            for cand in cands:
                if cand.record_id in pruned_eps:
                    continue
                if cand.record_id == expected_id:
                    conf = min(1.0, cand.raw_overlap / float(max(1, len(q_bits))))
                    if conf >= min_conf and cand.raw_overlap >= min_ov:
                        matched = True
                        break
            if not matched:
                failures += 1
                if is_prot:
                    protected_failures.append(anchor_id)

        return failures / float(len(anchors)), protected_failures

    def execute_pruning_cycle(
        self,
        agent_id: str = "system_admin",
        retention_threshold: float | None = None,
        compress_only: bool = False,
    ) -> PruningResult:
        eng = self._engine
        if not eng.is_initialized:
            eng.initialize(hydrate=True)

        with eng.storage._write_lock:
            eng.sync_if_stale()
            policy = eng.governance.get_agent_policy(agent_id)
            if (
                policy is None
                or policy.is_quarantined
                or policy.max_trust_bucket.rank < TrustBucket.SYSTEM_UI.rank
            ):
                eng.governance.log_governance_denial(agent_id, "PRUNE", "INSUFFICIENT_TRUST")
                raise GovernanceDeniedError(f"{agent_id!r} darf keinen Pruning-Zyklus ausführen.")

            thresh = (
                eng.config.retention_prune_threshold
                if retention_threshold is None
                else float(retention_threshold)
            )
            now_int = int(eng.now_ts())

            return self._execute_pruning_cycle_locked(
                agent_id=agent_id,
                thresh=thresh,
                compress_only=compress_only,
                now_int=now_int,
            )

    def _execute_pruning_cycle_locked(
        self,
        *,
        agent_id: str,
        thresh: float,
        compress_only: bool,
        now_int: int,
    ) -> PruningResult:
        eng = self._engine
        with eng.storage.write_transaction() as tx:
            comp_cur = tx.conn.execute(
                """
                UPDATE episodic_traces
                SET raw_summary_ref = NULL, updated_at = ?
                WHERE consolidation_stage >= ?
                  AND raw_summary_ref IS NOT NULL
                  AND status = 'ACTIVE'
                """,
                (now_int, eng.config.compression_stage_threshold),
            )
            compressed_count = comp_cur.rowcount
            if compressed_count:
                eng.storage.purge_fulltext_remnants(tx.conn)

            if compress_only:
                eng.storage.append_audit_log(
                    tx.conn,
                    agent_id=agent_id,
                    operation=AuditOperation.PRUNE,
                    target_id=None,
                    details={"compressed_episodes": compressed_count, "compress_only": True},
                    timestamp=now_int,
                )
                return PruningResult(
                    compressed_episodes=compressed_count,
                    pruned_hippocampal_indices=0,
                    pruned_semantic_edges=0,
                )

            baseline_err, _ = self.evaluate_validation_anchors(tx.conn)
            pruned_hip_ids: set[str] = set()
            pruned_edge_ids: set[str] = set()
            rolled_back = False
            rollback_reason: str | None = None
            post_err = baseline_err

            try:
                with tx.savepoint("pre_prune_check"):
                    hip_rows = tx.conn.execute(
                        """
                        SELECT h.episode_id, h.ca3_attractor_seed, e.trust_bucket
                        FROM hippocampal_indices h
                        JOIN episodic_traces e ON e.episode_id = h.episode_id
                        WHERE h.retention_score < ? AND h.is_protected = 0
                        """,
                        (thresh,),
                    ).fetchall()

                    for hrow in hip_rows:
                        ep_id = str(hrow["episode_id"])
                        ca3_bits = [int(b) for b in json.loads(hrow["ca3_attractor_seed"])]
                        tb = TrustBucket(hrow["trust_bucket"])
                        if ca3_bits:
                            eng.hippocampus.remove_episode_weights(
                                tx=tx, episode_id=ep_id, ca3_bits=ca3_bits, trust_weight=tb.default_ca3_weight
                            )
                        tx.conn.execute("DELETE FROM hippocampal_indices WHERE episode_id = ?", (ep_id,))
                        pruned_hip_ids.add(ep_id)

                    edge_rows = tx.conn.execute(
                        "SELECT edge_id FROM semantic_edges WHERE retention_score < ? AND is_protected = 0",
                        (thresh,),
                    ).fetchall()
                    for erow in edge_rows:
                        eid = str(erow["edge_id"])
                        tx.conn.execute("DELETE FROM semantic_edges WHERE edge_id = ?", (eid,))
                        pruned_edge_ids.add(eid)
                        tx.after_commit(lambda edge_id=eid: eng.semantic_memory.remove_edge(edge_id))

                    post_err, prot_fails = self.evaluate_validation_anchors(
                        tx.conn,
                        pruned_hip_episodes=pruned_hip_ids,
                        pruned_edge_ids=pruned_edge_ids,
                        staged_ca3_overlay=tx.ca3_staged_pairs,
                    )
                    error_increase = post_err - baseline_err
                    if prot_fails:
                        raise _PruningCircuitBreakerTripped(
                            f"PROTECTED_ANCHOR_DEGRADED:{','.join(prot_fails)}", post_err
                        )
                    if error_increase > eng.config.pruning_max_error_increase:
                        raise _PruningCircuitBreakerTripped(
                            f"ERROR_INCREASE_{error_increase:.4f}_EXCEEDS_{eng.config.pruning_max_error_increase:.4f}",
                            post_err,
                        )
            except _PruningCircuitBreakerTripped as tripped:
                rolled_back = True
                rollback_reason = tripped.reason
                post_err = tripped.post_error_rate
                pruned_hip_ids.clear()
                pruned_edge_ids.clear()
                eng.storage.append_audit_log(
                    tx.conn,
                    agent_id=agent_id,
                    operation=AuditOperation.PRUNE_ROLLBACK,
                    target_id=None,
                    details={
                        "reason": rollback_reason,
                        "baseline_error_rate": round(baseline_err, 4),
                        "post_prune_error_rate": round(post_err, 4),
                    },
                    timestamp=now_int,
                )
            else:
                eng.storage.append_audit_log(
                    tx.conn,
                    agent_id=agent_id,
                    operation=AuditOperation.PRUNE,
                    target_id=None,
                    details={
                        "compressed_episodes": compressed_count,
                        "pruned_hippocampal_indices": len(pruned_hip_ids),
                        "pruned_semantic_edges": len(pruned_edge_ids),
                        "baseline_error_rate": round(baseline_err, 4),
                        "post_prune_error_rate": round(post_err, 4),
                    },
                    timestamp=now_int,
                )

        return PruningResult(
            compressed_episodes=compressed_count,
            pruned_hippocampal_indices=len(pruned_hip_ids),
            pruned_semantic_edges=len(pruned_edge_ids),
            rolled_back=rolled_back,
            rollback_reason=rollback_reason,
            baseline_error_rate=round(baseline_err, 6),
            post_prune_error_rate=round(post_err, 6),
        )

    def cascade_delete_episodes_tx(
        self,
        tx: WriteTransactionContext,
        ep_rows: Sequence[sqlite3.Row],
        now_int: int,
    ) -> dict[str, int]:
        eng = self._engine
        target_ep_ids = [str(r["episode_id"]) for r in ep_rows]
        if not target_ep_ids:
            return {
                "deleted_episodes": 0,
                "deleted_temporal_triples": 0,
                "deleted_semantic_nodes": 0,
                "cleaned_mixed_nodes": 0,
                "deleted_semantic_edges": 0,
                "cleaned_procedural_policies": 0,
            }

        target_ep_set = set(target_ep_ids)
        deleted_nodes_count = 0
        cleaned_mixed_nodes_count = 0
        deleted_edges_count = 0
        cleaned_policies_count = 0
        deleted_node_ids: list[str] = []
        deleted_edge_ids: list[str] = []

        ep_placeholders = ",".join("?" for _ in target_ep_ids)
        affected_node_ids = [
            str(r["node_id"])
            for r in tx.conn.execute(
                f"SELECT DISTINCT node_id FROM semantic_node_provenance WHERE episode_id IN ({ep_placeholders})",
                target_ep_ids,
            ).fetchall()
        ]
        affected_edge_ids = [
            str(r["edge_id"])
            for r in tx.conn.execute(
                f"SELECT DISTINCT edge_id FROM semantic_edge_provenance WHERE episode_id IN ({ep_placeholders})",
                target_ep_ids,
            ).fetchall()
        ]
        affected_policy_ids = [
            str(r["policy_id"])
            for r in tx.conn.execute(
                f"SELECT DISTINCT policy_id FROM procedural_policy_provenance WHERE episode_id IN ({ep_placeholders})",
                target_ep_ids,
            ).fetchall()
        ]

        for r in ep_rows:
            ep_id = str(r["episode_id"])
            keys = r.keys()
            ep_tid = str(r["tenant_id"]) if "tenant_id" in keys else "default"
            ep_pid = str(r["project_id"]) if "project_id" in keys else "default"
            part = eng.get_partition(
                ScopeContext(tenant_id=ep_tid, project_id=ep_pid),
                hydrate_if_missing=False,
            )
            ca3_bits = [int(b) for b in json.loads(r["ca3_seed"])]
            tb = TrustBucket(r["trust_bucket"])
            if ca3_bits:
                part.hippocampus.remove_episode_weights(
                    tx=tx, episode_id=ep_id, ca3_bits=ca3_bits, trust_weight=tb.default_ca3_weight
                )
            tx.after_commit(lambda p=part, eid=ep_id: p.working_memory.evict(eid))
            tx.after_commit(lambda p=part, eid=ep_id: p.index.remove(RecordType.EPISODIC, eid))

        tx.conn.execute(
            f"UPDATE hippocampal_indices SET prev_episode_id = NULL WHERE prev_episode_id IN ({ep_placeholders})",
            target_ep_ids,
        )
        tx.conn.execute(
            f"UPDATE hippocampal_indices SET next_episode_id = NULL WHERE next_episode_id IN ({ep_placeholders})",
            target_ep_ids,
        )
        tx.conn.execute(
            f"""
            DELETE FROM temporal_triples
            WHERE status = 'hypothesis'
              AND EXISTS (
                  SELECT 1 FROM json_each(tags_json)
                  WHERE json_each.value IN ({ep_placeholders})
              )
            """,
            target_ep_ids,
        )
        tx.conn.execute(
            f"""
            UPDATE temporal_triples
            SET superseded_by_id = NULL
            WHERE superseded_by_id IN (
                SELECT triple_id FROM temporal_triples WHERE source_episode_id IN ({ep_placeholders})
            )
            """,
            target_ep_ids,
        )
        tt_deleted = tx.conn.execute(
            f"DELETE FROM temporal_triples WHERE source_episode_id IN ({ep_placeholders})",
            target_ep_ids,
        ).rowcount
        tx.conn.execute(
            f"DELETE FROM conflict_links WHERE existing_target_id IN ({ep_placeholders})",
            target_ep_ids,
        )
        tx.conn.execute(
            f"DELETE FROM validation_anchors WHERE expected_target_id IN ({ep_placeholders})",
            target_ep_ids,
        )
        ep_deleted = tx.conn.execute(
            f"DELETE FROM episodic_traces WHERE episode_id IN ({ep_placeholders})",
            target_ep_ids,
        ).rowcount
        eng.storage.purge_fulltext_remnants(tx.conn)

        for eid in affected_edge_ids:
            e_meta = tx.conn.execute(
                "SELECT tenant_id, project_id FROM semantic_edges WHERE edge_id = ?", (eid,)
            ).fetchone()
            e_tid = str(e_meta["tenant_id"]) if e_meta is not None else "default"
            e_pid = str(e_meta["project_id"]) if e_meta is not None else "default"
            e_part = eng.get_partition(
                ScopeContext(tenant_id=e_tid, project_id=e_pid), hydrate_if_missing=False
            )
            rem_rows = tx.conn.execute(
                "SELECT episode_id FROM semantic_edge_provenance WHERE edge_id = ?", (eid,)
            ).fetchall()
            rem_eps = sorted(str(r["episode_id"]) for r in rem_rows)
            if not rem_eps:
                cur = tx.conn.execute("DELETE FROM semantic_edges WHERE edge_id = ?", (eid,))
                deleted_edges_count += cur.rowcount
                deleted_edge_ids.append(eid)
                tx.after_commit(lambda p=e_part, edge_id=eid: p.semantic_memory.remove_edge(edge_id))
            else:
                tx.conn.execute(
                    "UPDATE semantic_edges SET support_episode_ids = ? WHERE edge_id = ?",
                    (canonical_json(rem_eps), eid),
                )
                existing_edge = e_part.semantic_memory.get_edge(eid)
                if existing_edge is not None:
                    upd_edge = SemanticEdgeRecord(
                        edge_id=existing_edge.edge_id,
                        source_node_id=existing_edge.source_node_id,
                        target_node_id=existing_edge.target_node_id,
                        relation_type=existing_edge.relation_type,
                        weight=existing_edge.weight,
                        trust_bucket=existing_edge.trust_bucket,
                        support_episode_ids=tuple(rem_eps),
                        retention_score=existing_edge.retention_score,
                        is_protected=existing_edge.is_protected,
                    )
                    tx.after_commit(lambda p=e_part, e=upd_edge: p.semantic_memory.upsert_edge(e))

        for nid in affected_node_ids:
            n_meta = tx.conn.execute(
                "SELECT tenant_id, project_id FROM semantic_nodes WHERE node_id = ?", (nid,)
            ).fetchone()
            n_tid = str(n_meta["tenant_id"]) if n_meta is not None else "default"
            n_pid = str(n_meta["project_id"]) if n_meta is not None else "default"
            n_scope = ScopeContext(tenant_id=n_tid, project_id=n_pid)
            n_part = eng.get_partition(n_scope, hydrate_if_missing=False)
            rem_rows = tx.conn.execute(
                "SELECT episode_id FROM semantic_node_provenance WHERE node_id = ?", (nid,)
            ).fetchall()
            rem_eps = tuple(sorted(str(r["episode_id"]) for r in rem_rows))

            if not rem_eps:
                node_row = tx.conn.execute(
                    "SELECT COUNT(*) FROM semantic_edges WHERE source_node_id = ? OR target_node_id = ?",
                    (nid, nid),
                ).fetchone()
                edge_refs = int(node_row[0]) if node_row else 0
                tx.conn.execute("DELETE FROM semantic_nodes WHERE node_id = ?", (nid,))
                deleted_nodes_count += 1
                deleted_edges_count += edge_refs
                deleted_node_ids.append(nid)
                tx.after_commit(lambda p=n_part, node_id=nid: p.semantic_memory.remove_node(node_id))
                tx.after_commit(lambda p=n_part, node_id=nid: p.index.remove(RecordType.SEMANTIC, node_id))
            else:
                n_row = tx.conn.execute(
                    """
                    SELECT label, canonical_triples, trust_bucket, is_protected, retention_score
                    FROM semantic_nodes WHERE node_id = ?
                    """,
                    (nid,),
                ).fetchone()
                if n_row is None:
                    continue
                raw_triples = [
                    SemanticTriple.model_validate(item)
                    for item in json.loads(n_row["canonical_triples"])
                ]
                cleaned_triples: list[SemanticTriple] = []
                for tr in raw_triples:
                    kept_src = tuple(ep for ep in tr.source_episode_ids if ep not in target_ep_set)
                    if kept_src:
                        cleaned_triples.append(
                            SemanticTriple(
                                subject=tr.subject,
                                predicate=tr.predicate,
                                object=tr.object,
                                source_episode_ids=kept_src,
                                confidence=tr.confidence,
                            )
                        )

                sdr_map = eng.consolidation.load_active_episode_sdr_map(tx.conn, rem_eps)
                weighted_sdrs = [sdr_map[eid] for eid in rem_eps if eid in sdr_map]
                if not weighted_sdrs:
                    tx.conn.execute("DELETE FROM semantic_nodes WHERE node_id = ?", (nid,))
                    deleted_nodes_count += 1
                    deleted_node_ids.append(nid)
                    tx.after_commit(lambda p=n_part, node_id=nid: p.semantic_memory.remove_node(node_id))
                    tx.after_commit(lambda p=n_part, node_id=nid: p.index.remove(RecordType.SEMANTIC, node_id))
                    continue

                new_proto = compute_consensus_prototype(weighted_sdrs, eng.config)
                rem_trusts = [
                    TrustBucket(r["trust_bucket"])
                    for r in tx.conn.execute(
                        f"SELECT trust_bucket FROM episodic_traces WHERE episode_id IN ({','.join('?' for _ in rem_eps)})",
                        list(rem_eps),
                    ).fetchall()
                ]
                best_trust = (
                    max(rem_trusts, key=lambda t: t.rank)
                    if rem_trusts
                    else TrustBucket(n_row["trust_bucket"])
                )
                cleaned_node = SemanticNodeRecord(
                    node_id=nid,
                    label=str(n_row["label"]),
                    prototype_bits=new_proto,
                    canonical_triples=tuple(cleaned_triples),
                    trust_bucket=best_trust,
                    support_count=len(rem_eps),
                    support_episode_ids=rem_eps,
                    is_protected=bool(n_row["is_protected"]),
                    retention_score=float(n_row["retention_score"]),
                    updated_at=now_int,
                )
                eng.consolidation.persist_semantic_node(
                    tx, cleaned_node, scope=n_scope, partition=n_part
                )
                cleaned_mixed_nodes_count += 1

        if deleted_node_ids:
            nph = ",".join("?" for _ in deleted_node_ids)
            tx.conn.execute(
                f"DELETE FROM conflict_links WHERE existing_target_id IN ({nph})",
                deleted_node_ids,
            )
            tx.conn.execute(
                f"DELETE FROM validation_anchors WHERE expected_target_id IN ({nph})",
                deleted_node_ids,
            )
        if deleted_edge_ids:
            eph = ",".join("?" for _ in deleted_edge_ids)
            tx.conn.execute(
                f"DELETE FROM validation_anchors WHERE expected_target_id IN ({eph})",
                deleted_edge_ids,
            )

        for pid in affected_policy_ids:
            p_meta = tx.conn.execute(
                "SELECT tenant_id, project_id FROM procedural_policies WHERE policy_id = ?", (pid,)
            ).fetchone()
            p_tid = str(p_meta["tenant_id"]) if p_meta is not None else "default"
            p_pid = str(p_meta["project_id"]) if p_meta is not None else "default"
            p_part = eng.get_partition(
                ScopeContext(tenant_id=p_tid, project_id=p_pid), hydrate_if_missing=False
            )
            tx.conn.execute("DELETE FROM procedural_policies WHERE policy_id = ?", (pid,))
            cleaned_policies_count += 1
            tx.after_commit(lambda p=p_part, policy_id=pid: p.procedural_memory.remove_policy(policy_id))

        tx.conn.execute("DELETE FROM system_kv_state WHERE key = 'online_sdr_margin_guard'")
        if eng.margin_guard is not None:
            guard_ref = eng.margin_guard

            def _reset_guard(g: OnlineSDRMarginGuard = guard_ref) -> None:
                g._weights.clear()
                g.bias = 0.0
                g.pos_updates = 0
                g.neg_updates = 0

            tx.after_commit(_reset_guard)

        return {
            "deleted_episodes": max(0, int(ep_deleted)),
            "deleted_temporal_triples": max(0, int(tt_deleted)),
            "deleted_semantic_nodes": deleted_nodes_count,
            "cleaned_mixed_nodes": cleaned_mixed_nodes_count,
            "deleted_semantic_edges": deleted_edges_count,
            "cleaned_procedural_policies": cleaned_policies_count,
        }

    def unlearn_tag(
        self,
        agent_id: str,
        tag: str,
        checkpoint_wal: bool = True,
        scope: ScopeContext | None = None,
    ) -> UnlearnResult:
        eng = self._engine
        if not eng.is_initialized:
            eng.initialize(hydrate=True)

        eff_scope = resolve_scope(scope, agent_id=agent_id)
        with eng.storage._write_lock:
            eng.sync_if_stale()
            policy = eng.governance.get_agent_policy(agent_id)
            if policy is None or policy.is_quarantined or not policy.can_unlearn:
                eng.governance.log_governance_denial(agent_id, "UNLEARN", f"UNLEARN_DENIED:{tag}")
                raise GovernanceDeniedError(
                    f"Agent {agent_id!r} besitzt keine Unlearning-Berechtigung."
                )

            now_int = int(eng.now_ts())
            now_iso = eng.now_iso(float(now_int))
            tag_sha256 = hashlib.sha256(tag.encode("utf-8")).hexdigest()
            cert_id = f"cert_{uuid.uuid4().hex[:16]}"
            deleted_ep_ids: list[str] = []

            with eng.storage.write_transaction() as tx:
                ep_rows = tx.conn.execute(
                    """
                    SELECT e.episode_id, e.tenant_id, e.project_id, e.trust_bucket,
                           COALESCE(h.ca3_attractor_seed, '[]') AS ca3_seed
                    FROM episodic_traces e
                    LEFT JOIN hippocampal_indices h ON h.episode_id = e.episode_id
                    WHERE e.tenant_id = ?
                      AND e.project_id = ?
                      AND EXISTS (SELECT 1 FROM json_each(e.tags_json) WHERE json_each.value = ?)
                    """,
                    (eff_scope.tenant_id, eff_scope.project_id, tag),
                ).fetchall()
                deleted_ep_ids = [str(r["episode_id"]) for r in ep_rows]

                stats = self.cascade_delete_episodes_tx(tx, ep_rows, now_int)

                eng.storage.append_audit_log(
                    tx.conn,
                    agent_id=agent_id,
                    operation=AuditOperation.UNLEARN,
                    target_id=f"tag_sha256:{tag_sha256[:16]}",
                    details={
                        "certificate_id": cert_id,
                        "tag_sha256": tag_sha256,
                        "tenant_id": eff_scope.tenant_id,
                        "project_id": eff_scope.project_id,
                        "deleted_episodes": stats["deleted_episodes"],
                        "deleted_temporal_triples": stats["deleted_temporal_triples"],
                        "deleted_semantic_nodes": stats["deleted_semantic_nodes"],
                        "cleaned_mixed_nodes": stats["cleaned_mixed_nodes"],
                        "deleted_semantic_edges": stats["deleted_semantic_edges"],
                        "cleaned_procedural_policies": stats["cleaned_procedural_policies"],
                    },
                    timestamp=now_int,
                )

            wal_mode = "TRUNCATE" if checkpoint_wal else "NONE"
            wal_pages = (0, 0, 0)
            if checkpoint_wal:
                wal_pages = eng.storage.wal_checkpoint("TRUNCATE")

            sd_row = (
                eng.storage._writer_conn.execute("PRAGMA secure_delete").fetchone()
                if eng.storage._writer_conn is not None
                else None
            )
            secure_delete_enabled = bool(sd_row and int(sd_row[0]) == 1)

            with eng.storage.read_connection(consistent_snapshot=False) as rconn:
                res_ep_row = rconn.execute(
                    """
                    SELECT COUNT(*)
                    FROM episodic_traces e
                    WHERE e.tenant_id = ?
                      AND e.project_id = ?
                      AND EXISTS (SELECT 1 FROM json_each(e.tags_json) WHERE json_each.value = ?)
                    """,
                    (eff_scope.tenant_id, eff_scope.project_id, tag),
                ).fetchone()
                residual_ep_count = int(res_ep_row[0]) if res_ep_row else 0

                if deleted_ep_ids:
                    ph = ",".join("?" for _ in deleted_ep_ids)
                    res_tt_row = rconn.execute(
                        f"SELECT COUNT(*) FROM temporal_triples WHERE source_episode_id IN ({ph})",
                        deleted_ep_ids,
                    ).fetchone()
                    residual_tt_count = int(res_tt_row[0]) if res_tt_row else 0
                else:
                    residual_tt_count = 0

            verified_clean = (
                residual_ep_count == 0
                and residual_tt_count == 0
                and secure_delete_enabled
            )
            cert_payload: dict[str, object] = {
                "certificate_id": cert_id,
                "tenant_id": eff_scope.tenant_id,
                "project_id": eff_scope.project_id,
                "tag_sha256": tag_sha256,
                "executed_by_agent_id": agent_id,
                "executed_at_iso": now_iso,
                "secure_delete_enabled": secure_delete_enabled,
                "wal_checkpoint_mode": wal_mode,
                "wal_checkpoint_pages": tuple(int(p) for p in wal_pages),
                "deleted_episodes": stats["deleted_episodes"],
                "deleted_temporal_triples": stats["deleted_temporal_triples"],
                "deleted_semantic_nodes": stats["deleted_semantic_nodes"],
                "cleaned_mixed_nodes": stats["cleaned_mixed_nodes"],
                "deleted_semantic_edges": stats["deleted_semantic_edges"],
                "cleaned_procedural_policies": stats["cleaned_procedural_policies"],
                "residual_episode_count": residual_ep_count,
                "residual_temporal_triple_count": residual_tt_count,
                "verified_clean": verified_clean,
            }
            cert_sha = compute_deletion_certificate_hash(cert_payload)
            cert = DeletionCertificate.model_validate(
                {**cert_payload, "certificate_sha256": cert_sha}
            )

            return UnlearnResult(
                tag=tag,
                deleted_episodes=stats["deleted_episodes"],
                deleted_semantic_nodes=stats["deleted_semantic_nodes"],
                cleaned_mixed_nodes=stats["cleaned_mixed_nodes"],
                deleted_semantic_edges=stats["deleted_semantic_edges"],
                cleaned_procedural_policies=stats["cleaned_procedural_policies"],
                wal_checkpoint_pages=wal_pages,
                certificate=cert,
            )

    def purge_expired_soft_deletes(self, now_iso: str | None = None) -> dict[str, int]:
        eng = self._engine
        if not eng.is_initialized:
            eng.initialize(hydrate=True)

        with eng.storage._write_lock:
            eng.sync_if_stale()
            now_int = int(eng.now_ts())
            eff_now_iso = now_iso or eng.now_iso()
            now_ms = parse_iso_ms(eff_now_iso) or eng.now_ms()
            grace_ms = int(float(eng.config.soft_delete_grace_hours) * 3_600_000)
            cutoff_iso = (
                dt.datetime.fromtimestamp((now_ms - grace_ms) / 1000.0, tz=dt.timezone.utc)
                .isoformat()
                .replace("+00:00", "Z")
            )

            with eng.storage.write_transaction() as tx:
                tx.conn.execute(
                    """
                    UPDATE temporal_triples
                    SET superseded_by_id = NULL
                    WHERE superseded_by_id IN (
                        SELECT triple_id FROM temporal_triples
                        WHERE (expires_at_iso IS NOT NULL AND expires_at_iso <= ?)
                           OR (soft_deleted_at_iso IS NOT NULL AND soft_deleted_at_iso <= ?)
                    )
                    """,
                    (eff_now_iso, cutoff_iso),
                )
                tt_ttl = tx.conn.execute(
                    "DELETE FROM temporal_triples WHERE expires_at_iso IS NOT NULL AND expires_at_iso <= ?",
                    (eff_now_iso,),
                ).rowcount
                tt_soft = tx.conn.execute(
                    "DELETE FROM temporal_triples WHERE soft_deleted_at_iso IS NOT NULL AND soft_deleted_at_iso <= ?",
                    (cutoff_iso,),
                ).rowcount

                dead_ep_rows = tx.conn.execute(
                    """
                    SELECT e.episode_id, e.tenant_id, e.project_id, e.trust_bucket, COALESCE(h.ca3_attractor_seed, '[]') AS ca3_seed
                    FROM episodic_traces e
                    LEFT JOIN hippocampal_indices h ON h.episode_id = e.episode_id
                    WHERE (e.expires_at_iso IS NOT NULL AND e.expires_at_iso <= ?)
                       OR (e.soft_deleted_at_iso IS NOT NULL AND e.soft_deleted_at_iso <= ?)
                    """,
                    (eff_now_iso, cutoff_iso),
                ).fetchall()

                purged_ep_ids = [str(r["episode_id"]) for r in dead_ep_rows]
                cascade_stats = self.cascade_delete_episodes_tx(tx, dead_ep_rows, now_int)

                result = {
                    "purged_ttl_triples": max(0, int(tt_ttl)),
                    "purged_soft_deleted_triples": max(0, int(tt_soft)),
                    "purged_episodes": cascade_stats["deleted_episodes"],
                }
                if any(result.values()):
                    eng.storage.append_audit_log(
                        tx.conn,
                        agent_id="system_retention",
                        operation=AuditOperation.PRUNE,
                        target_id=None,
                        details={
                            "action": "purge_expired_soft_deletes",
                            "cutoff_iso": cutoff_iso,
                            "purged_episode_ids": purged_ep_ids,
                            **result,
                        },
                        timestamp=now_int,
                    )

            return result
