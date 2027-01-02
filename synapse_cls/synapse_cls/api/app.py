from __future__ import annotations

import hmac
import json
import os
import signal
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.routing import Match, Mount

from synapse_cls.backups import BackupError, Backups
from synapse_cls.bridges import (
    BridgeDirection,
    BridgeStateSummary,
    BridgeSyncResult,
    list_bridge_states,
    sync_coding_agent_markdown,
)
from synapse_cls.core.engine import (
    DuplicateEpisodeError,
    EpisodeNotFoundError,
    GovernanceDeniedError,
    RateLimitExceededError,
    SynapseEngine,
)
from synapse_cls.core.extensions import (
    build_agent_briefing,
    export_knowledge_markdown,
    list_open_conflicts_detailed,
    multi_hop_reason,
    recall_temporal_window,
    resolve_conflict,
)
from synapse_cls.core.formatter import format_memory_output
from synapse_cls.core.scope import ScopeACL, ScopeContext
from synapse_cls.core.sleep_pipeline import create_sleep_llm_from_env
from synapse_cls.core.temporal_models import (
    AgentRolePreset,
    MemoryPresetConfig,
    TemporalSemanticTriple,
)
from synapse_cls.desktop import LAUNCH_CODE_PATH, LAUNCH_FOCUS_PATH, LAUNCH_PATH, LaunchCodes
from synapse_cls.eval.runner import run_eval_suite
from synapse_cls.hermes_memory import HermesMemory
from synapse_cls.integrations import IntegrationError, Integrations
from synapse_cls.meaning_setup import MeaningSetup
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
    MultiHopReasoningResult,
    OpenConflictDetail,
    ProceduralPolicySummary,
    PruningResult,
    RecallResult,
    ReconsolidateResult,
    RememberResult,
    SemanticTriple,
    TemporalEventRecord,
    TrustBucket,
    UnlearnResult,
    canonical_json,
)
from synapse_cls.ops import (
    CURRENT_SCHEMA_VERSION,
    is_loopback_host,
    resolve_allowed_bridge_dirs,
    resolve_allowed_vault_dirs,
    sync_obsidian_vault,
)
from synapse_cls.ui_state import UiState
from synapse_cls.updates import Updater
from synapse_cls.vault import VaultError, VaultSync
from synapse_cls.version import __version__

_DEFAULT_CORS_ORIGINS: tuple[str, ...] = (
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
)


class RememberRequest(BaseModel):
    # Ein vertippter Feldname soll auffallen, statt Inhalt still zu verlieren.
    model_config = ConfigDict(extra="forbid")

    agent_id: str
    tenant_id: str = "default"
    project_id: str = "default"
    user_id: str = "default"
    text: str | None = None
    symbols: list[str] | dict[str, Any] | None = None
    triples: list[SemanticTriple] | None = None
    context: ContextMetadata | None = None
    tags: list[str] | None = None
    requested_trust: TrustBucket | None = None
    episode_id: str | None = None
    prev_episode_id: str | None = None
    replay_priority: float = 0.5
    is_protected: bool = False
    auto_extract: bool = True
    ttl_seconds: float | None = Field(default=None, gt=0.0)
    role_preset: AgentRolePreset | str | None = None
    valid_from_iso: str | None = None
    valid_to_iso: str | None = None
    redact_pii: bool | None = None
    corrects: str | None = None


class UndoCorrectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_id: str
    episode_id: str
    tenant_id: str = "default"
    project_id: str = "default"
    user_id: str = "default"


class RecallRequest(BaseModel):
    # Ein vertippter Feldname soll auffallen, statt Inhalt still zu verlieren.
    model_config = ConfigDict(extra="forbid")

    query_text: str | None = None
    symbols: list[str] | dict[str, Any] | None = None
    triples: list[SemanticTriple] | None = None
    context: ContextMetadata | None = None
    top_k: int = Field(default=5, ge=1, le=100)
    include_history: bool = False
    output_format: Literal["auto", "markdown", "yaml", "json", "toon"] | None = None
    format_purpose: str = "rules_or_briefing"
    tenant_id: str = "default"
    project_id: str = "default"
    user_id: str = "default"
    agent_id: str | None = None
    as_of_event_iso: str | None = None
    as_of_write_iso: str | None = None


class ReconsolidateRequest(BaseModel):
    agent_id: str
    target_episode_id: str
    new_triples: list[SemanticTriple]
    new_text: str | None = None
    new_symbols: list[str] | dict[str, Any] | None = None
    new_context: ContextMetadata | None = None
    conflict_id: str | None = None


class UnlearnRequest(BaseModel):
    agent_id: str
    tag: str = Field(min_length=1)
    checkpoint_wal: bool = True
    tenant_id: str = "default"
    project_id: str = "default"


class SleepRequest(BaseModel):
    agent_id: str = Field(min_length=1)
    batch_size: int = Field(default=50, ge=1, le=1000)
    consolidation_step: float = Field(default=0.5, gt=0.0, le=1.0)
    cycles: int = Field(default=1, ge=1, le=20)
    tenant_id: str = "default"
    project_id: str = "default"


class PruneRequest(BaseModel):
    # Ältere Aufrufer mit compress_only sollen einen Fehler sehen statt einer vollen Bereinigung.
    model_config = ConfigDict(extra="forbid")

    agent_id: str = Field(min_length=1)
    retention_threshold: float | None = Field(default=None, ge=0.0, le=1.0)


class AgentPolicyUpdateRequest(BaseModel):
    admin_agent_id: str = Field(min_length=1)
    max_trust_bucket: TrustBucket | None = None
    can_write: bool | None = None
    can_reconsolidate: bool | None = None
    can_unlearn: bool | None = None
    is_quarantined: bool | None = None
    rate_limit_per_min: int | None = Field(default=None, ge=0)


class MultiHopReasonRequest(BaseModel):
    query_text: str | None = None
    symbols: list[str] | None = None
    max_hops: int = Field(default=3, ge=1, le=5)
    min_edge_weight: float = Field(default=0.25, ge=0.0, le=1.0)
    max_paths: int = Field(default=10, ge=1, le=50)
    use_quantum_walk: bool | None = None
    evolution_time: float = Field(default=1.5, gt=0.0, le=50.0)
    tenant_id: str = "default"
    project_id: str = "default"
    user_id: str = "default"
    agent_id: str | None = None


