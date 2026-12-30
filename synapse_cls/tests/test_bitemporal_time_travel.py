from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from synapse_cls.core.engine import SynapseEngine
from synapse_cls.core.errors import AgentIdentityMismatchError, GovernanceDeniedError
from synapse_cls.core.scope import ScopeContext
from synapse_cls.mcp.server import SynapseMCPTools
from synapse_cls.models import ConfidenceVerdict, SemanticTriple


def _ts(iso: str) -> float:
    return dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def test_bitemporal_event_vs_write_time_travel(tmp_path: Path) -> None:
    clock = [_ts("2025-10-01T00:00:00Z")]
    engine = SynapseEngine(tmp_path / "synapse.db", time_fn=lambda: clock[0])
    engine.initialize(hydrate=True)
    try:
        # Recorded Oct 1: Gateway uses_port 8080 since Oct 1
        engine.remember(
            agent_id="hermes",
            episode_id="ep_oct",
            text="Gateway service uses port:8080",
            symbols=["service:gateway", "port:8080"],
            triples=[SemanticTriple(subject="Gateway", predicate="uses_port", object="8080")],
            valid_from_iso="2025-10-01T00:00:00Z",
        )

        # Recorded Nov 1 (retroactive change from Oct 15): Gateway uses_port 8443
        clock[0] = _ts("2025-11-01T00:00:00Z")
        engine.remember(
            agent_id="hermes",
            episode_id="ep_nov",
            text="Gateway Portwechsel auf port:8443 seit Mitte Oktober",
            symbols=["service:gateway", "port:8443"],
            triples=[SemanticTriple(subject="Gateway", predicate="uses_port", object="8443")],
            valid_from_iso="2025-10-15T00:00:00Z",
        )

        # "Today" is Nov 15
        clock[0] = _ts("2025-11-15T00:00:00Z")

        # Verify distinct Event Time (valid_to_iso) and Write Time (superseded_at_iso) in DB
        with engine.storage.read_connection() as rconn:
            row = rconn.execute(
                """
                SELECT status, valid_from_iso, valid_to_iso, recorded_at_iso, superseded_at_iso
                FROM temporal_triples
                WHERE source_episode_id = 'ep_oct'
                """
            ).fetchone()
            assert row is not None
            assert str(row["status"]) == "superseded"
            assert str(row["valid_from_iso"]) == "2025-10-01T00:00:00Z"
            assert str(row["valid_to_iso"]) == "2025-10-15T00:00:00Z"
            assert str(row["recorded_at_iso"]) == "2025-10-01T00:00:00Z"
            assert str(row["superseded_at_iso"]) == "2025-11-01T00:00:00Z"

        # Test both before consolidation (episodic) and after consolidation (semantic + episodic)
        for phase in ("episodic", "consolidated"):
            if phase == "consolidated":
                engine.consolidate_and_replay(batch_size=20, cycles=1)

            rec_curr = engine.recall(
                query_text="Gateway uses_port",
                symbols=["service:gateway"],
            )
            assert [t.object for t in rec_curr.semantic_triples] == ["8443"]

            rec_hist = engine.recall(
                query_text="Gateway uses_port",
                symbols=["service:gateway"],
                include_history=True,
            )
            assert {t.object for t in rec_hist.semantic_triples} == {"8080", "8443"}

            rec_before = engine.recall(
                query_text="Gateway uses_port",
                symbols=["service:gateway"],
                as_of_event_iso="2025-09-15T00:00:00Z",
            )
            assert rec_before.semantic_triples == ()
            assert rec_before.verdict is ConfidenceVerdict.REKONSTRUIERT_UNSICHER
            assert rec_before.as_of_event_iso == "2025-09-15T00:00:00Z"

            rec_oct10 = engine.recall(
                query_text="Gateway uses_port",
                symbols=["service:gateway"],
                as_of_event_iso="2025-10-10T00:00:00Z",
            )
            assert {t.object for t in rec_oct10.semantic_triples} == {"8080"}

            # Half-open [valid_from, valid_to): exact change moment returns new value 8443
            rec_oct15 = engine.recall(
                query_text="Gateway uses_port",
                symbols=["service:gateway"],
                as_of_event_iso="2025-10-15T00:00:00Z",
            )
            assert {t.object for t in rec_oct15.semantic_triples} == {"8443"}

            # Today's knowledge about Oct 20 -> 8443
            rec_oct20_today = engine.recall(
                query_text="Gateway uses_port",
                symbols=["service:gateway"],
                as_of_event_iso="2025-10-20T00:00:00Z",
            )
            assert {t.object for t in rec_oct20_today.semantic_triples} == {"8443"}

            # Counterfactual audit: what did the system believe on Oct 20 about Oct 20 -> 8080
            rec_oct20_belief = engine.recall(
                query_text="Gateway uses_port",
                symbols=["service:gateway"],
                as_of_event_iso="2025-10-20T00:00:00Z",
                as_of_write_iso="2025-10-20T00:00:00Z",
            )
            assert {t.object for t in rec_oct20_belief.semantic_triples} == {"8080"}
            assert rec_oct20_belief.as_of_event_iso == "2025-10-20T00:00:00Z"
            assert rec_oct20_belief.as_of_write_iso == "2025-10-20T00:00:00Z"

            # Pure Write-Time snapshot as of Oct 20 -> 8080
            rec_write_oct20 = engine.recall(
                query_text="Gateway uses_port",
                symbols=["service:gateway"],
                as_of_write_iso="2025-10-20T00:00:00Z",
            )
            assert {t.object for t in rec_write_oct20.semantic_triples} == {"8080"}

            # Before first write -> empty
            rec_write_sep = engine.recall(
                query_text="Gateway uses_port",
                symbols=["service:gateway"],
                as_of_write_iso="2025-09-25T00:00:00Z",
            )
            assert rec_write_sep.semantic_triples == ()
    finally:
        engine.close()


