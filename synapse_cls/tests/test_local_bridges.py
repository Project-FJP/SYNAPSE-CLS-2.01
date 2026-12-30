from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

import pytest

from synapse_cls import cli
from synapse_cls.bridges import (
    MANAGED_END,
    MANAGED_START,
    CodingAgentMarkdownBridge,
    ObsidianDeltaBridge,
    list_bridge_states,
    sync_coding_agent_markdown,
    sync_obsidian_delta,
)
from synapse_cls.core.engine import GovernanceDeniedError, SynapseEngine
from synapse_cls.core.scope import ScopeContext
from synapse_cls.mcp.server import SynapseMCPTools, _safe_mcp_call
from synapse_cls.models import AuditOperation, SemanticTriple, TrustBucket


def test_coding_agent_md_bidirectional_delta_and_budget(tmp_path: Path) -> None:
    db_path = tmp_path / "synapse.db"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    claude_md = workspace / "CLAUDE.md"
    initial_md = (
        "# Project Guidelines\n"
        "Always preserve this intro prose.\n\n"
        "## Architecture Rules\n"
        "- Service Gateway uses port:8443 in production\n"
        "- [x] Local database uses SQLite WAL mode\n\n"
        "```bash\n"
        "- Ignore fenced bullet example-only=true\n"
        "```\n\n"
        "## Manual Footer\n"
        "Do not touch manual footer notes.\n"
    )
    claude_md.write_text(initial_md, encoding="utf-8")

    engine = SynapseEngine(db_path=db_path)
    engine.initialize(hydrate=True)
    try:
        engine.remember(
            agent_id="system_admin",
            episode_id="ep_seed_1",
            text="CacheCluster runs on Redis 7",
            symbols=["service:cache", "tech:redis"],
            triples=[
                SemanticTriple(subject="CacheCluster", predicate="runs_on", object="Redis7"),
            ],
        )
        engine.consolidate_and_replay(batch_size=10, cycles=1)
        engine.record_action_outcome(
            agent_id="system_admin",
            condition_text="Python lint check before commit",
            condition_symbols=["tool:ruff"],
            action_name="run_ruff_check",
            succeeded=True,
            outcome_summary="Caught unused import cleanly",
        )
        engine.record_action_outcome(
            agent_id="system_admin",
            condition_text="Deleting WAL files manually during writes",
            condition_symbols=["storage:wal"],
            action_name="unlink_wal_file",
            succeeded=False,
            outcome_summary="Corrupted open transaction",
        )

        bridge = CodingAgentMarkdownBridge(engine, allowed_roots=[workspace])
        res1 = bridge.sync(claude_md, agent_id="system_admin", max_chars=1600)
        assert res1.imported_count == 2
        assert res1.exported_count >= 1
        assert res1.blocked_secrets == 0
        assert res1.details["file_written"] is True

        text_after_1 = claude_md.read_text(encoding="utf-8")
        assert "Always preserve this intro prose." in text_after_1
        assert "Do not touch manual footer notes." in text_after_1
        assert MANAGED_START in text_after_1
        assert MANAGED_END in text_after_1

        managed_section = text_after_1[
            text_after_1.index(MANAGED_START) : text_after_1.index(MANAGED_END) + len(MANAGED_END)
        ]
        assert len(managed_section) <= 1600
        assert "CacheCluster" in managed_section
        assert "[PREFERRED] `run_ruff_check`" in managed_section
        assert "[AVOID] `unlink_wal_file`" in managed_section

        with engine.storage.read_connection() as rconn:
            fenced = rconn.execute(
                "SELECT COUNT(*) FROM episodic_traces WHERE raw_summary_ref LIKE '%example-only%'"
            ).fetchone()
        assert fenced is not None and int(fenced[0]) == 0

        rec = engine.retrieve_and_reconstruct(query_text="Gateway 8443", top_k=5)
        assert any(t.object == "8443" for t in rec.semantic_triples)

        mtime_after_1 = claude_md.stat().st_mtime_ns
        time.sleep(0.02)

        res2 = bridge.sync(claude_md, agent_id="system_admin", max_chars=1600)
        assert res2.imported_count == 0
        assert res2.exported_count == 0
        assert res2.skipped_unchanged >= 3
        assert res2.details["file_written"] is False
        assert claude_md.stat().st_mtime_ns == mtime_after_1

        updated_md = text_after_1.replace(
            "- [x] Local database uses SQLite WAL mode",
            "- [x] Local database uses SQLite WAL mode with PRAGMA secure_delete",
        ) + "\n## Addendum\n- Bridge uses SHA-256 delta manifest tracking\n"
        claude_md.write_text(updated_md, encoding="utf-8")

        res3 = bridge.sync(claude_md, agent_id="system_admin", max_chars=1600)
        assert res3.imported_count == 2
        assert res3.skipped_unchanged >= 1
        assert "Always preserve this intro prose." in claude_md.read_text(encoding="utf-8")

        # Strict tight budget check (clips cleanly without losing markers or user text)
        bridge.sync(claude_md, agent_id="system_admin", direction="push", max_chars=260)
        tight_text = claude_md.read_text(encoding="utf-8")
        tight_section = tight_text[
            tight_text.index(MANAGED_START) : tight_text.index(MANAGED_END) + len(MANAGED_END)
        ]
        assert len(tight_section) <= 260
        assert "Always preserve this intro prose." in tight_text
    finally:
        engine.close()


