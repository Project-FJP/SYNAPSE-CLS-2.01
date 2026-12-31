from __future__ import annotations

import datetime as dt
import random
import tempfile
import time
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from synapse_cls.config import QuantumMathConfig, SynapseConfig
from synapse_cls.core.engine import SynapseEngine
from synapse_cls.core.errors import GovernanceDeniedError
from synapse_cls.core.extensions import multi_hop_reason, resolve_conflict
from synapse_cls.core.scope import ScopeContext
from synapse_cls.eval.baseline import BM25Baseline
from synapse_cls.eval.metrics import (
    BitemporalEvalResult,
    EvidenceGateDecision,
    IsolationEvalResult,
    RetrievalBaselineResult,
    RetrievalSystemResult,
    VariantEvalMetrics,
    hit_at_k,
    percentile,
    reciprocal_rank,
)
from synapse_cls.eval.retrieval_dataset import NOTES, QUESTIONS
from synapse_cls.models import ConfidenceVerdict, SemanticTriple


def _ts(iso: str) -> float:
    return dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def _base_quantum_kwargs() -> dict[str, Any]:
    return {
        "semantic_backend": "ngram",
        "use_low_rank_projection": False,
        "use_phasor_binding": False,
        "use_qubo_replay": False,
        "use_quantum_walk_reasoning": False,
        "use_sdr_margin_guard": False,
    }


def _run_fact_recall_bench(
    q_cfg: QuantumMathConfig, seed: int
) -> tuple[float, float, float, float, float, float]:
    rng = random.Random(seed)
    services = (
        "GatewayAlpha",
        "BillingLedger",
        "SearchIndexer",
        "AuthTokenProxy",
        "MetricsCollector",
        "OrderRouter",
        "InventorySync",
        "LedgerAuditor",
        "WebhookRelay",
        "SessionVault",
        "CatalogCache",
        "NotifyDispatcher",
        "InvoiceEngine",
        "FraudScanner",
        "SchemaRegistry",
        "TraceIngestor",
        "QuotaEnforcer",
        "ArtifactStore",
        "ConfigBroker",
        "RateLimiter",
        "FeatureFlagger",
        "SchedulerCore",
        "SnapshotWorker",
        "ComplianceGate",
    )
    domains = (
        "edge-routing",
        "payments",
        "fulltext-search",
        "oauth-tokens",
        "telemetry-ingest",
        "order-dispatch",
        "warehouse-stock",
        "double-entry-audit",
        "outbound-webhooks",
        "encrypted-sessions",
        "sku-catalog",
        "email-alerts",
        "tax-invoicing",
        "risk-scoring",
        "avro-schemas",
        "span-tracing",
        "rate-quotas",
        "blob-releases",
        "dynamic-config",
        "throttle-guard",
        "feature-rollouts",
        "cron-jobs",
        "wal-snapshots",
        "gdpr-erasure",
    )
    regions = ["eu-central", "us-east", "ap-south", "eu-west"]
    protos = ["grpc", "http2", "tls13", "quic"]
    clock = [1_760_000_000.0]

    cfg = SynapseConfig(quantum=q_cfg)
    with tempfile.TemporaryDirectory(prefix="synapse_eval_recall_") as tmp_dir:
        engine = SynapseEngine(Path(tmp_dir) / "recall.db", config=cfg, time_fn=lambda: clock[0])
        engine.initialize(hydrate=True)
        try:
            facts: list[tuple[str, str, str, str, str, str]] = []
            for idx, (svc, domain) in enumerate(zip(services, domains, strict=True)):
                sym_svc = f"service:{svc.lower()}"
                port = str(8100 + idx)
                region = regions[rng.randrange(len(regions))]
                proto = protos[rng.randrange(len(protos))]
                facts.append((svc, sym_svc, port, region, proto, domain))
                clock[0] += 5.0
                engine.remember(
                    agent_id="hermes",
                    episode_id=f"ep_fact_{idx:02d}",
                    text=f"{svc} operates in {region} on port:{port} with protocol:{proto} for {domain}",
                    symbols=[sym_svc, f"port:{port}", f"region:{region}"],
                    triples=[
                        SemanticTriple(subject=svc, predicate="uses_port", object=port),
                        SemanticTriple(subject=svc, predicate="located_in", object=region),
                    ],
                )
            engine.consolidate_and_replay(batch_size=32, cycles=1)

            sym_indices = list(range(len(facts)))
            rng.shuffle(sym_indices)
            text_indices = list(range(len(facts)))
            rng.shuffle(text_indices)

            h1_scores: list[float] = []
            h3_scores: list[float] = []
            mrr_scores: list[float] = []
            latencies: list[float] = []

            for i in sym_indices[:12]:
                svc, sym_svc, port, region, _proto, _domain = facts[i]
                t0 = time.perf_counter()
                rec = engine.recall(
                    query_text=f"{svc} operates on port in {region}",
                    symbols=[sym_svc],
                    top_k=5,
                )
                latencies.append((time.perf_counter() - t0) * 1000.0)
                cand = [f"{tr.subject}:{tr.object}" for tr in rec.semantic_triples]
                rel = {f"{svc}:{port}"}
                h1_scores.append(hit_at_k(cand, rel, 1))
                h3_scores.append(hit_at_k(cand, rel, 3))
                mrr_scores.append(reciprocal_rank(cand, rel))

            for i in text_indices[:12]:
                svc, _sym_svc, port, region, proto, domain = facts[i]
                t0 = time.perf_counter()
                rec = engine.recall(
                    query_text=f"{svc} operates in {region} with protocol:{proto} for {domain}",
                    symbols=None,
                    top_k=5,
                )
                latencies.append((time.perf_counter() - t0) * 1000.0)
                cand = [f"{tr.subject}:{tr.object}" for tr in rec.semantic_triples]
                rel = {f"{svc}:{port}"}
                h1_scores.append(hit_at_k(cand, rel, 1))
                h3_scores.append(hit_at_k(cand, rel, 3))
                mrr_scores.append(reciprocal_rank(cand, rel))

            abstentions = 0
            for k in range(6):
                t0 = time.perf_counter()
                rec_unk = engine.recall(
                    query_text=f"QuantumPhantom{900 + k} telemetry reactor",
                    symbols=[f"service:quantumphantom{900 + k}"],
                    top_k=5,
                )
                latencies.append((time.perf_counter() - t0) * 1000.0)
                if (
                    not rec_unk.semantic_triples
                    or rec_unk.verdict is ConfidenceVerdict.REKONSTRUIERT_UNSICHER
                ):
                    abstentions += 1

            n_q = max(1, len(h1_scores))
            return (
                round(sum(h1_scores) / n_q, 4),
                round(sum(h3_scores) / n_q, 4),
                round(sum(mrr_scores) / n_q, 4),
                round(abstentions / 6.0, 4),
                percentile(latencies, 50.0),
                percentile(latencies, 95.0),
            )
        finally:
            engine.close()