def test_explicit_bounded_validity_and_validation_errors(tmp_path: Path) -> None:
    clock = [_ts("2025-11-15T00:00:00Z")]
    engine = SynapseEngine(tmp_path / "synapse.db", time_fn=lambda: clock[0])
    engine.initialize(hydrate=True)
    try:
        engine.remember(
            agent_id="hermes",
            episode_id="ep_promo",
            text="PromoGate temporary campaign enabled in October",
            symbols=["service:promogate", "status:enabled"],
            triples=[SemanticTriple(subject="PromoGate", predicate="has_status", object="enabled")],
            valid_from_iso="2025-10-01T00:00:00Z",
            valid_to_iso="2025-10-20T00:00:00Z",
        )

        # Currently (Nov 15) the bounded window [Oct 1, Oct 20) is inactive
        assert engine.recall(query_text="PromoGate", symbols=["service:promogate"]).semantic_triples == ()
        assert {
            t.object
            for t in engine.recall(
                query_text="PromoGate",
                symbols=["service:promogate"],
                as_of_event_iso="2025-10-10T00:00:00Z",
            ).semantic_triples
        } == {"enabled"}
        assert (
            engine.recall(
                query_text="PromoGate",
                symbols=["service:promogate"],
                as_of_event_iso="2025-10-20T00:00:00Z",
            ).semantic_triples
            == ()
        )
        assert {
            t.object
            for t in engine.recall(
                query_text="PromoGate",
                symbols=["service:promogate"],
                include_history=True,
            ).semantic_triples
        } == {"enabled"}

        # Validation guards
        with pytest.raises(ValueError):
            engine.remember(
                agent_id="hermes",
                text="Inverted window",
                valid_from_iso="2025-10-20T00:00:00Z",
                valid_to_iso="2025-10-10T00:00:00Z",
            )
        with pytest.raises(ValueError):
            engine.remember(agent_id="hermes", text="Bad ISO", valid_from_iso="not-a-timestamp")
        with pytest.raises(ValueError):
            engine.recall(query_text="PromoGate", as_of_event_iso="invalid-iso")
        with pytest.raises(ValueError):
            engine.reasoning.recall_temporal_window(0, 10**10, as_of_write_iso="   ")
    finally:
        engine.close()