def test_coding_agent_md_secret_guard_path_security_and_scope_isolation(tmp_path: Path) -> None:
    db_path = tmp_path / "synapse.db"
    workspace = tmp_path / "ws"
    sibling_evil = tmp_path / "ws_evil"
    workspace.mkdir()
    sibling_evil.mkdir()

    agents_md = workspace / "AGENTS.md"
    agents_md.write_text(
        "# Agent Instructions\n"
        "- Production OpenAI token is sk-live-1234567890abcdefghijklmnop\n"
        "- Service Worker uses port:7070 for local metrics\n",
        encoding="utf-8",
    )

    engine = SynapseEngine(db_path=db_path)
    engine.initialize(hydrate=True)
    try:
        res = sync_coding_agent_markdown(
            engine,
            agents_md,
            agent_id="system_admin",
            allowed_roots=[workspace],
        )
        assert res.blocked_secrets == 1
        assert res.imported_count == 1
        assert "sk-live" not in json.dumps(res.details)

        conn = sqlite3.connect(str(db_path))
        try:
            row = conn.execute(
                "SELECT COUNT(*) FROM episodic_traces WHERE raw_summary_ref LIKE '%sk-live%'"
            ).fetchone()
            assert row is not None and int(row[0]) == 0
        finally:
            conn.close()

        with pytest.raises(ValueError, match="BRIDGE_PATH_DENIED"):
            sync_coding_agent_markdown(
                engine,
                workspace / "notes.txt",
                agent_id="system_admin",
                allowed_roots=[workspace],
            )
        with pytest.raises(ValueError, match="BRIDGE_PATH_DENIED"):
            sync_coding_agent_markdown(
                engine,
                sibling_evil / "AGENTS.md",
                agent_id="system_admin",
                allowed_roots=[workspace],
            )
        with pytest.raises(ValueError, match="BRIDGE_PATH_DENIED"):
            sync_coding_agent_markdown(
                engine,
                workspace / ".." / "outside.md",
                agent_id="system_admin",
                allowed_roots=[workspace],
            )
        with pytest.raises(ValueError, match="BRIDGE_PATH_DENIED"):
            sync_coding_agent_markdown(
                engine,
                agents_md,
                agent_id="system_admin",
                allowed_roots=[],
            )

        bad_md = workspace / "BROKEN.md"
        bad_md.write_text(f"# Header\n{MANAGED_START}\nunclosed block\n", encoding="utf-8")
        with pytest.raises(ValueError, match="BRIDGE_MALFORMED_MARKERS"):
            sync_coding_agent_markdown(
                engine,
                bad_md,
                agent_id="system_admin",
                allowed_roots=[workspace],
            )
        assert bad_md.read_text(encoding="utf-8").endswith("unclosed block\n")

        engine.set_scope_acl(
            "system_admin",
            "acme",
            "alpha",
            "hermes",
            can_read=True,
            can_write=True,
            can_read_users=("self",),
            max_trust_bucket=TrustBucket.TRUSTED_INTERNAL,
        )
        alice_scope = ScopeContext(tenant_id="acme", project_id="alpha", user_id="alice", agent_id="system_admin")
        bob_scope = ScopeContext(tenant_id="acme", project_id="alpha", user_id="bob", agent_id="hermes")
        default_scope = ScopeContext(tenant_id="default", project_id="default", user_id="default", agent_id="system_admin")

        engine.remember(
            agent_id="system_admin",
            text="DefaultSecretRoot runs on HostAlpha",
            triples=[SemanticTriple(subject="DefaultSecretRoot", predicate="runs_on", object="HostAlpha")],
            scope=default_scope,
        )
        engine.remember(
            agent_id="system_admin",
            text="AlicePrivateKey owns VaultX",
            triples=[SemanticTriple(subject="AlicePrivateKey", predicate="owns", object="VaultX")],
            scope=alice_scope,
        )
        engine.remember(
            agent_id="hermes",
            text="BobProjectService runs on Port9191",
            triples=[SemanticTriple(subject="BobProjectService", predicate="runs_on", object="Port9191")],
            scope=bob_scope,
        )

        memory_md = workspace / "MEMORY.md"
        with pytest.raises(GovernanceDeniedError):
            sync_coding_agent_markdown(
                engine,
                memory_md,
                agent_id="dashboard_ui",
                scope=bob_scope,
                allowed_roots=[workspace],
            )

        scoped_res = sync_coding_agent_markdown(
            engine,
            memory_md,
            agent_id="hermes",
            direction="push",
            scope=bob_scope,
            allowed_roots=[workspace],
        )
        assert scoped_res.tenant_id == "acme"
        assert scoped_res.project_id == "alpha"
        written = memory_md.read_text(encoding="utf-8")
        assert "BobProjectService" in written
        assert "AlicePrivateKey" not in written
        assert "DefaultSecretRoot" not in written
    finally:
        engine.close()