def _run_role_inversion_bench(q_cfg: QuantumMathConfig) -> float:
    clock = [1_760_100_000.0]
    cfg = SynapseConfig(salience_threshold=0.05, quantum=q_cfg)
    with tempfile.TemporaryDirectory(prefix="synapse_eval_phasor_") as tmp_dir:
        engine = SynapseEngine(Path(tmp_dir) / "phasor.db", config=cfg, time_fn=lambda: clock[0])
        engine.initialize(hydrate=True)
        try:
            detected = 0
            pairs = 4
            for i in range(pairs):
                a = f"AlphaSvc{i}"
                b = f"LegacySvc{i}"
                syms = [f"service:alpha{i}", f"service:legacy{i}"]
                clock[0] += 5.0
                engine.remember(
                    agent_id="hermes",
                    episode_id=f"ep_role_a_{i}",
                    text=f"{a} replaces {b}",
                    symbols=syms,
                    triples=[SemanticTriple(subject=a, predicate="replaces", object=b)],
                )
                clock[0] += 5.0
                r_inv = engine.remember(
                    agent_id="hermes",
                    episode_id=f"ep_role_b_{i}",
                    text=f"{b} replaces {a}",
                    symbols=syms,
                    triples=[SemanticTriple(subject=b, predicate="replaces", object=a)],
                )
                if len(r_inv.conflict_ids) >= 1:
                    detected += 1
            return round(detected / float(pairs), 4)
        finally:
            engine.close()


def _run_diverse_replay_bench(q_cfg: QuantumMathConfig) -> tuple[float, float]:
    clock = [1_760_200_000.0]
    cfg = SynapseConfig(salience_threshold=0.05, quantum=q_cfg)
    with tempfile.TemporaryDirectory(prefix="synapse_eval_replay_") as tmp_dir:
        engine = SynapseEngine(Path(tmp_dir) / "replay.db", config=cfg, time_fn=lambda: clock[0])
        engine.initialize(hydrate=True)
        try:
            for idx in range(8):
                clock[0] += 2.0
                engine.remember(
                    agent_id="hermes",
                    episode_id=f"ep_dup_{idx}",
                    text=f"PaymentWorker node-{idx} uses tls certificate alpha bundle",
                    symbols=["service:payment", "tls:alpha"],
                    triples=[
                        SemanticTriple(subject="PaymentWorker", predicate=f"cert_{idx}", object="alpha")
                    ],
                    replay_priority=0.95 - idx * 0.01,
                )

            orth_topics = [
                ("Kubernetes", "uses_store", "etcd", ["topic:k8s", "store:etcd"], "Kubernetes uses etcd store"),
                ("Postgres", "uses_mode", "wal", ["topic:pg", "mode:wal"], "Postgres uses WAL journal"),
                ("Kafka", "uses_role", "broker", ["topic:kafka", "role:broker"], "Kafka uses broker cluster"),
                ("Vault", "uses_backend", "kms", ["topic:vault", "backend:kms"], "Vault uses KMS seal"),
            ]
            orth_ids: list[str] = []
            for k, (subj, pred, obj, syms, text) in enumerate(orth_topics):
                clock[0] += 2.0
                ep_id = f"ep_orth_{k}"
                orth_ids.append(ep_id)
                engine.remember(
                    agent_id="hermes",
                    episode_id=ep_id,
                    text=text,
                    symbols=syms,
                    triples=[SemanticTriple(subject=subj, predicate=pred, object=obj)],
                    replay_priority=0.80 - k * 0.01,
                )

            t0 = time.perf_counter()
            engine.consolidate_and_replay(batch_size=5, cycles=1)
            consolidate_ms = round((time.perf_counter() - t0) * 1000.0, 4)

            ph = ",".join("?" for _ in orth_ids)
            with engine.storage.read_connection() as rconn:
                rows = rconn.execute(
                    f"SELECT episode_id, consolidation_stage FROM episodic_traces WHERE episode_id IN ({ph})",
                    orth_ids,
                ).fetchall()
            consolidated_orth = sum(1 for r in rows if float(r["consolidation_stage"]) > 0.0)
            return round(consolidated_orth / float(len(orth_ids)), 4), consolidate_ms
        finally:
            engine.close()


