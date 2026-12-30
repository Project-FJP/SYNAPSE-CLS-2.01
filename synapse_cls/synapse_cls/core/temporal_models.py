from __future__ import annotations

import datetime as dt
import math
import uuid
from enum import StrEnum
from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator

from synapse_cls.models import SemanticTriple, TrustBucket


def utc_now_iso() -> str:
    """Gibt einen kanonischen UTC-ISO-8601-Zeitstempel mit 'Z'-Suffix zurück."""
    return dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")


def utc_now_ms() -> int:
    """Gibt die aktuelle UTC-Epoch-Zeit in Millisekunden zurück."""
    return int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000)


def parse_iso_ms(value: str | None) -> int | None:
    """Parst einen ISO-8601-Zeitstempel in UTC-Epoch-Millisekunden."""
    if not value:
        return None
    norm = value.strip()
    if norm.endswith(("Z", "z")):
        norm = f"{norm[:-1]}+00:00"
    parsed = dt.datetime.fromisoformat(norm)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return int(parsed.timestamp() * 1000)


def normalize_iso_utc(value: str | None) -> str | None:
    """Validiert einen ISO-8601-Zeitstempel und normalisiert ihn auf UTC mit 'Z'-Suffix."""
    if value is None:
        return None
    norm = value.strip()
    if not norm:
        raise ValueError("Zeitstempel darf nicht leer sein.")
    if norm.endswith(("Z", "z")):
        norm = f"{norm[:-1]}+00:00"
    try:
        parsed = dt.datetime.fromisoformat(norm)
    except ValueError as exc:
        raise ValueError(f"Ungültiger ISO-8601-Zeitstempel: {value!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")


def matches_bitemporal_window(
    *,
    valid_from_iso: str | None,
    valid_to_iso: str | None,
    recorded_at_iso: str | None,
    superseded_at_iso: str | None,
    status: str,
    soft_deleted_at_iso: str | None,
    expires_at_iso: str | None,
    now_iso: str,
    as_of_event_iso: str | None = None,
    as_of_write_iso: str | None = None,
    include_history: bool = False,
    include_quarantined: bool = False,
) -> bool:
    """Wertet bi-temporale Event-Time- und Write-Time-Fenster deterministisch in UTC-ms aus."""
    if status in {"hypothesis", "rejected"}:
        return False
    if status == "quarantined" and not include_quarantined:
        return False

    t_event = parse_iso_ms(as_of_event_iso)
    t_write = parse_iso_ms(as_of_write_iso)
    now_ms = parse_iso_ms(now_iso) or utc_now_ms()
    vf = parse_iso_ms(valid_from_iso)
    vt = parse_iso_ms(valid_to_iso)
    rec = parse_iso_ms(recorded_at_iso)
    sup = parse_iso_ms(superseded_at_iso)
    soft_del = parse_iso_ms(soft_deleted_at_iso)
    exp = parse_iso_ms(expires_at_iso)

    if t_write is not None:
        if soft_del is not None and soft_del <= t_write:
            return False
    elif soft_del is not None:
        return False

    ref_exp_ms = t_event if t_event is not None else (t_write if t_write is not None else now_ms)
    if exp is not None and exp <= ref_exp_ms:
        return False

    if t_event is None and t_write is None:
        if include_history:
            return True
        if status == "superseded":
            return False
        if vt is not None and vt <= now_ms:
            return False
        return vf is None or vf <= now_ms + 1000

    if t_write is not None and rec is not None and rec > t_write:
        return False

    supersede_not_yet_known = t_write is not None and sup is not None and sup > t_write
    if t_event is not None:
        if vf is not None and vf > t_event:
            return False
        effective_vt = None if supersede_not_yet_known else vt
        return effective_vt is None or effective_vt > t_event

    assert t_write is not None
    supersede_known = (sup is not None and sup <= t_write) or (
        status == "superseded" and sup is None
    )
    if not include_history:
        if supersede_known:
            return False
        if sup is None and vt is not None and vt <= t_write:
            return False
        if vf is not None and vf > t_write + 1000:
            return False
    return True


def iso_after_seconds(seconds: float | int, base_iso: str | None = None) -> str:
    """Berechnet einen UTC-ISO-8601-Zeitstempel `seconds` nach `base_iso` (oder jetzt)."""
    if base_iso is None:
        base_dt = dt.datetime.now(dt.timezone.utc)
    else:
        norm = base_iso.strip()
        if norm.endswith("Z"):
            norm = f"{norm[:-1]}+00:00"
        base_dt = dt.datetime.fromisoformat(norm)
        if base_dt.tzinfo is None:
            base_dt = base_dt.replace(tzinfo=dt.timezone.utc)
    target = base_dt + dt.timedelta(seconds=float(seconds))
    return target.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")


