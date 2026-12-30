from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, Literal

from synapse_cls.core.errors import EpisodeNotFoundError, GovernanceDeniedError, SecretDetectedError
from synapse_cls.core.sanitizer import detect_secrets
from synapse_cls.core.scope import ScopeContext
from synapse_cls.core.sdr import unpack_bits
from synapse_cls.core.semantic import (
    SemanticEdgeRecord,
    SemanticNodeRecord,
    compute_consensus_prototype,
)
from synapse_cls.core.storage import WriteTransactionContext
from synapse_cls.core.temporal_models import TemporalSemanticTriple
from synapse_cls.models import (
    AuditOperation,
    ConflictResolutionResult,
    ConflictResolutionState,
    ContextMetadata,
    EpisodeStatus,
    ReconsolidateResult,
    RecordType,
    SemanticTriple,
    TrustBucket,
    canonical_json,
    compute_episode_content_hash,
)

if TYPE_CHECKING:
    from synapse_cls.core.engine import SynapseEngine


class ReconsolidationService:
    """Stufe 4: Kontrollierte Rekonsolidierung, Konfliktauflösung & REM-Hypothesen-Review."""

    def __init__(self, engine: SynapseEngine) -> None:
        self._engine = engine

    @staticmethod
    def _normalize_str(value: str) -> str:
        return " ".join(value.strip().lower().split())

    def reconsolidate(
        self,
        agent_id: str,
        target_episode_id: str,
        new_triples: Sequence[SemanticTriple],
        new_text: str | None = None,
        new_symbols: Sequence[str] | Mapping[str, Any] | None = None,
        new_context: ContextMetadata | None = None,
        conflict_id: str | None = None,
        tx: WriteTransactionContext | None = None,
    ) -> ReconsolidateResult:
        eng = self._engine
        if not eng.is_initialized:
            eng.initialize(hydrate=True)

        if tx is not None:
            return self._reconsolidate_impl(
                agent_id=agent_id,
                target_episode_id=target_episode_id,
                new_triples=new_triples,
                new_text=new_text,
                new_symbols=new_symbols,
                new_context=new_context,
                conflict_id=conflict_id,
                outer_tx=tx,
            )

        with eng.storage._write_lock:
            eng.sync_if_stale()
            return self._reconsolidate_impl(
                agent_id=agent_id,
                target_episode_id=target_episode_id,
                new_triples=new_triples,
                new_text=new_text,
                new_symbols=new_symbols,
                new_context=new_context,
                conflict_id=conflict_id,
                outer_tx=None,
            )

    def _reconsolidate_impl(
        self,
        agent_id: str,
        target_episode_id: str,
        new_triples: Sequence[SemanticTriple],
        new_text: str | None = None,
        new_symbols: Sequence[str] | Mapping[str, Any] | None = None,
        new_context: ContextMetadata | None = None,
        conflict_id: str | None = None,
        outer_tx: WriteTransactionContext | None = None,
    ) -> ReconsolidateResult:
        eng = self._engine
        policy = eng.governance.get_agent_policy(agent_id)
        now_float = eng.now_ts()
        now_int = int(now_float)

        if outer_tx is not None:
            row = outer_tx.conn.execute(
                """
                SELECT e.episode_id, e.agent_id, e.tenant_id, e.project_id, e.user_id,
                       e.sdr_blob, e.context_meta_json,
                       e.canonical_triples, e.raw_summary_ref, e.trust_bucket,
                       e.status, e.created_at,
                       COALESCE(h.ca3_attractor_seed, '[]') AS ca3_seed,
                       COALESCE(h.is_protected, 0) AS is_protected
                FROM episodic_traces e
                LEFT JOIN hippocampal_indices h ON h.episode_id = e.episode_id
                WHERE e.episode_id = ?
                """,
                (target_episode_id,),
            ).fetchone()
        else:
            with eng.storage.read_connection() as rconn:
                row = rconn.execute(
                    """
                    SELECT e.episode_id, e.agent_id, e.tenant_id, e.project_id, e.user_id,
                           e.sdr_blob, e.context_meta_json,
                           e.canonical_triples, e.raw_summary_ref, e.trust_bucket,
                           e.status, e.created_at,
                           COALESCE(h.ca3_attractor_seed, '[]') AS ca3_seed,
                           COALESCE(h.is_protected, 0) AS is_protected
                    FROM episodic_traces e
                    LEFT JOIN hippocampal_indices h ON h.episode_id = e.episode_id
                    WHERE e.episode_id = ?
                    """,
                    (target_episode_id,),
                ).fetchone()

        if row is None:
            raise EpisodeNotFoundError(f"Episode {target_episode_id!r} nicht gefunden.")

        status = EpisodeStatus(row["status"])
        if status in (EpisodeStatus.QUARANTINED, EpisodeStatus.CORRUPTED):
            if outer_tx is not None:
                eng.storage.append_audit_log(
                    outer_tx.conn,
                    agent_id=agent_id,
                    operation=AuditOperation.GOVERNANCE_DENIED,
                    target_id=target_episode_id,
                    details={"action": "RECONSOLIDATE", "reason": f"TARGET_STATUS_{status.value}"},
                    timestamp=now_int,
                )
            else:
                eng.governance.log_governance_denial(
                    agent_id, "RECONSOLIDATE", f"TARGET_STATUS_{status.value}", target_id=target_episode_id
                )
            raise GovernanceDeniedError(
                f"Episode {target_episode_id!r} hat Status {status.value} und darf nicht rekonsolidiert werden."
            )

        existing_trust = TrustBucket(row["trust_bucket"])
        is_protected = bool(row["is_protected"])

        gate_failure: str | None = None
        if policy is None:
            gate_failure = "UNKNOWN_AGENT"
        elif policy.is_quarantined:
            gate_failure = "AGENT_QUARANTINED"
        elif not policy.can_reconsolidate:
            gate_failure = "RECONSOLIDATE_DISABLED"
        elif not policy.max_trust_bucket.can_override(existing_trust):
            gate_failure = f"TRUST_TOO_LOW:{policy.max_trust_bucket.value}<{existing_trust.value}"
        elif (is_protected or existing_trust is TrustBucket.TRUSTED_INTERNAL) and (
            policy.max_trust_bucket is not TrustBucket.TRUSTED_INTERNAL
        ):
            gate_failure = "TRUSTED_INTERNAL_REQUIRED"

        if gate_failure is not None:
            if outer_tx is None:
                with eng.storage.write_transaction() as gtx:
                    gtx.conn.execute(
                        "UPDATE episodic_traces SET is_labilized = 0, updated_at = ? WHERE episode_id = ?",
                        (now_int, target_episode_id),
                    )
                    if conflict_id is not None:
                        gtx.conn.execute(
                            "UPDATE conflict_links SET resolution_state = 'REJECTED' WHERE conflict_id = ?",
                            (conflict_id,),
                        )
                    eng.storage.append_audit_log(
                        gtx.conn,
                        agent_id=agent_id,
                        operation=AuditOperation.GOVERNANCE_DENIED,
                        target_id=target_episode_id,
                        details={"action": "RECONSOLIDATE", "reason": gate_failure},
                        timestamp=now_int,
                    )
                    gtx.after_commit(lambda: eng.working_memory.set_labilized(target_episode_id, False))
            raise GovernanceDeniedError(
                f"Rekonsolidierung für {target_episode_id!r} durch {agent_id!r} blockiert: {gate_failure}"
            )

        assert policy is not None
        new_trust = policy.max_trust_bucket
        original_created_at = int(row["created_at"])
        existing_ctx = ContextMetadata.model_validate(json.loads(row["context_meta_json"]))
        eff_ctx = new_context or existing_ctx
        eff_text = new_text if new_text is not None else row["raw_summary_ref"]
        eff_triples = [
            SemanticTriple(
                subject=t.subject,
                predicate=t.predicate,
                object=t.object,
                source_episode_ids=t.source_episode_ids or (target_episode_id,),
                confidence=t.confidence,
            )
            for t in new_triples
        ]

        if eng.config.block_secrets_on_write:
            findings = detect_secrets(
                text=eff_text,
                symbols=new_symbols,
                triples=eff_triples,
                context=eff_ctx,
            )
            if findings:
                rule_ids = tuple(sorted({f.rule_id for f in findings}))
                fields = tuple(sorted({f.field_name for f in findings}))
                if outer_tx is not None:
                    eng.storage.append_audit_log(
                        outer_tx.conn,
                        agent_id=agent_id,
                        operation=AuditOperation.GOVERNANCE_DENIED,
                        target_id=target_episode_id,
                        details={
                            "action": "RECONSOLIDATE",
                            "reason": f"SECRET_BLOCKED:{','.join(rule_ids)}",
                        },
                        timestamp=now_int,
                    )
                else:
                    eng.governance.log_governance_denial(
                        agent_id,
                        "RECONSOLIDATE",
                        f"SECRET_BLOCKED:{','.join(rule_ids)}",
                        target_id=target_episode_id,
                    )
                raise SecretDetectedError(
                    f"Rekonsolidierung blockiert: Secret erkannt ({', '.join(rule_ids)} in {', '.join(fields)}).",
                    rule_ids=rule_ids,
                    fields=fields,
                )

        new_sdr = eng.encoder.encode(
            text=eff_text, symbols=new_symbols, triples=eff_triples, context=eff_ctx
        )

        ep_neighbors = eng.index.query(
            new_sdr.active_bits,
            top_k=10,
            min_overlap=max(2, min(eng.config.min_candidate_overlap, len(new_sdr.active_bits) // 3)),
            record_type=RecordType.EPISODIC,
        )
        neighbor_bits_map: dict[str, tuple[int, ...]] = {}
        for cand in ep_neighbors:
            if cand.record_id == target_episode_id:
                continue
            nb = eng.index.get_active_bits(RecordType.EPISODIC, cand.record_id)
            if nb is not None:
                neighbor_bits_map[cand.record_id] = nb

        context_salt = (
            f"{eff_ctx.timestamp}|{eff_ctx.location or ''}|"
            f"{eff_ctx.session_id or ''}|{eff_ctx.agent_id or ''}"
        )
        new_dg_bits, _ = eng.hippocampus.separate_pattern(
            episode_id=target_episode_id,
            raw_sdr=new_sdr,
            neighbor_bits_map=neighbor_bits_map,
            context_salt=context_salt,
        )

        old_ca3_bits = [int(b) for b in json.loads(row["ca3_seed"])]
        triples_json_list = [t.model_dump(mode="json") for t in eff_triples]
        ctx_json_dict = eff_ctx.model_dump(mode="json")
        new_hash = compute_episode_content_hash(
            episode_id=target_episode_id,
            sdr_blob=new_sdr.sdr_blob,
            canonical_triples=triples_json_list,
            agent_id=agent_id,
            trust_bucket=new_trust,
            created_at=original_created_at,
            context_meta=ctx_json_dict,
            algorithm=eng.config.quantum.hash_algorithm,
        )
        new_phasor_blob = eng.ingestion.compute_phasor_blob(eff_triples)

        updated_node_ids: list[str] = []
        resolved_conflicts: list[str] = []

        def _apply_reconsolidate(tx: WriteTransactionContext) -> None:
            nonlocal resolved_conflicts
            if old_ca3_bits:
                eng.hippocampus.remove_episode_weights(
                    tx=tx,
                    episode_id=target_episode_id,
                    ca3_bits=old_ca3_bits,
                    trust_weight=existing_trust.default_ca3_weight,
                )
            eng.hippocampus.record_episode_weights(
                tx=tx,
                episode_id=target_episode_id,
                ca3_bits=new_dg_bits,
                trust_weight=new_trust.default_ca3_weight,
            )

            tx.conn.execute(
                """
                UPDATE episodic_traces
                SET agent_id = ?, sdr_blob = ?, active_bits_json = ?,
                    context_meta_json = ?, canonical_triples = ?, raw_summary_ref = ?,
                    trust_bucket = ?, is_labilized = 0, content_hash = ?, updated_at = ?,
                    phasor_angles_blob = ?
                WHERE episode_id = ?
                """,
                (
                    agent_id,
                    new_sdr.sdr_blob,
                    json.dumps(list(new_sdr.active_bits)),
                    canonical_json(ctx_json_dict),
                    canonical_json(triples_json_list),
                    eff_text,
                    new_trust.value,
                    new_hash,
                    now_int,
                    new_phasor_blob,
                    target_episode_id,
                ),
            )
            tx.conn.execute(
                "UPDATE hippocampal_indices SET dg_separated_bits = ?, ca3_attractor_seed = ? WHERE episode_id = ?",
                (json.dumps(list(new_dg_bits)), json.dumps(list(new_dg_bits)), target_episode_id),
            )

            recon_now_iso = eng.now_iso(now_float)
            soft_del = None if eng.config.preset.keep_invalidated_history else recon_now_iso
            ep_scope = ScopeContext(
                tenant_id=str(row["tenant_id"] or "default"),
                project_id=str(row["project_id"] or "default"),
                user_id=str(row["user_id"] or "default"),
                agent_id=agent_id,
            )
            new_temporal_triples = [
                TemporalSemanticTriple.from_semantic_triple(
                    t,
                    source_trace_id=target_episode_id,
                    trust_tier=new_trust.default_ca3_weight,
                    provenance=f"reconsolidate:{agent_id}",
                    valid_from_iso=recon_now_iso,
                    created_at_iso=recon_now_iso,
                    recorded_at_iso=recon_now_iso,
                    status="active",
                )
                for t in eff_triples
            ]
            rep_by_sp = {
                (self._normalize_str(tt.subject), self._normalize_str(tt.predicate)): tt.triple_id
                for tt in new_temporal_triples
                if not tt.negated
            }
            old_tt_rows = tx.conn.execute(
                """
                SELECT triple_id, subject, predicate, object
                FROM temporal_triples
                WHERE source_episode_id = ?
                  AND status = 'active'
                  AND soft_deleted_at_iso IS NULL
                """,
                (target_episode_id,),
            ).fetchall()
            superseded_objs: set[str] = set()
            for old_tt in old_tt_rows:
                old_sp = (
                    self._normalize_str(str(old_tt["subject"])),
                    self._normalize_str(str(old_tt["predicate"])),
                )
                superseded_objs.add(self._normalize_str(str(old_tt["object"])))
                tx.conn.execute(
                    """
                    UPDATE temporal_triples
                    SET status = 'superseded',
                        valid_to_iso = ?,
                        superseded_at_iso = ?,
                        soft_deleted_at_iso = COALESCE(soft_deleted_at_iso, ?),
                        superseded_by_id = ?
                    WHERE triple_id = ?
                    """,
                    (
                        recon_now_iso,
                        recon_now_iso,
                        soft_del,
                        rep_by_sp.get(old_sp),
                        str(old_tt["triple_id"]),
                    ),
                )
            for old_obj_norm in superseded_objs:
                tx.conn.execute(
                    """
                    UPDATE temporal_triples
                    SET status = 'superseded',
                        valid_to_iso = ?,
                        superseded_at_iso = ?,
                        soft_deleted_at_iso = COALESCE(soft_deleted_at_iso, ?)
                    WHERE source_episode_id = ?
                      AND status = 'active'
                      AND soft_deleted_at_iso IS NULL
                      AND LOWER(subject) = LOWER(?)
                      AND LOWER(object) = ?
                    """,
                    (
                        recon_now_iso,
                        recon_now_iso,
                        soft_del,
                        target_episode_id,
                        target_episode_id,
                        old_obj_norm,
                    ),
                )
            if new_temporal_triples:
                eng._persist_temporal_triples(
                    tx=tx,
                    episode_id=target_episode_id,
                    triples=new_temporal_triples,
                    now_iso=recon_now_iso,
                    now_int=now_int,
                    allow_supersede=False,
                    scope=ep_scope,
                )

            affected_node_rows = tx.conn.execute(
                "SELECT node_id FROM semantic_node_provenance WHERE episode_id = ?",
                (target_episode_id,),
            ).fetchall()
            affected_edge_rows = tx.conn.execute(
                "SELECT edge_id FROM semantic_edge_provenance WHERE episode_id = ?",
                (target_episode_id,),
            ).fetchall()

            for erow in affected_edge_rows:
                eid = str(erow["edge_id"])
                tx.conn.execute(
                    "DELETE FROM semantic_edge_provenance WHERE edge_id = ? AND episode_id = ?",
                    (eid, target_episode_id),
                )
                rem_eps = [
                    str(r["episode_id"])
                    for r in tx.conn.execute(
                        "SELECT episode_id FROM semantic_edge_provenance WHERE edge_id = ?", (eid,)
                    ).fetchall()
                ]
                if not rem_eps:
                    tx.conn.execute("DELETE FROM semantic_edges WHERE edge_id = ?", (eid,))
                    tx.after_commit(lambda edge_id=eid: eng.semantic_memory.remove_edge(edge_id))
                else:
                    tx.conn.execute(
                        "UPDATE semantic_edges SET support_episode_ids = ? WHERE edge_id = ?",
                        (canonical_json(sorted(rem_eps)), eid),
                    )
                    existing_edge = eng.semantic_memory.get_edge(eid)
                    if existing_edge is not None:
                        updated_e = SemanticEdgeRecord(
                            edge_id=existing_edge.edge_id,
                            source_node_id=existing_edge.source_node_id,
                            target_node_id=existing_edge.target_node_id,
                            relation_type=existing_edge.relation_type,
                            weight=existing_edge.weight,
                            trust_bucket=existing_edge.trust_bucket,
                            support_episode_ids=tuple(sorted(rem_eps)),
                            retention_score=existing_edge.retention_score,
                            is_protected=existing_edge.is_protected,
                        )
                        tx.after_commit(lambda e=updated_e: eng.semantic_memory.upsert_edge(e))

            staged_nodes = {n.node_id: n for n in eng.semantic_memory.list_nodes()}
            for nrow in affected_node_rows:
                nid = str(nrow["node_id"])
                node = staged_nodes.get(nid)
                if node is None:
                    continue
                kept_triples = []
                for tr in node.canonical_triples:
                    rem_src = tuple(ep for ep in tr.source_episode_ids if ep != target_episode_id)
                    if rem_src:
                        kept_triples.append(
                            SemanticTriple(
                                subject=tr.subject,
                                predicate=tr.predicate,
                                object=tr.object,
                                source_episode_ids=rem_src,
                                confidence=tr.confidence,
                            )
                        )
                matches_node = any(
                    self._normalize_str(t.subject) == self._normalize_str(node.label)
                    or self._normalize_str(t.object) == self._normalize_str(node.label)
                    for t in eff_triples
                )
                if matches_node:
                    for t in eff_triples:
                        if self._normalize_str(t.subject) == self._normalize_str(node.label):
                            kept_triples.append(t)
                    sdr_map = eng.consolidation.load_active_episode_sdr_map(
                        tx.conn, node.support_episode_ids
                    )
                    sdr_map[target_episode_id] = (new_sdr.active_bits, new_trust.default_ca3_weight)
                    weighted = [sdr_map[eid] for eid in node.support_episode_ids if eid in sdr_map]
                    new_proto = (
                        compute_consensus_prototype(weighted, eng.config)
                        if weighted
                        else new_sdr.active_bits
                    )
                    upd_node = SemanticNodeRecord(
                        node_id=node.node_id,
                        label=node.label,
                        prototype_bits=new_proto,
                        canonical_triples=tuple(kept_triples),
                        trust_bucket=new_trust if new_trust.rank >= node.trust_bucket.rank else node.trust_bucket,
                        support_count=node.support_count,
                        support_episode_ids=node.support_episode_ids,
                        is_protected=node.is_protected,
                        retention_score=node.retention_score,
                        updated_at=now_int,
                    )
                    eng.consolidation.persist_semantic_node(tx, upd_node)
                    staged_nodes[nid] = upd_node
                    updated_node_ids.append(nid)
                else:
                    tx.conn.execute(
                        "DELETE FROM semantic_node_provenance WHERE node_id = ? AND episode_id = ?",
                        (nid, target_episode_id),
                    )
                    rem_eps = tuple(sorted(ep for ep in node.support_episode_ids if ep != target_episode_id))
                    if not rem_eps:
                        tx.conn.execute("DELETE FROM semantic_nodes WHERE node_id = ?", (nid,))
                        staged_nodes.pop(nid, None)
                        tx.after_commit(lambda node_id=nid: eng.semantic_memory.remove_node(node_id))
                        tx.after_commit(lambda node_id=nid: eng.index.remove(RecordType.SEMANTIC, node_id))
                    else:
                        sdr_map = eng.consolidation.load_active_episode_sdr_map(tx.conn, rem_eps)
                        weighted = [sdr_map[eid] for eid in rem_eps if eid in sdr_map]
                        new_proto = compute_consensus_prototype(weighted, eng.config)
                        upd_node = SemanticNodeRecord(
                            node_id=node.node_id,
                            label=node.label,
                            prototype_bits=new_proto,
                            canonical_triples=tuple(kept_triples),
                            trust_bucket=node.trust_bucket,
                            support_count=len(rem_eps),
                            support_episode_ids=rem_eps,
                            is_protected=node.is_protected,
                            retention_score=node.retention_score,
                            updated_at=now_int,
                        )
                        eng.consolidation.persist_semantic_node(tx, upd_node)
                        staged_nodes[nid] = upd_node
                        updated_node_ids.append(nid)

            if affected_node_rows:
                for tr in eff_triples:
                    s_node, _, _ = eng.consolidation.upsert_semantic_node_from_episode(
                        tx=tx,
                        node_label=tr.subject,
                        ep_id=target_episode_id,
                        ep_trust=new_trust,
                        ep_bits=new_sdr.active_bits,
                        triple_to_attach=tr,
                        staged_nodes=staged_nodes,
                        now_int=now_int,
                    )
                    o_node, _, _ = eng.consolidation.upsert_semantic_node_from_episode(
                        tx=tx,
                        node_label=tr.object,
                        ep_id=target_episode_id,
                        ep_trust=new_trust,
                        ep_bits=new_sdr.active_bits,
                        triple_to_attach=None,
                        staged_nodes=staged_nodes,
                        now_int=now_int,
                    )
                    if s_node is not None and o_node is not None:
                        if s_node.node_id not in updated_node_ids:
                            updated_node_ids.append(s_node.node_id)
                        eid = eng.semantic_edge_id(s_node.node_id, tr.predicate, o_node.node_id)
                        new_edge = SemanticEdgeRecord(
                            edge_id=eid,
                            source_node_id=s_node.node_id,
                            target_node_id=o_node.node_id,
                            relation_type=tr.predicate,
                            weight=0.75,
                            trust_bucket=new_trust,
                            support_episode_ids=(target_episode_id,),
                            retention_score=1.0,
                            is_protected=False,
                        )
                        eng.consolidation.persist_semantic_edge(
                            tx, new_edge, add_provenance_ep_ids=(target_episode_id,)
                        )

            if conflict_id is not None:
                c_rows = tx.conn.execute(
                    """
                    SELECT conflict_id FROM conflict_links
                    WHERE resolution_state = 'OPEN'
                      AND (conflict_id = ? OR existing_target_id = ? OR new_episode_id = ?)
                    """,
                    (conflict_id, target_episode_id, target_episode_id),
                ).fetchall()
            else:
                c_rows = tx.conn.execute(
                    """
                    SELECT conflict_id FROM conflict_links
                    WHERE resolution_state = 'OPEN'
                      AND (existing_target_id = ? OR new_episode_id = ?)
                    """,
                    (target_episode_id, target_episode_id),
                ).fetchall()
            resolved_conflicts = [str(cr["conflict_id"]) for cr in c_rows]
            if resolved_conflicts:
                placeholders = ",".join("?" for _ in resolved_conflicts)
                tx.conn.execute(
                    f"UPDATE conflict_links SET resolution_state = 'RECONSOLIDATED' WHERE conflict_id IN ({placeholders})",
                    resolved_conflicts,
                )

            eng.storage.append_audit_log(
                tx.conn,
                agent_id=agent_id,
                operation=AuditOperation.RECONSOLIDATE,
                target_id=target_episode_id,
                details={
                    "new_content_hash": new_hash,
                    "resolved_conflicts": resolved_conflicts,
                    "updated_nodes": updated_node_ids,
                },
                timestamp=now_int,
            )

            tx.after_commit(
                lambda: eng.index.add(RecordType.EPISODIC, target_episode_id, new_sdr.active_bits)
            )
            tx.after_commit(
                lambda: eng.working_memory.put(
                    episode_id=target_episode_id,
                    active_bits=new_sdr.active_bits,
                    triples=tuple(eff_triples),
                    trust_bucket=new_trust,
                    agent_id=agent_id,
                    session_id=eff_ctx.session_id,
                    is_labilized=False,
                )
            )

        if outer_tx is not None:
            with outer_tx.savepoint("reconsolidate_op"):
                _apply_reconsolidate(outer_tx)
        else:
            with eng.storage.write_transaction() as tx:
                _apply_reconsolidate(tx)

        eng.last_activity_ts = now_float
        return ReconsolidateResult(
            episode_id=target_episode_id,
            new_content_hash=new_hash,
            trust_bucket=new_trust,
            conflicts_resolved=tuple(resolved_conflicts),
            semantic_nodes_updated=tuple(updated_node_ids),
        )

    def resolve_conflict(
        self,
        agent_id: str,
        conflict_id: str,
        decision: Literal[
            "keep_existing_quarantine_new",
            "accept_new_reconsolidate",
            "keep_both_separate",
        ],
        confirmed_triples: Sequence[SemanticTriple] | None = None,
    ) -> ConflictResolutionResult:
        eng = self._engine
        if not eng.is_initialized:
            eng.initialize(hydrate=True)
        with eng.storage._write_lock:
            eng.sync_if_stale()
            policy = eng.governance.get_agent_policy(agent_id)
            if (
                policy is None
                or policy.is_quarantined
                or (not policy.can_reconsolidate and policy.max_trust_bucket is not TrustBucket.SYSTEM_UI)
            ):
                eng.governance.log_governance_denial(
                    agent_id,
                    "RESOLVE_CONFLICT",
                    f"GOVERNANCE_DENIED:{conflict_id}",
                    target_id=conflict_id,
                )
                raise GovernanceDeniedError(
                    f"Agent {agent_id!r} besitzt keine Berechtigung zur Konfliktauflösung."
                )
            return self._resolve_conflict_locked(
                agent_id=agent_id,
                policy=policy,
                conflict_id=conflict_id,
                decision=decision,
                confirmed_triples=confirmed_triples,
            )

    def _resolve_conflict_locked(
        self,
        *,
        agent_id: str,
        policy: Any,
        conflict_id: str,
        decision: Literal[
            "keep_existing_quarantine_new",
            "accept_new_reconsolidate",
            "keep_both_separate",
        ],
        confirmed_triples: Sequence[SemanticTriple] | None = None,
    ) -> ConflictResolutionResult:
        eng = self._engine
        with eng.storage.read_connection() as rconn:
            crow = rconn.execute(
                """
                SELECT conflict_id, new_episode_id, existing_target_id, conflict_reason, resolution_state
                FROM conflict_links
                WHERE conflict_id = ?
                """,
                (conflict_id,),
            ).fetchone()
            if crow is None:
                raise EpisodeNotFoundError(f"Konflikt {conflict_id!r} nicht gefunden.")

            new_ep_id = str(crow["new_episode_id"])
            existing_target_id = str(crow["existing_target_id"])
            new_ep_row = rconn.execute(
                """
                SELECT e.trust_bucket, e.raw_summary_ref, e.context_meta_json, e.canonical_triples,
                       e.sdr_blob, COALESCE(h.ca3_attractor_seed, '[]') AS ca3_seed
                FROM episodic_traces e
                LEFT JOIN hippocampal_indices h ON h.episode_id = e.episode_id
                WHERE e.episode_id = ?
                """,
                (new_ep_id,),
            ).fetchone()
            ex_ep_row = rconn.execute(
                "SELECT episode_id, trust_bucket, status FROM episodic_traces WHERE episode_id = ?",
                (existing_target_id,),
            ).fetchone()

        now_float = eng.now_ts()
        now_int = int(now_float)

        if decision == "keep_existing_quarantine_new":
            with eng.storage.write_transaction() as tx:
                tx.conn.execute(
                    "UPDATE episodic_traces SET status = 'QUARANTINED', updated_at = ? WHERE episode_id = ?",
                    (now_int, new_ep_id),
                )
                tx.conn.execute(
                    "UPDATE temporal_triples SET status = 'quarantined' WHERE source_episode_id = ?",
                    (new_ep_id,),
                )
                tx.conn.execute(
                    "UPDATE hippocampal_indices SET replay_priority = 0.0 WHERE episode_id = ?",
                    (new_ep_id,),
                )
                tx.conn.execute(
                    "UPDATE conflict_links SET resolution_state = 'REJECTED' WHERE conflict_id = ?",
                    (conflict_id,),
                )
                if new_ep_row is not None:
                    ca3_bits = [int(b) for b in json.loads(new_ep_row["ca3_seed"])]
                    tb = TrustBucket(new_ep_row["trust_bucket"])
                    if ca3_bits:
                        eng.hippocampus.remove_episode_weights(
                            tx=tx, episode_id=new_ep_id, ca3_bits=ca3_bits, trust_weight=tb.default_ca3_weight
                        )

                affected_ids = [
                    str(r["triple_id"])
                    for r in tx.conn.execute(
                        "SELECT triple_id FROM temporal_triples WHERE source_episode_id = ?",
                        (new_ep_id,),
                    ).fetchall()
                ]
                audit_id = eng.storage.append_audit_log(
                    tx.conn,
                    agent_id=agent_id,
                    operation=AuditOperation.RECONSOLIDATE,
                    target_id=conflict_id,
                    details={
                        "decision": decision,
                        "quarantined_episode_id": new_ep_id,
                        "existing_target_id": existing_target_id,
                    },
                    timestamp=now_int,
                )
                tx.after_commit(lambda eid=new_ep_id: eng.index.remove(RecordType.EPISODIC, eid))
                tx.after_commit(lambda eid=new_ep_id: eng.working_memory.evict(eid))
                if (
                    eng.config.quantum.use_sdr_margin_guard
                    and eng.margin_guard is not None
                    and new_ep_row is not None
                ):
                    neg_bits = unpack_bits(bytes(new_ep_row["sdr_blob"]), eng.config.total_bits)
                    guard_ref = eng.margin_guard
                    tx.after_commit(lambda g=guard_ref, b=neg_bits: g.update(b, -1))

            return ConflictResolutionResult(
                conflict_id=conflict_id,
                decision=decision,
                resolution_state=ConflictResolutionState.REJECTED,
                quarantined_episode_id=new_ep_id,
                affected_triple_ids=tuple(affected_ids),
                audit_log_id=audit_id,
            )

        if decision == "accept_new_reconsolidate":
            if not policy.can_reconsolidate:
                eng.governance.log_governance_denial(
                    agent_id, "RESOLVE_CONFLICT", "RECONSOLIDATE_DISABLED", target_id=conflict_id
                )
                raise GovernanceDeniedError(
                    f"Agent {agent_id!r} besitzt keine Rekonsolidierungs-Berechtigung."
                )

            if confirmed_triples is not None:
                eff_triples = list(confirmed_triples)
            elif new_ep_row is not None:
                eff_triples = [
                    SemanticTriple.model_validate(item)
                    for item in json.loads(new_ep_row["canonical_triples"])
                ]
            else:
                eff_triples = []

            eff_text = new_ep_row["raw_summary_ref"] if new_ep_row is not None else None
            eff_ctx = (
                ContextMetadata.model_validate(json.loads(new_ep_row["context_meta_json"]))
                if new_ep_row is not None
                else None
            )

            if ex_ep_row is not None:
                with (
                    eng.storage.write_transaction() as tx,
                    tx.savepoint("resolve_conflict_accept"),
                ):
                    recons = eng.reconsolidate(
                        agent_id=agent_id,
                        target_episode_id=existing_target_id,
                        new_triples=eff_triples,
                        new_text=eff_text,
                        new_context=eff_ctx,
                        conflict_id=conflict_id,
                        tx=tx,
                    )
                    tx.conn.execute(
                        "UPDATE episodic_traces SET version = version + 1, updated_at = ? WHERE episode_id = ?",
                        (now_int, existing_target_id),
                    )
                    active_tt_rows = tx.conn.execute(
                        "SELECT triple_id FROM temporal_triples WHERE source_episode_id = ? AND status = 'active'",
                        (existing_target_id,),
                    ).fetchall()
                    affected_ids = tuple(str(r["triple_id"]) for r in active_tt_rows)
                    audit_id = eng.storage.append_audit_log(
                        tx.conn,
                        agent_id=agent_id,
                        operation=AuditOperation.RECONSOLIDATE,
                        target_id=conflict_id,
                        details={
                            "decision": decision,
                            "reconsolidated_target_id": existing_target_id,
                            "new_content_hash": recons.new_content_hash,
                        },
                        timestamp=now_int,
                    )

                return ConflictResolutionResult(
                    conflict_id=conflict_id,
                    decision=decision,
                    resolution_state=ConflictResolutionState.RECONSOLIDATED,
                    reconsolidated_target_id=existing_target_id,
                    affected_triple_ids=affected_ids,
                    audit_log_id=audit_id,
                )

            sem_node = eng.semantic_memory.get_node(existing_target_id)
            if sem_node is None:
                raise EpisodeNotFoundError(f"Konflikt-Ziel {existing_target_id!r} nicht gefunden.")
            if not policy.max_trust_bucket.can_override(sem_node.trust_bucket) or (
                (sem_node.is_protected or sem_node.trust_bucket is TrustBucket.TRUSTED_INTERNAL)
                and policy.max_trust_bucket is not TrustBucket.TRUSTED_INTERNAL
            ):
                eng.governance.log_governance_denial(
                    agent_id,
                    "RESOLVE_CONFLICT",
                    f"TRUST_TOO_LOW:{policy.max_trust_bucket.value}",
                    target_id=existing_target_id,
                )
                raise GovernanceDeniedError(
                    f"Agent {agent_id!r} darf SemanticNode {existing_target_id!r} nicht überschreiben."
                )

            new_sdr = eng.encoder.encode(text=eff_text, triples=eff_triples, context=eff_ctx)
            merged_support_eps = tuple(sorted(set([*sem_node.support_episode_ids, new_ep_id])))
            upd_node = SemanticNodeRecord(
                node_id=sem_node.node_id,
                label=sem_node.label,
                prototype_bits=new_sdr.active_bits if new_sdr.active_bits else sem_node.prototype_bits,
                canonical_triples=tuple(eff_triples),
                trust_bucket=policy.max_trust_bucket,
                support_count=len(merged_support_eps),
                support_episode_ids=merged_support_eps,
                is_protected=sem_node.is_protected,
                retention_score=sem_node.retention_score,
                updated_at=now_int,
            )
            with eng.storage.write_transaction() as tx:
                eng.consolidation.persist_semantic_node(
                    tx, upd_node, add_provenance_ep_ids=(new_ep_id,)
                )
                tx.conn.execute(
                    "UPDATE conflict_links SET resolution_state = 'RECONSOLIDATED' WHERE conflict_id = ?",
                    (conflict_id,),
                )
                audit_id = eng.storage.append_audit_log(
                    tx.conn,
                    agent_id=agent_id,
                    operation=AuditOperation.RECONSOLIDATE,
                    target_id=conflict_id,
                    details={
                        "decision": decision,
                        "reconsolidated_target_id": existing_target_id,
                        "target_type": "semantic",
                    },
                    timestamp=now_int,
                )

            return ConflictResolutionResult(
                conflict_id=conflict_id,
                decision=decision,
                resolution_state=ConflictResolutionState.RECONSOLIDATED,
                reconsolidated_target_id=existing_target_id,
                audit_log_id=audit_id,
            )

        with eng.storage.write_transaction() as tx:
            tx.conn.execute(
                "UPDATE conflict_links SET resolution_state = 'RECONSOLIDATED' WHERE conflict_id = ?",
                (conflict_id,),
            )
            audit_id = eng.storage.append_audit_log(
                tx.conn,
                agent_id=agent_id,
                operation=AuditOperation.RECONSOLIDATE,
                target_id=conflict_id,
                details={
                    "decision": decision,
                    "kept_separate": [new_ep_id, existing_target_id],
                },
                timestamp=now_int,
            )

        return ConflictResolutionResult(
            conflict_id=conflict_id,
            decision=decision,
            resolution_state=ConflictResolutionState.RECONSOLIDATED,
            audit_log_id=audit_id,
        )

    def list_hypotheses(
        self, status: str | None = "hypothesis", limit: int = 100
    ) -> list[TemporalSemanticTriple]:
        eng = self._engine
        eng.ensure_ready()
        with eng.storage.read_connection(consistent_snapshot=True) as rconn:
            if status is not None:
                rows = rconn.execute(
                    """
                    SELECT triple_id, subject, predicate, object, tags_json, functional, negated,
                           created_at_iso, last_verified_iso, valid_from_iso, valid_to_iso,
                           expires_at_iso, soft_deleted_at_iso, trust_tier, provenance,
                           source_episode_id, superseded_by_id, status
                    FROM temporal_triples
                    WHERE status = ? AND soft_deleted_at_iso IS NULL
                    ORDER BY created_at_iso DESC LIMIT ?
                    """,
                    (status, limit),
                ).fetchall()
            else:
                rows = rconn.execute(
                    """
                    SELECT triple_id, subject, predicate, object, tags_json, functional, negated,
                           created_at_iso, last_verified_iso, valid_from_iso, valid_to_iso,
                           expires_at_iso, soft_deleted_at_iso, trust_tier, provenance,
                           source_episode_id, superseded_by_id, status
                    FROM temporal_triples
                    WHERE status = 'hypothesis' OR provenance LIKE 'sleep-rem:%'
                    ORDER BY created_at_iso DESC LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            return [
                TemporalSemanticTriple(
                    triple_id=str(r["triple_id"]),
                    subject=str(r["subject"]),
                    predicate=str(r["predicate"]),
                    obj=str(r["object"]),
                    tags=tuple(str(x) for x in json.loads(r["tags_json"])),
                    functional=bool(r["functional"]),
                    negated=bool(r["negated"]),
                    created_at_iso=str(r["created_at_iso"]),
                    last_verified_iso=str(r["last_verified_iso"]),
                    valid_from_iso=str(r["valid_from_iso"]),
                    valid_to_iso=r["valid_to_iso"],
                    expires_at_iso=r["expires_at_iso"],
                    soft_deleted_at_iso=r["soft_deleted_at_iso"],
                    trust_tier=float(r["trust_tier"]),
                    provenance=str(r["provenance"]),
                    source_trace_id=str(r["source_episode_id"]),
                    superseded_by_id=r["superseded_by_id"],
                    status=str(r["status"]),  # type: ignore[arg-type]
                )
                for r in rows
            ]

    def approve_hypothesis(
        self,
        agent_id: str,
        triple_id: str,
        approve: bool = True,
    ) -> TemporalSemanticTriple:
        eng = self._engine
        if not eng.is_initialized:
            eng.initialize(hydrate=True)

        with eng.storage._write_lock:
            eng.sync_if_stale()
            policy = eng.governance.get_agent_policy(agent_id)
            if (
                policy is None
                or policy.is_quarantined
                or (
                    not policy.can_reconsolidate
                    and policy.max_trust_bucket.rank < TrustBucket.TRUSTED_INTERNAL.rank
                )
            ):
                eng.governance.log_governance_denial(
                    agent_id,
                    "APPROVE_HYPOTHESIS",
                    f"INSUFFICIENT_PRIVILEGES:{triple_id}",
                    target_id=triple_id,
                )
                raise GovernanceDeniedError(
                    f"Agent {agent_id!r} besitzt keine Supervisor-Berechtigung zur Hypothesen-Freigabe."
                )

            now_float = eng.now_ts()
            now_int = int(now_float)
            now_iso = eng.now_iso(now_float)

            with eng.storage.write_transaction() as tx:
                row = tx.conn.execute(
                    """
                    SELECT triple_id, subject, predicate, object, tags_json, functional, negated,
                           created_at_iso, last_verified_iso, valid_from_iso, valid_to_iso,
                           expires_at_iso, soft_deleted_at_iso, trust_tier, provenance,
                           source_episode_id, superseded_by_id, status
                    FROM temporal_triples
                    WHERE triple_id = ?
                    """,
                    (triple_id,),
                ).fetchone()
                if row is None:
                    raise EpisodeNotFoundError(f"Hypothese {triple_id!r} nicht gefunden.")

                new_status = "active" if approve else "rejected"
                new_valid_to = None if approve else now_iso
                new_soft_del = None if approve else now_iso
                tx.conn.execute(
                    """
                    UPDATE temporal_triples
                    SET status = ?,
                        last_verified_iso = ?,
                        valid_to_iso = ?,
                        soft_deleted_at_iso = ?
                    WHERE triple_id = ?
                    """,
                    (new_status, now_iso, new_valid_to, new_soft_del, triple_id),
                )

                raw_tags_or_sup = tuple(str(x) for x in json.loads(row["tags_json"]))
                src_ep = str(row["source_episode_id"])
                prov_str = str(row["provenance"])
                real_support_eps: set[str] = {src_ep} if src_ep else set()
                if prov_str.startswith("sleep-rem:") and raw_tags_or_sup:
                    ph = ",".join("?" for _ in raw_tags_or_sup)
                    verified_rows = tx.conn.execute(
                        f"SELECT episode_id FROM episodic_traces WHERE episode_id IN ({ph})",
                        raw_tags_or_sup,
                    ).fetchall()
                    for vrow in verified_rows:
                        real_support_eps.add(str(vrow["episode_id"]))
                support_ep_tuple = tuple(sorted(real_support_eps))

                res_triple = TemporalSemanticTriple(
                    triple_id=str(row["triple_id"]),
                    subject=str(row["subject"]),
                    predicate=str(row["predicate"]),
                    obj=str(row["object"]),
                    tags=raw_tags_or_sup,
                    functional=bool(row["functional"]),
                    negated=bool(row["negated"]),
                    created_at_iso=str(row["created_at_iso"]),
                    last_verified_iso=now_iso,
                    valid_from_iso=str(row["valid_from_iso"]),
                    valid_to_iso=new_valid_to,
                    expires_at_iso=row["expires_at_iso"],
                    soft_deleted_at_iso=new_soft_del,
                    trust_tier=float(row["trust_tier"]),
                    provenance=prov_str,
                    source_trace_id=src_ep,
                    superseded_by_id=row["superseded_by_id"],
                    status=new_status,  # type: ignore[arg-type]
                )

                if approve:
                    sem_triple = res_triple.to_semantic_triple()
                    sem_sdr = eng.encoder.encode(
                        text=f"{sem_triple.subject} {sem_triple.predicate} {sem_triple.object}",
                        triples=[sem_triple],
                    )
                    staged_nodes = {n.node_id: n for n in eng.semantic_memory.list_nodes()}
                    subj_node, _, _ = eng.consolidation.upsert_semantic_node_from_episode(
                        tx=tx,
                        node_label=sem_triple.subject,
                        ep_id=src_ep,
                        ep_trust=policy.max_trust_bucket,
                        ep_bits=sem_sdr.active_bits,
                        triple_to_attach=sem_triple,
                        staged_nodes=staged_nodes,
                        now_int=now_int,
                    )
                    obj_node, _, _ = eng.consolidation.upsert_semantic_node_from_episode(
                        tx=tx,
                        node_label=sem_triple.object,
                        ep_id=src_ep,
                        ep_trust=policy.max_trust_bucket,
                        ep_bits=sem_sdr.active_bits,
                        triple_to_attach=None,
                        staged_nodes=staged_nodes,
                        now_int=now_int,
                    )
                    if subj_node is not None and obj_node is not None:
                        eid = eng.semantic_edge_id(subj_node.node_id, sem_triple.predicate, obj_node.node_id)
                        edge = SemanticEdgeRecord(
                            edge_id=eid,
                            source_node_id=subj_node.node_id,
                            target_node_id=obj_node.node_id,
                            relation_type=sem_triple.predicate,
                            weight=0.75,
                            trust_bucket=policy.max_trust_bucket,
                            support_episode_ids=support_ep_tuple,
                            retention_score=1.0,
                            is_protected=False,
                        )
                        eng.consolidation.persist_semantic_edge(
                            tx, edge, add_provenance_ep_ids=support_ep_tuple
                        )

                eng.storage.append_audit_log(
                    tx.conn,
                    agent_id=agent_id,
                    operation=AuditOperation.RECONSOLIDATE,
                    target_id=triple_id,
                    details={
                        "hypothesis_approved": approve,
                        "status": new_status,
                        "support_episode_ids": list(support_ep_tuple),
                    },
                    timestamp=now_int,
                )

            return res_triple
