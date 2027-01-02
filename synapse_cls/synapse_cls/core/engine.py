from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import sqlite3
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from synapse_cls.config import QuantumMathConfig, SynapseConfig
from synapse_cls.core.errors import (
    AgentIdentityMismatchError,
    DuplicateEpisodeError,
    EpisodeNotFoundError,
    GovernanceDeniedError,
    RateLimitExceededError,
    SecretDetectedError,
)
from synapse_cls.core.fast_extractor import DeterministicExtractor
from synapse_cls.core.meaning import MeaningIndex
from synapse_cls.core.partition_manager import PartitionManager, ScopePartition
from synapse_cls.core.sanitizer import detect_secrets
from synapse_cls.core.scope import (
    DEFAULT_PROJECT_ID,
    DEFAULT_TENANT_ID,
    ScopeACL,
    ScopeContext,
    resolve_scope,
)
from synapse_cls.core.sdr import FeatureVectorizer, SDREncoder, unpack_bits
from synapse_cls.core.semantic import SemanticEdgeRecord, SemanticNodeRecord
from synapse_cls.core.services import (
    BackgroundSleepScheduler,
    ConsolidationService,
    CorrectionService,
    GovernanceService,
    IngestionService,
    ReasoningService,
    ReconsolidationService,
    RetentionService,
    RetrievalService,
)
from synapse_cls.core.sleep_pipeline import SleepCycleResult, SleepLLMClient
from synapse_cls.core.storage import SQLiteWALManager, WriteTransactionContext
from synapse_cls.core.temporal_models import (
    AgentRolePreset,
    MemoryPresetConfig,
    TemporalSemanticTriple,
)
from synapse_cls.experimental.quantum_math import OnlineSDRMarginGuard, UnitaryPhasorSpace
from synapse_cls.models import (
    ActionOutcomeResult,
    ActionSuggestionResult,
    AgentPolicy,
    AuditOperation,
    ConflictLink,
    ConflictResolutionResult,
    ConflictResolutionState,
    ConsolidationResult,
    ContextMetadata,
    PruningResult,
    RecallResult,
    ReconsolidateResult,
    RecordType,
    RememberResult,
    SemanticTriple,
    TrustBucket,
    UnlearnResult,
    canonical_json,
)

logger = logging.getLogger(__name__)

__all__ = [
    "AgentIdentityMismatchError",
    "BackgroundSleepScheduler",
    "DuplicateEpisodeError",
    "EpisodeNotFoundError",
    "GovernanceDeniedError",
    "RateLimitExceededError",
    "SynapseEngine",
]


