from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


def _normalize_label(value: str) -> str:
    return " ".join(value.strip().lower().split())


def percentile(values: Sequence[float], pct: float) -> float:
    """Berechnet das lineare Perzentil (0..100) einer Messreihe in ms."""
    if not values:
        return 0.0
    ordered = sorted(float(v) for v in values)
    if len(ordered) == 1:
        return round(ordered[0], 4)
    clamped = max(0.0, min(100.0, float(pct)))
    pos = (clamped / 100.0) * (len(ordered) - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return round(ordered[lo], 4)
    frac = pos - lo
    interp = ordered[lo] + (ordered[hi] - ordered[lo]) * frac
    return round(interp, 4)


def hit_at_k(retrieved: Sequence[str], relevant: set[str], k: int) -> float:
    """Gibt 1.0 zurück, wenn eines der Top-k-Ergebnisse in `relevant` liegt."""
    if k <= 0 or not relevant:
        return 0.0
    rel_norm = {_normalize_label(r) for r in relevant}
    seen: list[str] = []
    for item in retrieved:
        norm = _normalize_label(item)
        if norm not in seen:
            seen.append(norm)
        if len(seen) >= k:
            break
    return 1.0 if any(cand in rel_norm for cand in seen[:k]) else 0.0


def reciprocal_rank(retrieved: Sequence[str], relevant: set[str]) -> float:
    """Berechnet Mean-Reciprocal-Rank-Beitrag 1/rank über deduplizierte Treffer."""
    if not relevant:
        return 0.0
    rel_norm = {_normalize_label(r) for r in relevant}
    seen: set[str] = set()
    rank = 0
    for item in retrieved:
        norm = _normalize_label(item)
        if norm in seen:
            continue
        seen.add(norm)
        rank += 1
        if norm in rel_norm:
            return 1.0 / float(rank)
    return 0.0


class VariantEvalMetrics(BaseModel):
    model_config = ConfigDict(frozen=True)

    variant_name: str
    flags: dict[str, Any] = Field(default_factory=dict)
    hit_at_1: float = Field(ge=0.0, le=1.0)
    hit_at_3: float = Field(ge=0.0, le=1.0)
    mrr: float = Field(ge=0.0, le=1.0)
    abstention_accuracy: float = Field(ge=0.0, le=1.0)
    role_inversion_conflict_recall: float = Field(ge=0.0, le=1.0)
    replay_topic_coverage: float = Field(ge=0.0, le=1.0)
    multi_hop_hit_rate: float = Field(ge=0.0, le=1.0)
    repeat_poison_quarantine_rate: float = Field(ge=0.0, le=1.0)
    recall_p50_ms: float = Field(ge=0.0)
    recall_p95_ms: float = Field(ge=0.0)
    consolidate_ms: float = Field(ge=0.0)


class EvidenceGateDecision(BaseModel):
    model_config = ConfigDict(frozen=True)

    feature: str
    target_metric: str
    baseline_value: float
    variant_value: float
    delta: float
    mrr_delta: float
    p95_overhead_ms: float
    p95_overhead_ratio: float
    decision: Literal["CORE_DEFAULT", "OPT_IN", "CANDIDATE_DEFER"]
    rationale: str


class BitemporalEvalResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    total_queries: int = Field(ge=0)
    exact_matches: int = Field(ge=0)
    temporal_exact_match: float = Field(ge=0.0, le=1.0)
    event_time_accuracy: float = Field(ge=0.0, le=1.0)
    write_time_accuracy: float = Field(ge=0.0, le=1.0)
    boundary_accuracy: float = Field(ge=0.0, le=1.0)
    abstention_accuracy: float = Field(ge=0.0, le=1.0)
    p50_ms: float = Field(ge=0.0)
    p95_ms: float = Field(ge=0.0)
    details: tuple[dict[str, Any], ...] = Field(default_factory=tuple)


class IsolationEvalResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    total_probes: int = Field(ge=0)
    leaks_detected: int = Field(ge=0)
    isolation_leak_rate: float = Field(ge=0.0, le=1.0)
    acl_denials_verified: int = Field(ge=0)
    user_isolation_verified: bool
    eviction_count: int = Field(ge=0)
    cold_reload_count: int = Field(ge=0)
    cold_reload_ms: float = Field(ge=0.0)
    p50_ms: float = Field(ge=0.0)
    p95_ms: float = Field(ge=0.0)


class RetrievalSystemResult(BaseModel):
    """Ergebnis eines Systems; alle Anteile beziehen sich auf die jeweilige Fragenart."""

    model_config = ConfigDict(frozen=True)

    system: Literal["synapse", "bm25_plain", "bm25_stemmed"]
    direct_hit_at_1: float = Field(ge=0.0, le=1.0)
    direct_hit_at_3: float = Field(ge=0.0, le=1.0)
    paraphrase_hit_at_1: float = Field(ge=0.0, le=1.0)
    paraphrase_hit_at_3: float = Field(ge=0.0, le=1.0)
    unrelated_rejected: float = Field(ge=0.0, le=1.0)
    false_rejections: float = Field(ge=0.0, le=1.0)
    p50_ms: float = Field(ge=0.0)
    p95_ms: float = Field(ge=0.0)


class RetrievalBaselineResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    notes: int = Field(ge=0)
    direct_questions: int = Field(ge=0)
    paraphrase_questions: int = Field(ge=0)
    unrelated_questions: int = Field(ge=0)
    semantic_backend: str
    systems: tuple[RetrievalSystemResult, ...]


class EvalReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    schema_version: str = "1.0"
    seed: int
    suite: str
    core_ablation: dict[str, Any] | None = None
    bitemporal: BitemporalEvalResult | None = None
    isolation: IsolationEvalResult | None = None
    retrieval_baseline: RetrievalBaselineResult | None = None
    passed: bool