def recency_weight(
    created_at_ms: int,
    now_ms: int,
    half_life_hours: float = 168.0,
) -> float:
    """Berechnet einen exponentiellen Aktualitätsfaktor in [0.05, 1.0]."""
    if half_life_hours <= 0.0 or created_at_ms >= now_ms:
        return 1.0
    age_hours = max(0.0, (now_ms - created_at_ms) / 3_600_000.0)
    decay = math.pow(0.5, age_hours / float(half_life_hours))
    return max(0.05, min(1.0, decay))


class AgentRolePreset(StrEnum):
    """Rollen-Presets zur Governance-Abbildung auf TrustBucket und Agent-Rechte."""

    UNTRUSTED_READER = "untrusted_reader"
    WORKER = "worker"
    SUPERVISOR = "supervisor"


ROLE_DEFAULTS: dict[AgentRolePreset, dict[str, Any]] = {
    AgentRolePreset.UNTRUSTED_READER: {
        "trust_bucket": TrustBucket.UNVERIFIED_CHAT,
        "trust_tier": 0.40,
        "can_write": True,
        "can_reconsolidate": False,
        "can_unlearn": False,
        "can_sleep": False,
        "force_quarantine": True,
    },
    AgentRolePreset.WORKER: {
        "trust_bucket": TrustBucket.VERIFIED_AGENT,
        "trust_tier": 0.75,
        "can_write": True,
        "can_reconsolidate": False,
        "can_unlearn": False,
        "can_sleep": False,
        "force_quarantine": False,
    },
    AgentRolePreset.SUPERVISOR: {
        "trust_bucket": TrustBucket.TRUSTED_INTERNAL,
        "trust_tier": 1.00,
        "can_write": True,
        "can_reconsolidate": True,
        "can_unlearn": True,
        "can_sleep": True,
        "force_quarantine": False,
    },
}


def map_role_preset_to_trust(role_preset: AgentRolePreset | str) -> dict[str, Any]:
    """Explizite Mapping-Funktion zwischen AgentRolePreset und TrustBucket / agent_policies."""
    if isinstance(role_preset, str):
        role = AgentRolePreset(role_preset.strip().lower())
    else:
        role = role_preset
    return dict(ROLE_DEFAULTS[role])


CANONICAL_PREDICATES: dict[str, dict[str, Any]] = {
    "uses_port": {"functional": True, "inverse": "port_used_by"},
    "has_status": {"functional": True, "inverse": "status_of"},
    "has_version": {"functional": True, "inverse": "version_of"},
    "has_owner": {"functional": True, "inverse": "owns"},
    "owns": {"functional": False, "inverse": "has_owner"},
    "located_in": {"functional": True, "inverse": "location_of"},
    "has_value": {"functional": True, "inverse": None},
    "has_ip": {"functional": True, "inverse": "ip_of"},
    "has_url": {"functional": True, "inverse": "url_of"},
    "uses_env": {"functional": True, "inverse": None},
    "uses_tech": {"functional": False, "inverse": "tech_used_by"},
    "replaces": {"functional": False, "inverse": "replaced_by"},
    "depends_on": {"functional": False, "inverse": "required_by"},
    "has_path": {"functional": False, "inverse": None},
    "references_ticket": {"functional": False, "inverse": "referenced_by"},
    "causes": {"functional": False, "inverse": "caused_by"},
    "resolved_by": {"functional": False, "inverse": "resolves"},
    "mitigates": {"functional": False, "inverse": "mitigated_by"},
    "related_to": {"functional": False, "inverse": "related_to"},
    "no_longer_uses": {"functional": False, "inverse": None},
}


def is_functional_predicate(predicate: str) -> bool:
    spec = CANONICAL_PREDICATES.get(predicate.strip().lower())
    return bool(spec and spec.get("functional", False))


