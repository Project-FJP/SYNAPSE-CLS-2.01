from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from synapse_cls.config import SynapseConfig
from synapse_cls.core.engine import SecretDetectedError, SynapseEngine
from synapse_cls.core.scope import ScopeContext
from synapse_cls.mcp.server import SynapseMCPTools
from synapse_cls.models import (
    AuditOperation,
    SemanticTriple,
    verify_deletion_certificate,
)


def test_secret_guard_blocks_hard_secrets_without_leaking_values(tmp_path: Path) -> None:
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from synapse_cls.api.app import create_app

    engine = SynapseEngine(tmp_path / "synapse.db")
    engine.initialize(hydrate=True)
    try:
        # Build sensitive test strings dynamically so secret scanners do not treat test constants as real creds.
        gh_tok = "ghp_" + "A1B2C3D4E5F6G7H8I9J0K1L2M3N4O5P6Q7R8"
        aws_key = "AKIA" + "IOSFODNN7EXAMPLE"
        pem_hdr = "-----BEGIN RSA " + "PRIVATE KEY-----\nMIIEpAIBAAKCAQEA..."
        oai_key = "sk-proj-" + "1234567890abcdefghijklmnop"
        slack_tok = "xoxb-" + "1234567890-abcdef123456"
        stripe_key = "sk_live_" + "51H8AbCdEfGhIjKlMnOpQrSt"
        jwt_tok = "Bearer " + "eyJhbGciOiJIUzI1NiIs.eyJzdWIiOiIxMjM0NTY3ODkw.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV"
        assign_secret = "db_password=" + "S3cur3P@ssw0rd!9876543210"

        secret_cases = [
            ("text", {"text": f"Deploy with token {gh_tok}"}),
            ("text", {"text": f"AWS key is {aws_key}"}),
            ("text", {"text": pem_hdr}),
            ("text", {"text": f"OpenAI key: {oai_key}"}),
            ("symbols", {"text": "Slack note", "symbols": [f"tok:{slack_tok}"]}),
            ("triples", {"text": "Stripe note", "triples": [SemanticTriple(subject="Pay", predicate="uses_key", object=stripe_key)]}),
            ("text", {"text": f"Auth header: {jwt_tok}"}),
            ("text", {"text": f"Config {assign_secret}"}),
        ]
        raw_secrets = [gh_tok, aws_key, "PRIVATE KEY", oai_key, slack_tok, stripe_key, "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV", "S3cur3P@ssw0rd!9876543210"]

        for idx, (_field, kwargs) in enumerate(secret_cases):
            with pytest.raises(SecretDetectedError) as exc_info:
                engine.remember(agent_id="hermes", episode_id=f"ep_sec_{idx}", **kwargs)
            msg = str(exc_info.value)
            assert exc_info.value.rule_ids
            for raw in raw_secrets:
                assert raw not in msg

        # Verify zero episodes persisted and audit log contains rule IDs without secret values
        with engine.storage.read_connection() as rconn:
            assert int(rconn.execute("SELECT COUNT(*) FROM episodic_traces").fetchone()[0]) == 0

        denials = engine.list_audit_log(limit=20, operation=AuditOperation.GOVERNANCE_DENIED)
        assert len(denials) >= len(secret_cases)
        audit_blob = str(denials)
        for raw in raw_secrets:
            assert raw not in audit_blob

        # REST 403 on secret remember
        with TestClient(create_app(engine)) as client:
            resp = client.post(
                "/remember",
                json={"agent_id": "hermes", "text": f"Leak attempt {gh_tok}"},
            )
            assert resp.status_code == 403
            assert gh_tok not in resp.text

        # Normal developer artifacts & reconsolidation block check
        commit_sha = "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2"
        dev_res = engine.remember(
            agent_id="hermes",
            episode_id="ep_dev_ok",
            text=(
                f"Author: Alice Dev commit {commit_sha} failed in C:\\repo\\app.py:42 "
                "and /srv/app/main.py port:8443 uuid=550e8400-e29b-41d4-a716-446655440000 "
                "env_ref API_KEY=${SYNAPSE_TEST_KEY} parity-secret"
            ),
            symbols=["port:8443", f"commit:{commit_sha}"],
            triples=[SemanticTriple(subject="BuildJob", predicate="uses_port", object="8443")],
        )
        assert dev_res.accepted is True

        with pytest.raises(SecretDetectedError):
            engine.reconsolidate(
                agent_id="hermes",
                target_episode_id="ep_dev_ok",
                new_triples=[SemanticTriple(subject="BuildJob", predicate="uses_key", object=aws_key)],
                new_text="Injected on reconsolidate",
            )
    finally:
        engine.close()