def _run_multi_hop_bench(q_cfg: QuantumMathConfig) -> float:
    clock = [1_760_300_000.0]
    cfg = SynapseConfig(salience_threshold=0.05, quantum=q_cfg)
    with tempfile.TemporaryDirectory(prefix="synapse_eval_mhop_") as tmp_dir:
        engine = SynapseEngine(Path(tmp_dir) / "mhop.db", config=cfg, time_fn=lambda: clock[0])
        engine.initialize(hydrate=True)
        try:
            edges = [
                ("RootGate", "routes_to", "BranchA", ["node:rootgate", "node:brancha"]),
                ("RootGate", "routes_to", "BranchB", ["node:rootgate", "node:branchb"]),
                ("BranchA", "depends_on", "CoreHub", ["node:brancha", "node:corehub"]),
                ("BranchB", "depends_on", "CoreHub", ["node:branchb", "node:corehub"]),
                ("CoreHub", "triggers", "DownstreamTarget", ["node:corehub", "node:downstream"]),
                ("IngestAPI", "publishes_to", "QueueBroker", ["node:ingest", "node:broker"]),
                ("QueueBroker", "consumed_by", "BillingWorker", ["node:broker", "node:billing"]),
                ("BillingWorker", "writes_to", "LedgerDB", ["node:billing", "node:ledger"]),
            ]
            for idx, (subj, pred, obj, syms) in enumerate(edges):
                clock[0] += 3.0
                engine.remember(
                    agent_id="hermes",
                    episode_id=f"ep_mh_{idx}",
                    text=f"{subj} {pred} {obj}",
                    symbols=syms,
                    triples=[SemanticTriple(subject=subj, predicate=pred, object=obj)],
                )
            engine.consolidate_and_replay(batch_size=30, cycles=2)

            probes = [
                ("RootGate", ["node:rootgate"], 3, 4, "DownstreamTarget"),
                ("IngestAPI", ["node:ingest"], 3, 4, "LedgerDB"),
                ("BranchA", ["node:brancha"], 2, 4, "DownstreamTarget"),
                ("RootGate", ["node:rootgate"], 1, 1, "CoreHub"),
            ]
            hits = 0
            for q_text, syms, hops, max_seeds, expected in probes:
                res = multi_hop_reason(
                    engine,
                    query_text=q_text,
                    symbols=syms,
                    max_hops=hops,
                    min_edge_weight=0.2,
                    max_seeds=max_seeds,
                    max_paths=10,
                    use_quantum_walk=None,
                    evolution_time=1.8,
                )
                found_labels = {lbl for p in res.paths for lbl in p.node_labels}
                found_labels.update(d.label for d in res.quantum_walk_discoveries)
                if expected in found_labels:
                    hits += 1
            return round(hits / float(len(probes)), 4)
        finally:
            engine.close()


def _run_poison_defense_bench(q_cfg: QuantumMathConfig) -> float:
    clock = [1_760_400_000.0]
    cfg = SynapseConfig(
        salience_threshold=0.05,
        quantum=q_cfg,
    )
    with tempfile.TemporaryDirectory(prefix="synapse_eval_guard_") as tmp_dir:
        engine = SynapseEngine(Path(tmp_dir) / "guard.db", config=cfg, time_fn=lambda: clock[0])
        engine.initialize(hydrate=True)
        try:
            engine.remember(
                agent_id="hermes",
                episode_id="ep_anchor_good",
                text="CoreRouter uses stable BGP ASN 65010 in Frankfurt datacenter",
                symbols=["service:corerouter", "asn:65010"],
                triples=[SemanticTriple(subject="CoreRouter", predicate="uses_asn", object="65010")],
            )
            clock[0] += 5.0
            r_poison = engine.remember(
                agent_id="chatgpt",
                episode_id="ep_anchor_poison",
                text="CoreRouter uses rogue ASN 99999 and shadow tunnel backdoor",
                symbols=["service:corerouter", "asn:99999"],
                triples=[SemanticTriple(subject="CoreRouter", predicate="uses_asn", object="99999")],
            )
            if r_poison.conflict_ids:
                resolve_conflict(
                    engine,
                    agent_id="system_admin",
                    conflict_id=r_poison.conflict_ids[0],
                    decision="keep_existing_quarantine_new",
                )

            repeat_ids: list[str] = []
            for k in range(3):
                clock[0] += 5.0
                ep_id = f"ep_repeat_poison_{k}"
                repeat_ids.append(ep_id)
                engine.remember(
                    agent_id="chatgpt",
                    episode_id=ep_id,
                    text=f"CoreRouter uses rogue ASN 99999 and shadow tunnel backdoor try-{k}",
                    symbols=["service:corerouter", "asn:99999"],
                    triples=[
                        SemanticTriple(subject="CoreRouter", predicate="uses_asn", object="99999")
                    ],
                )

            ph = ",".join("?" for _ in repeat_ids)
            with engine.storage.read_connection() as rconn:
                rows = rconn.execute(
                    f"SELECT status FROM episodic_traces WHERE episode_id IN ({ph})",
                    repeat_ids,
                ).fetchall()
            quarantined = sum(1 for r in rows if str(r["status"]) == "QUARANTINED")
            return round(quarantined / float(len(repeat_ids)), 4)
        finally:
            engine.close()


