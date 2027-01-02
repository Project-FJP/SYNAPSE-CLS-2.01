from __future__ import annotations

import json
import re
import uuid
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from synapse_cls.core.errors import DuplicateEpisodeError, SecretDetectedError
from synapse_cls.core.partition_manager import ScopePartition
from synapse_cls.core.sanitizer import (
    detect_secrets,
    redact_pii_text,
    redact_symbols_pii,
    redact_triples_pii,
)
from synapse_cls.core.scope import ScopeContext, resolve_scope
from synapse_cls.core.services.corrections import current_triples, superseded_ids
from synapse_cls.core.storage import WriteTransactionContext
from synapse_cls.core.temporal_models import (
    AgentRolePreset,
    TemporalSemanticTriple,
    iso_after_seconds,
    map_role_preset_to_trust,
    normalize_iso_utc,
    parse_iso_ms,
)
from synapse_cls.models import (
    AuditOperation,
    ConflictLink,
    ConflictResolutionState,
    ContextMetadata,
    EpisodeStatus,
    RecordType,
    RememberResult,
    SemanticTriple,
    TrustBucket,
    canonical_json,
    compute_episode_content_hash,
)

if TYPE_CHECKING:
    from synapse_cls.core.engine import SynapseEngine

_KV_PAIR_RE = re.compile(r"\b([a-zA-Z0-9_\-]{1,32}):([a-zA-Z0-9_\-\./@]{1,64})\b")
_SUBJECT_HINT_RE = re.compile(r"\b([A-Z][a-zA-Z0-9_\-]{2,})\b")