def test_reconsolidate_sets_superseded_at_and_preserves_write_time_audit(tmp_path: Path) -> None:
    clock = [_ts("2025-10-01T00:00:00Z")]
    engine = SynapseEngine(tmp_path / "synapse.db", time_fn=lambda: clock[0])
    engine.initialize(hydrate=True)
    try:
        engine.remember(
            agent_id="hermes",
            episode_id="ep_rec",
            text="AuthSvc listens on port:5000",
            symbols=["service:authsvc", "port:5000"],
            triples=[SemanticTriple(subject="AuthSvc", predicate="uses_port", object="5000")],
        )

        clock[0] = _ts("2025-10-15T00:00:00Z")
        engine.reconsolidate(
            agent_id="hermes",
            target_episode_id="ep_rec",
            new_triples=[SemanticTriple(subject="AuthSvc", predicate="uses_port", object="5443")],
            new_text="AuthSvc now listens on port:5443",
            new_symbols=["service:authsvc", "port:5443"],
        )

        with engine.storage.read_connection() as rconn:
            rows = rconn.execute(
                """
                SELECT object, status, recorded_at_iso, valid_from_iso, valid_to_iso, superseded_at_iso
                FROM temporal_triples
                WHERE source_episode_id = 'ep_rec'
                """
            ).fetchall()
            by_obj = {str(r["object"]): r for r in rows}
            assert str(by_obj["5000"]["status"]) == "superseded"
            assert str(by_obj["5000"]["valid_to_iso"]) == "2025-10-15T00:00:00Z"
            assert str(by_obj["5000"]["superseded_at_iso"]) == "2025-10-15T00:00:00Z"
            assert str(by_obj["5443"]["status"]) == "active"
            assert str(by_obj["5443"]["recorded_at_iso"]) == "2025-10-15T00:00:00Z"
            assert by_obj["5443"]["superseded_at_iso"] is None

        rec_curr = engine.recall(query_text="AuthSvc", symbols=["service:authsvc"])
        assert [t.object for t in rec_curr.semantic_triples] == ["5443"]

        rec_audit_before = engine.recall(
            query_text="AuthSvc",
            symbols=["service:authsvc"],
            as_of_write_iso="2025-10-10T00:00:00Z",
        )
        assert {t.object for t in rec_audit_before.semantic_triples} == {"5000"}
    finally:
        engine.close()


