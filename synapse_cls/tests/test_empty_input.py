"""Leere Notizen und leere Suchen werden abgelehnt, auch wenn nur ein Feldname falsch war."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from synapse_cls.api.app import create_app
from synapse_cls.core.engine import SynapseEngine
from synapse_cls.mcp.server import create_mcp_server


@pytest.fixture
def engine(tmp_path: Path):
    eng = SynapseEngine(db_path=tmp_path / "s.db")
    eng.initialize(hydrate=True)
    yield eng
    eng.close()


def _notes(engine: SynapseEngine) -> int:
    with engine.storage.read_connection() as conn:
        return conn.execute("SELECT COUNT(*) FROM episodic_traces").fetchone()[0]


@pytest.mark.parametrize("text", [None, "", "  \n"])
def test_engine_rejects_empty_note_and_empty_search(engine: SynapseEngine, text: str | None) -> None:
    with pytest.raises(ValueError, match="'text'"):
        engine.encode_episode(agent_id="system_admin", text=text, tags=["x"])
    with pytest.raises(ValueError, match="'query_text'"):
        engine.retrieve_and_reconstruct(query_text=text)
    assert _notes(engine) == 0


def test_symbols_alone_are_enough(engine: SynapseEngine) -> None:
    assert engine.encode_episode(agent_id="system_admin", symbols=["port:8443"]).accepted
    assert engine.retrieve_and_reconstruct(symbols=["port:8443"]).provenance


@pytest.mark.parametrize(
    ("tool", "args", "right_name"),
    [
        ("remember", {"agent_id": "system_admin", "content": "Der Mail-Dienst nutzt Port 2525."}, "'text'"),
        ("recall", {"query": "Mail-Dienst"}, "'query_text'"),
        ("recall_formatted", {"query": "Mail-Dienst"}, "'query_text'"),
    ],
)
def test_mcp_names_the_right_parameter(engine: SynapseEngine, tool: str, args: dict[str, Any], right_name: str) -> None:
    with pytest.raises(Exception, match="INVALID_ARGUMENT") as caught:
        asyncio.run(create_mcp_server(engine).call_tool(tool, args))
    assert right_name in str(caught.value)
    assert _notes(engine) == 0


@pytest.mark.parametrize(
    ("path", "body", "wrong_name"),
    [
        ("/remember", {"agent_id": "system_admin", "content": "Der Mail-Dienst nutzt Port 2525."}, "content"),
        ("/remember", {"agent_id": "system_admin", "text": "Notiz", "tag": ["x"]}, "tag"),
        ("/recall", {"query": "Mail-Dienst"}, "query"),
    ],
)
def test_rest_names_the_wrong_field(engine: SynapseEngine, path: str, body: dict[str, Any], wrong_name: str) -> None:
    with TestClient(create_app(engine)) as client:
        res = client.post(path, json=body)
        assert res.status_code == 422
        assert wrong_name in json.dumps(res.json()["detail"])
        assert client.post("/recall", json={}).status_code == 400
        assert client.post("/remember", json={"agent_id": "system_admin"}).status_code == 400
    assert _notes(engine) == 0
