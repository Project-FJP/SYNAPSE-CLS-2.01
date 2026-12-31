from __future__ import annotations

import json
from pathlib import Path

from synapse_cls.cli import main as cli_main
from synapse_cls.config import QuantumMathConfig
from synapse_cls.eval import run_eval_suite


def test_eval_harness_all_suites_pass_and_are_deterministic() -> None:
    default_q = QuantumMathConfig()
    assert default_q.use_low_rank_projection is False
    assert default_q.use_phasor_binding is True
    assert default_q.use_qubo_replay is True
    assert default_q.use_quantum_walk_reasoning is True
    assert default_q.use_sdr_margin_guard is True

    rep_1 = run_eval_suite("all", seed=42)
    rep_2 = run_eval_suite("all", seed=42)

    assert rep_1.passed is True
    assert rep_2.passed is True

    assert rep_1.bitemporal is not None
    assert rep_1.bitemporal.temporal_exact_match == 1.0
    assert rep_2.bitemporal is not None
    assert rep_2.bitemporal.temporal_exact_match == 1.0

    assert rep_1.isolation is not None
    assert rep_1.isolation.isolation_leak_rate == 0.0
    assert rep_1.isolation.user_isolation_verified is True
    assert rep_1.isolation.eviction_count >= 1
    assert rep_1.isolation.cold_reload_count >= 1
    assert rep_1.isolation.cold_reload_ms < 500.0

    assert rep_1.core_ablation is not None
    assert rep_2.core_ablation is not None
    b1 = rep_1.core_ablation["baseline"]
    b2 = rep_2.core_ablation["baseline"]
    assert b1["mrr"] >= 0.85
    assert b1["abstention_accuracy"] >= 0.95
    assert b1["mrr"] == b2["mrr"]
    assert b1["hit_at_1"] == b2["hit_at_1"]

    gates_1 = {g["feature"]: g for g in rep_1.core_ablation["evidence_gates"]}
    gates_2 = {g["feature"]: g for g in rep_2.core_ablation["evidence_gates"]}
    expected_features = {
        "use_low_rank_projection",
        "use_phasor_binding",
        "use_qubo_replay",
        "use_quantum_walk_reasoning",
        "use_sdr_margin_guard",
    }
    assert set(gates_1.keys()) == expected_features
    assert gates_1["use_low_rank_projection"]["decision"] in {"CANDIDATE_DEFER", "OPT_IN"}
    assert gates_2["use_low_rank_projection"]["decision"] in {"CANDIDATE_DEFER", "OPT_IN"}
    for feat in expected_features:
        assert gates_1[feat]["delta"] == gates_2[feat]["delta"]
        assert gates_1[feat]["mrr_delta"] == gates_2[feat]["mrr_delta"]
        if feat != "use_low_rank_projection":
            assert gates_1[feat]["decision"] in {"CORE_DEFAULT", "OPT_IN"}
            assert gates_2[feat]["decision"] in {"CORE_DEFAULT", "OPT_IN"}


def test_eval_cli_outputs_json_and_markdown_files(tmp_path: Path, capsys: object) -> None:
    json_out = tmp_path / "artifacts" / "eval.json"
    md_out = tmp_path / "artifacts" / "eval.md"

    rc = cli_main(
        [
            "eval",
            "--suite",
            "bitemporal",
            "--seed",
            "7",
            "--format",
            "markdown",
            "--output-json",
            str(json_out),
            "--output-md",
            str(md_out),
        ]
    )
    assert rc == 0
    assert json_out.is_file()
    assert md_out.is_file()

    payload = json.loads(json_out.read_text(encoding="utf-8"))
    assert payload["passed"] is True
    assert payload["seed"] == 7
    assert payload["suite"] == "bitemporal"
    assert payload["bitemporal"]["temporal_exact_match"] == 1.0

    md_text = md_out.read_text(encoding="utf-8")
    assert "Bi-Temporal Time-Travel Suite" in md_text
    assert "| Exact Match |" in md_text