class MemoryPresetConfig(BaseModel):
    """Konfigurierbares Gedächtnis-Preset für bi-temporale und adaptive Betriebsmodi."""

    model_config = ConfigDict(frozen=True)

    name: Literal["synapse_cls", "mem0_add_update", "graphiti_bitemporal", "letta_sleep"] = "synapse_cls"
    auto_supersede_functional: bool = True
    keep_invalidated_history: bool = True
    recency_half_life_hours: float = Field(default=168.0, gt=0.0)
    enable_sleep_llm: bool = False
    sleep_idle_seconds: int = Field(default=300, ge=1)
    soft_delete_grace_hours: float = Field(default=24.0, ge=0.0)
    output_format: Literal["auto", "markdown", "yaml", "json", "toon"] = "auto"

    @classmethod
    def from_preset(cls, preset_name: str, **overrides: Any) -> MemoryPresetConfig:
        norm = preset_name.strip().lower()
        presets: dict[str, dict[str, Any]] = {
            "synapse_cls": {
                "name": "synapse_cls",
                "auto_supersede_functional": True,
                "keep_invalidated_history": True,
                "recency_half_life_hours": 168.0,
                "enable_sleep_llm": False,
                "sleep_idle_seconds": 300,
                "soft_delete_grace_hours": 24.0,
                "output_format": "auto",
            },
            "mem0_add_update": {
                "name": "mem0_add_update",
                "auto_supersede_functional": True,
                "keep_invalidated_history": False,
                "recency_half_life_hours": 72.0,
                "enable_sleep_llm": False,
                "sleep_idle_seconds": 300,
                "soft_delete_grace_hours": 24.0,
                "output_format": "auto",
            },
            "graphiti_bitemporal": {
                "name": "graphiti_bitemporal",
                "auto_supersede_functional": True,
                "keep_invalidated_history": True,
                "recency_half_life_hours": 720.0,
                "enable_sleep_llm": False,
                "sleep_idle_seconds": 300,
                "soft_delete_grace_hours": 72.0,
                "output_format": "auto",
            },
            "letta_sleep": {
                "name": "letta_sleep",
                "auto_supersede_functional": True,
                "keep_invalidated_history": True,
                "recency_half_life_hours": 168.0,
                "enable_sleep_llm": True,
                "sleep_idle_seconds": 60,
                "soft_delete_grace_hours": 24.0,
                "output_format": "markdown",
            },
        }
        if norm not in presets:
            raise ValueError(f"Unbekanntes Memory-Preset: {preset_name!r}")
        data = dict(presets[norm])
        data.update(overrides)
        return cls.model_validate(data)


class TemporalSemanticTriple(BaseModel):
    """Bi-temporales Fakten-Tripel mit Provenienz, Governance-Status und Ablaufdatum."""

    model_config = ConfigDict(frozen=True, populate_by_name=True)

    triple_id: str = Field(default_factory=lambda: f"tr_{uuid.uuid4().hex[:16]}")
    subject: str = Field(min_length=1)
    predicate: str = Field(min_length=1)
    obj: str = Field(min_length=1, validation_alias=AliasChoices("obj", "object"))
    tags: tuple[str, ...] = Field(default_factory=tuple)
    functional: bool = False
    negated: bool = False
    created_at_iso: str = Field(default_factory=utc_now_iso)
    recorded_at_iso: str | None = None
    last_verified_iso: str = Field(default_factory=utc_now_iso)
    valid_from_iso: str = Field(default_factory=utc_now_iso)
    valid_to_iso: str | None = None
    superseded_at_iso: str | None = None
    expires_at_iso: str | None = None
    soft_deleted_at_iso: str | None = None
    trust_tier: float = Field(default=0.75, ge=0.0, le=1.0)
    provenance: str = "system1:deterministic"
    source_trace_id: str = ""
    superseded_by_id: str | None = None
    status: Literal["active", "superseded", "hypothesis", "quarantined", "rejected"] = "active"

    @field_validator("tags", mode="before")
    @classmethod
    def _coerce_tags(cls, value: Any) -> tuple[str, ...]:
        if value is None:
            return ()
        return tuple(str(v) for v in value)

    @property
    def object(self) -> str:
        return self.obj

    def to_semantic_triple(self, confidence: float | None = None) -> SemanticTriple:
        conf = float(self.trust_tier if confidence is None else confidence)
        src_ids = (self.source_trace_id,) if self.source_trace_id else ()
        return SemanticTriple(
            subject=self.subject,
            predicate=self.predicate,
            object=self.obj,
            source_episode_ids=src_ids,
            confidence=max(0.0, min(1.0, conf)),
        )

    @classmethod
    def from_semantic_triple(
        cls,
        triple: SemanticTriple,
        *,
        source_trace_id: str = "",
        trust_tier: float | None = None,
        provenance: str = "explicit",
        tags: tuple[str, ...] = (),
        expires_at_iso: str | None = None,
        status: Literal["active", "superseded", "hypothesis", "quarantined", "rejected"] = "active",
        valid_from_iso: str | None = None,
        valid_to_iso: str | None = None,
        created_at_iso: str | None = None,
        recorded_at_iso: str | None = None,
    ) -> TemporalSemanticTriple:
        eff_created = created_at_iso or utc_now_iso()
        eff_recorded = recorded_at_iso or eff_created
        eff_valid_from = valid_from_iso or eff_created
        src = source_trace_id or (triple.source_episode_ids[0] if triple.source_episode_ids else "")
        pred_norm = triple.predicate.strip().lower()
        return cls(
            subject=triple.subject,
            predicate=triple.predicate,
            obj=triple.object,
            tags=tags,
            functional=is_functional_predicate(pred_norm),
            negated=pred_norm == "no_longer_uses",
            created_at_iso=eff_created,
            recorded_at_iso=eff_recorded,
            last_verified_iso=eff_created,
            valid_from_iso=eff_valid_from,
            valid_to_iso=valid_to_iso,
            expires_at_iso=expires_at_iso,
            trust_tier=float(triple.confidence if trust_tier is None else trust_tier),
            provenance=provenance,
            source_trace_id=src,
            status=status,
        )
