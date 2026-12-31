from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from synapse_cls import SynapseEngine
from synapse_cls.api.app import create_app
from synapse_cls.api_server import launch_hint, resolve_api_token
from synapse_cls.ops import ensure_api_token, load_user_env

TOKEN = "test-token-for-local-access"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
LOCAL = "http://127.0.0.1:8000"


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[SynapseEngine]:
    eng = SynapseEngine(tmp_path / "synapse.db")
    try:
        yield eng
    finally:
        eng.close()


@pytest.fixture
def static_dir(tmp_path: Path) -> Path:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<title>Observatory</title>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("// app", encoding="utf-8")
    # Trägt absichtlich den Namen eines API-Pfads: Die Datei darf den Schutz nicht öffnen.
    (dist / "agents").write_text("shadow", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("secret", encoding="utf-8")
    return dist


@pytest.fixture(autouse=True)
def _clean_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # setenv vor delenv: So räumt monkeypatch auch einen Wert weg, den load_user_env() setzt.
    monkeypatch.setenv("SYNAPSE_API_TOKEN", "x")
    monkeypatch.delenv("SYNAPSE_API_TOKEN")
    monkeypatch.setenv("SYNAPSE_CONFIG_DIR", str(tmp_path / "config"))


def test_loopback_server_creates_and_reuses_a_private_token(tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    first = resolve_api_token("127.0.0.1", require_auth=False, no_auth=False, config_dir=config_dir)
    assert first is not None and len(first) >= 32
    if os.name == "posix":
        assert (config_dir / ".env").stat().st_mode & 0o077 == 0

    load_user_env(config_dir)
    assert os.environ["SYNAPSE_API_TOKEN"] == first
    assert ensure_api_token(config_dir) == first


def test_token_is_added_without_losing_existing_settings(tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / ".env").write_text("SYNAPSE_PORT=9000\nSYNAPSE_API_TOKEN=", encoding="utf-8")
    token = ensure_api_token(config_dir)
    text = (config_dir / ".env").read_text(encoding="utf-8")
    assert "SYNAPSE_PORT=9000\n" in text
    assert text.rstrip().endswith(f"SYNAPSE_API_TOKEN={token}")


def test_configured_token_wins(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("SYNAPSE_API_TOKEN", TOKEN)
    token = resolve_api_token("0.0.0.0", require_auth=False, no_auth=False, config_dir=tmp_path)
    assert token == TOKEN
    assert not (tmp_path / ".env").exists()


@pytest.mark.parametrize(
    ("host", "require_auth", "no_auth"),
    [("0.0.0.0", False, False), ("0.0.0.0", False, True), ("127.0.0.1", True, True)],
)
def test_unsafe_combinations_are_refused(
    host: str, require_auth: bool, no_auth: bool, tmp_path: Path
) -> None:
    with pytest.raises(ValueError):
        resolve_api_token(host, require_auth=require_auth, no_auth=no_auth, config_dir=tmp_path)


def test_no_auth_is_an_explicit_choice_on_loopback(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("SYNAPSE_API_TOKEN", TOKEN)
    assert resolve_api_token("::1", require_auth=False, no_auth=True, config_dir=tmp_path) is None


def test_local_caller_cannot_act_as_admin_without_the_token(engine: SynapseEngine) -> None:
    app = create_app(engine, api_token=TOKEN)
    body = {"agent_id": "system_admin", "cycles": 1}
    with TestClient(app, base_url=LOCAL) as client:
        assert client.post("/sleep", json=body).status_code == 401
        assert client.post("/sleep", json=body, headers=AUTH).status_code == 200


def test_only_the_static_ui_is_readable_without_the_token(
    engine: SynapseEngine, static_dir: Path
) -> None:
    app = create_app(engine, api_token=TOKEN, static_dir=static_dir)
    with TestClient(app, base_url=LOCAL) as client:
        assert "Observatory" in client.get("/").text
        assert client.get("/assets/app.js").status_code == 200
        for path in ("/agents", "/api/state", "/docs", "/openapi.json", "/%2e%2e/secret.txt", "/%5C%5Chost%5Cshare", "/%00"):
            assert client.get(path).status_code == 401, path
        assert client.post("/").status_code == 401
        assert TOKEN not in client.get("/").text


def test_browser_ui_can_read_the_401_answer(engine: SynapseEngine) -> None:
    origin = "http://localhost:3000"
    with TestClient(create_app(engine, api_token=TOKEN), base_url=LOCAL) as client:
        response = client.get("/api/state", headers={"Origin": origin})
        assert response.status_code == 401
        assert response.headers["access-control-allow-origin"] == origin


@pytest.mark.parametrize(
    ("headers", "status"),
    [
        ({}, 200),
        ({"Host": "localhost:8000"}, 200),
        ({"Host": "[::1]:8000"}, 200),
        ({"Origin": "http://localhost:3000"}, 200),
        ({"Host": "rebind.example:8000"}, 403),
        ({"Host": "127.0.0.1.example"}, 403),
        ({"Origin": "https://evil.example"}, 403),
        ({"Origin": "null"}, 403),
    ],
)
def test_open_mode_answers_only_local_pages(
    engine: SynapseEngine, headers: dict[str, str], status: int
) -> None:
    app = create_app(engine, api_token="", local_only=True)
    with TestClient(app, base_url=LOCAL) as client:
        assert client.get("/api/state", headers=headers).status_code == status


def test_launch_hint_shows_the_token_only_in_a_terminal(tmp_path: Path) -> None:
    link = launch_hint("127.0.0.1", 8000, TOKEN, tmp_path, has_ui=True, interactive=True)
    assert f"http://127.0.0.1:8000/#token={TOKEN}" in link
    logged = launch_hint("127.0.0.1", 8000, TOKEN, tmp_path, has_ui=True, interactive=False)
    assert TOKEN not in logged
    assert str(tmp_path / ".env") in logged