class QuantumConfigUpdateRequest(BaseModel):
    agent_id: str = Field(min_length=1)
    semantic_backend: Literal["auto", "onnx", "ngram"] | None = None
    semantic_model_name: str | None = None
    semantic_local_files_only: bool | None = None
    use_low_rank_projection: bool | None = None
    low_rank_bond_dim: int | None = Field(default=None, ge=4, le=128)
    use_phasor_binding: bool | None = None
    phasor_dim: int | None = Field(default=None, ge=8, le=8192)
    use_qubo_replay: bool | None = None
    qubo_redundancy_weight: float | None = Field(default=None, ge=0.0, le=2.0)
    use_quantum_walk_reasoning: bool | None = None
    quantum_walk_max_subgraph: int | None = Field(default=None, ge=8, le=128)
    use_sdr_margin_guard: bool | None = None
    margin_guard_threshold: float | None = Field(default=None, ge=-10.0, le=10.0)
    hash_algorithm: Literal["sha256", "sha3_256", "blake2b"] | None = None


class ConflictResolveRequest(BaseModel):
    agent_id: str
    conflict_id: str
    decision: Literal[
        "keep_existing_quarantine_new",
        "accept_new_reconsolidate",
        "keep_both_separate",
    ]
    confirmed_triples: list[SemanticTriple] | None = None


class PresetUpdateRequest(BaseModel):
    agent_id: str = Field(min_length=1)
    preset_name: Literal["synapse_cls", "mem0_add_update", "graphiti_bitemporal", "letta_sleep"]
    auto_supersede_functional: bool | None = None
    keep_invalidated_history: bool | None = None
    recency_half_life_hours: float | None = Field(default=None, gt=0.0)
    enable_sleep_llm: bool | None = None
    sleep_idle_seconds: int | None = Field(default=None, ge=1)
    soft_delete_grace_hours: float | None = Field(default=None, ge=0.0)
    output_format: Literal["auto", "markdown", "yaml", "json", "toon"] | None = None


class HypothesisReviewRequest(BaseModel):
    agent_id: str
    approve: bool = True


class PolicySelectRequest(BaseModel):
    context_cues: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    goal: str = ""
    top_k: int = Field(default=1, ge=1, le=20)


class ScopeACLUpdateRequest(BaseModel):
    admin_agent_id: str = Field(min_length=1)
    tenant_id: str = Field(min_length=1)
    project_id: str = Field(default="default", min_length=1)
    target_agent_id: str = Field(min_length=1)
    can_read: bool = True
    can_write: bool = False
    can_read_users: list[str] = Field(default_factory=lambda: ["self"])
    can_cross_project: bool = False
    max_trust_bucket: TrustBucket | None = None


class ObsidianSyncRequest(BaseModel):
    agent_id: str = Field(min_length=1)
    vault_dir: str | None = None
    bidirectional: bool = False
    tenant_id: str = "default"
    project_id: str = "default"
    user_id: str = "default"
    redact_pii: bool | None = None


class AgentMarkdownSyncRequest(BaseModel):
    agent_id: str = Field(min_length=1)
    file_path: str = Field(min_length=1)
    direction: BridgeDirection = "both"
    max_chars: int = Field(default=3200, ge=256, le=32000)
    tenant_id: str = "default"
    project_id: str = "default"
    user_id: str = "default"
    redact_pii: bool | None = None
    tags: list[str] | None = None


class ActionOutcomeRequest(BaseModel):
    agent_id: str = Field(min_length=1)
    condition_text: str | None = None
    condition_symbols: list[str] | dict[str, Any] | None = None
    context: ContextMetadata | None = None
    action_name: str = Field(min_length=1)
    succeeded: bool
    tool_name: str | None = None
    parameters: dict[str, Any] | None = None
    outcome_summary: str | None = None
    reward: float | None = Field(default=None, ge=-1.0, le=1.0)
    source_episode_id: str | None = None
    tenant_id: str = "default"
    project_id: str = "default"
    user_id: str = "default"


class ActionSuggestRequest(BaseModel):
    condition_text: str | None = None
    condition_symbols: list[str] | dict[str, Any] | None = None
    context: ContextMetadata | None = None
    min_overlap: int = Field(default=3, ge=1, le=32)
    top_k: int = Field(default=5, ge=1, le=20)
    tenant_id: str = "default"
    project_id: str = "default"
    user_id: str = "default"
    agent_id: str | None = None


class EvalRunRequest(BaseModel):
    agent_id: str = Field(min_length=1)
    suite: Literal["core_ablation", "bitemporal", "isolation", "retrieval_baseline", "all"] = "bitemporal"
    seed: int = Field(default=42, ge=0, le=1_000_000)


def _build_quantum_status_payload(engine: SynapseEngine) -> dict[str, Any]:
    sem_enc = engine.encoder.semantic_encoder
    return {
        "semantic_backend": sem_enc.backend_name,
        "low_rank_enabled": sem_enc.low_rank_enabled,
        "low_rank_compression_ratio": round(sem_enc.compression_ratio, 4),
        "embedding_cache_size": sem_enc.cache_size,
        "phasor_active": engine.phasor_space is not None,
        "phasor_dim": (
            engine.phasor_space.dim
            if engine.phasor_space is not None
            else engine.config.quantum.phasor_dim
        ),
        "margin_guard": {
            "enabled": engine.margin_guard is not None,
            "ready": engine.margin_guard.is_ready if engine.margin_guard is not None else False,
            "pos_updates": engine.margin_guard.pos_updates if engine.margin_guard is not None else 0,
            "neg_updates": engine.margin_guard.neg_updates if engine.margin_guard is not None else 0,
        },
        "config": engine.config.quantum.model_dump(mode="json"),
    }


class LaunchRequest(BaseModel):
    code: str = Field(max_length=200)


class LaunchCodeRequest(BaseModel):
    secret: str = Field(max_length=200)


class MeaningRequest(BaseModel):
    enabled: bool


class SwitchConfirmation(BaseModel):
    """Bestätigt das Umstellen eines Eintrags, der bisher auf eine andere Datenbank zeigt."""

    # Die Datenbank, die der Mensch als bisherige gesehen hat; gilt nur, solange sie noch eingetragen ist.
    replace: str | None = Field(default=None, max_length=4096)
    # Zweite Bestätigung: von einer Datenbank mit Notizen auf eine leere.
    accept_empty: bool = False


