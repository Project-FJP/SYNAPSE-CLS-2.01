from __future__ import annotations

import hmac
import json
import re
import sqlite3
import time
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, Literal

from synapse_cls.core.fast_extractor import expand_aliases
from synapse_cls.core.formatter import format_memory_output
from synapse_cls.core.meaning import SIMILARITY_FLOOR
from synapse_cls.core.relevance import Relevance, assess_relevance, fulltext_query
from synapse_cls.core.scope import ScopeContext, resolve_scope
from synapse_cls.core.sdr import unpack_bits
from synapse_cls.core.semantic import SemanticNodeRecord
from synapse_cls.core.services.corrections import CONFLICT_IS_CURRENT, current_triples, superseded_ids
from synapse_cls.core.temporal_models import (
    TemporalSemanticTriple,
    matches_bitemporal_window,
    normalize_iso_utc,
    parse_iso_ms,
    recency_weight,
)
from synapse_cls.models import (
    AuditOperation,
    ConfidenceVerdict,
    ConflictResolutionState,
    ContextMetadata,
    EpisodeStatus,
    ProvenanceRecord,
    RecallResult,
    RecordType,
    SemanticTriple,
    TrustBucket,
    compute_episode_content_hash,
)

if TYPE_CHECKING:
    from synapse_cls.core.engine import SynapseEngine
    from synapse_cls.core.partition_manager import ScopePartition


# Kleiner Bonus, damit gemeinsame Wörter bei fast gleicher inhaltlicher Nähe entscheiden. Größer (0,1) nützt er langen
# Notizen kaum und schadet kurzen: Der beste Volltext-Treffer teilt mit der Frage oft nur ein Allerweltswort.
_KEYWORD_BONUS = 0.03
# Gewicht des SDR-Abgleichs neben BM25; gemessen mit LongMemEval, siehe README.
_SDR_SHARE = 0.2