def test_obsidian_two_way_delta_sync_and_secret_isolation(tmp_path: Path) -> None:
    db_path = tmp_path / "synapse.db"
    vault_root = tmp_path / "vault"
    mem_dir = vault_root / "00_Synapse_Memory"
    inbox_dir = mem_dir / "inbox"
    notes_dir = vault_root / "notes"
    inbox_dir.mkdir(parents=True)
    notes_dir.mkdir(parents=True)

    (vault_root / "PersonalNote.md").write_text("# Private\nDo not import me.\n", encoding="utf-8")
    arch_note = inbox_dir / "arch_decision.md"
    arch_note.write_text("ArchService uses Database DuckDB on NodeAlpha", encoding="utf-8")
    opted_note = notes_dir / "team_rule.md"
    opted_note.write_text(
        "---\n"
        "synapse_sync: true\n"
        "tags: [team, ops]\n"
        "valid_from: 2026-01-10T00:00:00Z\n"
        "---\n\n"
        "BackupPolicy requires VerifyIntegrity before Deploy\n",
        encoding="utf-8",
    )

    engine = SynapseEngine(db_path=db_path)
    engine.initialize(hydrate=True)
    try:
        engine.remember(
            agent_id="system_admin",
            episode_id="ep_obs_seed",
            text="Gateway routes traffic to CoreAPI",
            symbols=["service:gateway", "service:coreapi"],
            triples=[SemanticTriple(subject="Gateway", predicate="routes_to", object="CoreAPI")],
        )
        engine.consolidate_and_replay(batch_size=10, cycles=1)

        bridge = ObsidianDeltaBridge(engine, allowed_roots=[vault_root])
        res1 = bridge.sync(vault_root, agent_id="system_admin", bidirectional=True)
        assert res1.imported_count == 2
        assert res1.exported_count >= 3
        assert res1.blocked_secrets == 0

        with engine.storage.read_connection() as rconn:
            private_rows = rconn.execute(
                "SELECT COUNT(*) FROM episodic_traces WHERE raw_summary_ref LIKE '%Do not import me%'"
            ).fetchone()
            assert private_rows is not None and int(private_rows[0]) == 0
            imported_rows = rconn.execute(
                "SELECT episode_id, valid_from_iso FROM episodic_traces WHERE tags_json LIKE '%bridge:obsidian%' ORDER BY episode_id"
            ).fetchall()
            assert len(imported_rows) == 2

        rec_arch = engine.retrieve_and_reconstruct(query_text="ArchService DuckDB", top_k=5)
        assert any("ArchService" in t.subject or "DuckDB" in t.object for t in rec_arch.semantic_triples) or rec_arch.provenance

        briefing_path = mem_dir / "00_Live_Briefing.md"
        concept_files = list((mem_dir / "concepts").glob("*.md"))
        assert briefing_path.is_file()
        assert len(concept_files) >= 1
        briefing_mtime = briefing_path.stat().st_mtime_ns
        concept_mtime = concept_files[0].stat().st_mtime_ns
        time.sleep(0.02)

        summary2 = sync_obsidian_delta(
            engine,
            vault_root,
            allowed_roots=[vault_root],
            bidirectional=True,
            agent_id="system_admin",
        )
        assert summary2["notes_written"] == 0
        assert summary2["concepts_written"] == 0
        assert summary2["notes_unchanged"] >= 3
        assert summary2["imported_notes"] == 0
        assert summary2["imported_unchanged"] == 2
        assert briefing_path.stat().st_mtime_ns == briefing_mtime
        assert concept_files[0].stat().st_mtime_ns == concept_mtime

        arch_note.write_text("ArchService migrated Storage to SQLiteWAL", encoding="utf-8")
        (inbox_dir / "leaked.md").write_text(
            "Leaked GitHub token ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890",
            encoding="utf-8",
        )
        summary3 = sync_obsidian_delta(
            engine,
            vault_root,
            allowed_roots=[vault_root],
            bidirectional=True,
            agent_id="system_admin",
        )
        assert summary3["imported_notes"] == 1
        assert summary3["imported_unchanged"] == 1
        assert summary3["blocked_secrets"] == 1

        with engine.storage.read_connection() as rconn:
            chained = rconn.execute(
                """
                SELECT h.prev_episode_id
                FROM hippocampal_indices h
                JOIN episodic_traces e ON e.episode_id = h.episode_id
                WHERE e.raw_summary_ref LIKE '%SQLiteWAL%'
                """
            ).fetchone()
            assert chained is not None and chained["prev_episode_id"] is not None
            token_row = rconn.execute(
                "SELECT COUNT(*) FROM episodic_traces WHERE raw_summary_ref LIKE '%ghp_ABC%'"
            ).fetchone()
            assert token_row is not None and int(token_row[0]) == 0

        sibling_vault = tmp_path / "vault_evil"
        sibling_vault.mkdir()
        with pytest.raises(ValueError, match="VAULT_PATH_DENIED"):
            sync_obsidian_delta(engine, sibling_vault, allowed_roots=[vault_root])
    finally:
        engine.close()


