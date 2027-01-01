from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from synapse_cls.api.app import create_app
from synapse_cls.core.engine import SynapseEngine
from synapse_cls.ops import run_schema_migrations
from synapse_cls.ui_state import UI_STATE_FILE, UiState

TOKEN = "t" * 32
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
LAYOUT = json.dumps([{"id": "dashboard", "x": 40, "y": 30, "isOpen": True}])


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[SynapseEngine]:
    engine = SynapseEngine(tmp_path / "synapse.db")
    run_schema_migrations(engine.storage)
    engine.initialize()
    yield engine
    engine.close()


def _client(engine: SynapseEngine, config_dir: Path) -> TestClient:
    app = create_app(engine, api_token=TOKEN, ui_state=UiState(config_dir))
    return TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 5000))


def test_saved_values_reach_the_next_server(engine: SynapseEngine, tmp_path: Path) -> None:
    # Ein Neustart auf einem anderen Port ist für den Server nur eine neue Instanz mit demselben Konfigordner.
    values = {"synapse_observatory_windows_v2": LAYOUT, "synapse.motion.reduce": "true"}
    with _client(engine, tmp_path) as client:
        assert client.get("/api/ui-state", headers=HEADERS).json() == {"values": {}}
        assert client.put("/api/ui-state", json={"values": values}, headers=HEADERS).status_code == 200
    with _client(engine, tmp_path) as client:
        assert client.get("/api/ui-state", headers=HEADERS).json() == {"values": values}


def test_needs_the_token(engine: SynapseEngine, tmp_path: Path) -> None:
    with _client(engine, tmp_path) as client:
        assert client.get("/api/ui-state").status_code == 401
        assert client.put("/api/ui-state", json={"values": {"synapse.motion.reduce": "true"}}).status_code == 401
    assert not (tmp_path / UI_STATE_FILE).exists()


@pytest.mark.parametrize(
    "values",
    [
        {"fremd": "a"},
        {"synapse.motion.reduce": 1},
        {f"synapse_k{i}": "v" for i in range(33)},
        {"synapse_gross": "x" * 256_001},
        {f"synapse_k{i}": "x" * 250_000 for i in range(5)},
    ],
    ids=["fremder Schlüssel", "kein Text", "zu viele", "Wert zu groß", "alles zu groß"],
)
def test_rejects_what_the_interface_never_stores(
    engine: SynapseEngine, tmp_path: Path, values: dict[str, object]
) -> None:
    kept = {"synapse.motion.reduce": "true"}
    with _client(engine, tmp_path) as client:
        assert client.put("/api/ui-state", json={"values": kept}, headers=HEADERS).status_code == 200
        assert client.put("/api/ui-state", json={"values": values}, headers=HEADERS).status_code == 422
        assert client.get("/api/ui-state", headers=HEADERS).json() == {"values": kept}


def test_unreadable_file_counts_as_empty(engine: SynapseEngine, tmp_path: Path) -> None:
    (tmp_path / UI_STATE_FILE).write_text("{kaputt", encoding="utf-8")
    with _client(engine, tmp_path) as client:
        assert client.get("/api/ui-state", headers=HEADERS).json() == {"values": {}}
        saved = client.put("/api/ui-state", json={"values": {"synapse.motion.reduce": "true"}}, headers=HEADERS)
        assert saved.status_code == 200
    assert json.loads((tmp_path / UI_STATE_FILE).read_text(encoding="utf-8")) == {"synapse.motion.reduce": "true"}


def test_missing_where_no_config_dir_is_known(engine: SynapseEngine) -> None:
    app = create_app(engine, api_token=TOKEN)
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 5000)) as client:
        assert client.get("/api/ui-state", headers=HEADERS).status_code == 404