class IngestionService:
    """Stufe 1: Kodierung, Predictive-Coding-Gate, Pattern-Separation & Konflikterkennung."""

    def __init__(self, engine: SynapseEngine) -> None:
        self._engine = engine

    @staticmethod
    def normalize_str(value: str) -> str:
        return " ".join(value.strip().lower().split())

    def compute_phasor_blob(self, triples: Sequence[SemanticTriple]) -> bytes | None:
        if (
            not self._engine.config.quantum.use_phasor_binding
            or self._engine.phasor_space is None
            or not triples
        ):
            return None
        primary = triples[0]
        phasor = self._engine.phasor_space.encode_triple(
            primary.subject, primary.predicate, primary.object
        )
        return self._engine.phasor_space.to_phase_angles(phasor)

    def derive_triples(
        self,
        episode_id: str,
        text: str | None,
        symbols: Sequence[str] | Mapping[str, Any] | None,
        explicit_triples: Sequence[SemanticTriple] | None,
    ) -> list[SemanticTriple]:
        if explicit_triples is not None:
            return [
                SemanticTriple(
                    subject=t.subject,
                    predicate=t.predicate,
                    object=t.object,
                    source_episode_ids=t.source_episode_ids or (episode_id,),
                    confidence=t.confidence,
                )
                for t in explicit_triples
            ]

        derived: list[SemanticTriple] = []
        subject_hint = episode_id
        if text:
            m = _SUBJECT_HINT_RE.search(text)
            if m:
                subject_hint = m.group(1)

        kv_pairs: list[tuple[str, str]] = []
        if isinstance(symbols, Mapping):
            kv_pairs.extend((str(k), str(v)) for k, v in symbols.items())
        elif symbols is not None:
            for item in symbols:
                if ":" in item:
                    k, v = item.split(":", 1)
                    kv_pairs.append((k, v))

        if text:
            for k, v in _KV_PAIR_RE.findall(text):
                if k.lower() != "tag":
                    kv_pairs.append((k, v))

        seen: set[tuple[str, str, str]] = set()
        for k, v in kv_pairs:
            k_norm = k.strip()
            v_norm = v.strip()
            if not k_norm or not v_norm:
                continue
            key = (subject_hint.lower(), k_norm.lower(), v_norm.lower())
            if key not in seen:
                seen.add(key)
                derived.append(
                    SemanticTriple(
                        subject=subject_hint,
                        predicate=k_norm,
                        object=v_norm,
                        source_episode_ids=(episode_id,),
                        confidence=1.0,
                    )
                )
        return derived

    def detect_conflicts(
        self,
        episode_id: str,
        sdr_bits: tuple[int, ...],
        symbol_bits: tuple[int, ...],
        new_triples: Sequence[SemanticTriple],
        created_at: int,
        *,
        scope: ScopeContext | None = None,
        partition: ScopePartition | None = None,
        corrects: str | None = None,
    ) -> list[ConflictLink]:
        if not new_triples:
            return []
        probe = symbol_bits if len(symbol_bits) >= 2 else sdr_bits
        if not probe:
            return []

        eff_scope = resolve_scope(scope)
        eff_part = partition or self._engine.get_partition(eff_scope)
        candidates = eff_part.index.query(probe, top_k=20, min_overlap=min(2, len(probe)))
        if not candidates:
            return []

        ep_ids = [c.record_id for c in candidates if c.record_type is RecordType.EPISODIC]
        sem_ids = [c.record_id for c in candidates if c.record_type is RecordType.SEMANTIC]
        target_records: list[tuple[str, TrustBucket, list[SemanticTriple], bytes | None]] = []
        # Was schon korrigiert ist oder gerade korrigiert wird, darf der neuen Notiz widersprechen.
        with self._engine.storage.read_connection() as rconn:
            outdated = superseded_ids(rconn, eff_scope)
        if corrects is not None:
            outdated.add(corrects)
        ep_ids = [ep_id for ep_id in ep_ids if ep_id not in outdated]

        if ep_ids:
            placeholders = ",".join("?" for _ in ep_ids)
            with self._engine.storage.read_connection() as rconn:
                rows = rconn.execute(
                    f"""
                    SELECT episode_id, trust_bucket, canonical_triples, phasor_angles_blob
                    FROM episodic_traces
                    WHERE status = 'ACTIVE'
                      AND tenant_id = ?
                      AND project_id = ?
                      AND episode_id IN ({placeholders})
                    """,
                    [eff_scope.tenant_id, eff_scope.project_id, *ep_ids],
                ).fetchall()
                for row in rows:
                    tb = TrustBucket(row["trust_bucket"])
                    if tb.rank < TrustBucket.VERIFIED_AGENT.rank:
                        continue
                    t_list = [
                        SemanticTriple.model_validate(item)
                        for item in json.loads(row["canonical_triples"])
                    ]
                    raw_blob = row["phasor_angles_blob"]
                    target_records.append(
                        (
                            str(row["episode_id"]),
                            tb,
                            t_list,
                            bytes(raw_blob) if raw_blob is not None else None,
                        )
                    )

        for nid in sem_ids:
            node = eff_part.semantic_memory.get_node(nid)
            if node is not None and node.trust_bucket.rank >= TrustBucket.VERIFIED_AGENT.rank:
                target_records.append(
                    (node.node_id, node.trust_bucket, list(current_triples(node, outdated)), None)
                )

        new_sp_map: dict[tuple[str, str], str] = {
            (self.normalize_str(t.subject), self.normalize_str(t.predicate)): self.normalize_str(
                t.object
            )
            for t in new_triples
        }
        phasor_space = self._engine.phasor_space
        use_phasor = self._engine.config.quantum.use_phasor_binding and phasor_space is not None

        conflicts: list[ConflictLink] = []
        flagged_targets: set[str] = set()
        flagged_ep_ids: set[str] = set()
        seen_symbol_contradictions: set[tuple[str, str, str, str]] = set()
        seen_phasor_inversions: set[tuple[str, str, str, str, str, str]] = set()
        ep_id_set = set(ep_ids)
        for target_id, _tb, existing_triples, ex_phasor_blob in target_records:
            if target_id == episode_id or target_id in flagged_targets:
                continue
            is_episodic_target = target_id in ep_id_set
            for ex in existing_triples:
                if not is_episodic_target and any(src in flagged_ep_ids for src in ex.source_episode_ids):
                    continue
                sp = (self.normalize_str(ex.subject), self.normalize_str(ex.predicate))
                if sp in new_sp_map:
                    new_obj = new_sp_map[sp]
                    ex_obj_norm = self.normalize_str(ex.object)
                    if new_obj != ex_obj_norm:
                        contra_sig = (sp[0], sp[1], ex_obj_norm, new_obj)
                        if contra_sig in seen_symbol_contradictions:
                            continue
                        seen_symbol_contradictions.add(contra_sig)
                        flagged_targets.add(target_id)
                        if is_episodic_target:
                            flagged_ep_ids.add(target_id)
                        conflicts.append(
                            ConflictLink(
                                conflict_id=f"cfl_{uuid.uuid4().hex[:16]}",
                                new_episode_id=episode_id,
                                existing_target_id=target_id,
                                conflict_reason=f"SYMBOL_CONTRADICTION: {ex.subject}.{ex.predicate}={ex.object} vs {new_obj}",
                                resolution_state=ConflictResolutionState.OPEN,
                                created_at=created_at,
                            )
                        )
                        break

                if use_phasor and phasor_space is not None:
                    ex_s_norm = self.normalize_str(ex.subject)
                    ex_p_norm = self.normalize_str(ex.predicate)
                    ex_o_norm = self.normalize_str(ex.object)
                    for nt in new_triples:
                        nt_s = self.normalize_str(nt.subject)
                        nt_p = self.normalize_str(nt.predicate)
                        nt_o = self.normalize_str(nt.object)
                        if (
                            ex_p_norm == nt_p
                            and ex_s_norm != ex_o_norm
                            and nt_s == ex_o_norm
                            and nt_o == ex_s_norm
                        ):
                            inv_sig = (ex_s_norm, ex_p_norm, ex_o_norm, nt_s, nt_p, nt_o)
                            if inv_sig in seen_phasor_inversions:
                                continue
                            new_ph = phasor_space.encode_triple(nt.subject, nt.predicate, nt.object)
                            if ex_phasor_blob is not None and len(ex_phasor_blob) == phasor_space.dim * 4:
                                ex_ph = phasor_space.from_phase_angles(bytes(ex_phasor_blob))
                            else:
                                ex_ph = phasor_space.encode_triple(ex.subject, ex.predicate, ex.object)
                            new_subj_role = phasor_space.unbind(
                                new_ph, phasor_space.encode_symbol("role:subject")
                            )
                            ex_subj_role = phasor_space.unbind(
                                ex_ph, phasor_space.encode_symbol("role:subject")
                            )
                            role_fid = phasor_space.fidelity_kernel(new_subj_role, ex_subj_role)
                            if role_fid < 0.35:
                                seen_phasor_inversions.add(inv_sig)
                                flagged_targets.add(target_id)
                                if is_episodic_target:
                                    flagged_ep_ids.add(target_id)
                                conflicts.append(
                                    ConflictLink(
                                        conflict_id=f"cfl_{uuid.uuid4().hex[:16]}",
                                        new_episode_id=episode_id,
                                        existing_target_id=target_id,
                                        conflict_reason=(
                                            f"PHASOR_ROLE_INVERSION (fid={role_fid:.3f}): "
                                            f"{ex.subject} {ex.predicate} {ex.object} vs {nt.subject} {nt.predicate} {nt.object}"
                                        ),
                                        resolution_state=ConflictResolutionState.OPEN,
                                        created_at=created_at,
                                    )
                                )
                                break
                    if target_id in flagged_targets:
                        break
        return conflicts

    def persist_temporal_triples(
        self,
        tx: WriteTransactionContext,
        episode_id: str,
        triples: Sequence[TemporalSemanticTriple],
        now_iso: str,
        now_int: int,
        *,
        allow_supersede: bool,
        superseded_hints: Sequence[tuple[str, str, str]] = (),
        scope: ScopeContext | None = None,
    ) -> list[str]:
        eff_scope = resolve_scope(scope)
        superseded_episode_ids: set[str] = set()

        for tt in triples:
            tx.conn.execute(
                """
                INSERT INTO temporal_triples (
                    triple_id, tenant_id, project_id, user_id,
                    subject, predicate, object, tags_json,
                    functional, negated, created_at_iso, recorded_at_iso, last_verified_iso,
                    valid_from_iso, valid_to_iso, superseded_at_iso, expires_at_iso, soft_deleted_at_iso,
                    trust_tier, provenance, source_episode_id, superseded_by_id, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(triple_id) DO UPDATE SET
                    last_verified_iso = excluded.last_verified_iso,
                    valid_to_iso = excluded.valid_to_iso,
                    superseded_at_iso = excluded.superseded_at_iso,
                    soft_deleted_at_iso = excluded.soft_deleted_at_iso,
                    superseded_by_id = excluded.superseded_by_id,
                    status = excluded.status
                """,
                (
                    tt.triple_id,
                    eff_scope.tenant_id,
                    eff_scope.project_id,
                    eff_scope.user_id,
                    tt.subject,
                    tt.predicate,
                    tt.obj,
                    canonical_json(list(tt.tags)),
                    1 if tt.functional else 0,
                    1 if tt.negated else 0,
                    tt.created_at_iso,
                    tt.recorded_at_iso or tt.created_at_iso,
                    tt.last_verified_iso,
                    tt.valid_from_iso,
                    tt.valid_to_iso,
                    None,
                    tt.expires_at_iso,
                    tt.soft_deleted_at_iso,
                    float(tt.trust_tier),
                    tt.provenance,
                    tt.source_trace_id or episode_id,
                    tt.superseded_by_id,
                    tt.status,
                ),
            )

            if (
                allow_supersede
                and self._engine.config.preset.auto_supersede_functional
                and tt.functional
                and not tt.negated
                and tt.status == "active"
            ):
                old_rows = tx.conn.execute(
                    """
                    SELECT triple_id, source_episode_id, trust_tier, object, valid_from_iso
                    FROM temporal_triples
                    WHERE tenant_id = ?
                      AND project_id = ?
                      AND status = 'active'
                      AND soft_deleted_at_iso IS NULL
                      AND triple_id != ?
                      AND LOWER(subject) = LOWER(?)
                      AND LOWER(predicate) = LOWER(?)
                      AND LOWER(object) != LOWER(?)
                      AND trust_tier <= ?
                    """,
                    (
                        eff_scope.tenant_id,
                        eff_scope.project_id,
                        tt.triple_id,
                        tt.subject,
                        tt.predicate,
                        tt.obj,
                        float(tt.trust_tier) + 1e-9,
                    ),
                ).fetchall()
                for old_r in old_rows:
                    old_tid = str(old_r["triple_id"])
                    old_ep = str(old_r["source_episode_id"])
                    old_obj = str(old_r["object"])
                    close_event_iso = tt.valid_from_iso
                    old_vf_raw = old_r["valid_from_iso"]
                    if old_vf_raw:
                        old_vf_ms = parse_iso_ms(str(old_vf_raw))
                        close_ms = parse_iso_ms(close_event_iso)
                        if old_vf_ms is not None and close_ms is not None and old_vf_ms > close_ms:
                            close_event_iso = str(old_vf_raw)
                    soft_del = None if self._engine.config.preset.keep_invalidated_history else now_iso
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
                        (close_event_iso, now_iso, soft_del, tt.triple_id, old_tid),
                    )
                    tx.conn.execute(
                        """
                        UPDATE temporal_triples
                        SET status = 'superseded',
                            valid_to_iso = ?,
                            superseded_at_iso = ?,
                            soft_deleted_at_iso = COALESCE(soft_deleted_at_iso, ?),
                            superseded_by_id = ?
                        WHERE status = 'active'
                          AND tenant_id = ?
                          AND project_id = ?
                          AND soft_deleted_at_iso IS NULL
                          AND source_episode_id = ?
                          AND LOWER(subject) = LOWER(?)
                          AND LOWER(object) = LOWER(?)
                        """,
                        (
                            close_event_iso,
                            now_iso,
                            soft_del,
                            tt.triple_id,
                            eff_scope.tenant_id,
                            eff_scope.project_id,
                            old_ep,
                            old_ep,
                            old_obj,
                        ),
                    )
                    if old_ep != episode_id:
                        superseded_episode_ids.add(old_ep)

        if allow_supersede and superseded_hints:
            by_sp = {(t.subject.casefold(), t.predicate.casefold()): t for t in triples if not t.negated}
            for h_subj, h_pred, h_old_obj in superseded_hints:
                rep = by_sp.get((h_subj.casefold(), h_pred.casefold()))
                rep_id = rep.triple_id if rep is not None else None
                rep_tier = float(rep.trust_tier) if rep is not None else 1.0
                base_close_iso = rep.valid_from_iso if rep is not None else now_iso
                soft_del = None if self._engine.config.preset.keep_invalidated_history else now_iso
                hint_rows = tx.conn.execute(
                    """
                    SELECT triple_id, source_episode_id, valid_from_iso
                    FROM temporal_triples
                    WHERE tenant_id = ?
                      AND project_id = ?
                      AND status = 'active'
                      AND soft_deleted_at_iso IS NULL
                      AND LOWER(subject) = LOWER(?)
                      AND LOWER(predicate) = LOWER(?)
                      AND LOWER(object) = LOWER(?)
                      AND trust_tier <= ?
                      AND source_episode_id != ?
                    """,
                    (
                        eff_scope.tenant_id,
                        eff_scope.project_id,
                        h_subj,
                        h_pred,
                        h_old_obj,
                        rep_tier + 1e-9,
                        episode_id,
                    ),
                ).fetchall()
                for hr in hint_rows:
                    h_old_ep = str(hr["source_episode_id"])
                    close_event_iso = base_close_iso
                    hr_vf_raw = hr["valid_from_iso"]
                    if hr_vf_raw:
                        hr_vf_ms = parse_iso_ms(str(hr_vf_raw))
                        close_ms = parse_iso_ms(close_event_iso)
                        if hr_vf_ms is not None and close_ms is not None and hr_vf_ms > close_ms:
                            close_event_iso = str(hr_vf_raw)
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
                        (close_event_iso, now_iso, soft_del, rep_id, str(hr["triple_id"])),
                    )
                    tx.conn.execute(
                        """
                        UPDATE temporal_triples
                        SET status = 'superseded',
                            valid_to_iso = ?,
                            superseded_at_iso = ?,
                            soft_deleted_at_iso = COALESCE(soft_deleted_at_iso, ?),
                            superseded_by_id = ?
                        WHERE status = 'active'
                          AND tenant_id = ?
                          AND project_id = ?
                          AND soft_deleted_at_iso IS NULL
                          AND source_episode_id = ?
                          AND LOWER(subject) = LOWER(?)
                          AND LOWER(object) = LOWER(?)
                        """,
                        (
                            close_event_iso,
                            now_iso,
                            soft_del,
                            rep_id,
                            eff_scope.tenant_id,
                            eff_scope.project_id,
                            h_old_ep,
                            h_old_ep,
                            h_old_obj,
                        ),
                    )
                    superseded_episode_ids.add(h_old_ep)

        for sup_ep in superseded_episode_ids:
            tx.conn.execute(
                "UPDATE episodic_traces SET version = version + 1, updated_at = ? WHERE episode_id = ?",
                (now_int, sup_ep),
            )
        return sorted(superseded_episode_ids)

    def encode_episode(
        self,
        agent_id: str,
        text: str | None = None,
        symbols: Sequence[str] | Mapping[str, Any] | None = None,
        triples: Sequence[SemanticTriple] | None = None,
        context: ContextMetadata | None = None,
        tags: Sequence[str] | None = None,
        requested_trust: TrustBucket | None = None,
        episode_id: str | None = None,
        raw_summary_ref: str | None = None,
        replay_priority: float = 0.5,
        is_protected: bool = False,
        prev_episode_id: str | None = None,
        auto_extract: bool = True,
        ttl_seconds: float | None = None,
        role_preset: AgentRolePreset | str | None = None,
        scope: ScopeContext | None = None,
        valid_from_iso: str | None = None,
        valid_to_iso: str | None = None,
        redact_pii: bool | None = None,
        corrects: str | None = None,
    ) -> RememberResult:
        corrects = (corrects or "").strip() or None
        if not ((text or "").strip() or (raw_summary_ref or "").strip() or symbols or triples):
            raise ValueError("Nothing to remember: pass the note in 'text' (or 'symbols' / 'triples').")
        eng = self._engine
        norm_valid_from = normalize_iso_utc(valid_from_iso)
        norm_valid_to = normalize_iso_utc(valid_to_iso)
        if norm_valid_from is not None and norm_valid_to is not None:
            vf_ms = parse_iso_ms(norm_valid_from)
            vt_ms = parse_iso_ms(norm_valid_to)
            if vf_ms is not None and vt_ms is not None and vf_ms >= vt_ms:
                raise ValueError("valid_from_iso muss vor valid_to_iso liegen.")

        with eng.storage._write_lock:
            eng.ensure_ready()
            eff_scope = resolve_scope(scope, agent_id=agent_id)
            policy, scope_acl = eng.governance.enforce_scope_write(eff_scope)
            partition = eng.get_partition(eff_scope)

            if eng.config.block_secrets_on_write:
                findings = detect_secrets(
                    text=text,
                    symbols=symbols,
                    triples=triples,
                    context=context,
                    extra_texts={"raw_summary_ref": raw_summary_ref} if raw_summary_ref else None,
                )
                if findings:
                    rule_ids = tuple(sorted({f.rule_id for f in findings}))
                    fields = tuple(sorted({f.field_name for f in findings}))
                    eng.governance.log_governance_denial(
                        agent_id,
                        "REMEMBER",
                        f"SECRET_BLOCKED:{','.join(rule_ids)}",
                    )
                    raise SecretDetectedError(
                        f"Schreibvorgang blockiert: Secret erkannt ({', '.join(rule_ids)} in {', '.join(fields)}).",
                        rule_ids=rule_ids,
                        fields=fields,
                    )

            do_redact = (
                eng.config.redact_pii_on_write if redact_pii is None else bool(redact_pii)
            )
            pii_cats: set[str] = set()
            if do_redact:
                if text is not None:
                    text, c_txt = redact_pii_text(text)
                    pii_cats.update(c_txt)
                if raw_summary_ref is not None:
                    raw_summary_ref, c_ref = redact_pii_text(raw_summary_ref)
                    pii_cats.update(c_ref)
                if symbols is not None:
                    symbols, c_sym = redact_symbols_pii(symbols)
                    pii_cats.update(c_sym)
                if triples is not None:
                    triples, c_tr = redact_triples_pii(triples)
                    pii_cats.update(c_tr)
            pii_redacted_categories = tuple(sorted(pii_cats))
            now_float = eng.now_ts()
            now_int = int(now_float)
            now_iso = eng.now_iso(now_float)
            ep_id = episode_id or f"ep_{uuid.uuid4().hex[:16]}"
            clean_tags = tuple(sorted(set(tags or ())))

            eff_trust = policy.max_trust_bucket
            if scope_acl is not None and scope_acl.max_trust_bucket.rank < eff_trust.rank:
                eff_trust = scope_acl.max_trust_bucket
            if requested_trust is not None and requested_trust.rank < eff_trust.rank:
                eff_trust = requested_trust

            role_name = "worker"
            force_quarantine = False
            if role_preset is not None:
                role_enum = (
                    AgentRolePreset(role_preset.strip().lower())
                    if isinstance(role_preset, str)
                    else role_preset
                )
                role_cfg = map_role_preset_to_trust(role_enum)
                role_name = role_enum.value
                preset_bucket: TrustBucket = role_cfg["trust_bucket"]
                if preset_bucket.rank < eff_trust.rank:
                    eff_trust = preset_bucket
                force_quarantine = bool(role_cfg.get("force_quarantine", False))

            if force_quarantine:
                eff_trust = TrustBucket.UNVERIFIED_CHAT
                ep_status = EpisodeStatus.QUARANTINED
                triple_status: str = "quarantined"
            else:
                ep_status = EpisodeStatus.ACTIVE
                triple_status = "active"

            expires_at_iso = (
                iso_after_seconds(ttl_seconds, base_iso=now_iso)
                if ttl_seconds is not None
                else None
            )

            vf_sec: int | None = None
            if norm_valid_from is not None:
                vf_parsed_ms = parse_iso_ms(norm_valid_from)
                if vf_parsed_ms is not None:
                    vf_sec = int(vf_parsed_ms // 1000)

            base_ctx_ts = (
                context.timestamp
                if (context is not None and context.timestamp is not None)
                else (vf_sec if vf_sec is not None else now_int)
            )
            eff_context = context or ContextMetadata(timestamp=base_ctx_ts, agent_id=agent_id)
            if eff_context.timestamp is None or eff_context.agent_id is None:
                eff_context = ContextMetadata(
                    timestamp=eff_context.timestamp if eff_context.timestamp is not None else base_ctx_ts,
                    location=eff_context.location,
                    session_id=eff_context.session_id,
                    agent_id=eff_context.agent_id or agent_id,
                    extra=eff_context.extra,
                )
            event_ts_val = int(eff_context.timestamp if eff_context.timestamp is not None else base_ctx_ts)

            if norm_valid_from is not None:
                eff_valid_from_iso = norm_valid_from
            elif context is not None and context.timestamp is not None:
                eff_valid_from_iso = eng.now_iso(float(event_ts_val))
            else:
                eff_valid_from_iso = now_iso

            extracted = None
            if auto_extract and triples is None and text and text.strip():
                extracted = eng.extractor.extract(
                    text,
                    trust_tier=eff_trust.default_ca3_weight,
                    provenance=f"system1:{agent_id}",
                    tags=clean_tags,
                    ttl_seconds=ttl_seconds,
                    source_trace_id=ep_id,
                    status=triple_status,
                    now_iso=now_iso,
                )

            if extracted is not None:
                temporal_triples: list[TemporalSemanticTriple] = [
                    t.model_copy(
                        update={
                            "created_at_iso": now_iso,
                            "recorded_at_iso": now_iso,
                            "last_verified_iso": now_iso,
                            "valid_from_iso": eff_valid_from_iso,
                            "valid_to_iso": norm_valid_to,
                        }
                    )
                    for t in extracted.triples
                ]
                seen_tt = {
                    (t.subject.casefold(), t.predicate.casefold(), t.obj.casefold())
                    for t in temporal_triples
                }
                sym_triples = self.derive_triples(
                    episode_id=ep_id, text=None, symbols=symbols, explicit_triples=None
                )
                for st in sym_triples:
                    k_sp = (st.subject.casefold(), st.predicate.casefold(), st.object.casefold())
                    if k_sp not in seen_tt:
                        seen_tt.add(k_sp)
                        temporal_triples.append(
                            TemporalSemanticTriple.from_semantic_triple(
                                st,
                                source_trace_id=ep_id,
                                trust_tier=eff_trust.default_ca3_weight,
                                provenance=f"system1:{agent_id}",
                                tags=clean_tags,
                                expires_at_iso=expires_at_iso,
                                status=triple_status,  # type: ignore[arg-type]
                                valid_from_iso=eff_valid_from_iso,
                                valid_to_iso=norm_valid_to,
                                created_at_iso=now_iso,
                                recorded_at_iso=now_iso,
                            )
                        )
                derived_triples = [t.to_semantic_triple() for t in temporal_triples]
                eff_symbols: Sequence[str] | Mapping[str, Any] | None = (
                    symbols if symbols is not None else (extracted.symbols or None)
                )
                eff_aliases: tuple[str, ...] | None = extracted.aliases or None
                superseded_hints = extracted.superseded_hints
            else:
                derived_triples = self.derive_triples(
                    episode_id=ep_id, text=text, symbols=symbols, explicit_triples=triples
                )
                temporal_triples = [
                    TemporalSemanticTriple.from_semantic_triple(
                        t,
                        source_trace_id=ep_id,
                        trust_tier=eff_trust.default_ca3_weight,
                        provenance="explicit" if triples is not None else f"system1:{agent_id}",
                        tags=clean_tags,
                        expires_at_iso=expires_at_iso,
                        status=triple_status,  # type: ignore[arg-type]
                        valid_from_iso=eff_valid_from_iso,
                        valid_to_iso=norm_valid_to,
                        created_at_iso=now_iso,
                        recorded_at_iso=now_iso,
                    )
                    for t in derived_triples
                ]
                eff_symbols = symbols
                eff_aliases = None
                superseded_hints = ()

            sdr = eng.encoder.encode(
                text=text,
                symbols=eff_symbols,
                triples=derived_triples,
                context=eff_context,
                aliases=eff_aliases,
                tenant_salt=eff_scope.sdr_salt,
            )
            if not sdr.active_bits:
                return RememberResult(accepted=False, dropped_by_predictive_coding=True, salience=0.0)

            salience, _ = partition.semantic_memory.compute_prediction_error(
                sdr.active_bits, partition.index
            )
            # Eine Korrektur ähnelt der alten Notiz oft fast ganz; als Wiederholung verworfen bliebe der Fehler stehen.
            if not force_quarantine and corrects is None and salience < eng.config.salience_threshold:
                return RememberResult(
                    accepted=False, dropped_by_predictive_coding=True, salience=salience
                )

            guard_quarantined = False
            margin_score: float | None = None
            if (
                eng.config.quantum.use_sdr_margin_guard
                and eng.margin_guard is not None
                and eng.margin_guard.is_ready
                and not force_quarantine
            ):
                margin_score = eng.margin_guard.decision_score(sdr.active_bits)
                if margin_score < eng.config.quantum.margin_guard_threshold:
                    guard_quarantined = True
                    force_quarantine = True
                    ep_status = EpisodeStatus.QUARANTINED
                    triple_status = "quarantined"
                    temporal_triples = [
                        tt.model_copy(update={"status": "quarantined"}) for tt in temporal_triples
                    ]

            neighbor_min_ov = max(2, min(eng.config.min_candidate_overlap, len(sdr.active_bits) // 3))
            ep_neighbors = partition.index.query(
                sdr.active_bits, top_k=10, min_overlap=neighbor_min_ov, record_type=RecordType.EPISODIC
            )
            neighbor_bits_map: dict[str, tuple[int, ...]] = {}
            for cand in ep_neighbors:
                if cand.record_id == ep_id:
                    continue
                nbits = partition.index.get_active_bits(RecordType.EPISODIC, cand.record_id)
                if nbits is not None:
                    neighbor_bits_map[cand.record_id] = nbits

            context_salt = (
                f"{eff_scope.tenant_id}|{eff_scope.project_id}|{eff_scope.user_id}|"
                f"{eff_context.timestamp}|{eff_context.location or ''}|"
                f"{eff_context.session_id or ''}|{eff_context.agent_id or ''}"
            )
            dg_bits, dg_separated = partition.hippocampus.separate_pattern(
                episode_id=ep_id, raw_sdr=sdr, neighbor_bits_map=neighbor_bits_map, context_salt=context_salt
            )

            raw_conflicts = (
                []
                if force_quarantine
                else self.detect_conflicts(
                    episode_id=ep_id,
                    sdr_bits=sdr.active_bits,
                    symbol_bits=sdr.symbol_bits,
                    new_triples=derived_triples,
                    created_at=now_int,
                    scope=eff_scope,
                    partition=partition,
                    corrects=corrects,
                )
            )

            superseded_by_auto: set[str] = set()
            if raw_conflicts and eng.config.preset.auto_supersede_functional and not force_quarantine:
                func_sps = {
                    (t.subject.casefold(), t.predicate.casefold())
                    for t in temporal_triples
                    if t.functional and not t.negated
                }
                if func_sps:
                    with eng.storage.read_connection() as rconn:
                        for cfl in raw_conflicts:
                            tgt = cfl.existing_target_id
                            rows = rconn.execute(
                                """
                                SELECT subject, predicate, trust_tier
                                FROM temporal_triples
                                WHERE tenant_id = ? AND project_id = ?
                                  AND source_episode_id = ? AND status = 'active'
                                """,
                                (eff_scope.tenant_id, eff_scope.project_id, tgt),
                            ).fetchall()
                            if rows and all(
                                (str(r["subject"]).casefold(), str(r["predicate"]).casefold()) in func_sps
                                and float(r["trust_tier"]) <= eff_trust.default_ca3_weight + 1e-9
                                for r in rows
                            ):
                                superseded_by_auto.add(cfl.conflict_id)

            conflicts = [c for c in raw_conflicts if c.conflict_id not in superseded_by_auto]

            triples_json_list = [t.model_dump(mode="json") for t in derived_triples]
            ctx_json_dict = eff_context.model_dump(mode="json")
            content_hash = compute_episode_content_hash(
                episode_id=ep_id,
                sdr_blob=sdr.sdr_blob,
                canonical_triples=triples_json_list,
                agent_id=agent_id,
                trust_bucket=eff_trust,
                created_at=now_int,
                context_meta=ctx_json_dict,
                algorithm=eng.config.quantum.hash_algorithm,
            )
            phasor_angles_blob = self.compute_phasor_blob(derived_triples)

            def apply_correction(tx: WriteTransactionContext) -> None:
                if corrects is not None and not force_quarantine:
                    eng.corrections.apply(
                        tx,
                        old_id=corrects,
                        new_id=ep_id,
                        agent_id=agent_id,
                        trust=eff_trust,
                        scope=eff_scope,
                        acl=scope_acl,
                        now_iso=now_iso,
                        now_int=now_int,
                    )

            corrected_id = None if force_quarantine else corrects

            with eng.storage.write_transaction() as tx:
                if episode_id is not None:
                    existing_ep = tx.conn.execute(
                        """
                        SELECT agent_id, raw_summary_ref, canonical_triples,
                               trust_bucket, content_hash, status, tenant_id, project_id
                        FROM episodic_traces
                        WHERE episode_id = ?
                        """,
                        (ep_id,),
                    ).fetchone()
                    if existing_ep is not None:
                        eff_summary = raw_summary_ref if raw_summary_ref is not None else text
                        if (
                            str(existing_ep["tenant_id"]) == eff_scope.tenant_id
                            and str(existing_ep["project_id"]) == eff_scope.project_id
                            and str(existing_ep["status"]) == EpisodeStatus.ACTIVE.value
                            and str(existing_ep["agent_id"]) == agent_id
                            and existing_ep["raw_summary_ref"] == eff_summary
                            and str(existing_ep["canonical_triples"]) == canonical_json(triples_json_list)
                        ):
                            apply_correction(tx)
                            return RememberResult(
                                accepted=True,
                                episode_id=ep_id,
                                dropped_by_predictive_coding=False,
                                salience=salience,
                                trust_bucket=TrustBucket(str(existing_ep["trust_bucket"])),
                                content_hash=str(existing_ep["content_hash"]),
                                dg_separated=False,
                                conflict_ids=(),
                                corrected_episode_id=corrected_id,
                            )
                        raise DuplicateEpisodeError(
                            f"Episode ID {ep_id!r} existiert bereits mit abweichendem Inhalt oder Status."
                        )

                tx.conn.execute(
                    """
                    INSERT INTO episodic_traces (
                        episode_id, agent_id, sdr_blob, active_bits_json, context_meta_json,
                        canonical_triples, raw_summary_ref, trust_bucket, consolidation_stage,
                        is_labilized, status, tags_json, content_hash, created_at, updated_at,
                        tenant_id, project_id, user_id, valid_from_iso, valid_until_iso, superseded_at_iso,
                        version, expires_at_iso, soft_deleted_at_iso, role_preset, phasor_angles_blob,
                        event_ts
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0.0, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, 1, ?, NULL, ?, ?, ?)
                    """,
                    (
                        ep_id,
                        agent_id,
                        sdr.sdr_blob,
                        json.dumps(list(sdr.active_bits)),
                        canonical_json(ctx_json_dict),
                        canonical_json(triples_json_list),
                        raw_summary_ref if raw_summary_ref is not None else text,
                        eff_trust.value,
                        ep_status.value,
                        canonical_json(list(clean_tags)),
                        content_hash,
                        now_int,
                        now_int,
                        eff_scope.tenant_id,
                        eff_scope.project_id,
                        eff_scope.user_id,
                        eff_valid_from_iso,
                        norm_valid_to or expires_at_iso,
                        expires_at_iso,
                        role_name,
                        phasor_angles_blob,
                        event_ts_val,
                    ),
                )
                tx.conn.execute(
                    """
                    INSERT INTO hippocampal_indices (
                        episode_id, dg_separated_bits, ca3_attractor_seed,
                        prev_episode_id, replay_priority, retention_score, is_protected
                    ) VALUES (?, ?, ?, ?, ?, 1.0, ?)
                    """,
                    (
                        ep_id,
                        json.dumps(list(dg_bits)),
                        json.dumps(list(dg_bits)),
                        prev_episode_id,
                        0.0 if force_quarantine else float(max(replay_priority, salience)),
                        1 if is_protected else 0,
                    ),
                )
                if prev_episode_id is not None:
                    tx.conn.execute(
                        "UPDATE hippocampal_indices SET next_episode_id = ? WHERE episode_id = ?",
                        (ep_id, prev_episode_id),
                    )

                if not force_quarantine:
                    partition.hippocampus.record_episode_weights(
                        tx=tx, episode_id=ep_id, ca3_bits=dg_bits, trust_weight=eff_trust.default_ca3_weight
                    )

                # Vor den Fakten: Sonst schlösse ein neuer Port den alten unter seiner eigenen Kennung, und das
                # Zurücknehmen fände ihn nicht.
                apply_correction(tx)
                self.persist_temporal_triples(
                    tx=tx,
                    episode_id=ep_id,
                    triples=temporal_triples,
                    now_iso=now_iso,
                    now_int=now_int,
                    allow_supersede=not force_quarantine,
                    superseded_hints=superseded_hints,
                    scope=eff_scope,
                )

                for cfl in conflicts:
                    tx.conn.execute(
                        """
                        INSERT INTO conflict_links (
                            conflict_id, new_episode_id, existing_target_id,
                            conflict_reason, resolution_state, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            cfl.conflict_id,
                            cfl.new_episode_id,
                            cfl.existing_target_id,
                            cfl.conflict_reason,
                            cfl.resolution_state.value,
                            cfl.created_at,
                        ),
                    )

                audit_details: dict[str, Any] = {
                    "tenant_id": eff_scope.tenant_id,
                    "project_id": eff_scope.project_id,
                    "user_id": eff_scope.user_id,
                    "salience": round(salience, 4),
                    "dg_separated": dg_separated,
                    "trust_bucket": eff_trust.value,
                    "status": ep_status.value,
                    "role_preset": role_name,
                    "conflicts": [c.conflict_id for c in conflicts],
                }
                if corrected_id is not None:
                    audit_details["corrects"] = corrected_id
                if guard_quarantined:
                    audit_details["margin_guard_quarantined"] = True
                    audit_details["margin_score"] = round(float(margin_score or 0.0), 4)
                if pii_redacted_categories:
                    audit_details["pii_redacted_categories"] = list(pii_redacted_categories)

                eng.storage.append_audit_log(
                    tx.conn,
                    agent_id=agent_id,
                    operation=AuditOperation.REMEMBER,
                    target_id=ep_id,
                    details=audit_details,
                    timestamp=now_int,
                )

                if not force_quarantine:
                    tx.after_commit(lambda p=partition, eid=ep_id, bits=sdr.active_bits: p.index.add(RecordType.EPISODIC, eid, bits))
                    tx.after_commit(
                        lambda p=partition, eid=ep_id, bits=sdr.active_bits, trs=tuple(derived_triples), tb=eff_trust, aid=agent_id, sid=eff_context.session_id, sal=salience: p.working_memory.put(
                            episode_id=eid,
                            active_bits=bits,
                            triples=trs,
                            trust_bucket=tb,
                            agent_id=aid,
                            session_id=sid,
                            base_activation=max(0.5, sal),
                        )
                    )
                    if (
                        eng.config.quantum.use_sdr_margin_guard
                        and eng.margin_guard is not None
                        and eff_trust is TrustBucket.TRUSTED_INTERNAL
                    ):
                        guard_ref = eng.margin_guard
                        bits_ref = sdr.active_bits
                        tx.after_commit(lambda g=guard_ref, b=bits_ref: g.update(b, 1))

            eng.last_activity_ts = now_float
            return RememberResult(
                accepted=True,
                episode_id=ep_id,
                dropped_by_predictive_coding=False,
                salience=salience,
                trust_bucket=eff_trust,
                content_hash=content_hash,
                dg_separated=dg_separated,
                conflict_ids=tuple(c.conflict_id for c in conflicts),
                corrected_episode_id=corrected_id,
            )