def test_opt_in_pii_redaction_preserves_dev_paths_and_timestamps(tmp_path: Path) -> None:
    engine = SynapseEngine(tmp_path / "pii.db")
    engine.initialize(hydrate=True)
    try:
        raw_text = (
            "Incident at 2025-10-15T12:00:00Z in C:/dev/project/file.py port:8443; "
            "contact alice@example.org or +49 170 1234567; "
            "card 4532-0151-1283-0366 iban DE89 3704 0044 0532 0130 00"
        )
        res = engine.remember(
            agent_id="hermes",
            episode_id="ep_pii_optin",
            text=raw_text,
            symbols=["port:8443", "mail:alice@example.org"],
            triples=[SemanticTriple(subject="CustomerAlice", predicate="has_email", object="alice@example.org")],
            redact_pii=True,
        )
        assert res.accepted is True

        with engine.storage.read_connection() as rconn:
            row = rconn.execute(
                "SELECT raw_summary_ref, canonical_triples FROM episodic_traces WHERE episode_id = 'ep_pii_optin'"
            ).fetchone()
            assert row is not None
            stored_text = str(row["raw_summary_ref"])
            stored_triples = str(row["canonical_triples"])

        assert "alice@example.org" not in stored_text
        assert "alice@example.org" not in stored_triples
        assert "4532-0151-1283-0366" not in stored_text
        assert "DE89 3704 0044 0532 0130 00" not in stored_text
        assert "+49 170 1234567" not in stored_text

        assert "[REDACTED:EMAIL]" in stored_text
        assert "[REDACTED:CARD]" in stored_text
        assert "[REDACTED:IBAN]" in stored_text
        assert "[REDACTED:PHONE]" in stored_text
        assert "2025-10-15T12:00:00Z" in stored_text
        assert "C:/dev/project/file.py" in stored_text
        assert "port:8443" in stored_text

        logs = engine.list_audit_log(limit=10, operation=AuditOperation.REMEMBER)
        assert set(logs[0]["details"]["pii_redacted_categories"]) == {"CARD", "EMAIL", "IBAN", "PHONE"}
    finally:
        engine.close()


def test_verified_unlearning_deletion_certificate_and_scoped_mcp(tmp_path: Path) -> None:
    cfg = SynapseConfig()
    engine = SynapseEngine(tmp_path / "unlearn.db", config=cfg)
    engine.initialize(hydrate=True)
    try:
        engine.set_scope_acl(
            admin_agent_id="system_admin",
            tenant_id="acme",
            project_id="alpha",
            target_agent_id="hermes",
            can_read=True,
            can_write=True,
        )
        scope_acme = ScopeContext(tenant_id="acme", project_id="alpha", agent_id="hermes")

        engine.remember(
            agent_id="hermes",
            episode_id="ep_def_gdpr",
            text="Default BillingSvc uses port:9443",
            symbols=["service:billing", "port:9443"],
            triples=[SemanticTriple(subject="BillingSvc", predicate="uses_port", object="9443")],
            tags=["gdpr:user_42"],
        )
        engine.remember(
            agent_id="hermes",
            episode_id="ep_acme_gdpr",
            text="Acme EdgeSvc uses port:7443",
            symbols=["service:edge", "port:7443"],
            triples=[SemanticTriple(subject="EdgeSvc", predicate="uses_port", object="7443")],
            tags=["gdpr:user_42"],
            scope=scope_acme,
        )
        engine.consolidate_and_replay()
        engine.consolidate_and_replay(scope=scope_acme)

        # MCP scoped unlearn removes only acme/alpha
        tools = SynapseMCPTools(engine)
        mcp_unlearn = tools.unlearn_tag(
            agent_id="system_admin",
            tag="gdpr:user_42",
            tenant_id="acme",
            project_id="alpha",
        )
        assert mcp_unlearn["deleted_episodes"] == 1
        assert mcp_unlearn["certificate"]["verified_clean"] is True
        assert mcp_unlearn["certificate"]["tenant_id"] == "acme"
        assert mcp_unlearn["certificate"]["project_id"] == "alpha"

        # Default episode still intact
        assert {
            t.object for t in engine.recall(query_text="BillingSvc", symbols=["service:billing"]).semantic_triples
        } == {"9443"}

        # Full unlearn on default scope -> cryptographic certificate verification
        res = engine.unlearn_tag("system_admin", "gdpr:user_42")
        cert = res.certificate
        assert cert is not None
        assert res.deleted_episodes == 1
        assert cert.deleted_episodes == 1
        assert cert.deleted_temporal_triples >= 1
        assert cert.secure_delete_enabled is True
        assert cert.wal_checkpoint_mode == "TRUNCATE"
        assert cert.residual_episode_count == 0
        assert cert.residual_temporal_triple_count == 0
        assert cert.verified_clean is True
        assert cert.tag_sha256 == hashlib.sha256(b"gdpr:user_42").hexdigest()
        assert verify_deletion_certificate(cert) is True

        # Tampering invalidates certificate
        tampered = cert.model_copy(update={"deleted_episodes": 99})
        assert verify_deletion_certificate(tampered) is False

        # Raw tag must not leak in UNLEARN audit details
        unlearn_logs = engine.list_audit_log(limit=10, operation=AuditOperation.UNLEARN)
        assert unlearn_logs[0]["details"]["certificate_id"] == cert.certificate_id
        assert "gdpr:user_42" not in str(unlearn_logs[0])
    finally:
        engine.close()
