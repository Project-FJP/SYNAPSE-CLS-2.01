from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Literal

from synapse_cls.core.scope import ScopeContext
from synapse_cls.core.services.reasoning import (
    neutralize_untrusted_sentinels,
    wrap_untrusted_memory,
)
from synapse_cls.models import (
    ConflictResolutionResult,
    MultiHopReasoningResult,
    OpenConflictDetail,
    SemanticTriple,
    TemporalEventRecord,
)

if TYPE_CHECKING:
    from synapse_cls.core.engine import SynapseEngine

__all__ = [
    "build_agent_briefing",
    "export_knowledge_markdown",
    "list_open_conflicts_detailed",
    "multi_hop_reason",
    "neutralize_untrusted_sentinels",
    "recall_temporal_window",
    "resolve_conflict",
    "wrap_untrusted_memory",
]


def recall_temporal_window(
    engine: SynapseEngine,
    start_ts: int,
    end_ts: int,
    location: str | None = None,
    include_quarantined: bool = False,
    limit: int = 25,
    *,
    scope: ScopeContext | None = None,
    as_of_event_iso: str | None = None,
    as_of_write_iso: str | None = None,
    include_history: bool = False,
) -> list[TemporalEventRecord]:
    """Zeitfenster-Abruf mit optionalem Ortsfilter, Sequenzketten, Bi-Temporalität & Hash-Verifikation."""
    return engine.reasoning.recall_temporal_window(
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


def multi_hop_reason(
    engine: SynapseEngine,
    query_text: str | None = None,
    symbols: Sequence[str] | None = None,
    max_hops: int = 3,
    min_edge_weight: float = 0.25,
    max_seeds: int = 4,
    max_paths: int = 10,
    use_quantum_walk: bool | None = None,
    evolution_time: float = 1.5,
    *,
    scope: ScopeContext | None = None,
) -> MultiHopReasoningResult:
    """Zyklusfreie BFS- / Spreading-Activation-Suche + optionaler Continuous-Time Quantum Walk."""
    return engine.reasoning.multi_hop_reason(
        query_text=query_text,
        symbols=symbols,
        max_hops=max_hops,
        min_edge_weight=min_edge_weight,
        max_seeds=max_seeds,
        max_paths=max_paths,
        use_quantum_walk=use_quantum_walk,
        evolution_time=evolution_time,
        scope=scope,
    )


def list_open_conflicts_detailed(
    engine: SynapseEngine, limit: int = 100
) -> list[OpenConflictDetail]:
    """Verknüpft offene Konflikte mit Detaildaten beider Konfliktseiten."""
    return engine.reasoning.list_open_conflicts_detailed(limit=limit)


def resolve_conflict(
    engine: SynapseEngine,
    agent_id: str,
    conflict_id: str,
    decision: Literal[
        "keep_existing_quarantine_new",
        "accept_new_reconsolidate",
        "keep_both_separate",
    ],
    confirmed_triples: Sequence[SemanticTriple] | None = None,
) -> ConflictResolutionResult:
    """Human-in-the-Loop-Konfliktauflösung mit Governance-Prüfung & Audit-Protokoll."""
    return engine.reconsolidation.resolve_conflict(
        agent_id=agent_id,
        conflict_id=conflict_id,
        decision=decision,
        confirmed_triples=confirmed_triples,
    )


def build_agent_briefing(
    engine: SynapseEngine,
    max_chars: int = 2400,
    *,
    wrap_untrusted: bool = True,
) -> str:
    """Erstellt ein hart auf `max_chars` begrenztes System-Briefing."""
    return engine.reasoning.build_agent_briefing(
        max_chars=max_chars, wrap_untrusted=wrap_untrusted
    )


def export_knowledge_markdown(engine: SynapseEngine, max_chars: int | None = None) -> str:
    """Exportiert Semantik-Knoten, [[Wikilink]]-Kanten, bi-temporale Tripel & Routinen als Markdown."""
    return engine.reasoning.export_knowledge_markdown(max_chars=max_chars)
