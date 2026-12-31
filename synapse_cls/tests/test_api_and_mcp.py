from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from synapse_cls.core.engine import SynapseEngine
from synapse_cls.mcp.server import SynapseMCPTools, create_mcp_server
from synapse_cls.version import __version__


def test_mcp_tools_end_to_end(tmp_path: Path) -> None:
    engine = SynapseEngine(tmp_path / "synapse.db")
    engine.initialize(hydrate=True)
    try:
        tools = SynapseMCPTools(engine)

        rem = tools.remember(
            agent_id="hermes",
            episode_id="ep_mcp_1",
            text="Billing-Service läuft auf port:8080",
            symbols=["port:8080", "service:billing"],
            triples=[{"subject": "Billing-Service", "predicate": "uses_port", "object": "8080"}],
            tags=["mcp_test"],
        )
        assert rem["accepted"] is True

        rec = tools.recall(query_text="Wo läuft der Billing-Service?")
        assert rec["verdict"] == "gesichert"
        assert any(t["object"] == "8080" for t in rec["semantic_triples"])

        recons = tools.reconsolidate(
            agent_id="hermes",
            target_episode_id="ep_mcp_1",
            new_triples=[{"subject": "Billing-Service", "predicate": "uses_port", "object": "9443"}],
            new_text="Billing-Service läuft auf port:9443",
            new_symbols=["port:9443", "service:billing"],
        )
        assert recons["episode_id"] == "ep_mcp_1"

        rec2 = tools.recall(query_text="Billing-Service")
        assert any(t["object"] == "9443" for t in rec2["semantic_triples"])

        unl = tools.unlearn_tag(agent_id="system_admin", tag="mcp_test")
        assert unl["deleted_episodes"] == 1
    finally:
        engine.close()


def test_optional_mcp_server_registration(tmp_path: Path) -> None:
    pytest.importorskip("mcp")
    import asyncio

    engine = SynapseEngine(tmp_path / "synapse.db")
    engine.initialize(hydrate=True)
    try:
        server = create_mcp_server(engine, vault_dir=tmp_path / "vault")
        assert server is not None

        if hasattr(server, "list_tools"):
            tools = asyncio.run(server.list_tools())
            assert len(tools) >= 14
            by_name = {t.name: t for t in tools}
            for t in tools:
                assert getattr(t, "description", "").strip(), f"Missing docstring on tool {t.name}"
                dumped_tool = t.model_dump(by_alias=True) if hasattr(t, "model_dump") else {}
                schema = (
                    getattr(t, "inputSchema", None)
                    or getattr(t, "input_schema", None)
                    or dumped_tool.get("inputSchema")
                    or dumped_tool.get("input_schema")
                )
                assert schema is not None, f"Missing inputSchema on tool {t.name}"
            def _get_anno(anno: Any, camel: str, snake: str) -> Any:
                if hasattr(anno, "model_dump"):
                    dumped = anno.model_dump(by_alias=True)
                    if camel in dumped:
                        return dumped[camel]
                if isinstance(anno, dict):
                    return anno.get(camel, anno.get(snake))
                return getattr(anno, camel, getattr(anno, snake, None))

            if "recall" in by_name and getattr(by_name["recall"], "annotations", None) is not None:
                assert _get_anno(by_name["recall"].annotations, "readOnlyHint", "read_only_hint") is True
            if "unlearn_tag" in by_name and getattr(by_name["unlearn_tag"], "annotations", None) is not None:
                assert _get_anno(by_name["unlearn_tag"].annotations, "destructiveHint", "destructive_hint") is True

        if hasattr(server, "list_resources"):
            resources = asyncio.run(server.list_resources())
            def _get_mime(res: Any) -> Any:
                dumped = res.model_dump(by_alias=True) if hasattr(res, "model_dump") else {}
                return (
                    getattr(res, "mimeType", None)
                    or getattr(res, "mime_type", None)
                    or dumped.get("mimeType")
                    or dumped.get("mime_type")
                )
            uris = {str(r.uri): _get_mime(r) for r in resources}
            assert "synapse://context/briefing" in uris
            assert "synapse://context/health" in uris
            assert uris.get("ui://synapse-cls/inspector.html") == "text/html;profile=mcp-app"
    finally:
        engine.close()