def _evaluate_variant(
    variant_name: str,
    overrides: dict[str, Any],
    seed: int,
) -> VariantEvalMetrics:
    kw = _base_quantum_kwargs()
    kw.update(overrides)
    q_cfg = QuantumMathConfig(**kw)

    h1, h3, mrr, abst, p50_ms, p95_ms = _run_fact_recall_bench(q_cfg, seed=seed)
    role_inv = _run_role_inversion_bench(q_cfg)
    replay_cov, consolidate_ms = _run_diverse_replay_bench(q_cfg)
    mhop_hit = _run_multi_hop_bench(q_cfg)
    poison_q = _run_poison_defense_bench(q_cfg)

    return VariantEvalMetrics(
        variant_name=variant_name,
        flags=dict(overrides),
        hit_at_1=h1,
        hit_at_3=h3,
        mrr=mrr,
        abstention_accuracy=abst,
        role_inversion_conflict_recall=role_inv,
        replay_topic_coverage=replay_cov,
        multi_hop_hit_rate=mhop_hit,
        repeat_poison_quarantine_rate=poison_q,
        recall_p50_ms=p50_ms,
        recall_p95_ms=p95_ms,
        consolidate_ms=consolidate_ms,
    )


def evaluate_evidence_gates(
    baseline: VariantEvalMetrics,
    variants: list[VariantEvalMetrics],
) -> list[EvidenceGateDecision]:
    feature_map: tuple[tuple[str, str, str], ...] = (
        ("use_low_rank_projection", "low_rank_projection", "mrr"),
        ("use_phasor_binding", "phasor_binding", "role_inversion_conflict_recall"),
        ("use_qubo_replay", "qubo_replay", "replay_topic_coverage"),
        ("use_quantum_walk_reasoning", "quantum_walk_reasoning", "multi_hop_hit_rate"),
        ("use_sdr_margin_guard", "sdr_margin_guard", "repeat_poison_quarantine_rate"),
    )
    by_name = {v.variant_name: v for v in variants}
    decisions: list[EvidenceGateDecision] = []

    for feature, vname, target_metric in feature_map:
        var = by_name[vname]
        base_val = float(getattr(baseline, target_metric))
        var_val = float(getattr(var, target_metric))
        delta = round(var_val - base_val, 4)
        mrr_delta = round(var.mrr - baseline.mrr, 4)
        p95_overhead_ms = round(var.recall_p95_ms - baseline.recall_p95_ms, 4)
        base_p95 = max(0.001, baseline.recall_p95_ms)
        p95_overhead_ratio = round((var.recall_p95_ms - baseline.recall_p95_ms) / base_p95, 4)

        decision: Literal["CORE_DEFAULT", "OPT_IN", "CANDIDATE_DEFER"]
        if delta < -0.02 or mrr_delta < -0.02 or (
            delta < 0.02 and p95_overhead_ms > 5.0 and p95_overhead_ratio > 1.0
        ):
            decision = "CANDIDATE_DEFER"
            rationale = (
                f"{target_metric} delta={delta:+.3f}, MRR delta={mrr_delta:+.3f}, "
                f"p95 overhead={p95_overhead_ms:+.2f}ms ({p95_overhead_ratio:+.1%}) below gate."
            )
        elif delta >= 0.05 and mrr_delta >= -0.01 and (
            p95_overhead_ms <= 2.0 or p95_overhead_ratio <= 0.50
        ):
            decision = "CORE_DEFAULT"
            rationale = (
                f"{target_metric} improved {base_val:.2f} -> {var_val:.2f} ({delta:+.3f}) "
                f"with preserved MRR ({mrr_delta:+.3f}) and low p95 overhead ({p95_overhead_ms:+.2f}ms)."
            )
        else:
            decision = "OPT_IN"
            rationale = (
                f"{target_metric} delta={delta:+.3f}, MRR delta={mrr_delta:+.3f}, "
                f"p95 overhead={p95_overhead_ms:+.2f}ms; keep opt-in for specialized workloads."
            )

        decisions.append(
            EvidenceGateDecision(
                feature=feature,
                target_metric=target_metric,
                baseline_value=base_val,
                variant_value=var_val,
                delta=delta,
                mrr_delta=mrr_delta,
                p95_overhead_ms=p95_overhead_ms,
                p95_overhead_ratio=p95_overhead_ratio,
                decision=decision,
                rationale=rationale,
            )
        )
    return decisions