class IntegrationRequest(SwitchConfirmation):
    id: str = Field(max_length=40)
    action: Literal["connect", "disconnect", "template"]


class MemoryRulesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    enabled: bool


class ClaudeContextRequest(SwitchConfirmation):
    enabled: bool


class BackupRequest(BaseModel):
    action: Literal["create", "restore"]
    name: str = Field(default="", max_length=80)


class VaultRequest(BaseModel):
    action: Literal["connect", "sync", "disconnect"]
    path: str = Field(default="", max_length=1024)


class UiStateRequest(BaseModel):
    values: dict[str, str]


class UpdateRequest(BaseModel):
    action: Literal["check", "install", "restart"]


def _extract_bearer_token(auth_header: str | None) -> str | None:
    if not auth_header:
        return None
    parts = auth_header.strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token or None


def _parse_cors_origins() -> list[str]:
    raw = os.environ.get("SYNAPSE_CORS_ORIGINS", "").strip()
    if not raw:
        return list(_DEFAULT_CORS_ORIGINS)
    origins = [item.strip() for item in raw.split(",") if item.strip()]
    return origins or list(_DEFAULT_CORS_ORIGINS)


def _require_loopback_client(request: Request, what: str) -> None:
    client_host = request.client.host if request.client else ""
    if client_host not in {"127.0.0.1", "::1", "localhost", "testclient"}:
        raise HTTPException(status_code=403, detail=f"{what} nur über Loopback (localhost) zulässig.")


def _is_local_url(url: str) -> bool:
    try:
        host = urlsplit(url).hostname
    except ValueError:
        return False
    return host is not None and is_loopback_host(host)


def get_synced_engine(request: Request) -> SynapseEngine:
    eng: SynapseEngine = request.app.state.synapse_engine
    eng.ensure_ready()
    return eng


SyncedEngine = Annotated[SynapseEngine, Depends(get_synced_engine)]