def test_fastapi_endpoints_and_quarantine_governance(tmp_path: Path) -> None:
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from synapse_cls.api.app import create_app

    engine = SynapseEngine(tmp_path / "synapse.db")
    try:
        with TestClient(create_app(engine)) as client:
            health_res = client.get("/health")
            assert health_res.status_code == 200
            health_json = health_res.json()
            assert health_json["version"] == __version__
            assert health_json["sleep_scheduler_running"] is True

            r_mem = client.post(
                "/remember",
                json={
                    "agent_id": "hermes",
                    "episode_id": "ep_api_1",
                    "text": "Gateway läuft auf port:8443",
                    "symbols": ["port:8443", "service:gateway"],
                    "triples": [{"subject": "Gateway", "predicate": "uses_port", "object": "8443"}],
                    "tags": ["api_tag"],
                },
            )
            assert r_mem.status_code == 200
            assert r_mem.json()["accepted"] is True

            state_res = client.get("/api/state")
            assert state_res.status_code == 200
            state_json = state_res.json()
            assert state_json["hms_trace_count"] >= 1
            assert state_json["schema_version"] == 8
            assert state_json["active_partition_count"] >= 1
            assert state_json["bridge_count"] >= 0

            recent_res = client.get("/api/episodes/recent?limit=10")
            assert recent_res.status_code == 200
            assert any(ep["trace_id"] == "ep_api_1" for ep in recent_res.json()["episodes"])

            r_rec = client.post("/recall", json={"query_text": "Wo läuft das Gateway?"})
            assert r_rec.status_code == 200
            assert r_rec.json()["verdict"] == "gesichert"

            assert client.post("/sleep", json={"agent_id": "system_admin", "cycles": 1}).status_code == 200
            pol_sel_res = client.post(
                "/api/policy/select",
                json={"context_cues": ["port:8443"], "goal": "Gateway"},
            )
            assert pol_sel_res.status_code == 200
            assert "policy" in pol_sel_res.json()

            assert client.post("/prune", json={"agent_id": "system_admin"}).status_code == 200
            assert client.get("/audit").status_code == 200
            assert client.get("/conflicts").status_code == 200

            r_pol = client.put(
                "/agents/chatgpt/policy",
                json={"admin_agent_id": "dashboard_ui", "is_quarantined": True},
            )
            assert r_pol.status_code == 200
            assert r_pol.json()["is_quarantined"] is True

            r_denied = client.post("/remember", json={"agent_id": "chatgpt", "text": "Gesperrt"})
            assert r_denied.status_code == 403

            r_unl = client.post("/unlearn", json={"agent_id": "system_admin", "tag": "api_tag"})
            assert r_unl.status_code == 200
            assert r_unl.json()["deleted_episodes"] == 1
    finally:
        engine.close()


def test_cli_selftest_mode() -> None:
    from synapse_cls.__main__ import _parse_args, run_selftest

    args = _parse_args(["--mode", "selftest", "--port", "9000"])
    assert args.mode == "selftest"
    assert args.port == 9000

    report = run_selftest()
    assert report["status"] == "ok"
    assert report["accepted"] is True
    assert report["deleted_episodes"] == 1


def test_mcp_extended_tools_and_obsidian_sync(tmp_path: Path) -> None:
    engine = SynapseEngine(tmp_path / "synapse.db")
    engine.initialize(hydrate=True)
    try:
        tools = SynapseMCPTools(engine, vault_dir=tmp_path / "vault")

        rem = tools.remember(
            agent_id="hermes",
            episode_id="ep_ext_1",
            text="Worker-Service nutzt port:7070",
            symbols=["port:7070", "service:worker"],
            triples=[{"subject": "Worker-Service", "predicate": "uses_port", "object": "7070"}],
            tags=["ext_test"],
        )
        assert rem["accepted"] is True

        sleep_res = tools.trigger_sleep_consolidation(agent_id="system_admin", batch_size=8, cycles=1)
        assert isinstance(sleep_res, dict)

        conflicts = tools.list_open_conflicts(limit=10)
        assert isinstance(conflicts, list)

        hypotheses = tools.list_hypotheses(status="hypothesis", limit=10)
        assert isinstance(hypotheses, list)

        audit = tools.get_audit_log(limit=20)
        assert isinstance(audit, list)
        assert len(audit) >= 1

        vault_res = tools.sync_obsidian_vault(agent_id="system_admin")
        assert isinstance(vault_res, dict)
        assert (tmp_path / "vault" / "00_Synapse_Memory").is_dir()
    finally:
        engine.close()


