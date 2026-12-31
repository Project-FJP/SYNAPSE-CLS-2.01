from __future__ import annotations

from typing import Literal

from synapse_cls.eval.metrics import (
    BitemporalEvalResult,
    EvalReport,
    IsolationEvalResult,
    RetrievalBaselineResult,
)
from synapse_cls.eval.suites import (
    run_bitemporal_suite,
    run_core_ablation_suite,
    run_isolation_suite,
    run_retrieval_baseline_suite,
)


def run_eval_suite(
    suite: Literal["core_ablation", "bitemporal", "isolation", "retrieval_baseline", "all"] = "all",
    *,
    seed: int = 42,
) -> EvalReport:
    """Führt deterministische SYNAPSE-CLS v6.0 Evaluations-Suiten aus und prüft Schwellwerte."""
    core_ablation = (
        run_core_ablation_suite(seed=seed) if suite in {"core_ablation", "all"} else None
    )
    bitemporal: BitemporalEvalResult | None = (
        run_bitemporal_suite(seed=seed) if suite in {"bitemporal", "all"} else None
    )
    isolation: IsolationEvalResult | None = (
        run_isolation_suite(seed=seed) if suite in {"isolation", "all"} else None
    )
    retrieval_baseline: RetrievalBaselineResult | None = (
        run_retrieval_baseline_suite() if suite in {"retrieval_baseline", "all"} else None
    )

    passed = True
    if core_ablation is not None:
        base = core_ablation["baseline"]
        if float(base["mrr"]) < 0.85 or float(base["abstention_accuracy"]) < 0.95:
            passed = False
    if bitemporal is not None and bitemporal.temporal_exact_match < 1.0:
        passed = False
    if isolation is not None and (
        isolation.isolation_leak_rate > 0.0
        or not isolation.user_isolation_verified
        or isolation.eviction_count < 1
        or isolation.cold_reload_count < 1
    ):
        passed = False
    if retrieval_baseline is not None:
        # Mindestanspruch: Bei wörtlichen Fragen darf SYNAPSE nicht schlechter sein als einfaches BM25.
        by_name = {s.system: s for s in retrieval_baseline.systems}
        if by_name["synapse"].direct_hit_at_1 < by_name["bm25_plain"].direct_hit_at_1:
            passed = False

    return EvalReport(
        seed=seed,
        suite=suite,
        core_ablation=core_ablation,
        bitemporal=bitemporal,
        isolation=isolation,
        retrieval_baseline=retrieval_baseline,
        passed=passed,
    )


def format_eval_report_markdown(report: EvalReport) -> str:
    """Formatiert einen EvalReport als reproduzierbaren Markdown-Bench- & Evidence-Gating-Bericht."""
    lines: list[str] = [
        f"# SYNAPSE-CLS v6.0 Deterministic Eval Report (suite=`{report.suite}`, seed=`{report.seed}`)",
        "",
        f"- **Status:** {'PASSED' if report.passed else 'FAILED'}",
        f"- **Schema Version:** `{report.schema_version}`",
        "",
    ]

    if report.core_ablation is not None:
        lines.extend(
            [
                "## Core vs. Experimental Ablation Matrix",
                "",
                "| Variant | Hit@1 | Hit@3 | MRR | Abstention | RoleInv | ReplayCov | MultiHop | PoisonQuar | p50 ms | p95 ms | Cons ms |",
                "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
            ]
        )
        for v in report.core_ablation["variants"]:
            lines.append(
                f"| `{v['variant_name']}` | {v['hit_at_1']:.2f} | {v['hit_at_3']:.2f} | "
                f"{v['mrr']:.2f} | {v['abstention_accuracy']:.2f} | "
                f"{v['role_inversion_conflict_recall']:.2f} | {v['replay_topic_coverage']:.2f} | "
                f"{v['multi_hop_hit_rate']:.2f} | {v['repeat_poison_quarantine_rate']:.2f} | "
                f"{v['recall_p50_ms']:.2f} | {v['recall_p95_ms']:.2f} | {v['consolidate_ms']:.2f} |"
            )
        lines.extend(
            [
                "",
                "## Evidence-Gating Recommendations (v6.0 Core Defaults)",
                "",
                "| Feature | Target Metric | Baseline | Variant | Delta | MRR Delta | p95 Delta ms | Decision |",
                "| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :--- |",
            ]
        )
        for g in report.core_ablation["evidence_gates"]:
            lines.append(
                f"| `{g['feature']}` | `{g['target_metric']}` | {g['baseline_value']:.2f} | "
                f"{g['variant_value']:.2f} | {g['delta']:+.2f} | {g['mrr_delta']:+.2f} | "
                f"{g['p95_overhead_ms']:+.2f} | `{g['decision']}` |"
            )
        lines.append("")

    if report.bitemporal is not None:
        bt = report.bitemporal
        lines.extend(
            [
                "## Bi-Temporal Time-Travel Suite",
                "",
                "| Exact Match | Event Time | Write Time | Boundary | Abstention | p50 ms | p95 ms |",
                "| :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
                f"| {bt.exact_matches}/{bt.total_queries} ({bt.temporal_exact_match:.2%}) | "
                f"{bt.event_time_accuracy:.2%} | {bt.write_time_accuracy:.2%} | "
                f"{bt.boundary_accuracy:.2%} | {bt.abstention_accuracy:.2%} | "
                f"{bt.p50_ms:.2f} | {bt.p95_ms:.2f} |",
                "",
            ]
        )

    if report.isolation is not None:
        iso = report.isolation
        lines.extend(
            [
                "## Tenant, User & Partition-LRU Isolation Suite",
                "",
                "| Probes | Leaks | Leak Rate | ACL Denials | User Isolation | Evictions | Cold Reloads | Cold Reload ms | p95 ms |",
                "| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
                f"| {iso.total_probes} | {iso.leaks_detected} | {iso.isolation_leak_rate:.2%} | "
                f"{iso.acl_denials_verified} | {iso.user_isolation_verified} | "
                f"{iso.eviction_count} | {iso.cold_reload_count} | {iso.cold_reload_ms:.2f} | "
                f"{iso.p95_ms:.2f} |",
                "",
            ]
        )

    if report.retrieval_baseline is not None:
        rb = report.retrieval_baseline
        lines.extend(
            [
                "## SYNAPSE vs. Plain Keyword Search",
                "",
                f"{rb.notes} notes, {rb.direct_questions} direct, {rb.paraphrase_questions} paraphrased and "
                f"{rb.unrelated_questions} unrelated questions (semantic backend: `{rb.semantic_backend}`).",
                "",
                "| System | Direct Hit@1 | Direct Hit@3 | Paraphrase Hit@1 | Paraphrase Hit@3 | "
                "Unrelated rejected | False rejections | p50 ms | p95 ms |",
                "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
            ]
        )
        for s in rb.systems:
            lines.append(
                f"| `{s.system}` | {s.direct_hit_at_1:.0%} | {s.direct_hit_at_3:.0%} | "
                f"{s.paraphrase_hit_at_1:.0%} | {s.paraphrase_hit_at_3:.0%} | "
                f"{s.unrelated_rejected:.0%} | {s.false_rejections:.0%} | {s.p50_ms:.2f} | {s.p95_ms:.2f} |"
            )
        lines.append("")

    return "\n".join(lines)
