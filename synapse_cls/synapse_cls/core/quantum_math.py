"""Deprecated compatibility shim for ``synapse_cls.experimental.quantum_math``."""

from __future__ import annotations

import warnings

warnings.warn(
    "synapse_cls.core.quantum_math is deprecated; import from synapse_cls.experimental.quantum_math instead.",
    DeprecationWarning,
    stacklevel=2,
)

from synapse_cls.experimental.quantum_math import (  # noqa: E402, F401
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