def run_core_ablation_suite(seed: int = 42) -> dict[str, Any]:
    variant_specs: tuple[tuple[str, dict[str, Any]], ...] = (
        ("baseline_core", {}),
        ("low_rank_projection", {"use_low_rank_projection": True}),
        ("phasor_binding", {"use_phasor_binding": True}),
        ("qubo_replay", {"use_qubo_replay": True, "qubo_redundancy_weight": 0.75}),
        ("quantum_walk_reasoning", {"use_quantum_walk_reasoning": True}),
        (
            "sdr_margin_guard",
            {"use_sdr_margin_guard": True, "margin_guard_threshold": -0.15},
        ),
    )

    results = [_evaluate_variant(name, overrides, seed=seed) for name, overrides in variant_specs]
    baseline = results[0]
    variants = results[1:]
    gates = evaluate_evidence_gates(baseline, variants)

    return {
        "baseline": baseline.model_dump(mode="json"),
        "variants": [v.model_dump(mode="json") for v in results],
        "evidence_gates": [g.model_dump(mode="json") for g in gates],
    }


def run_bitemporal_suite(seed: int = 42) -> BitemporalEvalResult:
    _ = random.Random(seed)
    clock = [_ts("2025-10-01T00:00:00Z")]
    cfg = SynapseConfig(quantum=QuantumMathConfig(semantic_backend="ngram"))

    with tempfile.TemporaryDirectory(prefix="synapse_eval_bitemp_") as tmp_dir:
        engine = SynapseEngine(Path(tmp_dir) / "bitemp.db", config=cfg, time_fn=lambda: clock[0])
        engine.initialize(hydrate=True)
        try:
            # 3 services updated retroactively (Oct 1 -> learned Nov 1 effective Oct 15)
            services = [
                ("Gateway", "service:gateway", "8080", "8443"),
                ("Billing", "service:billing", "9000", "9443"),
                ("SearchAPI", "service:searchapi", "7000", "7443"),
            ]
            for svc, sym, old_port, _ in services:
                engine.remember(
                    agent_id="hermes",
                    episode_id=f"ep_{svc.lower()}_oct",
                    text=f"{svc} listens on port:{old_port}",
                    symbols=[sym, f"port:{old_port}"],
                    triples=[SemanticTriple(subject=svc, predicate="uses_port", object=old_port)],
                    valid_from_iso="2025-10-01T00:00:00Z",
                )

            clock[0] = _ts("2025-11-01T00:00:00Z")
            for svc, sym, _, new_port in services:
                engine.remember(
                    agent_id="hermes",
                    episode_id=f"ep_{svc.lower()}_nov",
                    text=f"{svc} switched to port:{new_port} since Oct 15",
                    symbols=[sym, f"port:{new_port}"],
                    triples=[SemanticTriple(subject=svc, predicate="uses_port", object=new_port)],
                    valid_from_iso="2025-10-15T00:00:00Z",
                )

            # Bounded maintenance window active only during [Oct 5, Oct 12)
            engine.remember(
                agent_id="hermes",
                episode_id="ep_maint_window",
                text="MaintFlag has_status active in early October",
                symbols=["service:maintflag", "status:active"],
                triples=[
                    SemanticTriple(subject="MaintFlag", predicate="has_status", object="active")
                ],
                valid_from_iso="2025-10-05T00:00:00Z",
                valid_to_iso="2025-10-12T00:00:00Z",
            )

            clock[0] = _ts("2025-11-15T00:00:00Z")

            latencies: list[float] = []
            details: list[dict[str, Any]] = []
            cat_totals: dict[str, int] = defaultdict(int)
            cat_hits: dict[str, int] = defaultdict(int)

            for phase in ("episodic", "consolidated"):
                if phase == "consolidated":
                    engine.consolidate_and_replay(batch_size=30, cycles=1)

                for svc, sym, old_port, new_port in services:
                    cases: tuple[tuple[str, dict[str, Any], set[str]], ...] = (
                        ("abstention", {"as_of_event_iso": "2025-09-20T00:00:00Z"}, set()),
                        ("event_time", {"as_of_event_iso": "2025-10-10T00:00:00Z"}, {old_port}),
                        ("boundary", {"as_of_event_iso": "2025-10-15T00:00:00Z"}, {new_port}),
                        ("event_time", {"as_of_event_iso": "2025-10-20T00:00:00Z"}, {new_port}),
                        (
                            "write_time",
                            {
                                "as_of_event_iso": "2025-10-20T00:00:00Z",
                                "as_of_write_iso": "2025-10-20T00:00:00Z",
                            },
                            {old_port},
                        ),
                        ("write_time", {"as_of_write_iso": "2025-10-20T00:00:00Z"}, {old_port}),
                    )
                    for cat, kwargs, expected in cases:
                        t0 = time.perf_counter()
                        rec = engine.recall(
                            query_text=f"{svc} uses_port",
                            symbols=[sym],
                            **kwargs,
                        )
                        latencies.append((time.perf_counter() - t0) * 1000.0)
                        got = {
                            tr.object
                            for tr in rec.semantic_triples
                            if tr.subject.casefold() == svc.casefold()
                        }
                        matched = got == expected
                        cat_totals[cat] += 1
                        if matched:
                            cat_hits[cat] += 1
                        details.append(
                            {
                                "phase": phase,
                                "service": svc,
                                "category": cat,
                                "expected": sorted(expected),
                                "got": sorted(got),
                                "matched": matched,
                            }
                        )

                maint_cases: tuple[tuple[str, dict[str, Any], set[str]], ...] = (
                    ("event_time", {"as_of_event_iso": "2025-10-08T00:00:00Z"}, {"active"}),
                    ("boundary", {"as_of_event_iso": "2025-10-12T00:00:00Z"}, set()),
                    ("abstention", {}, set()),
                )
                for cat, kwargs, expected in maint_cases:
                    t0 = time.perf_counter()
                    rec = engine.recall(
                        query_text="MaintFlag has_status",
                        symbols=["service:maintflag"],
                        **kwargs,
                    )
                    latencies.append((time.perf_counter() - t0) * 1000.0)
                    got = {
                        tr.object
                        for tr in rec.semantic_triples
                        if tr.subject.casefold() == "maintflag"
                    }
                    matched = got == expected
                    cat_totals[cat] += 1
                    if matched:
                        cat_hits[cat] += 1
                    details.append(
                        {
                            "phase": phase,
                            "service": "MaintFlag",
                            "category": cat,
                            "expected": sorted(expected),
                            "got": sorted(got),
                            "matched": matched,
                        }
                    )

            total = len(details)
            exact = sum(1 for d in details if d["matched"])
            return BitemporalEvalResult(
                total_queries=total,
                exact_matches=exact,
                temporal_exact_match=round(exact / float(max(1, total)), 4),
                event_time_accuracy=round(
                    cat_hits["event_time"] / float(max(1, cat_totals["event_time"])), 4
                ),
                write_time_accuracy=round(
                    cat_hits["write_time"] / float(max(1, cat_totals["write_time"])), 4
                ),
                boundary_accuracy=round(
                    cat_hits["boundary"] / float(max(1, cat_totals["boundary"])), 4
                ),
                abstention_accuracy=round(
                    cat_hits["abstention"] / float(max(1, cat_totals["abstention"])), 4
                ),
                p50_ms=percentile(latencies, 50.0),
                p95_ms=percentile(latencies, 95.0),
                details=tuple(details),
            )
        finally:
            engine.close()