class RetrievalService:
    """Stufe 2: Abruf, CA3-Vervollständigung, Integritätsprüfung und Read-Queries."""

    def __init__(self, engine: SynapseEngine) -> None:
        self._engine = engine

    @staticmethod
    def _normalize_str(value: str) -> str:
        return " ".join(value.strip().lower().split())

    def verify_episode_hash(
        self,
        *,
        episode_id: str,
        sdr_blob: bytes,
        canonical_triples: Any,
        agent_id: str,
        trust_bucket: TrustBucket,
        created_at: int,
        context_meta: Any,
        stored_hash: str,
    ) -> tuple[bool, str]:
        eng = self._engine
        alg_pref = eng.config.quantum.hash_algorithm
        expected = compute_episode_content_hash(
            episode_id=episode_id,
            sdr_blob=sdr_blob,
            canonical_triples=canonical_triples,
            agent_id=agent_id,
            trust_bucket=trust_bucket,
            created_at=created_at,
            context_meta=context_meta,
            algorithm=alg_pref,
        )
        if hmac.compare_digest(expected, stored_hash):
            return True, expected

        if alg_pref != "sha256":
            legacy_expected = compute_episode_content_hash(
                episode_id=episode_id,
                sdr_blob=sdr_blob,
                canonical_triples=canonical_triples,
                agent_id=agent_id,
                trust_bucket=trust_bucket,
                created_at=created_at,
                context_meta=context_meta,
                algorithm="sha256",
            )
            if hmac.compare_digest(legacy_expected, stored_hash):
                return True, legacy_expected
        return False, expected

    def quarantine_corrupted_episodes(
        self,
        corrupted_items: list[tuple[str, str, str, str, TrustBucket]],
        *,
        partition: ScopePartition | None = None,
    ) -> None:
        if not corrupted_items:
            return
        eng = self._engine
        hippocampus = partition.hippocampus if partition is not None else eng.hippocampus
        index = partition.index if partition is not None else eng.index
        working_memory = partition.working_memory if partition is not None else eng.working_memory
        now_int = int(eng.now_ts())
        with eng.storage.write_transaction() as tx:
            for ep_id, expected_hash, stored_hash, dg_bits_json, tb in corrupted_items:
                tx.conn.execute(
                    "UPDATE episodic_traces SET status = 'CORRUPTED', updated_at = ? WHERE episode_id = ?",
                    (now_int, ep_id),
                )
                ca3_bits = [int(b) for b in json.loads(dg_bits_json)] if dg_bits_json else []
                if ca3_bits:
                    hippocampus.remove_episode_weights(
                        tx=tx, episode_id=ep_id, ca3_bits=ca3_bits, trust_weight=tb.default_ca3_weight
                    )
                eng.storage.append_audit_log(
                    tx.conn,
                    agent_id="system_integrity",
                    operation=AuditOperation.CORRUPTION_DETECTED,
                    target_id=ep_id,
                    details={"expected_sha256": expected_hash, "stored_sha256": stored_hash},
                    timestamp=now_int,
                )
                tx.after_commit(lambda eid=ep_id, idx=index: idx.remove(RecordType.EPISODIC, eid))
                tx.after_commit(lambda eid=ep_id, wm=working_memory: wm.evict(eid))

    def _fulltext_candidates(
        self, query_text: str | None, scope: ScopeContext, *, limit: int, hidden: set[str]
    ) -> list[tuple[str, float]]:
        """Liefert (episode_id, Stärke 0..1) der besten BM25-Treffer im Mandanten."""
        match = fulltext_query(query_text or "")
        if match is None:
            return []
        with self._engine.storage.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT e.episode_id, bm25(episode_fts) AS cost
                FROM episode_fts
                JOIN episode_fts_ids i ON i.id = episode_fts.rowid
                JOIN episodic_traces e ON e.episode_id = i.episode_id
                WHERE episode_fts MATCH ?
                  AND e.tenant_id = ? AND e.project_id = ? AND e.status = 'ACTIVE'
                ORDER BY cost, e.episode_id
                LIMIT ?
                """,
                (match, scope.tenant_id, scope.project_id, limit + len(hidden)),
            ).fetchall()
        rows = [r for r in rows if str(r["episode_id"]) not in hidden][:limit]
        # bm25() ist negativ; je kleiner, desto besser.
        best = min((float(r["cost"]) for r in rows), default=0.0) or -1.0
        return [(str(r["episode_id"]), float(r["cost"]) / best) for r in rows]

    @staticmethod
    def _record_relevance(
        *,
        query_text: str | None,
        query_triples: Sequence[SemanticTriple] | None,
        query_symbol_bits: set[int],
        record_text: str,
        record_triples: Sequence[SemanticTriple],
        record_bits: set[int],
    ) -> Relevance | None:
        """Bewertet, wie gut ein Eintrag Fragetext und Symbole belegt (None: Anfrage ohne Inhalt)."""
        query = query_text or " ".join(
            f"{t.subject} {t.predicate} {t.object}" for t in query_triples or ()
        )
        evidence = " ".join(
            (record_text, *(f"{t.subject} {t.predicate} {t.object}" for t in record_triples))
        )
        text_level = assess_relevance(query, evidence, [t.subject for t in record_triples])
        if not query_symbol_bits:
            # Reine Füllwortfragen ("Wer ist das?") belegen nichts; ohne Text entscheidet der Kontext.
            return Relevance.NONE if text_level is None and query.strip() else text_level

        symbol_ratio = len(query_symbol_bits & record_bits) / float(len(query_symbol_bits))
        if symbol_ratio >= 0.6:
            symbol_level = Relevance.FULL
        elif symbol_ratio >= 0.3:
            symbol_level = Relevance.PARTIAL
        else:
            symbol_level = Relevance.NONE
        if text_level is None:
            return symbol_level
        if text_level is Relevance.NONE:
            # Ein exakt genanntes Symbol identifiziert den Eintrag, belegt aber nicht die Frage selbst.
            return Relevance.PARTIAL if symbol_level is Relevance.FULL else Relevance.NONE
        if symbol_level is Relevance.FULL and not record_text:
            # Nach der Textkompression fehlt der Beleg für einzelne Wörter; Subjekt und Symbol genügen.
            return Relevance.FULL
        return text_level

    @staticmethod
    def _rank_by_meaning(
        candidates: Sequence[tuple[tuple[RecordType, str], float]],
        relevance: Mapping[tuple[RecordType, str], Relevance | None],
        similarity: Mapping[str, float],
        keyword_strength: Mapping[str, float],
        episodes: Mapping[str, dict[str, Any]],
        partition: ScopePartition,
    ) -> list[tuple[tuple[RecordType, str], float]]:
        """Ordnet nach inhaltlicher Nähe; leer, wenn kein Eintrag nah genug ist.

        Einträge, deren Wörter die ganze Frage belegen, bleiben vorn. Alter und SDR-Punktzahl entscheiden hier
        nicht: Eine ein Jahr alte Notiz beantwortet eine Frage nach ihr genauso gut wie eine neue.
        """
        ranked: list[tuple[tuple[RecordType, str], float]] = []
        for key, _score in candidates:
            rtype, rid = key
            if rtype is RecordType.EPISODIC:
                if episodes[rid]["is_stale"]:
                    continue
                sim = similarity.get(rid, 0.0)
            else:
                node = partition.semantic_memory.get_node(rid)
                sources = node.support_episode_ids if node is not None else ()
                sim = max((similarity.get(eid, 0.0) for eid in sources), default=0.0)
            level = relevance.get(key) or Relevance.NONE
            if sim >= SIMILARITY_FLOOR or level is not Relevance.NONE or rid in keyword_strength:
                ranked.append((key, sim + _KEYWORD_BONUS * keyword_strength.get(rid, 0.0)))
        if not any(sim >= SIMILARITY_FLOOR for sim in similarity.values()):
            return []
        ranked.sort(
            key=lambda kv: (relevance.get(kv[0]) is not Relevance.FULL, -kv[1], kv[0][0].value, kv[0][1])
        )
        return ranked

    def retrieve_and_reconstruct(
        self,
        query_text: str | None = None,
        symbols: Sequence[str] | Mapping[str, Any] | None = None,
        triples: Sequence[SemanticTriple] | None = None,
        context: ContextMetadata | None = None,
        top_k: int = 5,
        include_history: bool = False,
        output_format: Literal["auto", "markdown", "yaml", "json", "toon"] | None = None,
        format_purpose: str = "rules_or_briefing",
        include_debug_bits: bool = True,
        scope: ScopeContext | None = None,
        as_of_event_iso: str | None = None,
        as_of_write_iso: str | None = None,
    ) -> RecallResult:
        if not ((query_text or "").strip() or symbols or triples or context):
            raise ValueError("Nothing to search for: pass the question in 'query_text' (or 'symbols' / 'triples').")
        eng = self._engine
        eng.ensure_ready()
        norm_as_of_event = normalize_iso_utc(as_of_event_iso)
        norm_as_of_write = normalize_iso_utc(as_of_write_iso)
        eff_scope = resolve_scope(scope)
        scope_acl = eng.governance.enforce_scope_read(eff_scope)
        partition = eng.get_partition(eff_scope)

        t0 = time.perf_counter()
        now_float = eng.now_ts()
        now_ms = eng.now_ms(now_float)
        now_iso = eng.now_iso(now_float)
        is_point_in_time = norm_as_of_event is not None or norm_as_of_write is not None
        t_write_ms = parse_iso_ms(norm_as_of_write)
        ref_now_ms = parse_iso_ms(norm_as_of_write or norm_as_of_event) or now_ms

        # Korrigierte Notizen zeigt nur der Verlauf. Sie fallen vor der Auswahl weg, damit sie keinen Platz belegen.
        hidden: set[str] = set()
        if not include_history and not is_point_in_time:
            with eng.storage.read_connection() as rconn:
                hidden = superseded_ids(rconn, eff_scope)

        query_aliases: Sequence[str] | None = None
        if symbols is None and query_text:
            q_tokens = re.findall(r"[\w\-]+", query_text)
            q_al = expand_aliases(q_tokens)
            if q_al:
                query_aliases = q_al

        query_sdr = eng.encoder.encode(
            text=query_text,
            symbols=symbols,
            triples=triples,
            context=context,
            aliases=query_aliases,
            tenant_salt=eff_scope.sdr_salt,
        )
        query_bits = query_sdr.active_bits
        if not query_bits:
            return RecallResult(
                semantic_triples=(),
                reconstructed_gap_ratio=1.0,
                verdict=ConfidenceVerdict.REKONSTRUIERT_UNSICHER,
                provenance=(),
                completed_bits=(),
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                as_of_event_iso=norm_as_of_event,
                as_of_write_iso=norm_as_of_write,
                formatted_output=(
                    format_memory_output((), mode=output_format, purpose=format_purpose)
                    if output_format is not None
                    else None
                ),
            )

        initial_min_ov = (
            eng.config.min_candidate_overlap
            if len(query_bits) >= 8
            else min(eng.config.min_candidate_overlap, max(1, len(query_bits) // 2))
        )
        direct_candidates = partition.index.query(
            query_bits, top_k=max(top_k, 10) + len(hidden), min_overlap=initial_min_ov
        )

        completed_bits = partition.hippocampus.complete_pattern(query_bits)
        completed_min_ov = (
            eng.config.min_candidate_overlap
            if len(completed_bits) >= 8
            else min(eng.config.min_candidate_overlap, max(1, len(completed_bits) // 2))
        )
        completed_candidates = partition.index.query(
            completed_bits, top_k=max(top_k, 10) + len(hidden), min_overlap=completed_min_ov
        )

        query_set = set(query_bits)
        query_symbol_set = set(query_sdr.symbol_bits)
        comp_len = max(1, len(completed_bits))
        min_anchor = 2 if len(query_set) >= 6 else 1
        direct_keys: set[tuple[RecordType, str]] = set()
        merged_scores: dict[tuple[RecordType, str], float] = {}
        for c in direct_candidates:
            if c.record_id in hidden:
                continue
            key = (c.record_type, c.record_id)
            direct_keys.add(key)
            merged_scores[key] = max(merged_scores.get(key, 0.0), c.score * 2.0)
        for c in completed_candidates:
            if c.record_id in hidden:
                continue
            key = (c.record_type, c.record_id)
            cand_bits = partition.index.get_active_bits(c.record_type, c.record_id)
            q_ov = len(query_set.intersection(cand_bits)) if cand_bits else 0
            if key not in direct_keys:
                if q_ov == 0:
                    continue
                if q_ov < min_anchor:
                    symbol_cue_matched = (not query_symbol_set) or bool(
                        query_symbol_set.intersection(cand_bits or ())
                    )
                    high_purity_attractor = (c.raw_overlap / float(comp_len)) >= 0.80
                    if not (symbol_cue_matched and high_purity_attractor):
                        continue
            anchored_score = c.score * (q_ov / float(max(1, len(query_set))))
            merged_scores[key] = max(merged_scores.get(key, 0.0), anchored_score)

        # Volltext-Treffer (BM25) führen, der SDR-Abgleich ergänzt und entscheidet bei ähnlicher Stärke.
        fulltext_keys: set[tuple[RecordType, str]] = set()
        top_sdr_score = max(merged_scores.values(), default=1.0) or 1.0
        fulltext_hits = self._fulltext_candidates(query_text, eff_scope, limit=max(top_k, 10), hidden=hidden)
        if fulltext_hits:
            merged_scores = {key: score * _SDR_SHARE for key, score in merged_scores.items()}
        for ep_id, strength in fulltext_hits:
            key = (RecordType.EPISODIC, ep_id)
            fulltext_keys.add(key)
            merged_scores[key] = merged_scores.get(key, 0.0) + strength * top_sdr_score

        ranked_keys = sorted(
            merged_scores.items(), key=lambda kv: (-kv[1], kv[0][0].value, kv[0][1])
        )[: max(top_k * 3, 15)]

        # Bedeutungstreffer kommen immer in die engere Wahl, auch ohne gemeinsames Wort.
        similarity = {
            ep_id: sim
            for ep_id, sim in eng.meaning.similarities(query_text, eff_scope).items()
            if ep_id not in hidden
        }
        chosen = {key for key, _ in ranked_keys}
        closest = sorted(similarity.items(), key=lambda kv: (-kv[1], kv[0]))[: max(top_k, 10)]
        for ep_id, sim in closest:
            key = (RecordType.EPISODIC, ep_id)
            if sim >= SIMILARITY_FLOOR and key not in chosen:
                ranked_keys.append((key, merged_scores.get(key, 0.0)))

        ep_ids = [rid for (rtype, rid), _ in ranked_keys if rtype is RecordType.EPISODIC]
        sem_ids = [rid for (rtype, rid), _ in ranked_keys if rtype is RecordType.SEMANTIC]

        corrupted_to_lock: list[tuple[str, str, str, str, TrustBucket]] = []
        verified_episodes: dict[str, dict[str, Any]] = {}
        open_conflicts_by_target: dict[str, list[str]] = defaultdict(list)
        blocked_sem_triples: set[tuple[str, str, str]] = set()
        user_restricted = scope_acl is not None and "*" not in scope_acl.can_read_users
        filter_sem = user_restricted or is_point_in_time
        allowed_sem_nodes: set[str] = set()
        allowed_sem_triples: dict[str, tuple[SemanticTriple, ...]] = {}

        if ep_ids or sem_ids:
            with eng.storage.read_connection(consistent_snapshot=True) as rconn:
                tt_by_ep: dict[str, list[sqlite3.Row]] = defaultdict(list)
                if ep_ids:
                    placeholders = ",".join("?" for _ in ep_ids)
                    rows = rconn.execute(
                        f"""
                        SELECT e.episode_id, e.agent_id, e.user_id, e.sdr_blob, e.context_meta_json,
                               e.canonical_triples, e.raw_summary_ref, e.trust_bucket, e.status,
                               e.content_hash, e.created_at,
                               e.valid_from_iso, e.valid_until_iso, e.superseded_at_iso, e.superseded_by_id,
                               e.expires_at_iso, e.soft_deleted_at_iso,
                               COALESCE(h.ca3_attractor_seed, '[]') AS ca3_seed
                        FROM episodic_traces e
                        LEFT JOIN hippocampal_indices h ON h.episode_id = e.episode_id
                        WHERE e.tenant_id = ?
                          AND e.project_id = ?
                          AND e.episode_id IN ({placeholders})
                        """,
                        [eff_scope.tenant_id, eff_scope.project_id, *ep_ids],
                    ).fetchall()

                    tt_rows = rconn.execute(
                        f"""
                        SELECT triple_id, subject, predicate, object,
                               valid_from_iso, valid_to_iso, created_at_iso,
                               recorded_at_iso, superseded_at_iso,
                               expires_at_iso, soft_deleted_at_iso,
                               trust_tier, source_episode_id, status
                        FROM temporal_triples
                        WHERE tenant_id = ?
                          AND project_id = ?
                          AND source_episode_id IN ({placeholders})
                        ORDER BY valid_from_iso DESC
                        """,
                        [eff_scope.tenant_id, eff_scope.project_id, *ep_ids],
                    ).fetchall()
                    for tr_row in tt_rows:
                        tt_by_ep[str(tr_row["source_episode_id"])].append(tr_row)

                    for row in rows:
                        ep_id = str(row["episode_id"])
                        row_user_id = str(row["user_id"] or "default")
                        if scope_acl is not None and not scope_acl.allows_user(
                            row_user_id, eff_scope.user_id
                        ):
                            continue
                        status = EpisodeStatus(row["status"])
                        if status in (EpisodeStatus.QUARANTINED, EpisodeStatus.CORRUPTED):
                            continue
                        if not is_point_in_time:
                            if row["soft_deleted_at_iso"] is not None:
                                continue
                            ep_exp = row["expires_at_iso"]
                            if ep_exp is not None and str(ep_exp) <= now_iso:
                                continue
                        elif t_write_ms is not None and int(row["created_at"]) * 1000 > t_write_ms:
                            continue

                        triples_raw = json.loads(row["canonical_triples"])
                        ctx_raw = json.loads(row["context_meta_json"])
                        tb = TrustBucket(row["trust_bucket"])
                        sdr_bytes = bytes(row["sdr_blob"])
                        stored_hash = str(row["content_hash"])
                        hash_ok, expected_hash = self.verify_episode_hash(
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
                            corrupted_to_lock.append(
                                (ep_id, expected_hash, stored_hash, str(row["ca3_seed"]), tb)
                            )
                            continue

                        ep_tt_rows = tt_by_ep.get(ep_id, [])
                        if ep_tt_rows:
                            filtered_triples: list[SemanticTriple] = []
                            for ttr in ep_tt_rows:
                                keep_tr = matches_bitemporal_window(
                                    valid_from_iso=ttr["valid_from_iso"],
                                    valid_to_iso=ttr["valid_to_iso"],
                                    recorded_at_iso=ttr["recorded_at_iso"] or ttr["created_at_iso"],
                                    superseded_at_iso=ttr["superseded_at_iso"],
                                    status=str(ttr["status"]),
                                    soft_deleted_at_iso=ttr["soft_deleted_at_iso"],
                                    expires_at_iso=ttr["expires_at_iso"],
                                    now_iso=now_iso,
                                    as_of_event_iso=norm_as_of_event,
                                    as_of_write_iso=norm_as_of_write,
                                    include_history=include_history,
                                )
                                if not keep_tr:
                                    if not is_point_in_time:
                                        blocked_sem_triples.add(
                                            (
                                                self._normalize_str(str(ttr["subject"])),
                                                self._normalize_str(str(ttr["predicate"])),
                                                self._normalize_str(str(ttr["object"])),
                                            )
                                        )
                                    continue
                                filtered_triples.append(
                                    SemanticTriple(
                                        subject=str(ttr["subject"]),
                                        predicate=str(ttr["predicate"]),
                                        object=str(ttr["object"]),
                                        source_episode_ids=(ep_id,),
                                        confidence=float(ttr["trust_tier"]),
                                    )
                                )
                            if is_point_in_time and not filtered_triples:
                                continue
                            ep_triples_tuple = tuple(filtered_triples)
                        else:
                            if is_point_in_time:
                                ep_rec_iso = eng.now_iso(float(row["created_at"]))
                                if not matches_bitemporal_window(
                                    valid_from_iso=row["valid_from_iso"] or ep_rec_iso,
                                    valid_to_iso=row["valid_until_iso"],
                                    recorded_at_iso=ep_rec_iso,
                                    superseded_at_iso=row["superseded_at_iso"],
                                    status="active",
                                    soft_deleted_at_iso=row["soft_deleted_at_iso"],
                                    expires_at_iso=row["expires_at_iso"],
                                    now_iso=now_iso,
                                    as_of_event_iso=norm_as_of_event,
                                    as_of_write_iso=norm_as_of_write,
                                    include_history=include_history,
                                ):
                                    continue
                            ep_triples_tuple = tuple(
                                SemanticTriple.model_validate(item) for item in triples_raw
                            )

                        verified_episodes[ep_id] = {
                            "episode_id": ep_id,
                            "agent_id": str(row["agent_id"]),
                            "created_at": int(row["created_at"]),
                            "trust_bucket": tb,
                            "triples": ep_triples_tuple,
                            "bits": {int(b) for b in unpack_bits(sdr_bytes, eng.config.total_bits)},
                            "session_id": ctx_raw.get("session_id"),
                            "text": str(row["raw_summary_ref"] or ""),
                            "corrected_by": row["superseded_by_id"],
                            # Alle Fakten des Eintrags sind ersetzt oder abgelaufen
                            "is_stale": bool(ep_tt_rows) and not ep_triples_tuple,
                        }

                if filter_sem and sem_ids:
                    sem_ep_id_set: set[str] = set()
                    sem_nodes_by_id: dict[str, SemanticNodeRecord] = {}
                    for rid in sem_ids:
                        node = partition.semantic_memory.get_node(rid)
                        if node is None:
                            continue
                        sem_nodes_by_id[rid] = node
                        sem_ep_id_set.update(node.support_episode_ids)
                        for tr in node.canonical_triples:
                            sem_ep_id_set.update(tr.source_episode_ids)

                    ep_meta: dict[str, sqlite3.Row] = {}
                    sem_tt_by_ep: dict[str, list[sqlite3.Row]] = defaultdict(list)
                    if sem_ep_id_set:
                        sem_ep_ids = sorted(sem_ep_id_set)
                        sem_placeholders = ",".join("?" for _ in sem_ep_ids)
                        ep_meta_rows = rconn.execute(
                            f"""
                            SELECT episode_id, user_id, status, created_at,
                                   valid_from_iso, valid_until_iso, superseded_at_iso,
                                   soft_deleted_at_iso, expires_at_iso
                            FROM episodic_traces
                            WHERE tenant_id = ?
                              AND project_id = ?
                              AND episode_id IN ({sem_placeholders})
                            """,
                            [eff_scope.tenant_id, eff_scope.project_id, *sem_ep_ids],
                        ).fetchall()
                        ep_meta = {str(r["episode_id"]): r for r in ep_meta_rows}

                        if is_point_in_time:
                            sem_tt_rows = rconn.execute(
                                f"""
                                SELECT subject, predicate, object,
                                       valid_from_iso, valid_to_iso, created_at_iso,
                                       recorded_at_iso, superseded_at_iso,
                                       expires_at_iso, soft_deleted_at_iso,
                                       trust_tier, source_episode_id, status
                                FROM temporal_triples
                                WHERE tenant_id = ?
                                  AND project_id = ?
                                  AND source_episode_id IN ({sem_placeholders})
                                ORDER BY valid_from_iso DESC
                                """,
                                [eff_scope.tenant_id, eff_scope.project_id, *sem_ep_ids],
                            ).fetchall()
                            for ttr in sem_tt_rows:
                                sem_tt_by_ep[str(ttr["source_episode_id"])].append(ttr)

                    for rid, node in sem_nodes_by_id.items():
                        cand_eps = set(node.support_episode_ids)
                        for tr in node.canonical_triples:
                            cand_eps.update(tr.source_episode_ids)
                        auth_eps: set[str] = set()
                        for eid in cand_eps:
                            erow = ep_meta.get(eid)
                            if erow is None or eid in hidden:
                                continue
                            if EpisodeStatus(str(erow["status"])) in (
                                EpisodeStatus.QUARANTINED,
                                EpisodeStatus.CORRUPTED,
                            ):
                                continue
                            if (
                                user_restricted
                                and scope_acl is not None
                                and not scope_acl.allows_user(
                                    str(erow["user_id"] or "default"), eff_scope.user_id
                                )
                            ):
                                continue
                            if t_write_ms is not None and int(erow["created_at"]) * 1000 > t_write_ms:
                                continue
                            auth_eps.add(eid)

                        if is_point_in_time:
                            kept_triples: list[SemanticTriple] = []
                            seen_sem_t: set[tuple[str, str, str]] = set()
                            node_lbl_norm = self._normalize_str(node.label)
                            for eid in sorted(auth_eps):
                                ep_ttrs = sem_tt_by_ep.get(eid)
                                if ep_ttrs is not None:
                                    for ttr in ep_ttrs:
                                        subj_norm = self._normalize_str(str(ttr["subject"]))
                                        if subj_norm != node_lbl_norm:
                                            continue
                                        if not matches_bitemporal_window(
                                            valid_from_iso=ttr["valid_from_iso"],
                                            valid_to_iso=ttr["valid_to_iso"],
                                            recorded_at_iso=ttr["recorded_at_iso"]
                                            or ttr["created_at_iso"],
                                            superseded_at_iso=ttr["superseded_at_iso"],
                                            status=str(ttr["status"]),
                                            soft_deleted_at_iso=ttr["soft_deleted_at_iso"],
                                            expires_at_iso=ttr["expires_at_iso"],
                                            now_iso=now_iso,
                                            as_of_event_iso=norm_as_of_event,
                                            as_of_write_iso=norm_as_of_write,
                                            include_history=include_history,
                                        ):
                                            continue
                                        t_k = (
                                            subj_norm,
                                            self._normalize_str(str(ttr["predicate"])),
                                            self._normalize_str(str(ttr["object"])),
                                        )
                                        if t_k not in seen_sem_t:
                                            seen_sem_t.add(t_k)
                                            kept_triples.append(
                                                SemanticTriple(
                                                    subject=str(ttr["subject"]),
                                                    predicate=str(ttr["predicate"]),
                                                    object=str(ttr["object"]),
                                                    source_episode_ids=(eid,),
                                                    confidence=float(ttr["trust_tier"]),
                                                )
                                            )
                                else:
                                    erow = ep_meta[eid]
                                    ep_rec_iso = eng.now_iso(float(erow["created_at"]))
                                    if not matches_bitemporal_window(
                                        valid_from_iso=erow["valid_from_iso"] or ep_rec_iso,
                                        valid_to_iso=erow["valid_until_iso"],
                                        recorded_at_iso=ep_rec_iso,
                                        superseded_at_iso=erow["superseded_at_iso"],
                                        status="active",
                                        soft_deleted_at_iso=erow["soft_deleted_at_iso"],
                                        expires_at_iso=erow["expires_at_iso"],
                                        now_iso=now_iso,
                                        as_of_event_iso=norm_as_of_event,
                                        as_of_write_iso=norm_as_of_write,
                                        include_history=include_history,
                                    ):
                                        continue
                                    for tr in node.canonical_triples:
                                        src_eps = tr.source_episode_ids or node.support_episode_ids
                                        if eid not in src_eps:
                                            continue
                                        t_k = (
                                            self._normalize_str(tr.subject),
                                            self._normalize_str(tr.predicate),
                                            self._normalize_str(tr.object),
                                        )
                                        if t_k not in seen_sem_t:
                                            seen_sem_t.add(t_k)
                                            kept_triples.append(tr)
                            if kept_triples:
                                allowed_sem_nodes.add(rid)
                                allowed_sem_triples[rid] = tuple(kept_triples)
                        else:
                            kept_triples = []
                            for tr in node.canonical_triples:
                                src_eps = tr.source_episode_ids or node.support_episode_ids
                                if any(eid in auth_eps for eid in src_eps):
                                    kept_triples.append(tr)
                            node_allowed = bool(kept_triples) or any(
                                eid in auth_eps for eid in node.support_episode_ids
                            )
                            if node_allowed:
                                allowed_sem_nodes.add(rid)
                                allowed_sem_triples[rid] = tuple(kept_triples)

                if hidden and not filter_sem:
                    # Im Schlaf gebildete Konzepte tragen die Fakten korrigierter Notizen weiter.
                    filter_sem = True
                    for rid in sem_ids:
                        node = partition.semantic_memory.get_node(rid)
                        if node is None:
                            continue
                        current = current_triples(node, hidden)
                        if current or not node.canonical_triples:
                            allowed_sem_nodes.add(rid)
                            allowed_sem_triples[rid] = current

                all_target_ids = list(verified_episodes.keys()) + sem_ids
                if all_target_ids:
                    t_placeholders = ",".join("?" for _ in all_target_ids)
                    conflict_sql = f"""
                        SELECT conflict_id, new_episode_id, existing_target_id
                        FROM conflict_links c
                        WHERE resolution_state = 'OPEN'
                          AND {CONFLICT_IS_CURRENT}
                          AND (existing_target_id IN ({t_placeholders})
                               OR new_episode_id IN ({t_placeholders}))
                    """
                    conflict_params: list[Any] = [*all_target_ids, *all_target_ids]
                    if t_write_ms is not None:
                        conflict_sql += " AND created_at <= ?"
                        conflict_params.append(int(t_write_ms // 1000))
                    c_rows = rconn.execute(conflict_sql, conflict_params).fetchall()
                    for crow in c_rows:
                        cid = str(crow["conflict_id"])
                        open_conflicts_by_target[str(crow["existing_target_id"])].append(cid)
                        open_conflicts_by_target[str(crow["new_episode_id"])].append(cid)

        if corrupted_to_lock:
            self.quarantine_corrupted_episodes(corrupted_to_lock, partition=partition)

        half_life = eng.config.preset.recency_half_life_hours
        weighted_ranked: list[tuple[tuple[RecordType, str], float]] = []
        for (rtype, rid), base_score in ranked_keys:
            if rtype is RecordType.EPISODIC:
                ep = verified_episodes.get(rid)
                if ep is None:
                    continue
                rw = recency_weight(
                    int(ep["created_at"]) * 1000, ref_now_ms, half_life_hours=half_life
                )
                weighted_ranked.append(((rtype, rid), base_score * rw))
            else:
                if filter_sem and rid not in allowed_sem_nodes:
                    continue
                node = partition.semantic_memory.get_node(rid)
                if node is None:
                    continue
                rw = recency_weight(
                    int(node.updated_at) * 1000, ref_now_ms, half_life_hours=half_life
                )
                weighted_ranked.append(((rtype, rid), base_score * rw))

        relevance: dict[tuple[RecordType, str], Relevance | None] = {}
        for (rtype, rid), _score in weighted_ranked:
            if rtype is RecordType.EPISODIC:
                ep = verified_episodes[rid]
                rec_text, rec_triples, rec_bits = ep["text"], ep["triples"], ep["bits"]
            else:
                node = partition.semantic_memory.get_node(rid)
                if node is None:
                    continue
                rec_text, rec_bits = node.label, set(node.prototype_bits)
                rec_triples = (
                    allowed_sem_triples.get(rid, ()) if filter_sem else node.canonical_triples
                )
            relevance[(rtype, rid)] = self._record_relevance(
                query_text=query_text,
                query_triples=triples,
                query_symbol_bits=query_symbol_set if symbols else set(),
                record_text=rec_text,
                record_triples=rec_triples,
                record_bits=rec_bits,
            )
            if rtype is RecordType.EPISODIC and verified_episodes[rid]["is_stale"]:
                relevance[(rtype, rid)] = Relevance.NONE
        # Ausdrücklich genannte Symbole sind genauer als inhaltliche Nähe und behalten ihre Rangfolge.
        by_meaning = [] if symbols else self._rank_by_meaning(
            weighted_ranked, relevance, similarity, dict(fulltext_hits), verified_episodes, partition
        )
        best_relevance = max((r for r in relevance.values() if r is not None), default=None)
        if best_relevance:
            weighted_ranked = [
                kv
                for kv in weighted_ranked
                if relevance.get(kv[0]) is not Relevance.NONE or kv[0] in fulltext_keys
            ]
        # Nur ein vollständiger Beleg geht vor; halbe Belege sagen weniger aus als seltene gemeinsame Wörter.
        weighted_ranked.sort(
            key=lambda kv: (relevance.get(kv[0]) is not Relevance.FULL, -kv[1], kv[0][0].value, kv[0][1])
        )
        if by_meaning:
            weighted_ranked = by_meaning

        collected_triples: list[SemanticTriple] = []
        provenance_list: list[ProvenanceRecord] = []
        seen_triple_keys: set[tuple[str, str, str]] = set()
        seen_sp_best_trust: dict[tuple[str, str], int] = {}

        primary_episode: dict[str, Any] | None = None
        primary_semantic: SemanticNodeRecord | None = None

        for (rtype, rid), _score in weighted_ranked:
            if len(provenance_list) >= top_k:
                break
            if rtype is RecordType.EPISODIC:
                ep = verified_episodes.get(rid)
                if ep is None:
                    continue
                if primary_episode is None:
                    primary_episode = ep
                cids = tuple(sorted(set(open_conflicts_by_target.get(rid, ()))))
                tb = ep["trust_bucket"]
                provenance_list.append(
                    ProvenanceRecord(
                        record_type=RecordType.EPISODIC,
                        record_id=rid,
                        agent_id=ep["agent_id"],
                        created_at=ep["created_at"],
                        trust_bucket=tb,
                        conflict_ids=cids,
                        text=None if ep["is_stale"] else (ep["text"] or None),
                        similarity=round(similarity[rid], 4) if rid in similarity else None,
                        corrected_by=ep["corrected_by"],
                    )
                )
                for tr in ep["triples"]:
                    sp_key = (self._normalize_str(tr.subject), self._normalize_str(tr.predicate))
                    t_key = (*sp_key, self._normalize_str(tr.object))
                    best_rank = seen_sp_best_trust.get(sp_key, 0)
                    if tb.rank < best_rank:
                        continue
                    if tb.rank > best_rank:
                        seen_sp_best_trust[sp_key] = tb.rank
                    if t_key not in seen_triple_keys:
                        seen_triple_keys.add(t_key)
                        collected_triples.append(tr)

                if not is_point_in_time:
                    partition.working_memory.put(
                        episode_id=rid,
                        active_bits=tuple(sorted(ep["bits"])),
                        triples=ep["triples"],
                        trust_bucket=tb,
                        agent_id=ep["agent_id"],
                        session_id=ep["session_id"],
                    )
            else:
                if filter_sem and rid not in allowed_sem_nodes:
                    continue
                node = partition.semantic_memory.get_node(rid)
                if node is None:
                    continue
                if primary_semantic is None:
                    primary_semantic = node
                cids = tuple(sorted(set(open_conflicts_by_target.get(rid, ()))))
                provenance_list.append(
                    ProvenanceRecord(
                        record_type=RecordType.SEMANTIC,
                        record_id=rid,
                        agent_id=None,
                        created_at=node.updated_at,
                        trust_bucket=node.trust_bucket,
                        conflict_ids=cids,
                    )
                )
                sem_triples = (
                    allowed_sem_triples.get(rid, ()) if filter_sem else node.canonical_triples
                )
                for tr in sem_triples:
                    sp_key = (self._normalize_str(tr.subject), self._normalize_str(tr.predicate))
                    t_key = (*sp_key, self._normalize_str(tr.object))
                    if not include_history and t_key in blocked_sem_triples:
                        continue
                    best_rank = seen_sp_best_trust.get(sp_key, 0)
                    if node.trust_bucket.rank < best_rank:
                        continue
                    if node.trust_bucket.rank > best_rank:
                        seen_sp_best_trust[sp_key] = node.trust_bucket.rank
                    if t_key not in seen_triple_keys:
                        seen_triple_keys.add(t_key)
                        collected_triples.append(tr)

        completed_set = set(completed_bits)
        denom = max(1, len(completed_set))

        if primary_episode is not None:
            b_ep: set[int] = primary_episode["bits"]
            comp_gap = min(1.0, len(completed_set - b_ep) / float(denom))
            if (RecordType.EPISODIC, primary_episode["episode_id"]) in direct_keys and len(
                completed_set & b_ep
            ) < len(query_set & b_ep):
                direct_gap = min(1.0, len(query_set - b_ep) / float(max(1, len(query_set))))
                gap_ratio = min(comp_gap, direct_gap)
            else:
                gap_ratio = comp_gap
            derived_from_semantic_only = False
            primary_trust_rank = primary_episode["trust_bucket"].rank
            primary_has_open_conflict = bool(
                open_conflicts_by_target.get(primary_episode["episode_id"])
            )
        elif primary_semantic is not None:
            b_node = set(primary_semantic.prototype_bits)
            interpolated = len(completed_set - (query_set | b_node))
            gap_ratio = min(1.0, max(0.20, interpolated / float(denom)))
            derived_from_semantic_only = True
            primary_trust_rank = primary_semantic.trust_bucket.rank
            primary_has_open_conflict = bool(
                open_conflicts_by_target.get(primary_semantic.node_id)
            )
        else:
            gap_ratio = 1.0
            derived_from_semantic_only = False
            primary_trust_rank = TrustBucket.UNVERIFIED_CHAT.rank
            primary_has_open_conflict = False

        primary_relevance: Relevance | None = None
        if primary_episode is not None:
            primary_relevance = relevance.get((RecordType.EPISODIC, primary_episode["episode_id"]))
        elif primary_semantic is not None:
            primary_relevance = relevance.get((RecordType.SEMANTIC, primary_semantic.node_id))

        # Ein Volltext-Treffer, der die ganze Frage belegt, braucht keine passende Bit-Rekonstruktion.
        found_by_text = (
            primary_episode is not None
            and primary_relevance is Relevance.FULL
            and (RecordType.EPISODIC, primary_episode["episode_id"]) in fulltext_keys
        )

        if not provenance_list or (
            primary_has_open_conflict
            or primary_relevance is Relevance.NONE
            or primary_trust_rank <= TrustBucket.UNVERIFIED_CHAT.rank
            or (gap_ratio > eng.config.gap_ratio_probable_max and not found_by_text)
        ):
            verdict = ConfidenceVerdict.REKONSTRUIERT_UNSICHER
        elif (
            not derived_from_semantic_only
            and primary_relevance is not Relevance.PARTIAL
            and gap_ratio <= eng.config.gap_ratio_secured_max
        ):
            verdict = ConfidenceVerdict.GESICHERT
        else:
            verdict = ConfidenceVerdict.WAHRSCHEINLICH

        formatted_out = (
            format_memory_output(collected_triples, mode=output_format, purpose=format_purpose)
            if output_format is not None
            else None
        )

        return RecallResult(
            semantic_triples=tuple(collected_triples),
            reconstructed_gap_ratio=round(gap_ratio, 6),
            verdict=verdict,
            provenance=tuple(provenance_list),
            completed_bits=completed_bits if include_debug_bits else (),
            corrupted_ids_detected=tuple(item[0] for item in corrupted_to_lock),
            latency_ms=(time.perf_counter() - t0) * 1000.0,
            as_of_event_iso=norm_as_of_event,
            as_of_write_iso=norm_as_of_write,
            formatted_output=formatted_out,
        )

    def list_recent_episodes(self, limit: int = 20) -> list[dict[str, Any]]:
        eng = self._engine
        eng.ensure_ready()
        now_iso = eng.now_iso()
        open_conflicts = eng.list_conflicts(state=ConflictResolutionState.OPEN, limit=500)
        open_conflict_map: dict[str, list[str]] = {}
        for c in open_conflicts:
            open_conflict_map.setdefault(c.new_episode_id, []).append(c.conflict_id)
            open_conflict_map.setdefault(c.existing_target_id, []).append(c.conflict_id)
        open_conflict_targets = {c.new_episode_id for c in open_conflicts}
        episodes: list[dict[str, Any]] = []
        with eng.storage.read_connection(consistent_snapshot=True) as rconn:
            rows = rconn.execute(
                """
                SELECT e.episode_id, e.agent_id, e.created_at, e.trust_bucket, e.status,
                       e.raw_summary_ref, e.canonical_triples, e.tags_json,
                       COALESCE(h.replay_priority, 0.5) AS replay_priority, e.consolidation_stage,
                       e.superseded_at_iso, e.superseded_by_id
                FROM episodic_traces e
                LEFT JOIN hippocampal_indices h ON h.episode_id = e.episode_id
                WHERE e.soft_deleted_at_iso IS NULL
                  AND (e.expires_at_iso IS NULL OR e.expires_at_iso > ?)
                ORDER BY e.created_at DESC
                LIMIT ?
                """,
                (now_iso, limit),
            ).fetchall()
            for r in rows:
                ep_id = str(r["episode_id"])
                ep_status = str(r["status"])
                if ep_status in ("QUARANTINED", "CORRUPTED"):
                    ver_status = "QUARANTINED"
                elif ep_id in open_conflict_targets:
                    ver_status = "CONFLICTING"
                else:
                    tb = TrustBucket(str(r["trust_bucket"]))
                    ver_status = (
                        "VERIFIED" if tb.rank >= TrustBucket.VERIFIED_AGENT.rank else "UNVERIFIED"
                    )
                triples_raw = json.loads(r["canonical_triples"]) if r["canonical_triples"] else []
                tags_raw = json.loads(r["tags_json"]) if r["tags_json"] else []
                created_sec = int(r["created_at"])
                episodes.append(
                    {
                        "trace_id": ep_id,
                        "created_at_ms": (
                            created_sec * 1000 if created_sec < 10_000_000_000 else created_sec
                        ),
                        "source_origin": str(r["agent_id"]),
                        "verification_status": ver_status,
                        "source_trust_tier": TrustBucket(str(r["trust_bucket"])).default_ca3_weight,
                        "summary": str(r["raw_summary_ref"] or ""),
                        "triples": [
                            {
                                "subject": str(t.get("subject", "")),
                                "predicate": str(t.get("predicate", "")),
                                "object": str(t.get("object", "")),
                                "source_trace_id": ep_id,
                            }
                            for t in triples_raw
                            if isinstance(t, dict)
                        ],
                        "tags": [str(tag) for tag in tags_raw],
                        "conflict_links": open_conflict_map.get(ep_id, []),
                        "salience": float(r["replay_priority"]),
                        "consolidated": float(r["consolidation_stage"]) > 0.0,
                        "superseded": r["superseded_at_iso"] is not None,
                        "corrected_by": r["superseded_by_id"],
                    }
                )
        return episodes

    def list_active_temporal_triples(self, limit: int = 100) -> list[TemporalSemanticTriple]:
        eng = self._engine
        eng.ensure_ready()
        now_iso = eng.now_iso()
        triples: list[TemporalSemanticTriple] = []
        with eng.storage.read_connection(consistent_snapshot=True) as rconn:
            rows = rconn.execute(
                """
                SELECT triple_id, subject, predicate, object, tags_json, functional, negated,
                       created_at_iso, recorded_at_iso, last_verified_iso,
                       valid_from_iso, valid_to_iso, superseded_at_iso,
                       expires_at_iso, soft_deleted_at_iso, trust_tier, provenance,
                       source_episode_id, superseded_by_id, status
                FROM temporal_triples
                WHERE status = 'active'
                  AND soft_deleted_at_iso IS NULL
                  AND (expires_at_iso IS NULL OR expires_at_iso > ?)
                ORDER BY valid_from_iso DESC
                LIMIT ?
                """,
                (now_iso, limit),
            ).fetchall()
            for r in rows:
                triples.append(
                    TemporalSemanticTriple(
                        triple_id=str(r["triple_id"]),
                        subject=str(r["subject"]),
                        predicate=str(r["predicate"]),
                        obj=str(r["object"]),
                        tags=tuple(str(x) for x in json.loads(r["tags_json"])),
                        functional=bool(r["functional"]),
                        negated=bool(r["negated"]),
                        created_at_iso=str(r["created_at_iso"]),
                        recorded_at_iso=r["recorded_at_iso"],
                        last_verified_iso=str(r["last_verified_iso"]),
                        valid_from_iso=str(r["valid_from_iso"]),
                        valid_to_iso=r["valid_to_iso"],
                        superseded_at_iso=r["superseded_at_iso"],
                        expires_at_iso=r["expires_at_iso"],
                        soft_deleted_at_iso=r["soft_deleted_at_iso"],
                        trust_tier=float(r["trust_tier"]),
                        provenance=str(r["provenance"]),
                        source_trace_id=str(r["source_episode_id"]),
                        superseded_by_id=r["superseded_by_id"],
                        status=str(r["status"]),  # type: ignore[arg-type]
                    )
                )
        return triples
