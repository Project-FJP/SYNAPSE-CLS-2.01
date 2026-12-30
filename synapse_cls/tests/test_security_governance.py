from __future__ import annotations

from pathlib import Path

import pytest

from synapse_cls.core.engine import GovernanceDeniedError, SynapseEngine
from synapse_cls.models import TrustBucket


def test_update_agent_policy_blocks_privilege_escalation(tmp_path: Path) -> None:
    """dashboard_ui (SYSTEM_UI) must not elevate trust or write/unlearn flags or touch higher-rank admins."""
    engine = SynapseEngine(tmp_path / "synapse.db")
    engine.initialize(hydrate=True)
    try:
        # 1. Cannot elevate self to TRUSTED_INTERNAL or grant self can_write/can_unlearn
        with pytest.raises(GovernanceDeniedError):
            engine.update_agent_policy(
                admin_agent_id="dashboard_ui",
                target_agent_id="dashboard_ui",
                max_trust_bucket=TrustBucket.TRUSTED_INTERNAL,
            )
        with pytest.raises(GovernanceDeniedError):
            engine.update_agent_policy(
                admin_agent_id="dashboard_ui",
                target_agent_id="dashboard_ui",
                can_write=True,
            )
        with pytest.raises(GovernanceDeniedError):
            engine.update_agent_policy(
                admin_agent_id="dashboard_ui",
                target_agent_id="chatgpt",
                can_unlearn=True,
            )
        with pytest.raises(GovernanceDeniedError):
            engine.update_agent_policy(
                admin_agent_id="dashboard_ui",
                target_agent_id="chatgpt",
                can_reconsolidate=True,
            )
        # 2. Cannot quarantine or downgrade higher-rank system_admin / hermes
        with pytest.raises(GovernanceDeniedError):
            engine.update_agent_policy(
                admin_agent_id="dashboard_ui",
                target_agent_id="system_admin",
                is_quarantined=True,
            )
        with pytest.raises(GovernanceDeniedError):
            engine.update_agent_policy(
                admin_agent_id="dashboard_ui",
                target_agent_id="hermes",
                is_quarantined=True,
            )

        # 3. Lower-rank quarantine by dashboard_ui remains allowed
        updated = engine.update_agent_policy(
            admin_agent_id="dashboard_ui",
            target_agent_id="chatgpt",
            is_quarantined=True,
        )
        assert updated.is_quarantined is True

        # 4. system_admin retains full privilege management
        elevated = engine.update_agent_policy(
            admin_agent_id="system_admin",
            target_agent_id="claude",
            can_reconsolidate=True,
        )
        assert elevated.can_reconsolidate is True
    finally:
        engine.close()


def test_rest_governance_parity_and_status_codes(tmp_path: Path) -> None:
    """REST mutating endpoints must require agent_id and match MCP governance + HTTP status codes."""
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from synapse_cls.api.app import create_app

    vault_dir = tmp_path / "vault"
    engine = SynapseEngine(tmp_path / "synapse.db")
    try:
        with TestClient(create_app(engine, vault_dir=vault_dir)) as client:
            # Missing agent_id -> 422
            assert client.post("/preset", json={"preset_name": "synapse_cls"}).status_code == 422
            assert client.post("/sleep", json={"cycles": 1}).status_code == 422
            assert client.post("/api/obsidian/sync", json={}).status_code == 422
            assert client.post("/prune", json={}).status_code == 422
            assert (
                client.put(
                    "/agents/hermes/policy",
                    json={"can_unlearn": True},
                ).status_code
                == 422
            )

            # Unprivileged agent -> 403
            assert (
                client.post(
                    "/prune",
                    json={"agent_id": "claude"},
                ).status_code
                == 403
            )
            assert (
                client.post(
                    "/preset",
                    json={"agent_id": "hermes", "preset_name": "graphiti_bitemporal"},
                ).status_code
                == 403
            )
            assert (
                client.post(
                    "/api/quantum/config",
                    json={"agent_id": "hermes", "use_qubo_replay": True},
                ).status_code
                == 403
            )
            assert (
                client.post(
                    "/sleep",
                    json={"agent_id": "dashboard_ui", "cycles": 1},
                ).status_code
                == 403
            )
            assert (
                client.post(
                    "/api/obsidian/sync",
                    json={"agent_id": "dashboard_ui"},
                ).status_code
                == 403
            )

            # Authorized agents succeed
            assert (
                client.post(
                    "/preset",
                    json={"agent_id": "system_admin", "preset_name": "graphiti_bitemporal"},
                ).status_code
                == 200
            )
            assert (
                client.post(
                    "/sleep",
                    json={"agent_id": "system_admin", "cycles": 1},
                ).status_code
                == 200
            )
            assert (
                client.post(
                    "/prune",
                    json={"agent_id": "system_admin"},
                ).status_code
                == 200
            )
            assert (
                client.post(
                    "/api/obsidian/sync",
                    json={"agent_id": "system_admin"},
                ).status_code
                == 200
            )

            # Conflicting duplicate episode_id -> 409 Conflict
            first = client.post(
                "/remember",
                json={
                    "agent_id": "hermes",
                    "episode_id": "ep_dup_http",
                    "text": "ServiceA on port:8080",
                    "triples": [{"subject": "ServiceA", "predicate": "uses_port", "object": "8080"}],
                },
            )
            assert first.status_code == 200
            conflict_dup = client.post(
                "/remember",
                json={
                    "agent_id": "hermes",
                    "episode_id": "ep_dup_http",
                    "text": "ServiceA on port:9090",
                    "triples": [{"subject": "ServiceA", "predicate": "uses_port", "object": "9090"}],
                },
            )
            assert conflict_dup.status_code == 409

            # Invalid timeline window -> 400 Bad Request
            bad_tl = client.get("/api/timeline", params={"start_ts": 2000, "end_ts": 1000})
            assert bad_tl.status_code == 400
    finally:
        engine.close()