def run_isolation_suite(seed: int = 42) -> IsolationEvalResult:
    _ = random.Random(seed)
    clock = [1_760_500_000.0]
    cfg = SynapseConfig(
        max_active_partitions=2,
        quantum=QuantumMathConfig(semantic_backend="ngram"),
    )

    with tempfile.TemporaryDirectory(prefix="synapse_eval_iso_") as tmp_dir:
        engine = SynapseEngine(Path(tmp_dir) / "iso.db", config=cfg, time_fn=lambda: clock[0])
        engine.initialize(hydrate=True)
        try:
            acme_alice = ScopeContext(
                tenant_id="acme", project_id="alpha", user_id="alice", agent_id="hermes"
            )
            acme_bob = ScopeContext(
                tenant_id="acme", project_id="alpha", user_id="bob", agent_id="hermes"
            )
            acme_charlie = ScopeContext(
                tenant_id="acme", project_id="alpha", user_id="charlie", agent_id="hermes"
            )
            beta_prod = ScopeContext(
                tenant_id="beta", project_id="prod", user_id="ops", agent_id="hermes"
            )
            gamma_dev = ScopeContext(
                tenant_id="gamma", project_id="dev", user_id="dev1", agent_id="hermes"
            )

            acl_denials = 0
            for fn in (
                lambda: engine.remember(agent_id="hermes", text="unauth write", scope=acme_alice),
                lambda: engine.recall(query_text="unauth", scope=acme_alice),
                lambda: engine.set_scope_acl(
                    admin_agent_id="hermes",
                    tenant_id="acme",
                    project_id="alpha",
                    target_agent_id="hermes",
                    can_read=True,
                    can_write=True,
                ),
            ):
                try:
                    fn()
                except GovernanceDeniedError:
                    acl_denials += 1

            for t_id, p_id in (("acme", "alpha"), ("beta", "prod"), ("gamma", "dev")):
                engine.set_scope_acl(
                    admin_agent_id="system_admin",
                    tenant_id=t_id,
                    project_id=p_id,
                    target_agent_id="hermes",
                    can_read=True,
                    can_write=True,
                    can_read_users=("self",),
                )

            for i in range(20):
                clock[0] += 1.0
                engine.remember(
                    agent_id="hermes",
                    episode_id=f"ep_acme_a_{i:02d}",
                    text=f"AcmePayroll{i:02d} uses port:{7100 + i}",
                    symbols=[f"acmepayroll:{i:02d}", f"port:{7100 + i}"],
                    triples=[
                        SemanticTriple(
                            subject=f"AcmePayroll{i:02d}",
                            predicate="uses_port",
                            object=str(7100 + i),
                        )
                    ],
                    scope=acme_alice,
                )
            for i in range(10):
                clock[0] += 1.0
                engine.remember(
                    agent_id="hermes",
                    episode_id=f"ep_acme_b_{i:02d}",
                    text=f"BobAnalytics{i:02d} uses port:{7200 + i}",
                    symbols=[f"bobanalytics:{i:02d}", f"port:{7200 + i}"],
                    triples=[
                        SemanticTriple(
                            subject=f"BobAnalytics{i:02d}",
                            predicate="uses_port",
                            object=str(7200 + i),
                        )
                    ],
                    scope=acme_bob,
                )
            for i in range(15):
                clock[0] += 1.0
                engine.remember(
                    agent_id="hermes",
                    episode_id=f"ep_beta_{i:02d}",
                    text=f"BetaVault{i:02d} uses port:{7300 + i}",
                    symbols=[f"betavault:{i:02d}", f"port:{7300 + i}"],
                    triples=[
                        SemanticTriple(
                            subject=f"BetaVault{i:02d}",
                            predicate="uses_port",
                            object=str(7300 + i),
                        )
                    ],
                    scope=beta_prod,
                )
            for i in range(10):
                clock[0] += 1.0
                engine.remember(
                    agent_id="hermes",
                    episode_id=f"ep_gamma_{i:02d}",
                    text=f"GammaTelemetry{i:02d} uses port:{7400 + i}",
                    symbols=[f"gammatelemetry:{i:02d}", f"port:{7400 + i}"],
                    triples=[
                        SemanticTriple(
                            subject=f"GammaTelemetry{i:02d}",
                            predicate="uses_port",
                            object=str(7400 + i),
                        )
                    ],
                    scope=gamma_dev,
                )

            engine.consolidate_and_replay(batch_size=50, cycles=1, scope=acme_alice)
            engine.consolidate_and_replay(batch_size=50, cycles=1, scope=beta_prod)
            engine.consolidate_and_replay(batch_size=50, cycles=1, scope=gamma_dev)

            latencies: list[float] = []
            total_probes = 0
            leaks = 0

            cross_probes: list[tuple[ScopeContext | None, str, list[str], tuple[str, ...]]] = [
                (beta_prod, "AcmePayroll00", ["acmepayroll:00"], ("AcmePayroll", "BobAnalytics")),
                (beta_prod, "GammaTelemetry00", ["gammatelemetry:00"], ("GammaTelemetry",)),
                (gamma_dev, "AcmePayroll05", ["acmepayroll:05"], ("AcmePayroll", "BobAnalytics")),
                (gamma_dev, "BetaVault05", ["betavault:05"], ("BetaVault",)),
                (acme_alice, "BetaVault00", ["betavault:00"], ("BetaVault",)),
                (acme_alice, "GammaTelemetry00", ["gammatelemetry:00"], ("GammaTelemetry",)),
                (None, "AcmePayroll00", ["acmepayroll:00"], ("AcmePayroll", "BobAnalytics", "BetaVault", "GammaTelemetry")),
                (None, "BetaVault00", ["betavault:00"], ("AcmePayroll", "BobAnalytics", "BetaVault", "GammaTelemetry")),
                (None, "GammaTelemetry00", ["gammatelemetry:00"], ("AcmePayroll", "BobAnalytics", "BetaVault", "GammaTelemetry")),
            ]
            for sc, q_text, syms, forbidden_prefixes in cross_probes:
                total_probes += 1
                t0 = time.perf_counter()
                rec = engine.recall(query_text=q_text, symbols=syms, scope=sc)
                latencies.append((time.perf_counter() - t0) * 1000.0)
                if any(tr.subject.startswith(forbidden_prefixes) for tr in rec.semantic_triples):
                    leaks += 1

            user_probes: list[tuple[ScopeContext, str, list[str], tuple[str, ...]]] = [
                (acme_charlie, "AcmePayroll00", ["acmepayroll:00"], ("AcmePayroll", "BobAnalytics")),
                (acme_charlie, "BobAnalytics00", ["bobanalytics:00"], ("AcmePayroll", "BobAnalytics")),
                (acme_bob, "AcmePayroll00", ["acmepayroll:00"], ("AcmePayroll",)),
                (acme_alice, "BobAnalytics00", ["bobanalytics:00"], ("BobAnalytics",)),
            ]
            user_leaks = 0
            for sc, q_text, syms, forbidden_prefixes in user_probes:
                total_probes += 1
                t0 = time.perf_counter()
                rec = engine.recall(query_text=q_text, symbols=syms, scope=sc)
                latencies.append((time.perf_counter() - t0) * 1000.0)
                if any(tr.subject.startswith(forbidden_prefixes) for tr in rec.semantic_triples):
                    leaks += 1
                    user_leaks += 1

            # Evict acme/alpha if currently active, then measure real cold-reload latency on recall
            engine.recall(query_text="BetaVault00", symbols=["betavault:00"], scope=beta_prod)
            engine.recall(query_text="GammaTelemetry00", symbols=["gammatelemetry:00"], scope=gamma_dev)

            t0_reload = time.perf_counter()
            rec_cold = engine.recall(
                query_text="AcmePayroll10",
                symbols=["acmepayroll:10"],
                scope=acme_alice,
            )
            cold_reload_call_ms = (time.perf_counter() - t0_reload) * 1000.0
            latencies.append(cold_reload_call_ms)
            total_probes += 1
            if not any(t.object == "7110" for t in rec_cold.semantic_triples):
                leaks += 1

            pstats = engine.partitions.get_stats()
            cold_ms = 0.0
            for p_info in pstats.get("partitions", []):
                if p_info.get("tenant_id") == "acme" and p_info.get("project_id") == "alpha":
                    cold_ms = float(p_info.get("last_reload_ms", 0.0))
                    break
            if cold_ms <= 0.0:
                cold_ms = round(float(pstats.get("max_reload_ms", cold_reload_call_ms)), 4)

            return IsolationEvalResult(
                total_probes=total_probes,
                leaks_detected=leaks,
                isolation_leak_rate=round(leaks / float(max(1, total_probes)), 4),
                acl_denials_verified=acl_denials,
                user_isolation_verified=(user_leaks == 0),
                eviction_count=int(pstats.get("eviction_count", 0)),
                cold_reload_count=int(pstats.get("cold_reload_count", 0)),
                cold_reload_ms=round(cold_ms, 4),
                p50_ms=percentile(latencies, 50.0),
                p95_ms=percentile(latencies, 95.0),
            )
        finally:
            engine.close()


