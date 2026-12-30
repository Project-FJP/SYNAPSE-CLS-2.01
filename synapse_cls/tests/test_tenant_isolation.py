from __future__ import annotations

from pathlib import Path

import pytest

from synapse_cls.config import SynapseConfig
from synapse_cls.core.engine import GovernanceDeniedError, SynapseEngine
from synapse_cls.core.scope import ScopeContext
from synapse_cls.core.sdr import sdr_jaccard_overlap
from synapse_cls.models import ConflictResolutionState, SemanticTriple, TrustBucket


def test_default_scope_unsalted_vs_cross_tenant_salted_sdrs() -> None:
    cfg = SynapseConfig()
    from synapse_cls.core.sdr import SDREncoder

    enc = SDREncoder(cfg)
    default_scope = ScopeContext.default(agent_id="hermes")
    tenant_a = ScopeContext(tenant_id="acme", project_id="alpha", agent_id="hermes")
    tenant_b = ScopeContext(tenant_id="globex", project_id="beta", agent_id="hermes")

    assert default_scope.sdr_salt == ""
    assert tenant_a.sdr_salt == "acme:alpha"

    sdr_def = enc.encode(
        text="Gateway service listens on port 9443",
        symbols=["service:gateway", "port:9443"],
        tenant_salt=default_scope.sdr_salt,
    )
    sdr_plain = enc.encode(
        text="Gateway service listens on port 9443",
        symbols=["service:gateway", "port:9443"],
    )
    assert sdr_def.sdr_blob == sdr_plain.sdr_blob

    sdr_a = enc.encode(
        text="Gateway service listens on port 9443",
        symbols=["service:gateway", "port:9443"],
        tenant_salt=tenant_a.sdr_salt,
    )
    sdr_b = enc.encode(
        text="Gateway service listens on port 9443",
        symbols=["service:gateway", "port:9443"],
        tenant_salt=tenant_b.sdr_salt,
    )
    assert len(sdr_a.active_bits) == len(sdr_b.active_bits)
    assert sdr_jaccard_overlap(sdr_a.active_bits, sdr_b.active_bits) < 0.25


def test_strict_tenant_project_user_isolation_and_partition_lru_reload(tmp_path: Path) -> None:
    clock = [1796673600.0]
    cfg = SynapseConfig(max_active_partitions=2)
    engine = SynapseEngine(tmp_path / "synapse.db", config=cfg, time_fn=lambda: clock[0])
    engine.initialize(hydrate=True)
    try:
        scope_a = ScopeContext(tenant_id="acme", project_id="alpha", user_id="alice", agent_id="hermes")
        scope_b = ScopeContext(tenant_id="beta", project_id="prod", user_id="bob", agent_id="hermes")

        # 1. Default-deny in non-default tenant for non-admin without ScopeACL
        with pytest.raises(GovernanceDeniedError):
            engine.remember(
                agent_id="hermes",
                text="Secret acme port:9443",
                triples=[SemanticTriple(subject="Gateway", predicate="uses_port", object="9443")],
                scope=scope_a,
            )
        with pytest.raises(GovernanceDeniedError):
            engine.recall(query_text="Gateway", scope=scope_a)

        # Cannot delegate ScopeACL as non-privileged agent or escalate rank via dashboard_ui
        with pytest.raises(GovernanceDeniedError):
            engine.set_scope_acl(
                admin_agent_id="hermes",
                tenant_id="acme",
                project_id="alpha",
                target_agent_id="hermes",
                can_read=True,
                can_write=True,
            )
        with pytest.raises(GovernanceDeniedError):
            engine.set_scope_acl(
                admin_agent_id="dashboard_ui",
                tenant_id="acme",
                project_id="alpha",
                target_agent_id="hermes",
                can_read=True,
                can_write=True,
                max_trust_bucket=TrustBucket.TRUSTED_INTERNAL,
            )

        # 2. Grant explicit ScopeACLs via system_admin
        engine.set_scope_acl(
            admin_agent_id="system_admin",
            tenant_id="acme",
            project_id="alpha",
            target_agent_id="hermes",
            can_read=True,
            can_write=True,
            can_read_users=("self",),
            max_trust_bucket=TrustBucket.TRUSTED_INTERNAL,
        )
        engine.set_scope_acl(
            admin_agent_id="system_admin",
            tenant_id="beta",
            project_id="prod",
            target_agent_id="hermes",
            can_read=True,
            can_write=True,
            can_read_users=("self",),
            max_trust_bucket=TrustBucket.TRUSTED_INTERNAL,
        )

        # 3. Write conflicting facts for same subject+predicate across tenants -> ZERO cross-tenant conflicts
        res_a = engine.remember(
            agent_id="hermes",
            episode_id="ep_acme_1",
            text="Gateway uses_port 9443 in acme alpha",
            symbols=["service:gateway", "port:9443"],
            triples=[SemanticTriple(subject="Gateway", predicate="uses_port", object="9443")],
            tags=["scope:shared_tag"],
            scope=scope_a,
        )
        res_b = engine.remember(
            agent_id="hermes",
            episode_id="ep_beta_1",
            text="Gateway uses_port 7001 in beta prod",
            symbols=["service:gateway", "port:7001"],
            triples=[SemanticTriple(subject="Gateway", predicate="uses_port", object="7001")],
            tags=["scope:shared_tag"],
            scope=scope_b,
        )
        assert res_a.accepted and res_b.accepted
        assert engine.list_conflicts(state=ConflictResolutionState.OPEN) == []

        # 4. Consolidate each tenant independently -> zero semantic/CA3 cross-leakage
        engine.consolidate_and_replay(scope=scope_a)
        engine.consolidate_and_replay(scope=scope_b)

        rec_a = engine.recall(
            query_text="Gateway uses_port",
            symbols=["service:gateway", "port:9443"],
            scope=scope_a,
        )
        assert any(t.object == "9443" for t in rec_a.semantic_triples)
        assert all(t.object != "7001" for t in rec_a.semantic_triples)

        rec_b = engine.recall(
            query_text="Gateway uses_port",
            symbols=["service:gateway", "port:7001"],
            scope=scope_b,
        )
        assert any(t.object == "7001" for t in rec_b.semantic_triples)
        assert all(t.object != "9443" for t in rec_b.semantic_triples)

        # Default partition must see neither tenant's private records
        rec_def = engine.recall(query_text="Gateway uses_port", symbols=["service:gateway"])
        assert rec_def.semantic_triples == ()

        # 5. User-level read isolation inside same tenant/project ('self' ACL)
        scope_a_charlie = ScopeContext(
            tenant_id="acme", project_id="alpha", user_id="charlie", agent_id="hermes"
        )
        rec_charlie = engine.recall(
            query_text="Gateway uses_port",
            symbols=["service:gateway", "port:9443"],
            scope=scope_a_charlie,
        )
        assert rec_charlie.semantic_triples == ()

        # Touch scope_b so acme/alpha is evicted by LRU (max_active_partitions=2) before cold reload check
        engine.recall(
            query_text="Gateway uses_port",
            symbols=["service:gateway", "port:7001"],
            scope=scope_b,
        )

        # 6. LRU partition eviction (max_active_partitions=2: default + 1 non-default) + cold reload latency check
        stats_after_b = engine.partitions.get_stats()
        assert stats_after_b["eviction_count"] >= 1
        assert stats_after_b["active_partition_count"] == 2

        reloads_before = engine.partitions.cold_reload_count
        rec_a_cold = engine.recall(
            query_text="Gateway uses_port",
            symbols=["service:gateway", "port:9443"],
            scope=scope_a,
        )
        assert any(t.object == "9443" for t in rec_a_cold.semantic_triples)
        assert engine.partitions.cold_reload_count > reloads_before
        assert engine.partitions.max_reload_ms < 250.0

        # 7. Scoped unlearn only removes target tenant's episode & semantic node
        unlearn_res = engine.unlearn_tag("system_admin", "scope:shared_tag", scope=scope_a)
        assert unlearn_res.deleted_episodes == 1
        assert (
            engine.recall(
                query_text="Gateway uses_port",
                symbols=["service:gateway", "port:9443"],
                scope=scope_a,
            ).semantic_triples
            == ()
        )
        assert any(
            t.object == "7001"
            for t in engine.recall(
                query_text="Gateway uses_port",
                symbols=["service:gateway", "port:7001"],
                scope=scope_b,
            ).semantic_triples
        )
    finally:
        engine.close()