def test_bitemporal_and_scoped_rest_and_mcp_parity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from synapse_cls.api.app import create_app

    clock = [_ts("2025-10-01T00:00:00Z")]
    engine = SynapseEngine(tmp_path / "synapse.db", time_fn=lambda: clock[0])
    engine.initialize(hydrate=True)
    try:
        engine.set_scope_acl(
            admin_agent_id="system_admin",
            tenant_id="acme",
            project_id="ops",
            target_agent_id="hermes",
            can_read=True,
            can_write=True,
        )

        with TestClient(create_app(engine)) as client:
            r1 = client.post(
                "/remember",
                json={
                    "agent_id": "hermes",
                    "tenant_id": "acme",
                    "project_id": "ops",
                    "episode_id": "ep_acme_cache_1",
                    "text": "CacheSvc uses port:6379",
                    "symbols": ["service:cachesvc", "port:6379"],
                    "triples": [{"subject": "CacheSvc", "predicate": "uses_port", "object": "6379"}],
                    "valid_from_iso": "2025-10-01T00:00:00Z",
                },
            )
            assert r1.status_code == 200 and r1.json()["accepted"] is True

            clock[0] = _ts("2025-11-01T00:00:00Z")
            r2 = client.post(
                "/remember",
                json={
                    "agent_id": "hermes",
                    "tenant_id": "acme",
                    "project_id": "ops",
                    "episode_id": "ep_acme_cache_2",
                    "text": "CacheSvc upgraded to port:6380 mid-October",
                    "symbols": ["service:cachesvc", "port:6380"],
                    "triples": [{"subject": "CacheSvc", "predicate": "uses_port", "object": "6380"}],
                    "valid_from_iso": "2025-10-15T00:00:00Z",
                },
            )
            assert r2.status_code == 200 and r2.json()["accepted"] is True
            clock[0] = _ts("2025-11-15T00:00:00Z")

            # REST /recall bi-temporal + governance errors
            rec_oct10 = client.post(
                "/recall",
                json={
                    "tenant_id": "acme",
                    "project_id": "ops",
                    "agent_id": "hermes",
                    "query_text": "CacheSvc uses_port",
                    "symbols": ["service:cachesvc"],
                    "as_of_event_iso": "2025-10-10T00:00:00Z",
                },
            )
            assert rec_oct10.status_code == 200
            assert {t["object"] for t in rec_oct10.json()["semantic_triples"]} == {"6379"}

            rec_oct20_belief = client.post(
                "/recall",
                json={
                    "tenant_id": "acme",
                    "project_id": "ops",
                    "agent_id": "hermes",
                    "query_text": "CacheSvc uses_port",
                    "symbols": ["service:cachesvc"],
                    "as_of_event_iso": "2025-10-20T00:00:00Z",
                    "as_of_write_iso": "2025-10-20T00:00:00Z",
                },
            )
            assert rec_oct20_belief.status_code == 200
            assert {t["object"] for t in rec_oct20_belief.json()["semantic_triples"]} == {"6379"}

            rec_bad_iso = client.post(
                "/recall",
                json={
                    "tenant_id": "acme",
                    "project_id": "ops",
                    "agent_id": "hermes",
                    "query_text": "CacheSvc",
                    "as_of_event_iso": "invalid-date",
                },
            )
            assert rec_bad_iso.status_code == 400

            rec_unauth = client.post(
                "/recall",
                json={"tenant_id": "acme", "project_id": "ops", "query_text": "CacheSvc"},
            )
            assert rec_unauth.status_code == 403

            # REST /api/timeline scoped & bi-temporal
            tl_unauth = client.get(
                "/api/timeline",
                params={"start_ts": 0, "end_ts": 2_000_000_000, "tenant_id": "acme", "project_id": "ops"},
            )
            assert tl_unauth.status_code == 403

            tl_bad_iso = client.get(
                "/api/timeline",
                params={
                    "start_ts": 0,
                    "end_ts": 2_000_000_000,
                    "tenant_id": "acme",
                    "project_id": "ops",
                    "agent_id": "hermes",
                    "as_of_write_iso": "bad-iso",
                },
            )
            assert tl_bad_iso.status_code == 400

            tl_write_oct20 = client.get(
                "/api/timeline",
                params={
                    "start_ts": 0,
                    "end_ts": 2_000_000_000,
                    "tenant_id": "acme",
                    "project_id": "ops",
                    "agent_id": "hermes",
                    "as_of_write_iso": "2025-10-20T00:00:00Z",
                },
            )
            assert tl_write_oct20.status_code == 200
            assert [ev["episode_id"] for ev in tl_write_oct20.json()] == ["ep_acme_cache_1"]

            # Consolidate scoped partition & verify /api/reason scoped ACL + path retrieval
            engine.consolidate_and_replay(
                scope=ScopeContext(tenant_id="acme", project_id="ops", agent_id="hermes")
            )
            assert (
                client.post(
                    "/api/reason",
                    json={"tenant_id": "acme", "project_id": "ops", "query_text": "CacheSvc"},
                ).status_code
                == 403
            )
            reason_ok = client.post(
                "/api/reason",
                json={
                    "tenant_id": "acme",
                    "project_id": "ops",
                    "agent_id": "hermes",
                    "query_text": "CacheSvc",
                    "symbols": ["service:cachesvc"],
                },
            )
            assert reason_ok.status_code == 200
            assert len(reason_ok.json()["paths"]) >= 1

        # MCP tools parity (with pinned SYNAPSE_MCP_AGENT_ID fallback & mismatch check)
        tools = SynapseMCPTools(engine)
        monkeypatch.setenv("SYNAPSE_MCP_AGENT_ID", "hermes")

        mcp_rec = tools.recall(
            query_text="CacheSvc uses_port",
            symbols=["service:cachesvc"],
            tenant_id="acme",
            project_id="ops",
            as_of_event_iso="2025-10-20T00:00:00Z",
        )
        assert {t["object"] for t in mcp_rec["semantic_triples"]} == {"6380"}

        mcp_tl = tools.query_timeline(
            start_ts=0,
            end_ts=2_000_000_000,
            tenant_id="acme",
            project_id="ops",
            as_of_event_iso="2025-10-10T00:00:00Z",
        )
        assert [ev["episode_id"] for ev in mcp_tl] == ["ep_acme_cache_1"]

        mcp_reason = tools.reason_multi_hop(
            query_text="CacheSvc",
            symbols=["service:cachesvc"],
            tenant_id="acme",
            project_id="ops",
        )
        assert len(mcp_reason["paths"]) >= 1

        with pytest.raises(AgentIdentityMismatchError):
            tools.recall(
                query_text="CacheSvc",
                tenant_id="acme",
                project_id="ops",
                agent_id="claude",
            )

        monkeypatch.delenv("SYNAPSE_MCP_AGENT_ID", raising=False)
        with pytest.raises(GovernanceDeniedError):
            tools.recall(query_text="CacheSvc", tenant_id="acme", project_id="ops")
    finally:
        engine.close()