def test_mcp_set_quantum_config_requires_privileged_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from synapse_cls.core.engine import GovernanceDeniedError

    monkeypatch.delenv("SYNAPSE_MCP_AGENT_ID", raising=False)
    engine = SynapseEngine(tmp_path / "synapse.db")
    engine.initialize(hydrate=True)
    try:
        tools = SynapseMCPTools(engine)

        with pytest.raises(GovernanceDeniedError):
            tools.set_quantum_config(use_qubo_replay=True)

        with pytest.raises(GovernanceDeniedError):
            tools.set_quantum_config(agent_id="hermes", use_qubo_replay=True)

        updated = tools.set_quantum_config(agent_id="system_admin", use_qubo_replay=True)
        assert updated["config"]["use_qubo_replay"] is True

        monkeypatch.setenv("SYNAPSE_MCP_AGENT_ID", "system_admin")
        updated_via_env = tools.set_quantum_config(use_qubo_replay=False)
        assert updated_via_env["config"]["use_qubo_replay"] is False
    finally:
        engine.close()


def test_load_user_env_expands_tilde_and_preserves_existing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from synapse_cls.ops import load_user_env

    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / ".env").write_text(
        "\n".join(
            [
                "# Kommentar",
                "SYNAPSE_DB_PATH=~/custom-synapse/synapse.db",
                "SYNAPSE_PORT='8765'",
                'SYNAPSE_HOST="127.0.0.1"',
                "SYNAPSE_VAULT_DIR=   ",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    monkeypatch.delenv("SYNAPSE_DB_PATH", raising=False)
    monkeypatch.delenv("SYNAPSE_HOST", raising=False)
    monkeypatch.setenv("SYNAPSE_PORT", "9999")

    loaded = load_user_env(config_dir=cfg_dir)

    expected_db = str(Path("~/custom-synapse/synapse.db").expanduser())
    assert loaded["SYNAPSE_DB_PATH"] == expected_db
    assert loaded["SYNAPSE_HOST"] == "127.0.0.1"
    assert "SYNAPSE_PORT" not in loaded
    assert "SYNAPSE_VAULT_DIR" not in loaded
    assert Path(expected_db).is_absolute()


def test_cross_process_wal_sync_if_stale(tmp_path: Path) -> None:
    db_file = tmp_path / "shared_synapse.db"
    writer = SynapseEngine(db_file)
    reader = SynapseEngine(db_file)
    writer.initialize(hydrate=True)
    reader.initialize(hydrate=True)
    try:
        assert reader.sync_if_stale() is False

        writer_tools = SynapseMCPTools(writer)
        rem = writer_tools.remember(
            agent_id="hermes",
            episode_id="ep_wal_sync_1",
            text="Auth-Service läuft auf port:9001",
            symbols=["port:9001", "service:auth"],
            triples=[{"subject": "Auth-Service", "predicate": "uses_port", "object": "9001"}],
            tags=["wal_sync"],
        )
        assert rem["accepted"] is True

        assert reader.sync_if_stale() is True
        reader_tools = SynapseMCPTools(reader)
        rec = reader_tools.recall(query_text="Wo läuft der Auth-Service?")
        assert any(t["object"] == "9001" for t in rec["semantic_triples"])
    finally:
        reader.close()
        writer.close()


def test_reasoning_path_exposes_readable_chain_and_chain_text() -> None:
    from synapse_cls.models import ReasoningPathRecord, TrustBucket

    path_rec = ReasoningPathRecord(
        seed_node_id="node_auth",
        node_ids=("node_auth", "node_port_9001"),
        node_labels=("Auth-Service", "port:9001"),
        relations=("uses_port",),
        edge_weights=(0.92,),
        hops=1,
        path_score=0.92,
        min_trust_bucket=TrustBucket.VERIFIED_AGENT,
        chain_text="Auth-Service -> uses_port -> port:9001",
    )
    dumped = path_rec.model_dump(mode="json")
    assert dumped["chain_text"] == "Auth-Service -> uses_port -> port:9001"
    assert dumped["readable_chain"] == "Auth-Service -> uses_port -> port:9001"


def test_fastapi_paket_b_agents_conflicts_and_health_auth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from synapse_cls.api.app import create_app

    monkeypatch.setenv("SYNAPSE_API_TOKEN", "secret-test-token")
    engine = SynapseEngine(tmp_path / "synapse.db")
    try:
        with TestClient(create_app(engine)) as client:
            # Unauthenticated /health exposes only minimal liveness info
            h_min = client.get("/health")
            assert h_min.status_code == 200
            assert h_min.json() == {"status": "ok", "auth_required": True}

            # Protected endpoints reject missing Bearer token
            assert client.get("/agents").status_code == 401
            assert client.post("/api/shutdown").status_code == 401

            headers = {"Authorization": "Bearer secret-test-token"}
            h_full = client.get("/health", headers=headers)
            assert h_full.status_code == 200
            assert h_full.json()["auth_enabled"] is True

            agents_res = client.get("/agents", headers=headers)
            assert agents_res.status_code == 200
            assert isinstance(agents_res.json(), list)

            state_res = client.get("/api/state", headers=headers)
            assert state_res.status_code == 200
            assert "sleep_scheduler_running" in state_res.json()

            recent_res = client.get("/api/episodes/recent?limit=5", headers=headers)
            assert recent_res.status_code == 200
            for ep in recent_res.json()["episodes"]:
                assert "conflict_links" in ep
    finally:
        engine.close()


def test_mcp_structured_errors_and_text_guard() -> None:
    from synapse_cls.core.engine import EpisodeNotFoundError, GovernanceDeniedError, RateLimitExceededError
    from synapse_cls.mcp.server import _safe_mcp_call, _safe_mcp_text
    from synapse_cls.models import SemanticTriple

    def _raise_gov() -> dict[str, str]:
        raise GovernanceDeniedError("forbidden op")

    gov = _safe_mcp_call(_raise_gov)
    assert isinstance(gov, dict)
    assert gov["code"] == "GOVERNANCE_DENIED"
    assert "forbidden op" in gov["error"]
    assert gov["hint"]

    def _raise_nf() -> dict[str, str]:
        raise EpisodeNotFoundError("ep_missing")

    nf = _safe_mcp_call(_raise_nf)
    assert isinstance(nf, dict) and nf["code"] == "NOT_FOUND"

    def _raise_rl() -> dict[str, str]:
        raise RateLimitExceededError("too fast")

    rl = _safe_mcp_call(_raise_rl)
    assert isinstance(rl, dict) and rl["code"] == "RATE_LIMITED"

    def _raise_val() -> SemanticTriple:
        return SemanticTriple.model_validate({"subject": "", "predicate": "", "object": ""})

    val = _safe_mcp_call(_raise_val)
    assert isinstance(val, dict) and val["code"] in {"VALIDATION_ERROR", "INVALID_ARGUMENT"}

    text_err = _safe_mcp_text(lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    assert text_err.startswith("ERROR [INTERNAL_ERROR]:")
    assert "Hint:" in text_err


def test_mcp_inspector_html_escapes_untrusted_content(tmp_path: Path) -> None:
    from synapse_cls.mcp.server import render_inspector_html

    engine = SynapseEngine(tmp_path / "synapse.db")
    engine.initialize(hydrate=True)
    try:
        tools = SynapseMCPTools(engine)
        tools.remember(
            agent_id="hermes",
            episode_id="ep_xss",
            text="Check <script>alert(1)</script>",
            symbols=["service:inspector"],
            triples=[
                {
                    "subject": "<img src=x onerror=alert(1)>",
                    "predicate": "uses_port",
                    "object": "8443",
                }
            ],
            tags=["inspector_test"],
        )
        html_doc = render_inspector_html(tools)
        assert "<!doctype html>" in html_doc.lower()
        assert "READ-ONLY" in html_doc
        assert "<script>alert(1)</script>" not in html_doc
        assert "<img src=x onerror=alert(1)>" not in html_doc
    finally:
        engine.close()


def test_plugin_bundle_manifests_are_valid() -> None:
    import json

    repo_root = Path(__file__).resolve().parents[2]
    plugin_dir = repo_root / "plugins" / "synapse-cls"
    plugin_json = json.loads((plugin_dir / "plugin.json").read_text(encoding="utf-8"))
    allowed_fields = {
        "name",
        "displayName",
        "version",
        "description",
        "author",
        "homepage",
        "repository",
        "logo",
        "suggestedPrompts",
        "disabled",
    }
    assert set(plugin_json.keys()).issubset(allowed_fields)
    assert plugin_json["name"] == "synapse-cls"
    assert isinstance(plugin_json.get("suggestedPrompts"), list)
    assert 1 <= len(plugin_json["suggestedPrompts"]) <= 3
    assert (plugin_dir / plugin_json["logo"]).is_file()

    mcp_cfg = json.loads((plugin_dir / "mcp_config.json").read_text(encoding="utf-8"))
    assert "synapse-cls-memory" in mcp_cfg["mcpServers"]
    cfg_env = mcp_cfg["mcpServers"]["synapse-cls-memory"]["env"]
    assert "SYNAPSE_DB_PATH" in cfg_env
    assert cfg_env.get("SYNAPSE_MCP_AGENT_ID") == "claude"
    assert cfg_env.get("SYNAPSE_VAULT_DIR") == ""

    mcp_tpl = json.loads((plugin_dir / "mcp_config.template.json").read_text(encoding="utf-8"))
    assert mcp_tpl["mcpServers"]["synapse-cls-memory"]["args"] == ["-m", "synapse_cls", "--mode", "mcp"]
    assert mcp_tpl["mcpServers"]["synapse-cls-memory"]["env"].get("SYNAPSE_MCP_AGENT_ID") == "claude"

    agents_md = (plugin_dir / "rules" / "AGENTS.md").read_text(encoding="utf-8")
    assert not agents_md.lstrip().startswith("---")
    assert "synapse-cls-memory" in agents_md

    skill_md = (plugin_dir / "skills" / "synapse-memory" / "SKILL.md").read_text(encoding="utf-8")
    assert skill_md.startswith("---")
    assert "get_agent_briefing" in skill_md
    assert "unlearn_tag" in skill_md
    assert (plugin_dir / "scripts" / "install_plugin.mjs").is_file()


def test_plugin_bundle_loads_mcp_server_in_claude_code() -> None:
    import json

    repo_root = Path(__file__).resolve().parents[2]
    plugin_dir = repo_root / "plugins" / "synapse-cls"
    antigravity = json.loads((plugin_dir / "plugin.json").read_text(encoding="utf-8"))
    manifest = json.loads((plugin_dir / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    for field in ("name", "description", "repository"):
        assert manifest[field] == antigravity[field]
    # Claude Code does not need a version, so releases have one place less to update.
    assert "version" not in manifest
    # Claude Code expects an object here, Antigravity a plain string.
    assert manifest["author"] == {"name": antigravity["author"]}

    server = json.loads((plugin_dir / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]["synapse-cls-memory"]
    assert server["command"] == "node"
    prefix = "${CLAUDE_PLUGIN_ROOT}/"
    assert server["args"][0].startswith(prefix)
    assert (plugin_dir / server["args"][0].removeprefix(prefix)).is_file()
    # Empty placeholders could hide SYNAPSE_* variables exported in the user's shell.
    assert server["env"] == {"SYNAPSE_MCP_AGENT_ID": "claude"}


def test_fastapi_eval_endpoints_and_persistence(tmp_path: Path) -> None:
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from synapse_cls.api.app import create_app

    engine = SynapseEngine(tmp_path / "synapse.db")
    try:
        with TestClient(create_app(engine)) as client:
            empty = client.get("/api/eval/latest")
            assert empty.status_code == 200
            assert empty.json() == {"available": False, "updated_at": None, "report": None}

            denied = client.post(
                "/api/eval/run",
                json={"agent_id": "dashboard_ui", "suite": "bitemporal", "seed": 42},
            )
            assert denied.status_code == 403

            run_res = client.post(
                "/api/eval/run",
                json={"agent_id": "system_admin", "suite": "bitemporal", "seed": 42},
            )
            assert run_res.status_code == 200
            payload = run_res.json()
            assert payload["available"] is True
            assert isinstance(payload["updated_at"], int)
            assert payload["report"]["passed"] is True
            assert payload["report"]["bitemporal"]["exact_matches"] == 42

            latest = client.get("/api/eval/latest")
            assert latest.status_code == 200
            assert latest.json()["available"] is True
            assert latest.json()["report"]["bitemporal"]["exact_matches"] == 42
    finally:
        engine.close()