def test_rest_scope_acl_and_cross_tenant_isolation(tmp_path: Path) -> None:
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from synapse_cls.api.app import create_app

    engine = SynapseEngine(tmp_path / "synapse.db")
    try:
        with TestClient(create_app(engine)) as client:
            # Missing admin_agent_id -> 422
            assert (
                client.put(
                    "/api/scopes/acls",
                    json={"tenant_id": "t1", "target_agent_id": "hermes", "can_write": True},
                ).status_code
                == 422
            )
            # Non-default tenant without ACL -> 403
            assert (
                client.post(
                    "/remember",
                    json={
                        "agent_id": "hermes",
                        "tenant_id": "t1",
                        "project_id": "p1",
                        "text": "Billing runs on port:4444",
                    },
                ).status_code
                == 403
            )
            # Grant ACL via system_admin
            grant = client.put(
                "/api/scopes/acls",
                json={
                    "admin_agent_id": "system_admin",
                    "tenant_id": "t1",
                    "project_id": "p1",
                    "target_agent_id": "hermes",
                    "can_read": True,
                    "can_write": True,
                },
            )
            assert grant.status_code == 200
            # Write & recall in t1/p1
            rem = client.post(
                "/remember",
                json={
                    "agent_id": "hermes",
                    "tenant_id": "t1",
                    "project_id": "p1",
                    "text": "Billing runs on port:4444",
                    "symbols": ["service:billing", "port:4444"],
                    "triples": [{"subject": "Billing", "predicate": "uses_port", "object": "4444"}],
                },
            )
            assert rem.status_code == 200 and rem.json()["accepted"] is True

            rec = client.post(
                "/recall",
                json={
                    "agent_id": "hermes",
                    "tenant_id": "t1",
                    "project_id": "p1",
                    "query_text": "Billing uses_port",
                    "symbols": ["service:billing", "port:4444"],
                },
            )
            assert rec.status_code == 200
            assert any(t["object"] == "4444" for t in rec.json()["semantic_triples"])

            # Partition stats endpoint reports active partitions
            pstats = client.get("/api/partitions/stats")
            assert pstats.status_code == 200
            assert pstats.json()["active_partition_count"] >= 2
    finally:
        engine.close()