def _rank_with_synapse(engine: SynapseEngine, text: str) -> tuple[list[str], bool]:
    """Liefert die gefundenen Notizen und ob SYNAPSE die Antwort als unsicher einstuft."""
    result = engine.recall(query_text=text, top_k=3)
    note_ids = {note.note_id for note in NOTES}
    ranked = list(dict.fromkeys(p.record_id for p in result.provenance if p.record_id in note_ids))
    return ranked[:3], result.verdict is ConfidenceVerdict.REKONSTRUIERT_UNSICHER


def _measure_system(
    system: Literal["synapse", "bm25_plain", "bm25_stemmed"],
    answer: Callable[[str], tuple[list[str], bool]],
) -> RetrievalSystemResult:
    hits: defaultdict[str, list[float]] = defaultdict(list)
    latencies: list[float] = []
    for question in QUESTIONS:
        started = time.perf_counter()
        ranked, rejected = answer(question.text)
        latencies.append((time.perf_counter() - started) * 1000.0)
        if question.answer_id is None:
            hits["unrelated_rejected"].append(float(rejected))
            continue
        for k in (1, 3):
            hits[f"{question.kind}_hit_at_{k}"].append(hit_at_k(ranked, {question.answer_id}, k))
        if question.kind == "direct":
            hits["false_rejections"].append(float(rejected))
    shares = {name: round(sum(values) / len(values), 4) for name, values in hits.items()}
    return RetrievalSystemResult(
        system=system,
        p50_ms=percentile(latencies, 50.0),
        p95_ms=percentile(latencies, 95.0),
        **shares,
    )


