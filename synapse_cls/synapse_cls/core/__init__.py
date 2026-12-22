"""Lazy PEP 562 re-exports for ``synapse_cls.core``.

All public symbols remain importable from ``synapse_cls.core`` while avoiding
eager submodule imports that trigger circular import errors when
``synapse_cls.config`` imports ``synapse_cls.core.temporal_models``.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from synapse_cls.core.engine import (
        BackgroundSleepScheduler,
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
    from synapse_cls.core.fast_extractor import (
        DOMAIN_ALIASES,
        DeterministicExtractor,
        ExtractionResult,
        expand_aliases,
    )
    from synapse_cls.core.formatter import (
        count_tokens_approx,
        format_memory_output,
        to_json,
        to_markdown,
        to_toon,
        to_yaml,
    )
    from synapse_cls.core.hippocampus import HippocampalMemorySystem
    from synapse_cls.core.index import InvertedSDRIndex
    from synapse_cls.core.procedural import (
        BasalGangliaProceduralMemory,
        ProceduralPolicyRecord,
    )
    from synapse_cls.core.quantum_math import (
        LowRankTensorProjector,
        OnlineSDRMarginGuard,
        QuantumWalkGraphReasoner,
        QuantumWalkResult,
        UnitaryPhasorSpace,
        qubo_select_diverse_replay_batch,
    )
    from synapse_cls.core.sdr import (
        FeatureVectorizer,
        FlyHash,
        SDREncoder,
        SignedNGramFeatureVectorizer,
        pack_bits,
        sdr_jaccard_overlap,
        sdr_recall_overlap,
        unpack_bits,
    )
    from synapse_cls.core.security import (
        AgentSignatureProvider,
        HMACSHA256SignatureProvider,
        NullSignatureProvider,
    )
    from synapse_cls.core.semantic import (
        NeocorticalSemanticMemory,
        SemanticEdgeRecord,
        SemanticNodeRecord,
        compute_consensus_prototype,
    )
    from synapse_cls.core.semantic_encoder import (
        CharNGramFallbackEmbedder,
        FlyHashProjector,
        HybridSemanticSDREncoder,
        OnnxMiniLMEmbedder,
    )
    from synapse_cls.core.sleep_pipeline import (
        SLEEP_OUTPUT_SCHEMA,
        ClaudeHaikuSleepClient,
        OllamaSleepClient,
        SafeMultiPhaseSleepPipeline,
        SleepCycleResult,
        SleepEpisodeInput,
        SleepLLMClient,
    )
    from synapse_cls.core.storage import SQLiteWALManager, WriteTransactionContext
    from synapse_cls.core.temporal_models import (
        CANONICAL_PREDICATES,
        ROLE_DEFAULTS,
        AgentRolePreset,
        MemoryPresetConfig,
        TemporalSemanticTriple,
        is_functional_predicate,
        iso_after_seconds,
        map_role_preset_to_trust,
        parse_iso_ms,
        recency_weight,
        utc_now_iso,
        utc_now_ms,
    )
    from synapse_cls.core.working_memory import WorkingMemoryBuffer, WorkingMemorySlot

_EXPORTS: dict[str, tuple[str, str]] = {
    "BackgroundSleepScheduler": ("synapse_cls.core.engine", "BackgroundSleepScheduler"),
    "EpisodeNotFoundError": ("synapse_cls.core.engine", "EpisodeNotFoundError"),
    "GovernanceDeniedError": ("synapse_cls.core.engine", "GovernanceDeniedError"),
    "RateLimitExceededError": ("synapse_cls.core.engine", "RateLimitExceededError"),
    "SynapseEngine": ("synapse_cls.core.engine", "SynapseEngine"),
    "build_agent_briefing": ("synapse_cls.core.extensions", "build_agent_briefing"),
    "export_knowledge_markdown": ("synapse_cls.core.extensions", "export_knowledge_markdown"),
    "list_open_conflicts_detailed": (
        "synapse_cls.core.extensions",
        "list_open_conflicts_detailed",
    ),
    "multi_hop_reason": ("synapse_cls.core.extensions", "multi_hop_reason"),
    "recall_temporal_window": ("synapse_cls.core.extensions", "recall_temporal_window"),
    "resolve_conflict": ("synapse_cls.core.extensions", "resolve_conflict"),
    "DOMAIN_ALIASES": ("synapse_cls.core.fast_extractor", "DOMAIN_ALIASES"),
    "DeterministicExtractor": ("synapse_cls.core.fast_extractor", "DeterministicExtractor"),
    "ExtractionResult": ("synapse_cls.core.fast_extractor", "ExtractionResult"),
    "expand_aliases": ("synapse_cls.core.fast_extractor", "expand_aliases"),
    "count_tokens_approx": ("synapse_cls.core.formatter", "count_tokens_approx"),
    "format_memory_output": ("synapse_cls.core.formatter", "format_memory_output"),
    "to_json": ("synapse_cls.core.formatter", "to_json"),
    "to_markdown": ("synapse_cls.core.formatter", "to_markdown"),
    "to_toon": ("synapse_cls.core.formatter", "to_toon"),
    "to_yaml": ("synapse_cls.core.formatter", "to_yaml"),
    "HippocampalMemorySystem": ("synapse_cls.core.hippocampus", "HippocampalMemorySystem"),
    "InvertedSDRIndex": ("synapse_cls.core.index", "InvertedSDRIndex"),
    "BasalGangliaProceduralMemory": (
        "synapse_cls.core.procedural",
        "BasalGangliaProceduralMemory",
    ),
    "ProceduralPolicyRecord": ("synapse_cls.core.procedural", "ProceduralPolicyRecord"),
    "LowRankTensorProjector": ("synapse_cls.core.quantum_math", "LowRankTensorProjector"),
    "OnlineSDRMarginGuard": ("synapse_cls.core.quantum_math", "OnlineSDRMarginGuard"),
    "QuantumWalkGraphReasoner": ("synapse_cls.core.quantum_math", "QuantumWalkGraphReasoner"),
    "QuantumWalkResult": ("synapse_cls.core.quantum_math", "QuantumWalkResult"),
    "UnitaryPhasorSpace": ("synapse_cls.core.quantum_math", "UnitaryPhasorSpace"),
    "qubo_select_diverse_replay_batch": (
        "synapse_cls.core.quantum_math",
        "qubo_select_diverse_replay_batch",
    ),
    "FeatureVectorizer": ("synapse_cls.core.sdr", "FeatureVectorizer"),
    "FlyHash": ("synapse_cls.core.sdr", "FlyHash"),
    "SDREncoder": ("synapse_cls.core.sdr", "SDREncoder"),
    "SignedNGramFeatureVectorizer": (
        "synapse_cls.core.sdr",
        "SignedNGramFeatureVectorizer",
    ),
    "pack_bits": ("synapse_cls.core.sdr", "pack_bits"),
    "sdr_jaccard_overlap": ("synapse_cls.core.sdr", "sdr_jaccard_overlap"),
    "sdr_recall_overlap": ("synapse_cls.core.sdr", "sdr_recall_overlap"),
    "unpack_bits": ("synapse_cls.core.sdr", "unpack_bits"),
    "AgentSignatureProvider": ("synapse_cls.core.security", "AgentSignatureProvider"),
    "HMACSHA256SignatureProvider": (
        "synapse_cls.core.security",
        "HMACSHA256SignatureProvider",
    ),
    "NullSignatureProvider": ("synapse_cls.core.security", "NullSignatureProvider"),
    "NeocorticalSemanticMemory": ("synapse_cls.core.semantic", "NeocorticalSemanticMemory"),
    "SemanticEdgeRecord": ("synapse_cls.core.semantic", "SemanticEdgeRecord"),
    "SemanticNodeRecord": ("synapse_cls.core.semantic", "SemanticNodeRecord"),
    "compute_consensus_prototype": (
        "synapse_cls.core.semantic",
        "compute_consensus_prototype",
    ),
    "CharNGramFallbackEmbedder": (
        "synapse_cls.core.semantic_encoder",
        "CharNGramFallbackEmbedder",
    ),
    "FlyHashProjector": ("synapse_cls.core.semantic_encoder", "FlyHashProjector"),
    "HybridSemanticSDREncoder": (
        "synapse_cls.core.semantic_encoder",
        "HybridSemanticSDREncoder",
    ),
    "OnnxMiniLMEmbedder": ("synapse_cls.core.semantic_encoder", "OnnxMiniLMEmbedder"),
    "SLEEP_OUTPUT_SCHEMA": ("synapse_cls.core.sleep_pipeline", "SLEEP_OUTPUT_SCHEMA"),
    "ClaudeHaikuSleepClient": (
        "synapse_cls.core.sleep_pipeline",
        "ClaudeHaikuSleepClient",
    ),
    "OllamaSleepClient": ("synapse_cls.core.sleep_pipeline", "OllamaSleepClient"),
    "SafeMultiPhaseSleepPipeline": (
        "synapse_cls.core.sleep_pipeline",
        "SafeMultiPhaseSleepPipeline",
    ),
    "SleepCycleResult": ("synapse_cls.core.sleep_pipeline", "SleepCycleResult"),
    "SleepEpisodeInput": ("synapse_cls.core.sleep_pipeline", "SleepEpisodeInput"),
    "SleepLLMClient": ("synapse_cls.core.sleep_pipeline", "SleepLLMClient"),
    "SQLiteWALManager": ("synapse_cls.core.storage", "SQLiteWALManager"),
    "WriteTransactionContext": ("synapse_cls.core.storage", "WriteTransactionContext"),
    "CANONICAL_PREDICATES": (
        "synapse_cls.core.temporal_models",
        "CANONICAL_PREDICATES",
    ),
    "ROLE_DEFAULTS": ("synapse_cls.core.temporal_models", "ROLE_DEFAULTS"),
    "AgentRolePreset": ("synapse_cls.core.temporal_models", "AgentRolePreset"),
    "MemoryPresetConfig": ("synapse_cls.core.temporal_models", "MemoryPresetConfig"),
    "TemporalSemanticTriple": (
        "synapse_cls.core.temporal_models",
        "TemporalSemanticTriple",
    ),
    "is_functional_predicate": (
        "synapse_cls.core.temporal_models",
        "is_functional_predicate",
    ),
    "iso_after_seconds": ("synapse_cls.core.temporal_models", "iso_after_seconds"),
    "map_role_preset_to_trust": (
        "synapse_cls.core.temporal_models",
        "map_role_preset_to_trust",
    ),
    "parse_iso_ms": ("synapse_cls.core.temporal_models", "parse_iso_ms"),
    "recency_weight": ("synapse_cls.core.temporal_models", "recency_weight"),
    "utc_now_iso": ("synapse_cls.core.temporal_models", "utc_now_iso"),
    "utc_now_ms": ("synapse_cls.core.temporal_models", "utc_now_ms"),
    "WorkingMemoryBuffer": ("synapse_cls.core.working_memory", "WorkingMemoryBuffer"),
    "WorkingMemorySlot": ("synapse_cls.core.working_memory", "WorkingMemorySlot"),
}

__all__ = [
    "AgentRolePreset",
    "AgentSignatureProvider",
    "BackgroundSleepScheduler",
    "BasalGangliaProceduralMemory",
    "CANONICAL_PREDICATES",
    "CharNGramFallbackEmbedder",
    "ClaudeHaikuSleepClient",
    "DOMAIN_ALIASES",
    "DeterministicExtractor",
    "EpisodeNotFoundError",
    "ExtractionResult",
    "FeatureVectorizer",
    "FlyHash",
    "FlyHashProjector",
    "GovernanceDeniedError",
    "HMACSHA256SignatureProvider",
    "HippocampalMemorySystem",
    "HybridSemanticSDREncoder",
    "InvertedSDRIndex",
    "LowRankTensorProjector",
    "MemoryPresetConfig",
    "NeocorticalSemanticMemory",
    "NullSignatureProvider",
    "OllamaSleepClient",
    "OnlineSDRMarginGuard",
    "OnnxMiniLMEmbedder",
    "ProceduralPolicyRecord",
    "QuantumWalkGraphReasoner",
    "QuantumWalkResult",
    "ROLE_DEFAULTS",
    "RateLimitExceededError",
    "SDREncoder",
    "SLEEP_OUTPUT_SCHEMA",
    "SQLiteWALManager",
    "SafeMultiPhaseSleepPipeline",
    "SemanticEdgeRecord",
    "SemanticNodeRecord",
    "SignedNGramFeatureVectorizer",
    "SleepCycleResult",
    "SleepEpisodeInput",
    "SleepLLMClient",
    "SynapseEngine",
    "TemporalSemanticTriple",
    "UnitaryPhasorSpace",
    "WorkingMemoryBuffer",
    "WorkingMemorySlot",
    "WriteTransactionContext",
    "build_agent_briefing",
    "compute_consensus_prototype",
    "count_tokens_approx",
    "expand_aliases",
    "export_knowledge_markdown",
    "format_memory_output",
    "is_functional_predicate",
    "iso_after_seconds",
    "list_open_conflicts_detailed",
    "map_role_preset_to_trust",
    "multi_hop_reason",
    "pack_bits",
    "parse_iso_ms",
    "qubo_select_diverse_replay_batch",
    "recall_temporal_window",
    "recency_weight",
    "resolve_conflict",
    "sdr_jaccard_overlap",
    "sdr_recall_overlap",
    "to_json",
    "to_markdown",
    "to_toon",
    "to_yaml",
    "unpack_bits",
    "utc_now_iso",
    "utc_now_ms",
]


def __getattr__(name: str) -> Any:
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = target
    module = import_module(module_name)
    value = getattr(module, attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