def test_bridges_cli_rest_mcp_and_audit_parity(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from synapse_cls.api.app import create_app

    db_path = tmp_path / "synapse.db"
    cfg_dir = tmp_path / "cfg"
    bkp_dir = tmp_path / "bkp"
    vault_root = tmp_path / "vault"
    workspace_root = tmp_path / "workspace"
    outside_dir = tmp_path / "outside"
    (vault_root / "00_Synapse_Memory" / "inbox").mkdir(parents=True)
    workspace_root.mkdir()
    outside_dir.mkdir()

    (vault_root / "00_Synapse_Memory" / "inbox" / "cli_note.md").write_text(
        "CliBridge Note syncs reliably",
        encoding="utf-8",
    )
    cli_claude = workspace_root / "CLAUDE.md"
    cli_claude.write_text("# CLI Rules\n- CLI rule runs strict verification\n", encoding="utf-8")

    rc_md = cli.main(
        [
            "sync-agent-md",
            "--db-path",
            str(db_path),
            "--config-dir",
            str(cfg_dir),
            "--backup-dir",
            str(bkp_dir),
            "--vault-dir",
            str(vault_root),
            "--file",
            str(cli_claude),
            "--agent-id",
            "system_admin",
        ]
    )
    assert rc_md == 0
    md_out = json.loads(capsys.readouterr().out)
    assert md_out["status"] == "ok"
    assert md_out["imported_count"] == 1
    assert MANAGED_START in cli_claude.read_text(encoding="utf-8")

    rc_obs = cli.main(
        [
            "sync-obsidian",
            "--db-path",
            str(db_path),
            "--config-dir",
            str(cfg_dir),
            "--backup-dir",
            str(bkp_dir),
            "--vault-dir",
            str(vault_root),
            "--bidirectional",
            "--agent-id",
            "system_admin",
        ]
    )
    assert rc_obs == 0
    obs_out = json.loads(capsys.readouterr().out)
    assert obs_out["status"] == "ok"
    assert obs_out["imported_notes"] == 1

    engine = SynapseEngine(db_path=db_path)
    engine.initialize(hydrate=True)
    try:
        app = create_app(engine, vault_dir=vault_root, workspace_dir=workspace_root)
        with TestClient(app) as client:
            r_denied = client.post(
                "/api/bridges/agent-md/sync",
                json={"agent_id": "dashboard_ui", "file_path": str(cli_claude)},
            )
            assert r_denied.status_code == 403

            r_outside = client.post(
                "/api/bridges/agent-md/sync",
                json={"agent_id": "system_admin", "file_path": str(outside_dir / "CLAUDE.md")},
            )
            assert r_outside.status_code == 400
            assert "BRIDGE_PATH_DENIED" in r_outside.json()["detail"]

            rest_agents_md = workspace_root / "AGENTS.md"
            rest_agents_md.write_text("- RESTAgent syncs workspace state\n", encoding="utf-8")
            r_ok = client.post(
                "/api/bridges/agent-md/sync",
                json={"agent_id": "system_admin", "file_path": str(rest_agents_md)},
            )
            assert r_ok.status_code == 200
            assert r_ok.json()["imported_count"] == 1

            r_obs = client.post(
                "/api/obsidian/sync",
                json={"agent_id": "system_admin", "bidirectional": True},
            )
            assert r_obs.status_code == 200
            assert r_obs.json()["bidirectional"] is True

            r_status = client.get("/api/bridges/status")
            assert r_status.status_code == 200
            statuses = r_status.json()
            bridge_names = {item["bridge_name"] for item in statuses}
            assert {"coding_agent_md", "obsidian_delta"} <= bridge_names

        tools = SynapseMCPTools(engine, vault_dir=vault_root, workspace_dir=workspace_root)
        mcp_md = workspace_root / "MEMORY.md"
        mcp_md.write_text("- MCPBridge remembers local context\n", encoding="utf-8")
        mcp_res = tools.sync_agent_markdown(file_path=str(mcp_md), agent_id="system_admin")
        assert mcp_res["imported_count"] == 1

        err_outside = _safe_mcp_call(
            lambda: tools.sync_agent_markdown(
                file_path=str(outside_dir / "MEMORY.md"),
                agent_id="system_admin",
            )
        )
        assert isinstance(err_outside, dict) and err_outside["code"] == "BRIDGE_PATH_DENIED"

        mcp_status = tools.list_bridge_status(bridge_name="coding_agent_md")
        assert len(mcp_status) >= 3

        all_states = list_bridge_states(engine)
        assert any(s.bridge_name == "obsidian_delta" for s in all_states)

        bridge_audits = engine.list_audit_log(limit=20, operation=AuditOperation.BRIDGE_SYNC)
        assert len(bridge_audits) >= 5
    finally:
        engine.close()
