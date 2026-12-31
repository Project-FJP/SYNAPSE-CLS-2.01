from __future__ import annotations

from synapse_cls.eval.metrics import (
    BitemporalEvalResult,
    EvalReport,
    EvidenceGateDecision,
    IsolationEvalResult,
    RetrievalBaselineResult,
    RetrievalSystemResult,
    VariantEvalMetrics,
    hit_at_k,
    percentile,
    reciprocal_rank,
)
from synapse_cls.eval.runner import format_eval_report_markdown, run_eval_suite
from synapse_cls.eval.suites import (
    evaluate_evidence_gates,
    run_bitemporal_suite,
    run_core_ablation_suite,
    run_isolation_suite,
    run_retrieval_baseline_suite,
)

__all__ = [
    "BitemporalEvalResult",
    "EvalReport",
    "EvidenceGateDecision",
    "IsolationEvalResult",
    "RetrievalBaselineResult",
    "RetrievalSystemResult",
    "VariantEvalMetrics",
    "evaluate_evidence_gates",
    "format_eval_report_markdown",
    "hit_at_k",
    "percentile",
    "reciprocal_rank",
    "run_bitemporal_suite",
    "run_core_ablation_suite",
    "run_eval_suite",
    "run_isolation_suite",
    "run_retrieval_baseline_suite",
]