class SynapseEngine:
    """Schlanke Fassade über alle 5 kognitiven Verarbeitungsstufen von SYNAPSE-CLS."""

    def __init__(
        self,
        db_path: str | Path,
        config: SynapseConfig | None = None,
        vectorizer: FeatureVectorizer | None = None,
        time_fn: Callable[[], float] | None = None,
    ) -> None:
        self.config = config or SynapseConfig()
        self._time_fn = time_fn or time.time
        self.storage = SQLiteWALManager(db_path, config=self.config)
        self.storage.set_before_write_hook(self._sync_if_stale_in_tx)
        self.encoder = SDREncoder(config=self.config, vectorizer=vectorizer)
        self.extractor = DeterministicExtractor()
        self.partitions = PartitionManager(config=self.config, time_fn=self._time_fn)
        default_part = self.partitions.default_partition
        self.index = default_part.index
        self.working_memory = default_part.working_memory
        self.hippocampus = default_part.hippocampus
        self.semantic_memory = default_part.semantic_memory
        self.procedural_memory = default_part.procedural_memory

        self._initialized = False
        self._last_data_version: int | None = None
        self.last_activity_ts: float = self._time_fn()
        self._sleep_scheduler: BackgroundSleepScheduler | None = None
        self.last_sleep_cycle_result: SleepCycleResult | None = None
        self.phasor_space: UnitaryPhasorSpace | None = None
        self.margin_guard: OnlineSDRMarginGuard | None = None

        self.governance = GovernanceService(self)
        self.ingestion = IngestionService(self)
        self.corrections = CorrectionService(self)
        self.retrieval = RetrievalService(self)
        self.consolidation = ConsolidationService(self)
        self.reconsolidation = ReconsolidationService(self)
        self.retention = RetentionService(self)
        self.reasoning = ReasoningService(self)
        meaning_dir = self.config.meaning_model_dir
        self.meaning = MeaningIndex(self, directory=Path(meaning_dir) if meaning_dir else None)

        self.sync_quantum_components()

    # ------------------------------------------------------------------
    # Zeit-, Lifecycle- & Konfigurations-Helfer
    # ------------------------------------------------------------------

    def now_ts(self) -> float:
        return float(self._time_fn())

    def now_iso(self, ts: float | None = None) -> str:
        eff_ts = self._time_fn() if ts is None else ts
        return dt.datetime.fromtimestamp(eff_ts, tz=dt.timezone.utc).isoformat().replace("+00:00", "Z")

    def now_ms(self, ts: float | None = None) -> int:
        eff_ts = self._time_fn() if ts is None else ts
        return int(eff_ts * 1000)

    def _now_iso(self, ts: float | None = None) -> str:
        return self.now_iso(ts)

    def _now_ms(self, ts: float | None = None) -> int:
        return self.now_ms(ts)

    @staticmethod
    def _normalize_str(value: str) -> str:
        return " ".join(value.strip().lower().split())

    @classmethod
    def semantic_node_id(
        cls,
        label: str,
        tenant_id: str = DEFAULT_TENANT_ID,
        project_id: str = DEFAULT_PROJECT_ID,
    ) -> str:
        norm = cls._normalize_str(label)
        payload = (
            norm
            if tenant_id == DEFAULT_TENANT_ID and project_id == DEFAULT_PROJECT_ID
            else f"{tenant_id}|{project_id}|{norm}"
        )
        return f"node_{hashlib.sha256(payload.encode('utf-8')).hexdigest()[:16]}"

    @classmethod
    def semantic_edge_id(
        cls,
        source_node_id: str,
        relation_type: str,
        target_node_id: str,
        tenant_id: str = DEFAULT_TENANT_ID,
        project_id: str = DEFAULT_PROJECT_ID,
    ) -> str:
        norm_rel = cls._normalize_str(relation_type)
        key = (
            f"{source_node_id}|{norm_rel}|{target_node_id}"
            if tenant_id == DEFAULT_TENANT_ID and project_id == DEFAULT_PROJECT_ID
            else f"{tenant_id}|{project_id}|{source_node_id}|{norm_rel}|{target_node_id}"
        )
        return f"edge_{hashlib.sha256(key.encode('utf-8')).hexdigest()[:16]}"

    @classmethod
    def _semantic_node_id(cls, label: str) -> str:
        return cls.semantic_node_id(label)

    @classmethod
    def _semantic_edge_id(cls, source_node_id: str, relation_type: str, target_node_id: str) -> str:
        return cls.semantic_edge_id(source_node_id, relation_type, target_node_id)

    def _hydrate_margin_guard_from_db(self, conn: sqlite3.Connection) -> None:
        if self.margin_guard is None:
            return
        row = conn.execute(
            "SELECT value_json FROM system_kv_state WHERE key = 'online_sdr_margin_guard'"
        ).fetchone()
        if row is not None:
            try:
                state = json.loads(str(row["value_json"]))
                if isinstance(state, dict) and int(state.get("dim", 0)) == self.margin_guard.dim:
                    self.margin_guard.load_state(state)
            except (ValueError, KeyError, TypeError) as exc:
                logger.warning("Ignoring corrupt persisted online_sdr_margin_guard state: %s", exc)

    def _persist_margin_guard_locked(self) -> None:
        if not self._initialized or self.margin_guard is None or self.storage._closed:
            return
        state_json = canonical_json(self.margin_guard.get_state())
        now_int = int(self._time_fn())
        with self.storage.write_transaction(skip_before_write_hook=True) as tx:
            tx.conn.execute(
                """
                INSERT INTO system_kv_state (key, value_json, updated_at)
                VALUES ('online_sdr_margin_guard', ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (state_json, now_int),
            )

    def sync_quantum_components(self) -> None:
        qcfg = self.config.quantum
        self.encoder.configure_semantic(self.config)

        if qcfg.use_phasor_binding:
            if self.phasor_space is None or self.phasor_space.dim != qcfg.phasor_dim:
                self.phasor_space = UnitaryPhasorSpace(dim=qcfg.phasor_dim, seed=42)
        else:
            self.phasor_space = None

        if qcfg.use_sdr_margin_guard:
            if self.margin_guard is None or self.margin_guard.dim != self.config.total_bits:
                self.margin_guard = OnlineSDRMarginGuard(dim=self.config.total_bits, c_reg=0.5)
            if self._initialized and (self.margin_guard.pos_updates == 0 and self.margin_guard.neg_updates == 0):
                with self.storage.read_connection(consistent_snapshot=False) as rconn:
                    self._hydrate_margin_guard_from_db(rconn)
        else:
            self.margin_guard = None

    def set_quantum_config(self, updates: Mapping[str, Any] | QuantumMathConfig) -> QuantumMathConfig:
        with self.storage._write_lock:
            if isinstance(updates, QuantumMathConfig):
                new_qcfg = updates
            else:
                merged = self.config.quantum.model_dump()
                for key, val in updates.items():
                    if val is not None:
                        merged[key] = val
                new_qcfg = QuantumMathConfig.model_validate(merged)

            new_config = self.config.model_copy(update={"quantum": new_qcfg})
            self._apply_config(new_config)
            return new_qcfg

    def set_memory_preset(self, preset_name: str, **overrides: Any) -> MemoryPresetConfig:
        with self.storage._write_lock:
            clean_overrides = {k: v for k, v in overrides.items() if v is not None}
            new_preset = MemoryPresetConfig.from_preset(preset_name, **clean_overrides)
            new_config = self.config.model_copy(
                update={
                    "preset": new_preset,
                    "idle_sleep_seconds": new_preset.sleep_idle_seconds,
                    "soft_delete_grace_hours": new_preset.soft_delete_grace_hours,
                    "recency_half_life_hours": new_preset.recency_half_life_hours,
                    "default_output_format": new_preset.output_format,
                }
            )
            self._apply_config(new_config)
            return new_preset

    def _apply_config(self, new_config: SynapseConfig) -> None:
        self.config = new_config
        self.storage.config = new_config
        self.encoder.config = new_config
        self.partitions.apply_config(new_config)
        self.sync_quantum_components()

    def initialize(self, hydrate: bool = True) -> None:
        self.storage.initialize()
        self._initialized = True
        if hydrate:
            self.hydrate()

    def _hydrate_partition_from_conn(
        self,
        part: ScopePartition,
        conn: sqlite3.Connection,
    ) -> dict[str, int]:
        now_iso = self.now_iso()
        ep_rows = conn.execute(
            """
            SELECT episode_id, sdr_blob
            FROM episodic_traces
            WHERE tenant_id = ?
              AND project_id = ?
              AND status = 'ACTIVE'
              AND soft_deleted_at_iso IS NULL
              AND (expires_at_iso IS NULL OR expires_at_iso > ?)
            """,
            (part.tenant_id, part.project_id, now_iso),
        ).fetchall()
        ep_entries: list[tuple[RecordType, str, tuple[int, ...]]] = [
            (
                RecordType.EPISODIC,
                str(row["episode_id"]),
                tuple(int(b) for b in unpack_bits(bytes(row["sdr_blob"]), self.config.total_bits)),
            )
            for row in ep_rows
        ]
        sem_nodes, sem_edges, sem_entries = part.semantic_memory.load_snapshot(
            conn, tenant_id=part.tenant_id, project_id=part.project_id
        )
        part.index.bulk_load([*ep_entries, *sem_entries], replace=True)
        sem_count = part.semantic_memory.apply_snapshot(sem_nodes, sem_edges)
        ca3_count = part.hippocampus.hydrate_from_db(conn)
        proc_count = part.procedural_memory.hydrate_from_db(conn)
        return {
            "episodic_indexed": len(ep_entries),
            "semantic_nodes": sem_count,
            "ca3_pairs": ca3_count,
            "procedural_policies": proc_count,
        }

    def _hydrate_from_conn(self, conn: sqlite3.Connection) -> dict[str, int]:
        stats = self._hydrate_partition_from_conn(self.partitions.default_partition, conn)
        self.partitions.invalidate_non_default()
        if self.margin_guard is not None:
            self._hydrate_margin_guard_from_db(conn)
        return stats

    def get_partition(
        self,
        scope: ScopeContext | None = None,
        *,
        hydrate_if_missing: bool = True,
    ) -> ScopePartition:
        eff_scope = resolve_scope(scope)
        tid, pid = eff_scope.partition_key
        if not hydrate_if_missing:
            part = self.partitions.get_if_loaded(tid, pid)
            if part is None:
                part, _ = self.partitions.get_or_create(tid, pid)
            return part

        curr_ver = self._last_data_version
        existing = self.partitions.get_if_loaded(tid, pid)
        if existing is not None and (
            (tid == DEFAULT_TENANT_ID and pid == DEFAULT_PROJECT_ID)
            or (curr_ver is not None and existing.last_hydrated_version == curr_ver)
        ):
            return existing

        with self.storage._write_lock:
            part, created = self.partitions.get_or_create(tid, pid)
            if not created and (
                (tid == DEFAULT_TENANT_ID and pid == DEFAULT_PROJECT_ID)
                or (self._last_data_version is not None and part.last_hydrated_version == self._last_data_version)
            ):
                return part
            t0 = time.perf_counter()
            if self.storage._writer_conn is not None and self.storage._writer_conn.in_transaction:
                self._hydrate_partition_from_conn(part, self.storage._writer_conn)
                ver_after = self._last_data_version
            else:
                ver_after = self.storage.get_data_version()
                with self.storage.read_connection(consistent_snapshot=True) as rconn:
                    self._hydrate_partition_from_conn(part, rconn)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self.partitions.record_reload(part, elapsed_ms, ver_after)
            return part

    def _sync_if_stale_in_tx(self, conn: sqlite3.Connection) -> None:
        if not self._initialized or self.storage._closed:
            return
        row = conn.execute("PRAGMA data_version").fetchone()
        curr_ver = int(row[0]) if row else 0
        if self._last_data_version is not None and curr_ver == self._last_data_version:
            return
        self._hydrate_from_conn(conn)
        self._last_data_version = curr_ver
        self.partitions.default_partition.last_hydrated_version = curr_ver

    def hydrate(self) -> dict[str, int]:
        with self.storage._write_lock:
            if not self._initialized:
                self.storage.initialize()
                self._initialized = True
            ver_before = self.storage.get_data_version()
            t0 = time.perf_counter()
            with self.storage.read_connection(consistent_snapshot=True) as rconn:
                stats = self._hydrate_from_conn(rconn)
            self._last_data_version = ver_before
            self.partitions.default_partition.last_hydrated_version = ver_before
            self.partitions.default_partition.last_reload_ms = round(
                (time.perf_counter() - t0) * 1000.0, 4
            )
            return stats

    def sync_if_stale(self) -> bool:
        with self.storage._write_lock:
            if not self._initialized or self.storage._closed:
                return False
            curr_ver = self.storage.get_data_version()
            if self._last_data_version is None or curr_ver != self._last_data_version:
                self.hydrate()
                return True
            return False

    @property
    def is_initialized(self) -> bool:
        return self._initialized

    @property
    def is_sleep_scheduler_running(self) -> bool:
        return bool(self._sleep_scheduler is not None and self._sleep_scheduler.is_running)

    def ensure_ready(self) -> None:
        if not self._initialized:
            self.initialize(hydrate=True)
        else:
            self.sync_if_stale()

    def start_sleep_scheduler(self, poll_interval_seconds: float = 1.0) -> BackgroundSleepScheduler:
        if self._sleep_scheduler is None:
            self._sleep_scheduler = BackgroundSleepScheduler(
                self, poll_interval_seconds=poll_interval_seconds
            )
        self._sleep_scheduler.start()
        return self._sleep_scheduler

    def stop_sleep_scheduler(self) -> None:
        if self._sleep_scheduler is not None:
            self._sleep_scheduler.stop()

    def close(self) -> None:
        self.stop_sleep_scheduler()
        if self._initialized and self.margin_guard is not None and not self.storage._closed:
            try:
                self._persist_margin_guard_locked()
            except Exception as exc:
                logger.warning("Failed to persist online_sdr_margin_guard during close(): %s", exc)
        self.storage.close()

    # ------------------------------------------------------------------
    # Delegierte Core-Operationen (Governance, Ingestion, Retrieval, Sleep, Retention)
    # ------------------------------------------------------------------

    def get_agent_policy(self, agent_id: str) -> AgentPolicy | None:
        return self.governance.get_agent_policy(agent_id)

    def list_agent_policies(self) -> list[AgentPolicy]:
        return self.governance.list_agent_policies()

    def update_agent_policy(
        self,
        admin_agent_id: str,
        target_agent_id: str,
        max_trust_bucket: TrustBucket | None = None,
        can_write: bool | None = None,
        can_reconsolidate: bool | None = None,
        can_unlearn: bool | None = None,
        is_quarantined: bool | None = None,
        rate_limit_per_min: int | None = None,
    ) -> AgentPolicy:
        return self.governance.update_agent_policy(
            admin_agent_id=admin_agent_id,
            target_agent_id=target_agent_id,
            max_trust_bucket=max_trust_bucket,
            can_write=can_write,
            can_reconsolidate=can_reconsolidate,
            can_unlearn=can_unlearn,
            is_quarantined=is_quarantined,
            rate_limit_per_min=rate_limit_per_min,
        )

    def log_governance_denial(
        self, agent_id: str, action: str, reason: str, target_id: str | None = None
    ) -> None:
        self.governance.log_governance_denial(agent_id, action, reason, target_id=target_id)

    def require_writer_agent(self, agent_id: str, action: str) -> AgentPolicy:
        return self.governance.require_writer_agent(agent_id, action)

    def require_privileged_agent(self, agent_id: str, action: str) -> AgentPolicy:
        return self.governance.require_privileged_agent(agent_id, action)

    def list_conflicts(
        self, state: ConflictResolutionState | None = None, limit: int = 100
    ) -> list[ConflictLink]:
        return self.governance.list_conflicts(state=state, limit=limit)

    def list_audit_log(
        self, limit: int = 100, operation: AuditOperation | None = None
    ) -> list[dict[str, Any]]:
        return self.governance.list_audit_log(limit=limit, operation=operation)

    def get_scope_acl(
        self, tenant_id: str, project_id: str, agent_id: str
    ) -> ScopeACL | None:
        return self.governance.get_scope_acl(tenant_id, project_id, agent_id)

    def list_scope_acls(
        self, tenant_id: str | None = None, project_id: str | None = None
    ) -> list[ScopeACL]:
        return self.governance.list_scope_acls(tenant_id=tenant_id, project_id=project_id)

    def set_scope_acl(
        self,
        admin_agent_id: str,
        tenant_id: str,
        project_id: str,
        target_agent_id: str,
        *,
        can_read: bool = True,
        can_write: bool = False,
        can_read_users: tuple[str, ...] = ("self",),
        can_cross_project: bool = False,
        max_trust_bucket: TrustBucket | None = None,
    ) -> ScopeACL:
        return self.governance.set_scope_acl(
            admin_agent_id=admin_agent_id,
            tenant_id=tenant_id,
            project_id=project_id,
            target_agent_id=target_agent_id,
            can_read=can_read,
            can_write=can_write,
            can_read_users=can_read_users,
            can_cross_project=can_cross_project,
            max_trust_bucket=max_trust_bucket,
        )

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
        result = self.ingestion.encode_episode(
            agent_id=agent_id,
            text=text,
            symbols=symbols,
            triples=triples,
            context=context,
            tags=tags,
            requested_trust=requested_trust,
            episode_id=episode_id,
            raw_summary_ref=raw_summary_ref,
            replay_priority=replay_priority,
            is_protected=is_protected,
            prev_episode_id=prev_episode_id,
            auto_extract=auto_extract,
            ttl_seconds=ttl_seconds,
            role_preset=role_preset,
            scope=scope,
            valid_from_iso=valid_from_iso,
            valid_to_iso=valid_to_iso,
            redact_pii=redact_pii,
            corrects=corrects,
        )
        if result.accepted:
            self.meaning.catch_up(limit=1)
        return result

    def remember(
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
        result = self.ingestion.encode_episode(
            agent_id=agent_id,
            text=text,
            symbols=symbols,
            triples=triples,
            context=context,
            tags=tags,
            requested_trust=requested_trust,
            episode_id=episode_id,
            raw_summary_ref=raw_summary_ref,
            replay_priority=replay_priority,
            is_protected=is_protected,
            prev_episode_id=prev_episode_id,
            auto_extract=auto_extract,
            ttl_seconds=ttl_seconds,
            role_preset=role_preset,
            scope=scope,
            valid_from_iso=valid_from_iso,
            valid_to_iso=valid_to_iso,
            redact_pii=redact_pii,
            corrects=corrects,
        )
        if result.accepted:
            self.meaning.catch_up(limit=1)
        return result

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
        return self.retrieval.retrieve_and_reconstruct(
            query_text=query_text,
            symbols=symbols,
            triples=triples,
            context=context,
            top_k=top_k,
            include_history=include_history,
            output_format=output_format,
            format_purpose=format_purpose,
            include_debug_bits=include_debug_bits,
            scope=scope,
            as_of_event_iso=as_of_event_iso,
            as_of_write_iso=as_of_write_iso,
        )

    def undo_correction(
        self, agent_id: str, correction_id: str, *, scope: ScopeContext | None = None
    ) -> dict[str, Any]:
        return self.corrections.undo(agent_id, correction_id, scope=scope)

    def recall(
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
        return self.retrieval.retrieve_and_reconstruct(
            query_text=query_text,
            symbols=symbols,
            triples=triples,
            context=context,
            top_k=top_k,
            include_history=include_history,
            output_format=output_format,
            format_purpose=format_purpose,
            include_debug_bits=include_debug_bits,
            scope=scope,
            as_of_event_iso=as_of_event_iso,
            as_of_write_iso=as_of_write_iso,
        )

    def list_recent_episodes(self, limit: int = 20) -> list[dict[str, Any]]:
        return self.retrieval.list_recent_episodes(limit=limit)

    def list_active_temporal_triples(self, limit: int = 100) -> list[TemporalSemanticTriple]:
        return self.retrieval.list_active_temporal_triples(limit=limit)

    def consolidate_and_replay(
        self,
        batch_size: int = 50,
        consolidation_step: float = 0.5,
        cycles: int = 1,
        sleep_llm: SleepLLMClient | None = None,
        measure_error_fn: Callable[[sqlite3.Connection], float] | None = None,
        scope: ScopeContext | None = None,
    ) -> ConsolidationResult:
        return self.consolidation.consolidate_and_replay(
            batch_size=batch_size,
            consolidation_step=consolidation_step,
            cycles=cycles,
            sleep_llm=sleep_llm,
            measure_error_fn=measure_error_fn,
            scope=scope,
        )

    def _persist_semantic_node(
        self,
        tx: WriteTransactionContext,
        node: SemanticNodeRecord,
        add_provenance_ep_ids: Sequence[str] = (),
    ) -> None:
        self.consolidation.persist_semantic_node(
            tx, node, add_provenance_ep_ids=add_provenance_ep_ids
        )

    def _persist_semantic_edge(
        self,
        tx: WriteTransactionContext,
        edge: SemanticEdgeRecord,
        add_provenance_ep_ids: Sequence[str] = (),
    ) -> None:
        self.consolidation.persist_semantic_edge(
            tx, edge, add_provenance_ep_ids=add_provenance_ep_ids
        )

    def _persist_temporal_triples(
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
        return self.ingestion.persist_temporal_triples(
            tx=tx,
            episode_id=episode_id,
            triples=triples,
            now_iso=now_iso,
            now_int=now_int,
            allow_supersede=allow_supersede,
            superseded_hints=superseded_hints,
            scope=scope,
        )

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
        return self.reconsolidation.reconsolidate(
            agent_id=agent_id,
            target_episode_id=target_episode_id,
            new_triples=new_triples,
            new_text=new_text,
            new_symbols=new_symbols,
            new_context=new_context,
            conflict_id=conflict_id,
            tx=tx,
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
        return self.reconsolidation.resolve_conflict(
            agent_id=agent_id,
            conflict_id=conflict_id,
            decision=decision,
            confirmed_triples=confirmed_triples,
        )

    def list_hypotheses(
        self, status: str | None = "hypothesis", limit: int = 100
    ) -> list[TemporalSemanticTriple]:
        return self.reconsolidation.list_hypotheses(status=status, limit=limit)

    def approve_hypothesis(
        self,
        agent_id: str,
        triple_id: str,
        approve: bool = True,
    ) -> TemporalSemanticTriple:
        return self.reconsolidation.approve_hypothesis(
            agent_id=agent_id, triple_id=triple_id, approve=approve
        )

    def register_validation_anchor(
        self,
        anchor_id: str,
        query_text: str,
        expected_target_id: str,
        query_symbols: Sequence[str] = (),
        min_confidence: float = 0.75,
        is_protected_fact: bool = True,
    ) -> None:
        self.retention.register_validation_anchor(
            anchor_id=anchor_id,
            query_text=query_text,
            expected_target_id=expected_target_id,
            query_symbols=query_symbols,
            min_confidence=min_confidence,
            is_protected_fact=is_protected_fact,
        )

    def execute_pruning_cycle(
        self,
        agent_id: str = "system_admin",
        retention_threshold: float | None = None,
        compress_only: bool = False,
    ) -> PruningResult:
        return self.retention.execute_pruning_cycle(
            agent_id=agent_id,
            retention_threshold=retention_threshold,
            compress_only=compress_only,
        )

    def unlearn_tag(
        self,
        agent_id: str,
        tag: str,
        checkpoint_wal: bool = True,
        scope: ScopeContext | None = None,
    ) -> UnlearnResult:
        return self.retention.unlearn_tag(
            agent_id=agent_id,
            tag=tag,
            checkpoint_wal=checkpoint_wal,
            scope=scope,
        )

    def purge_expired_soft_deletes(self, now_iso: str | None = None) -> dict[str, int]:
        return self.retention.purge_expired_soft_deletes(now_iso=now_iso)

    def record_action_outcome(
        self,
        agent_id: str,
        *,
        condition_text: str | None = None,
        condition_symbols: Sequence[str] | Mapping[str, Any] | None = None,
        context: ContextMetadata | None = None,
        action_name: str,
        succeeded: bool,
        tool_name: str | None = None,
        parameters: dict[str, Any] | None = None,
        outcome_summary: str | None = None,
        reward: float | None = None,
        source_episode_id: str | None = None,
        scope: ScopeContext | None = None,
    ) -> ActionOutcomeResult:
        self.ensure_ready()
        eff_scope = resolve_scope(scope, agent_id=agent_id)
        with self.storage._write_lock:
            self.sync_if_stale()
            self.governance.enforce_scope_write(eff_scope)
            partition = self.get_partition(eff_scope)

            if self.config.block_secrets_on_write:
                findings = detect_secrets(
                    text=condition_text,
                    symbols=condition_symbols,
                    context=context,
                    extra_texts={
                        "action_name": action_name,
                        "tool_name": tool_name,
                        "outcome_summary": outcome_summary,
                        "parameters": parameters,
                    },
                )
                if findings:
                    rule_ids = tuple(sorted({f.rule_id for f in findings}))
                    fields = tuple(sorted({f.field_name for f in findings}))
                    self.governance.log_governance_denial(
                        agent_id, "ACTION_OUTCOME", f"SECRET_BLOCKED:{','.join(rule_ids)}"
                    )
                    raise SecretDetectedError(
                        f"Action-Outcome blockiert: Secret erkannt ({', '.join(rule_ids)} in {', '.join(fields)}).",
                        rule_ids=rule_ids,
                        fields=fields,
                    )

            trigger_sdr = self.encoder.encode(
                text=condition_text,
                symbols=condition_symbols,
                context=context,
                tenant_salt=eff_scope.sdr_salt,
            )
            if not trigger_sdr.active_bits:
                raise ValueError(
                    "Bedingungskontext (condition_text oder condition_symbols) darf nicht leer sein."
                )

            now_float = self.now_ts()
            now_int = int(now_float)
            with self.storage.write_transaction() as tx:
                if source_episode_id is not None:
                    ep_exists = tx.conn.execute(
                        "SELECT 1 FROM episodic_traces WHERE episode_id = ? AND tenant_id = ? AND project_id = ?",
                        (source_episode_id, eff_scope.tenant_id, eff_scope.project_id),
                    ).fetchone()
                    if ep_exists is None:
                        raise EpisodeNotFoundError(
                            f"Quell-Episode {source_episode_id!r} im Scope {eff_scope.tenant_id}/{eff_scope.project_id} nicht gefunden."
                        )

                result = partition.procedural_memory.record_outcome(
                    tx=tx,
                    trigger_bits=trigger_sdr.active_bits,
                    action_name=action_name,
                    succeeded=succeeded,
                    tool_name=tool_name,
                    parameters=parameters,
                    outcome_summary=outcome_summary,
                    reward=reward,
                    source_episode_id=source_episode_id,
                    now_ts=now_int,
                )
                self.storage.append_audit_log(
                    tx.conn,
                    agent_id=agent_id,
                    operation=AuditOperation.ACTION_OUTCOME,
                    target_id=result.policy_id,
                    details={
                        "tenant_id": eff_scope.tenant_id,
                        "project_id": eff_scope.project_id,
                        "action_name": result.action_name,
                        "tool_name": result.tool_name,
                        "succeeded": bool(succeeded),
                        "q_value": result.q_value,
                        "success_rate": result.success_rate,
                        "execution_count": result.execution_count,
                        "recommendation": result.recommendation,
                        "merged": result.merged,
                    },
                    timestamp=now_int,
                )
            self.last_activity_ts = now_float
            return result

    def suggest_action_policies(
        self,
        *,
        condition_text: str | None = None,
        condition_symbols: Sequence[str] | Mapping[str, Any] | None = None,
        context: ContextMetadata | None = None,
        min_overlap: int = 3,
        top_k: int = 5,
        scope: ScopeContext | None = None,
    ) -> ActionSuggestionResult:
        self.ensure_ready()
        eff_scope = resolve_scope(scope)
        self.governance.enforce_scope_read(eff_scope)
        partition = self.get_partition(eff_scope)

        t0 = time.perf_counter()
        q_sdr = self.encoder.encode(
            text=condition_text,
            symbols=condition_symbols,
            context=context,
            tenant_salt=eff_scope.sdr_salt,
        )
        rec, avoid, neutral = partition.procedural_memory.suggest_actions(
            q_sdr.active_bits, min_overlap=min_overlap, top_k=top_k
        )
        return ActionSuggestionResult(
            recommended=tuple(rec),
            avoid_warnings=tuple(avoid),
            neutral=tuple(neutral),
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 4),
        )
