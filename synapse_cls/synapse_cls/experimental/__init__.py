"""Experimental quantum-inspired extensions for SYNAPSE-CLS (opt-in only)."""

from __future__ import annotations

from synapse_cls.experimental.quantum_math import (
    LowRankTensorProjector,
    OnlineSDRMarginGuard,
    QuantumWalkGraphReasoner,
    QuantumWalkResult,
    UnitaryPhasorSpace,
    qubo_select_diverse_replay_batch,
)

__all__ = [
    "LowRankTensorProjector",
    "OnlineSDRMarginGuard",
    "QuantumWalkGraphReasoner",
    "QuantumWalkResult",
    "UnitaryPhasorSpace",
    "qubo_select_diverse_replay_batch",
]