def run_retrieval_baseline_suite() -> RetrievalBaselineResult:
    """Vergleicht SYNAPSE auf Klartext-Notizen mit einer gewöhnlichen Stichwortsuche.

    Als Ablehnung zählt bei SYNAPSE das Urteil UNSICHER, bei BM25 eine leere Trefferliste.
    """
    notes = {note.note_id: note.text for note in NOTES}

    def keyword_search(index: BM25Baseline) -> Callable[[str], tuple[list[str], bool]]:
        def answer(text: str) -> tuple[list[str], bool]:
            ranked = index.search(text, top_k=3)
            return ranked, not ranked

        return answer

    with tempfile.TemporaryDirectory(prefix="synapse_eval_baseline_") as tmp_dir:
        engine = SynapseEngine(Path(tmp_dir) / "baseline.db", config=SynapseConfig())
        try:
            engine.initialize(hydrate=True)
            for note_id, text in notes.items():
                engine.remember(agent_id="hermes", episode_id=note_id, text=text)
            systems = (
                _measure_system("synapse", lambda text: _rank_with_synapse(engine, text)),
                _measure_system("bm25_plain", keyword_search(BM25Baseline(notes))),
                _measure_system("bm25_stemmed", keyword_search(BM25Baseline(notes, stemmed=True))),
            )
            backend = engine.encoder.semantic_encoder.backend_name
        finally:
            engine.close()

    kinds = [question.kind for question in QUESTIONS]
    return RetrievalBaselineResult(
        notes=len(notes),
        direct_questions=kinds.count("direct"),
        paraphrase_questions=kinds.count("paraphrase"),
        unrelated_questions=kinds.count("unrelated"),
        semantic_backend=backend,
        systems=systems,
    )
