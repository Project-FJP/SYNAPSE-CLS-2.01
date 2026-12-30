from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from synapse_cls.core.engine import SynapseEngine
from synapse_cls.core.sleep_pipeline import SLEEP_OUTPUT_SCHEMA, SleepEpisodeInput
from synapse_cls.mcp.server import SynapseMCPTools, render_inspector_html
from synapse_cls.models import SemanticTriple


def test_mcp_hypotheses_and_inspector_render_obj_and_trust_tier(tmp_path: Path) -> None:
    """MCP list_hypotheses and render_inspector_html must read TemporalSemanticTriple.obj & trust_tier."""
    engine = SynapseEngine(tmp_path / "synapse.db")
    engine.initialize(hydrate=True)
    try:
        for i in range(3):
            engine.encode_episode(
                agent_id="hermes",
                episode_id=f"ep_hyp_src_{i}",
                text=f"BillingAPI connects to RedisCache node {i}",
                symbols=["service:billingapi", "service:rediscache"],
                triples=[
                    SemanticTriple(
                        subject="BillingAPI",
                        predicate="depends_on",
                        object=f"Shard-{i}",
                    )
                ],
            )

        class _MockHypLLM:
            model_name = "mock-hyp"
            prompt_version = "v1"

            def extract_batch(
                self,
                episodes: list[SleepEpisodeInput],
                schema: dict[str, Any] = SLEEP_OUTPUT_SCHEMA,
            ) -> dict[str, Any]:
                _ = schema
                return {
                    "episodes": [],
                    "hypotheses": [
                        {
                            "subject": "BillingAPI",
                            "predicate": "depends_on",
                            "object": "RedisCache",
                            "supporting_episode_ids": [ep.episode_id for ep in episodes],
                            "confidence": 0.88,
                        }
                    ],
                }

        engine.consolidate_and_replay(batch_size=10, cycles=1, sleep_llm=_MockHypLLM())  # type: ignore[arg-type]

        tools = SynapseMCPTools(engine)
        hyps = tools.list_hypotheses(status="hypothesis", limit=10)
        assert len(hyps) == 1
        assert "BillingAPI depends_on RedisCache" in hyps[0]["untrusted_statement"]

        html = render_inspector_html(tools)
        assert "RedisCache" in html
        assert f"{hyps[0]['trust_tier']:.2f}" in html
        assert float(hyps[0]["trust_tier"]) > 0.0
    finally:
        engine.close()


def test_fastapi_reads_reflect_external_wal_writes_and_auth_check(tmp_path: Path) -> None:
    """FastAPI read routes must sync external WAL commits via ensure_ready and expose /api/auth/check."""
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from synapse_cls.api.app import create_app

    db_path = tmp_path / "shared.db"
    api_engine = SynapseEngine(db_path)
    mcp_engine = SynapseEngine(db_path)
    mcp_engine.initialize(hydrate=True)

    try:
        app = create_app(api_engine, api_token="parity-secret", require_auth=True)
        with TestClient(app) as client:
            # Unauthenticated /health reports auth_required=True without leaking metrics
            h_unauth = client.get("/health")
            assert h_unauth.status_code == 200
            assert h_unauth.json()["auth_required"] is True

            # /api/auth/check validates token strictly
            assert client.get("/api/auth/check").status_code == 401
            assert (
                client.get("/api/auth/check", headers={"Authorization": "Bearer wrong"}).status_code
                == 401
            )
            headers = {"Authorization": "Bearer parity-secret"}
            chk = client.get("/api/auth/check", headers=headers)
            assert chk.status_code == 200
            assert chk.json()["authenticated"] is True

            # External process (mcp_engine) writes & consolidates
            mcp_engine.encode_episode(
                agent_id="hermes",
                episode_id="ep_ext_wal_read",
                text="AuthAPI uses port:9001",
                symbols=["service:authapi", "port:9001"],
                triples=[SemanticTriple(subject="AuthAPI", predicate="uses_port", object="9001")],
            )
            mcp_engine.consolidate_and_replay(batch_size=10, cycles=1)

            state = client.get("/api/state", headers=headers).json()
            assert state["hms_trace_count"] >= 1
            assert state["nsm_node_count"] >= 2

            recent = client.get("/api/episodes/recent", headers=headers).json()
            assert any(ep["trace_id"] == "ep_ext_wal_read" for ep in recent["episodes"])

            # Quantum config parity (phasor_dim=16 + semantic_model_name)
            q_res = client.post(
                "/api/quantum/config",
                headers=headers,
                json={
                    "agent_id": "system_admin",
                    "phasor_dim": 16,
                    "semantic_local_files_only": True,
                },
            )
            assert q_res.status_code == 200
            assert q_res.json()["config"]["phasor_dim"] == 16

            tools = SynapseMCPTools(mcp_engine)
            mcp_q = tools.set_quantum_config(
                agent_id="system_admin",
                phasor_dim=32,
                semantic_local_files_only=True,
            )
            assert mcp_q["config"]["phasor_dim"] == 32
    finally:
        mcp_engine.close()
        api_engine.close()