def create_app(
    engine: SynapseEngine,
    *,
    api_token: str | None = None,
    require_auth: bool = False,
    local_only: bool = False,
    vault_dir: Path | str | None = None,
    workspace_dir: Path | str | None = None,
    static_dir: Path | None = None,
    shutdown_callback: Callable[[], None] | None = None,
    launch_codes: LaunchCodes | None = None,
    updater: Updater | None = None,
    backups: Backups | None = None,
    vault: VaultSync | None = None,
    focus_callback: Callable[[], None] | None = None,
    ui_state: UiState | None = None,
) -> FastAPI:
    raw_token = api_token if api_token is not None else os.environ.get("SYNAPSE_API_TOKEN", "")
    effective_token = raw_token.strip() or None
    if require_auth and not effective_token:
        raise ValueError("SYNAPSE_API_TOKEN ist erforderlich, wenn API-Authentifizierung aktiv ist.")
    auth_enabled = effective_token is not None or require_auth

    env_vault = os.environ.get("SYNAPSE_VAULT_DIR", "").strip()
    configured_vault: Path | None = (
        Path(vault_dir).expanduser().resolve()
        if vault_dir is not None
        else (Path(env_vault).expanduser().resolve() if env_vault else None)
    )
    env_workspace = os.environ.get("SYNAPSE_WORKSPACE_DIR", "").strip()
    configured_workspace: Path | None = (
        Path(workspace_dir).expanduser().resolve()
        if workspace_dir is not None
        else (Path(env_workspace).expanduser().resolve() if env_workspace else None)
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        engine.ensure_ready()
        engine.start_sleep_scheduler(poll_interval_seconds=1.0)
        try:
            yield
        finally:
            engine.stop_sleep_scheduler()

    app = FastAPI(title="SYNAPSE-CLS API", version=__version__, lifespan=lifespan)
    app.state.synapse_engine = engine
    meaning_setup = MeaningSetup(engine)
    app.state.meaning_setup = meaning_setup
    integrations = Integrations(engine)
    active_backups = backups or Backups(engine)
    hermes_memory = HermesMemory(engine, integrations.hermes_memory_folder())
    active_updater = updater or Updater(None)

    def _is_public_ui_file(request: Request) -> bool:
        """Nur vorhandene UI-Dateien, deren Pfad zu keiner API-Route gehört, sind ohne Token lesbar."""
        if static_dir is None or request.method not in {"GET", "HEAD"}:
            return False
        # Auf Windows würde resolve() bei "\\\\host\\share" einen fremden Rechner kontaktieren.
        if any(char in request.url.path for char in "\\:\0"):
            return False
        if any(
            not isinstance(route, Mount) and route.matches(request.scope)[0] is not Match.NONE
            for route in app.routes
        ):
            return False
        root = static_dir.resolve()
        target = (root / request.url.path.lstrip("/")).resolve()
        return target == root or (target.is_relative_to(root) and target.is_file())

    if local_only:
        allowed_origins = _parse_cors_origins()

        @app.middleware("http")
        async def _local_pages_only_middleware(request: Request, call_next: Any) -> Response:
            # Ohne Token schützt nur diese Prüfung vor fremden Webseiten (CSRF, DNS-Rebinding).
            origin = request.headers.get("origin")
            origin_ok = origin is None or origin in allowed_origins or _is_local_url(origin)
            if not origin_ok or not _is_local_url(f"//{request.headers.get('host', '')}"):
                return JSONResponse(
                    status_code=403, content={"detail": "Nur lokale Zugriffe erlaubt."}
                )
            return await call_next(request)

    if auth_enabled:

        @app.middleware("http")
        async def _bearer_auth_middleware(request: Request, call_next: Any) -> Response:
            if (
                request.method == "OPTIONS"
                or request.url.path == "/health"
                or (
                    launch_codes is not None
                    and request.url.path in {LAUNCH_PATH, LAUNCH_CODE_PATH, LAUNCH_FOCUS_PATH}
                )
                or _is_public_ui_file(request)
            ):
                return await call_next(request)
            provided = _extract_bearer_token(request.headers.get("authorization"))
            if (
                effective_token is None
                or provided is None
                or not hmac.compare_digest(
                    provided.encode("utf-8"),
                    effective_token.encode("utf-8"),
                )
            ):
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Unauthorized"},
                    headers={"WWW-Authenticate": "Bearer"},
                )
            return await call_next(request)

    # Zuletzt hinzugefügt, also außen: Auch 401-Antworten brauchen CORS-Header für die Oberfläche.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_parse_cors_origins(),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/health")
    def health(request: Request, synced_engine: SyncedEngine) -> dict[str, Any]:
        if auth_enabled:
            provided = _extract_bearer_token(request.headers.get("authorization"))
            is_authed = (
                effective_token is not None
                and provided is not None
                and hmac.compare_digest(
                    provided.encode("utf-8"),
                    effective_token.encode("utf-8"),
                )
            )
            if not is_authed:
                return {"status": "ok", "auth_required": True}
        return {
            "status": "ok",
            "version": __version__,
            "auth_enabled": auth_enabled,
            "auth_required": auth_enabled,
            "preset": synced_engine.config.preset.name,
            "semantic_backend": synced_engine.encoder.semantic_encoder.backend_name,
            "meaning_search": "on" if synced_engine.meaning.active else "off",
            "sleep_scheduler_running": synced_engine.is_sleep_scheduler_running,
            "indexed_entries": len(synced_engine.index),
            "working_memory_slots": len(synced_engine.working_memory),
            "ca3_active_episodes": synced_engine.hippocampus.active_episode_count(),
            "ca3_pairs": synced_engine.hippocampus.ca3_pair_count(),
            "semantic_nodes": len(synced_engine.semantic_memory.list_nodes()),
            "procedural_policies": len(synced_engine.procedural_memory),
        }

    if launch_codes is not None and effective_token is not None:

        @app.post(LAUNCH_PATH)
        def api_launch(req: LaunchRequest) -> dict[str, str]:
            if not launch_codes.redeem(req.code):
                raise HTTPException(status_code=403, detail="Startlink ist abgelaufen oder verbraucht.")
            return {"token": effective_token}

        @app.post(LAUNCH_CODE_PATH)
        def api_launch_code(req: LaunchCodeRequest) -> dict[str, str]:
            if not launch_codes.knows(req.secret):
                raise HTTPException(status_code=403, detail="Unbekannte Instanz.")
            return {"code": launch_codes.issue()}

        if focus_callback is not None:

            @app.post(LAUNCH_FOCUS_PATH)
            def api_launch_focus(req: LaunchCodeRequest) -> dict[str, bool]:
                # Ein zweiter Doppelklick holt das offene Fenster nach vorne, statt einen zweiten Server zu starten.
                if not launch_codes.knows(req.secret):
                    raise HTTPException(status_code=403, detail="Unbekannte Instanz.")
                focus_callback()
                return {"focused": True}

    @app.get("/api/meaning")
    def api_meaning() -> dict[str, Any]:
        engine.ensure_ready()
        return meaning_setup.status()

    @app.post("/api/meaning")
    def api_set_meaning(req: MeaningRequest) -> dict[str, Any]:
        engine.ensure_ready()
        try:
            meaning_setup.set_enabled(req.enabled)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return meaning_setup.status()

    @app.get("/api/integrations")
    def api_integrations(request: Request) -> dict[str, Any]:
        _require_loopback_client(request, "Integrationen sind")
        return integrations.overview()

    @app.post("/api/integrations")
    def api_change_integration(
        req: IntegrationRequest, request: Request, synced_engine: SyncedEngine
    ) -> dict[str, Any]:
        _require_loopback_client(request, "Integrationen sind")
        step = {
            "connect": partial(integrations.connect, replace=req.replace, accept_empty=req.accept_empty),
            "disconnect": integrations.disconnect,
            "template": integrations.template,
        }[req.action]
        try:
            return step(req.id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Unbekannte Integration.") from exc
        except (IntegrationError, OSError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/claude-context")
    def api_claude_context(req: ClaudeContextRequest, request: Request) -> dict[str, Any]:
        _require_loopback_client(request, "Integrationen sind")
        try:
            return integrations.set_claude_context(req.enabled, replace=req.replace, accept_empty=req.accept_empty)
        except (IntegrationError, OSError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/memory-rules")
    def api_memory_rules(req: MemoryRulesRequest, request: Request) -> dict[str, Any]:
        _require_loopback_client(request, "Integrationen sind")
        try:
            return integrations.set_rules(req.id, req.enabled)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Unbekannte Anweisungsdatei.") from exc
        except (IntegrationError, OSError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/hermes-memory")
    def api_hermes_memory(request: Request) -> dict[str, Any]:
        _require_loopback_client(request, "Erinnerungen von Hermes sind")
        return hermes_memory.status()

    @app.post("/api/hermes-memory")
    def api_import_hermes_memory(request: Request, synced_engine: SyncedEngine) -> dict[str, Any]:
        _require_loopback_client(request, "Erinnerungen von Hermes sind")
        try:
            active_backups.create()
        except BackupError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return hermes_memory.import_new()

    @app.get("/api/backups")
    def api_backups() -> dict[str, Any]:
        return active_backups.status()

    @app.post("/api/backups")
    def api_run_backup(req: BackupRequest, request: Request) -> dict[str, Any]:
        _require_loopback_client(request, "Sicherungen sind")
        try:
            if req.action == "create":
                active_backups.create()
            else:
                active_backups.restore(req.name)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Diese Sicherung gibt es nicht mehr.") from exc
        except BackupError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return active_backups.status()

    def _require_vault() -> VaultSync:
        if vault is None:
            raise HTTPException(status_code=404, detail="Der Obsidian-Abgleich ist hier nicht eingerichtet.")
        return vault

    @app.get("/api/vault")
    def api_vault(request: Request) -> dict[str, Any]:
        _require_loopback_client(request, "Vaults sind")
        return _require_vault().status()

    @app.post("/api/vault")
    def api_change_vault(req: VaultRequest, request: Request) -> dict[str, Any]:
        _require_loopback_client(request, "Vaults sind")
        active_vault = _require_vault()
        try:
            if req.action == "disconnect":
                active_vault.disconnect()
            else:
                if req.action == "connect":
                    # Danach können Dateien aus dem Vault Notizen ändern.
                    active_vault.connect(req.path, before=active_backups.create)
                active_vault.run(settle_s=0)
        except (VaultError, BackupError, OSError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return active_vault.status()

    def _require_ui_state() -> UiState:
        if ui_state is None:
            raise HTTPException(status_code=404, detail="Hier merkt sich der Server keine Werte der Oberfläche.")
        return ui_state

    @app.get("/api/ui-state")
    def api_ui_state() -> dict[str, Any]:
        return {"values": _require_ui_state().load()}

    @app.put("/api/ui-state")
    def api_save_ui_state(req: UiStateRequest) -> dict[str, Any]:
        try:
            _require_ui_state().save(req.values)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"Werte nicht gespeichert: {exc}") from exc
        return {"saved": True}

    @app.get("/api/update")
    def api_update() -> dict[str, Any]:
        return active_updater.status()

    @app.post("/api/update")
    def api_run_update(req: UpdateRequest, request: Request) -> dict[str, Any]:
        _require_loopback_client(request, "Updates sind")
        step = {
            "check": active_updater.check,
            "install": active_updater.install,
            "restart": active_updater.request_restart,
        }[req.action]
        try:
            step()
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return active_updater.status()

    @app.get("/api/auth/check")
    def api_auth_check() -> dict[str, Any]:
        return {
            "status": "ok",
            "auth_enabled": auth_enabled,
            "authenticated": True,
        }

    @app.get("/api/state")
    def api_state(synced_engine: SyncedEngine) -> dict[str, Any]:
        open_conflicts = synced_engine.list_conflicts(
            state=ConflictResolutionState.OPEN, limit=500
        )
        scheduler_running = synced_engine.is_sleep_scheduler_running
        next_sleep_in_sec = (
            int(synced_engine.config.preset.sleep_idle_seconds) if scheduler_running else None
        )
        return {
            "semantic_backend": synced_engine.encoder.semantic_encoder.backend_name,
            "hms_trace_count": synced_engine.hippocampus.active_episode_count(),
            "ca3_pair_refcount_size": synced_engine.hippocampus.ca3_pair_count(),
            "nsm_node_count": len(synced_engine.semantic_memory.list_nodes()),
            "nsm_edge_count": len(synced_engine.semantic_memory.list_edges()),
            "bgpm_policy_count": len(synced_engine.procedural_memory),
            "wm_slot_count": len(synced_engine.working_memory),
            "conflict_trace_count": len(open_conflicts),
            "indexed_entries": len(synced_engine.index),
            "preset": synced_engine.config.preset.name,
            "sleep_scheduler_running": scheduler_running,
            "next_sleep_in_sec": next_sleep_in_sec,
            "schema_version": CURRENT_SCHEMA_VERSION,
            "active_partition_count": synced_engine.partitions.get_stats()["active_partition_count"],
            "bridge_count": len(list_bridge_states(synced_engine)),
        }

    @app.get("/api/episodes/recent")
    def api_recent_episodes(
        synced_engine: SyncedEngine,
        limit: int = Query(default=20, ge=1, le=200),
    ) -> dict[str, Any]:
        return {"episodes": synced_engine.list_recent_episodes(limit=limit)}

    @app.post("/api/policy/select")
    def api_select_policy(
        req: PolicySelectRequest,
        synced_engine: SyncedEngine,
    ) -> dict[str, Any]:
        cues = [*req.context_cues, *req.tags]
        query_text = req.goal.strip() or (" ".join(cues) if cues else None)
        if not query_text and not cues:
            return {"policy": None}
        sdr = synced_engine.encoder.encode(text=query_text, symbols=cues or None)
        matches = synced_engine.procedural_memory.match_policies(
            sdr.active_bits,
            min_overlap=1,
            top_k=req.top_k,
        )
        if not matches:
            return {"policy": None}
        best_pol, _score = matches[0]
        summary = best_pol.to_summary()
        action_seq = [
            json.dumps(step, ensure_ascii=False) if isinstance(step, dict) else str(step)
            for step in summary.action_plan
        ]
        return {
            "policy": {
                "policy_id": summary.policy_id,
                "expected_reward": summary.q_value,
                "action_sequence": action_seq,
                "trigger_tags": list(summary.source_episode_ids),
            }
        }

    @app.post("/remember", response_model=RememberResult)
    def remember(req: RememberRequest, synced_engine: SyncedEngine) -> RememberResult:
        try:
            scope = ScopeContext(
                tenant_id=req.tenant_id,
                project_id=req.project_id,
                user_id=req.user_id,
                agent_id=req.agent_id,
            )
            return synced_engine.encode_episode(
                agent_id=req.agent_id,
                text=req.text,
                symbols=req.symbols,
                triples=req.triples,
                context=req.context,
                tags=req.tags,
                requested_trust=req.requested_trust,
                episode_id=req.episode_id,
                prev_episode_id=req.prev_episode_id,
                replay_priority=req.replay_priority,
                is_protected=req.is_protected,
                auto_extract=req.auto_extract,
                ttl_seconds=req.ttl_seconds,
                role_preset=req.role_preset,
                scope=scope,
                valid_from_iso=req.valid_from_iso,
                valid_to_iso=req.valid_to_iso,
                redact_pii=req.redact_pii,
                corrects=req.corrects,
            )
        except RateLimitExceededError as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        except GovernanceDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except EpisodeNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except DuplicateEpisodeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/corrections/undo")
    def undo_correction(req: UndoCorrectionRequest, synced_engine: SyncedEngine) -> dict[str, Any]:
        scope = ScopeContext(
            tenant_id=req.tenant_id, project_id=req.project_id, user_id=req.user_id, agent_id=req.agent_id
        )
        try:
            return synced_engine.undo_correction(req.agent_id, req.episode_id, scope=scope)
        except RateLimitExceededError as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        except GovernanceDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except EpisodeNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/recall", response_model=RecallResult)
    def recall(req: RecallRequest, synced_engine: SyncedEngine) -> RecallResult:
        try:
            scope = ScopeContext(
                tenant_id=req.tenant_id,
                project_id=req.project_id,
                user_id=req.user_id,
                agent_id=req.agent_id,
            )
            return synced_engine.retrieve_and_reconstruct(
                query_text=req.query_text,
                symbols=req.symbols,
                triples=req.triples,
                context=req.context,
                top_k=req.top_k,
                include_history=req.include_history,
                output_format=req.output_format,
                format_purpose=req.format_purpose,
                scope=scope,
                as_of_event_iso=req.as_of_event_iso,
                as_of_write_iso=req.as_of_write_iso,
            )
        except GovernanceDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/reconsolidate", response_model=ReconsolidateResult)
    def reconsolidate(
        req: ReconsolidateRequest,
        synced_engine: SyncedEngine,
    ) -> ReconsolidateResult:
        try:
            return synced_engine.reconsolidate(
                agent_id=req.agent_id,
                target_episode_id=req.target_episode_id,
                new_triples=req.new_triples,
                new_text=req.new_text,
                new_symbols=req.new_symbols,
                new_context=req.new_context,
                conflict_id=req.conflict_id,
            )
        except EpisodeNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except GovernanceDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/unlearn", response_model=UnlearnResult)
    def unlearn(req: UnlearnRequest, synced_engine: SyncedEngine) -> UnlearnResult:
        try:
            scope = ScopeContext(
                tenant_id=req.tenant_id,
                project_id=req.project_id,
                agent_id=req.agent_id,
            )
            res = synced_engine.unlearn_tag(
                agent_id=req.agent_id,
                tag=req.tag,
                checkpoint_wal=req.checkpoint_wal,
                scope=scope,
            )
            if configured_vault is not None:
                sync_obsidian_vault(synced_engine, configured_vault)
            return res
        except GovernanceDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/sleep", response_model=ConsolidationResult)
    def sleep(req: SleepRequest, synced_engine: SyncedEngine) -> ConsolidationResult:
        try:
            synced_engine.require_writer_agent(req.agent_id, "SLEEP")
            scope = ScopeContext(
                tenant_id=req.tenant_id,
                project_id=req.project_id,
                agent_id=req.agent_id,
            )
            sleep_llm = create_sleep_llm_from_env(synced_engine.config)
            res = synced_engine.consolidate_and_replay(
                batch_size=req.batch_size,
                consolidation_step=req.consolidation_step,
                cycles=req.cycles,
                sleep_llm=sleep_llm,
                scope=scope,
            )
            if configured_vault is not None:
                sync_obsidian_vault(synced_engine, configured_vault)
            return res
        except GovernanceDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/scopes/acls", response_model=list[ScopeACL])
    def list_scopes_acls(
        synced_engine: SyncedEngine,
        tenant_id: str | None = Query(default=None),
        project_id: str | None = Query(default=None),
    ) -> list[ScopeACL]:
        return synced_engine.list_scope_acls(tenant_id=tenant_id, project_id=project_id)

    @app.put("/api/scopes/acls", response_model=ScopeACL)
    def upsert_scope_acl(
        req: ScopeACLUpdateRequest,
        synced_engine: SyncedEngine,
    ) -> ScopeACL:
        try:
            return synced_engine.set_scope_acl(
                admin_agent_id=req.admin_agent_id,
                tenant_id=req.tenant_id,
                project_id=req.project_id,
                target_agent_id=req.target_agent_id,
                can_read=req.can_read,
                can_write=req.can_write,
                can_read_users=tuple(req.can_read_users),
                can_cross_project=req.can_cross_project,
                max_trust_bucket=req.max_trust_bucket,
            )
        except GovernanceDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/partitions/stats")
    def partition_stats(synced_engine: SyncedEngine) -> dict[str, Any]:
        return synced_engine.partitions.get_stats()

    @app.post("/prune", response_model=PruningResult)
    def prune(req: PruneRequest, synced_engine: SyncedEngine) -> PruningResult:
        try:
            return synced_engine.execute_pruning_cycle(
                agent_id=req.agent_id,
                retention_threshold=req.retention_threshold,
            )
        except GovernanceDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @app.get("/conflicts", response_model=list[ConflictLink])
    def conflicts(
        synced_engine: SyncedEngine,
        state: Annotated[ConflictResolutionState | None, Query()] = None,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
    ) -> list[ConflictLink]:
        return synced_engine.list_conflicts(state=state, limit=limit)

    @app.get("/audit")
    def audit(
        synced_engine: SyncedEngine,
        operation: Annotated[AuditOperation | None, Query()] = None,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
    ) -> list[dict[str, Any]]:
        return synced_engine.list_audit_log(limit=limit, operation=operation)

    @app.get("/policies/procedural", response_model=list[ProceduralPolicySummary])
    def procedural_policies(synced_engine: SyncedEngine) -> list[ProceduralPolicySummary]:
        return [p.to_summary() for p in synced_engine.procedural_memory.list_policies()]

    @app.post("/api/procedural/outcome", response_model=ActionOutcomeResult)
    def record_action_outcome_endpoint(
        req: ActionOutcomeRequest,
        synced_engine: SyncedEngine,
    ) -> ActionOutcomeResult:
        try:
            scope = ScopeContext(
                tenant_id=req.tenant_id,
                project_id=req.project_id,
                user_id=req.user_id,
                agent_id=req.agent_id,
            )
            return synced_engine.record_action_outcome(
                req.agent_id,
                condition_text=req.condition_text,
                condition_symbols=req.condition_symbols,
                context=req.context,
                action_name=req.action_name,
                succeeded=req.succeeded,
                tool_name=req.tool_name,
                parameters=req.parameters,
                outcome_summary=req.outcome_summary,
                reward=req.reward,
                source_episode_id=req.source_episode_id,
                scope=scope,
            )
        except EpisodeNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except GovernanceDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/procedural/suggest", response_model=ActionSuggestionResult)
    def suggest_action_policies_endpoint(
        req: ActionSuggestRequest,
        synced_engine: SyncedEngine,
    ) -> ActionSuggestionResult:
        try:
            scope = ScopeContext(
                tenant_id=req.tenant_id,
                project_id=req.project_id,
                user_id=req.user_id,
                agent_id=req.agent_id,
            )
            return synced_engine.suggest_action_policies(
                condition_text=req.condition_text,
                condition_symbols=req.condition_symbols,
                context=req.context,
                min_overlap=req.min_overlap,
                top_k=req.top_k,
                scope=scope,
            )
        except GovernanceDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/agents", response_model=list[AgentPolicy])
    def list_agents(synced_engine: SyncedEngine) -> list[AgentPolicy]:
        return synced_engine.list_agent_policies()

    @app.get("/agents/{agent_id}/policy", response_model=AgentPolicy)
    def get_policy(agent_id: str, synced_engine: SyncedEngine) -> AgentPolicy:
        pol = synced_engine.get_agent_policy(agent_id)
        if pol is None:
            raise HTTPException(status_code=404, detail=f"Agent {agent_id!r} nicht gefunden.")
        return pol

    @app.put("/agents/{agent_id}/policy", response_model=AgentPolicy)
    def put_policy(
        agent_id: str,
        req: AgentPolicyUpdateRequest,
        synced_engine: SyncedEngine,
    ) -> AgentPolicy:
        try:
            return synced_engine.update_agent_policy(
                admin_agent_id=req.admin_agent_id,
                target_agent_id=agent_id,
                max_trust_bucket=req.max_trust_bucket,
                can_write=req.can_write,
                can_reconsolidate=req.can_reconsolidate,
                can_unlearn=req.can_unlearn,
                is_quarantined=req.is_quarantined,
                rate_limit_per_min=req.rate_limit_per_min,
            )
        except GovernanceDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    # ------------------------------------------------------------------
    # v4.0 / v5.0 Kognitive Erweiterungen & Adaptiver Formatter
    # ------------------------------------------------------------------

    @app.get("/api/timeline", response_model=list[TemporalEventRecord])
    def timeline(
        synced_engine: SyncedEngine,
        start_ts: int = Query(...),
        end_ts: int = Query(...),
        location: str | None = Query(default=None),
        include_quarantined: bool = Query(default=False),
        limit: int = Query(default=25, ge=1, le=250),
        as_of_event_iso: str | None = Query(default=None),
        as_of_write_iso: str | None = Query(default=None),
        include_history: bool = Query(default=False),
        tenant_id: str = Query(default="default"),
        project_id: str = Query(default="default"),
        user_id: str = Query(default="default"),
        agent_id: str | None = Query(default=None),
    ) -> list[TemporalEventRecord]:
        try:
            scope = ScopeContext(
                tenant_id=tenant_id,
                project_id=project_id,
                user_id=user_id,
                agent_id=agent_id,
            )
            return recall_temporal_window(
                synced_engine,
                start_ts=start_ts,
                end_ts=end_ts,
                location=location,
                include_quarantined=include_quarantined,
                limit=limit,
                scope=scope,
                as_of_event_iso=as_of_event_iso,
                as_of_write_iso=as_of_write_iso,
                include_history=include_history,
            )
        except GovernanceDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/reason", response_model=MultiHopReasoningResult)
    def reason(
        req: MultiHopReasonRequest,
        synced_engine: SyncedEngine,
    ) -> MultiHopReasoningResult:
        try:
            scope = ScopeContext(
                tenant_id=req.tenant_id,
                project_id=req.project_id,
                user_id=req.user_id,
                agent_id=req.agent_id,
            )
            return multi_hop_reason(
                synced_engine,
                query_text=req.query_text,
                symbols=req.symbols,
                max_hops=req.max_hops,
                min_edge_weight=req.min_edge_weight,
                max_paths=req.max_paths,
                use_quantum_walk=req.use_quantum_walk,
                evolution_time=req.evolution_time,
                scope=scope,
            )
        except GovernanceDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/quantum/status")
    def get_quantum_status(synced_engine: SyncedEngine) -> dict[str, Any]:
        return _build_quantum_status_payload(synced_engine)

    @app.post("/api/quantum/config")
    def update_quantum_config(
        req: QuantumConfigUpdateRequest,
        synced_engine: SyncedEngine,
    ) -> dict[str, Any]:
        try:
            synced_engine.require_privileged_agent(req.agent_id, "QUANTUM_CONFIG_UPDATE")
        except GovernanceDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

        updates = req.model_dump(exclude={"agent_id"}, exclude_none=True)
        try:
            if updates:
                synced_engine.set_quantum_config(updates)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _build_quantum_status_payload(synced_engine)

    @app.get("/api/conflicts/detailed", response_model=list[OpenConflictDetail])
    def conflicts_detailed(
        synced_engine: SyncedEngine,
        limit: int = Query(default=50, ge=1, le=500),
    ) -> list[OpenConflictDetail]:
        return list_open_conflicts_detailed(synced_engine, limit=limit)

    @app.post("/api/conflicts/resolve", response_model=ConflictResolutionResult)
    def resolve_memory_conflict(
        req: ConflictResolveRequest,
        synced_engine: SyncedEngine,
    ) -> ConflictResolutionResult:
        try:
            return resolve_conflict(
                synced_engine,
                agent_id=req.agent_id,
                conflict_id=req.conflict_id,
                decision=req.decision,
                confirmed_triples=req.confirmed_triples,
            )
        except GovernanceDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except EpisodeNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/briefing", response_class=PlainTextResponse)
    def briefing(
        synced_engine: SyncedEngine,
        max_chars: int = Query(default=2400, ge=64, le=32000),
    ) -> PlainTextResponse:
        return PlainTextResponse(build_agent_briefing(synced_engine, max_chars=max_chars))

    @app.get("/api/export/markdown")
    def export_markdown(synced_engine: SyncedEngine) -> Response:
        md = export_knowledge_markdown(synced_engine)
        return Response(
            content=md,
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="synapse_knowledge.md"'},
        )

    @app.get("/preset", response_model=MemoryPresetConfig)
    def get_preset(synced_engine: SyncedEngine) -> MemoryPresetConfig:
        return synced_engine.config.preset

    @app.post("/preset", response_model=MemoryPresetConfig)
    def set_preset(
        req: PresetUpdateRequest,
        synced_engine: SyncedEngine,
    ) -> MemoryPresetConfig:
        try:
            synced_engine.require_privileged_agent(req.agent_id, "MEMORY_PRESET_UPDATE")
            return synced_engine.set_memory_preset(
                req.preset_name,
                auto_supersede_functional=req.auto_supersede_functional,
                keep_invalidated_history=req.keep_invalidated_history,
                recency_half_life_hours=req.recency_half_life_hours,
                enable_sleep_llm=req.enable_sleep_llm,
                sleep_idle_seconds=req.sleep_idle_seconds,
                soft_delete_grace_hours=req.soft_delete_grace_hours,
                output_format=req.output_format,
            )
        except GovernanceDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/hypotheses", response_model=list[TemporalSemanticTriple])
    def list_hypotheses(
        synced_engine: SyncedEngine,
        status: str | None = Query(default="hypothesis"),
        limit: int = Query(default=100, ge=1, le=500),
    ) -> list[TemporalSemanticTriple]:
        return synced_engine.list_hypotheses(status=status, limit=limit)

    @app.post("/api/hypotheses/{triple_id}/review", response_model=TemporalSemanticTriple)
    def review_hypothesis(
        triple_id: str,
        req: HypothesisReviewRequest,
        synced_engine: SyncedEngine,
    ) -> TemporalSemanticTriple:
        try:
            return synced_engine.approve_hypothesis(
                agent_id=req.agent_id,
                triple_id=triple_id,
                approve=req.approve,
            )
        except GovernanceDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except EpisodeNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/formatted-export")
    def formatted_export(
        synced_engine: SyncedEngine,
        format: Literal["auto", "markdown", "yaml", "json", "toon"] = Query(default="auto"),
        purpose: str = Query(default="rules_or_briefing"),
        limit: int = Query(default=100, ge=1, le=500),
    ) -> dict[str, Any]:
        triples = synced_engine.list_active_temporal_triples(limit=limit)
        if not triples:
            fallback: list[SemanticTriple] = []
            for node in synced_engine.semantic_memory.list_nodes():
                fallback.extend(node.canonical_triples)
            return format_memory_output(fallback[:limit], mode=format, purpose=purpose)
        return format_memory_output(triples, mode=format, purpose=purpose)

    @app.post("/api/obsidian/sync")
    def obsidian_sync(
        req: ObsidianSyncRequest,
        synced_engine: SyncedEngine,
    ) -> dict[str, Any]:
        try:
            synced_engine.require_writer_agent(req.agent_id, "SYNC_OBSIDIAN_VAULT")
        except GovernanceDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

        if configured_vault is None and not (req.vault_dir and req.vault_dir.strip()):
            raise HTTPException(
                status_code=400,
                detail="Kein Obsidian-Vault konfiguriert (SYNAPSE_VAULT_DIR setzen).",
            )
        allowed_roots = resolve_allowed_vault_dirs(configured_vault)
        target: Path | str = (
            req.vault_dir.strip()
            if req.vault_dir and req.vault_dir.strip()
            else (configured_vault if configured_vault is not None else allowed_roots[0])
        )
        try:
            scope = ScopeContext(
                tenant_id=req.tenant_id,
                project_id=req.project_id,
                user_id=req.user_id,
                agent_id=req.agent_id,
            )
            summary = sync_obsidian_vault(
                synced_engine,
                target,
                allowed_roots=allowed_roots,
                bidirectional=req.bidirectional,
                agent_id=req.agent_id,
                scope=scope,
                redact_pii=req.redact_pii,
            )
        except GovernanceDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"status": "ok", **summary}

    @app.post("/api/bridges/agent-md/sync", response_model=BridgeSyncResult)
    def bridge_agent_md_sync(
        req: AgentMarkdownSyncRequest,
        synced_engine: SyncedEngine,
    ) -> BridgeSyncResult:
        allowed_roots = resolve_allowed_bridge_dirs(configured_workspace)
        try:
            scope = ScopeContext(
                tenant_id=req.tenant_id,
                project_id=req.project_id,
                user_id=req.user_id,
                agent_id=req.agent_id,
            )
            return sync_coding_agent_markdown(
                synced_engine,
                req.file_path,
                agent_id=req.agent_id,
                direction=req.direction,
                max_chars=req.max_chars,
                scope=scope,
                allowed_roots=allowed_roots,
                redact_pii=req.redact_pii,
                tags=req.tags,
            )
        except GovernanceDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/bridges/status", response_model=list[BridgeStateSummary])
    def bridge_status(
        synced_engine: SyncedEngine,
        bridge_name: str | None = Query(default=None),
        tenant_id: str | None = Query(default=None),
        project_id: str | None = Query(default=None),
    ) -> list[BridgeStateSummary]:
        return list_bridge_states(
            synced_engine,
            bridge_name=bridge_name,
            tenant_id=tenant_id,
            project_id=project_id,
        )

    @app.get("/api/eval/latest")
    def eval_latest(synced_engine: SyncedEngine) -> dict[str, Any]:
        with synced_engine.storage.read_connection(consistent_snapshot=False) as rconn:
            row = rconn.execute(
                "SELECT value_json, updated_at FROM system_kv_state WHERE key = 'eval_latest_report'"
            ).fetchone()
        if row is None:
            return {"available": False, "updated_at": None, "report": None}
        try:
            parsed = json.loads(str(row["value_json"]))
        except (TypeError, ValueError):
            parsed = None
        if not isinstance(parsed, dict):
            return {"available": False, "updated_at": None, "report": None}
        return {
            "available": True,
            "updated_at": int(row["updated_at"]),
            "report": parsed,
        }

    @app.post("/api/eval/run")
    def eval_run(
        req: EvalRunRequest,
        synced_engine: SyncedEngine,
    ) -> dict[str, Any]:
        try:
            synced_engine.require_writer_agent(req.agent_id, "EVAL_RUN")
        except GovernanceDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

        report = run_eval_suite(suite=req.suite, seed=req.seed)
        report_dict = report.model_dump(mode="json")
        now_ts = int(synced_engine.now_ts())
        payload_json = canonical_json(report_dict)
        with synced_engine.storage.write_transaction() as tx:
            tx.conn.execute(
                """
                INSERT INTO system_kv_state (key, value_json, updated_at)
                VALUES ('eval_latest_report', ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (payload_json, now_ts),
            )
        return {
            "available": True,
            "updated_at": now_ts,
            "report": report_dict,
        }

    @app.post("/api/shutdown")
    def api_shutdown(request: Request, synced_engine: SyncedEngine) -> dict[str, Any]:
        _require_loopback_client(request, "Graceful Shutdown ist")

        def _trigger_graceful_exit() -> None:
            try:
                synced_engine.stop_sleep_scheduler()
            finally:
                if shutdown_callback is not None:
                    shutdown_callback()
                elif os.name == "nt":
                    os.kill(os.getpid(), signal.SIGINT)
                else:
                    os.kill(os.getpid(), signal.SIGTERM)

        timer = threading.Timer(0.15, _trigger_graceful_exit)
        timer.daemon = True
        timer.start()
        return {"status": "shutting_down"}

    if static_dir is not None:
        app.mount("/", StaticFiles(directory=str(static_dir), html=True), name="observatory-ui")

    return app
