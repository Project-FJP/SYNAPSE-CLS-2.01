from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import tomllib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ruamel.yaml import YAML

from synapse_cls import integrations as module
from synapse_cls.api.app import create_app
from synapse_cls.core.engine import SynapseEngine
from synapse_cls.integrations import PROGRAMS, IntegrationError, Integrations, Places
from synapse_cls.models import TrustBucket
from synapse_cls.ops import resolve_runtime_paths

HERMES = """\
# Meine Einstellungen
model: "gemma"   # lokal
toolsets:
  - web
  - files
mcp_servers:
  # Dateien
  files:
    command: npx
    args: ["-y", "server-files"]
"""


@pytest.fixture
def places(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Places:
    monkeypatch.delenv("HERMES_HOME", raising=False)
    home = tmp_path / "home"
    return Places(home, home / ".config", home / ".config", "linux")


@pytest.fixture
def engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SynapseEngine]:
    monkeypatch.setenv("SYNAPSE_DATA_DIR", str(tmp_path / "Daten Ordner"))
    monkeypatch.setenv("SYNAPSE_CONFIG_DIR", str(tmp_path / "config"))
    engine = SynapseEngine(tmp_path / "Daten Ordner" / "synapse.db")
    engine.initialize()
    yield engine
    engine.close()


@pytest.fixture
def menu(engine: SynapseEngine, places: Places) -> Integrations:
    return Integrations(engine, places=places)


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode())
    return path


def _state(menu: Integrations, program_id: str) -> str:
    return next(p["state"] for p in menu.overview()["programs"] if p["id"] == program_id)


def _backups(path: Path) -> list[Path]:
    return sorted(path.parent.glob(f"{path.name}.vor-synapse-*"))


def _wanted(menu: Integrations) -> dict[str, Any]:
    return menu._entry("x")


def _database(path: Path, notes: int, *, keep_open: bool = False) -> SynapseEngine:
    """Eine zweite Datenbank, etwa die echte neben der eines Testfensters."""
    other = SynapseEngine(path)
    other.initialize()
    for number in range(notes):
        other.encode_episode(agent_id="claude", text=f"Notiz {number}: Port {8000 + number}", symbols=[], tags=[])
    if not keep_open:
        other.close()
    return other


def _pointing_to(menu: Integrations, database: Path, *, mode: str = "mcp") -> dict[str, Any]:
    entry = _wanted(menu) if mode == "mcp" else menu._context_hook()
    return entry | {"args": [*entry["args"][:-1], str(database)]}


def test_overview_finds_only_installed_programs_and_writes_nothing(menu: Integrations, places: Places) -> None:
    assert {p["state"] for p in menu.overview()["programs"]} == {"missing"}
    assert not places.home.exists()
    with pytest.raises(IntegrationError, match="nicht gefunden"):
        menu.connect("cursor")
    assert not places.home.exists()


@pytest.mark.parametrize("program", PROGRAMS, ids=lambda p: p.id)
def test_connect_and_disconnect_every_program(
    menu: Integrations, engine: SynapseEngine, places: Places, program: module.Program
) -> None:
    path, marks = program.locate(places)
    if marks[0] == path:
        _write(path, "{}")
    else:
        marks[0].mkdir(parents=True)
    assert _state(menu, program.id) == "available"

    assert menu.connect(program.id)["state"] == "connected"
    data = YAML(typ="safe").load(path.read_text()) if path.suffix == ".yaml" else json.loads(path.read_text())
    entry = data[program.section]["synapse-cls"]
    assert entry["command"] == sys.executable
    assert entry["args"][-2:] == ["--db-path", str(engine.storage.db_path)]
    assert entry["env"]["SYNAPSE_MCP_AGENT_ID"] == program.agent_id
    assert (entry.get("type") == "stdio") == program.needs_type
    policy = engine.get_agent_policy(program.agent_id)
    assert policy is not None and policy.can_write and not policy.can_unlearn

    assert menu.disconnect(program.id)["state"] == "available"
    with pytest.raises(IntegrationError, match="nicht eingetragen"):
        menu.disconnect(program.id)


@pytest.mark.parametrize("line_end", ["\n", "\r\n"])
def test_yaml_keeps_everything_else_byte_for_byte(menu: Integrations, places: Places, line_end: str) -> None:
    original = HERMES.replace("\n", line_end)
    path = _write(places.home / ".hermes" / "config.yaml", original)
    result = menu.connect("hermes")
    text = path.read_bytes().decode()
    assert text.startswith(original)
    assert text.count("\n") == text.count(line_end)
    assert Path(result["backup"]).read_bytes().decode() == original
    menu.disconnect("hermes")
    assert path.read_bytes().decode() == original


def test_yaml_keeps_wider_indentation(menu: Integrations, places: Places) -> None:
    original = "agent:\n    name: a\n    tools:\n    - web\nmcp_servers:\n    files:\n        command: npx\n"
    path = _write(places.home / ".hermes" / "config.yaml", original)
    menu.connect("hermes")
    assert path.read_text().startswith(original)


def test_json_keeps_foreign_entries_order_and_mode(menu: Integrations, places: Places) -> None:
    data = {"zuletzt": "Ä", "mcpServers": {"b": {"command": "b", "env": {"KEY": "geheim"}}, "a": {"url": "https://x"}}}
    path = _write(places.home / ".cursor" / "mcp.json", "\ufeff" + json.dumps(data, ensure_ascii=False))
    path.chmod(0o600)
    menu.connect("cursor")
    after = json.loads(path.read_text(encoding="utf-8"))
    assert list(after) == ["zuletzt", "mcpServers"]
    assert list(after["mcpServers"]) == ["b", "a", "synapse-cls"]
    assert after["mcpServers"].pop("synapse-cls")
    assert after == data
    if sys.platform != "win32":
        assert path.stat().st_mode & 0o777 == 0o600
        assert _backups(path)[0].stat().st_mode & 0o777 == 0o600


def test_existing_entry_is_switched_in_place(menu: Integrations, engine: SynapseEngine, places: Places) -> None:
    path = _write(
        places.home / ".hermes" / "config.yaml",
        "mcp_servers:\n"
        "  gedaechtnis:\n"
        "    command: 'C:\\alt\\synapse-cls.exe'\n"
        "    args: [--mode, mcp, --db-path, 'C:\\alt\\synapse.db']\n"
        "    timeout: 120  # langsam\n"
        "    enabled: false\n"
        "    env:\n"
        "      SYNAPSE_DB_PATH: 'C:\\alt\\synapse.db'\n"
        "      EIGENES: '1'\n",
    )
    program = next(p for p in menu.overview()["programs"] if p["id"] == "hermes")
    assert (program["state"], program["detail"]) == ("other", "C:\\alt\\synapse-cls.exe")
    # Die alte Datenbank fehlt auf diesem Rechner: eine Bestätigung genügt, eine zweite braucht es nicht.
    assert program["switch"]["current"] == {"path": "C:\\alt\\synapse.db", "exists": False, "notes": 0}
    assert program["switch"]["to_empty"] is False
    with pytest.raises(IntegrationError, match="bestätigen"):
        menu.connect("hermes")
    assert menu.connect("hermes", replace="C:\\alt\\synapse.db")["state"] == "connected"
    servers = YAML(typ="safe").load(path.read_text())["mcp_servers"]
    assert list(servers) == ["gedaechtnis"]
    entry = servers["gedaechtnis"]
    assert entry["timeout"] == 120 and "# langsam" in path.read_text()
    assert entry["env"]["EIGENES"] == "1"
    assert "SYNAPSE_DB_PATH" not in entry["env"]
    # Der Eintrag lief bisher ohne feste Identität; daran ändert das Umstellen nichts.
    assert "SYNAPSE_MCP_AGENT_ID" not in entry["env"]
    assert entry["args"][-1] == str(engine.storage.db_path)


def test_switch_from_notes_to_an_empty_database_needs_two_confirmations(
    menu: Integrations, engine: SynapseEngine, places: Places, tmp_path: Path
) -> None:
    """Der Vorfall vom 31.12.: Ein Testfenster mit leerer Datenbank stellt ein Programm auf sich um."""
    real = tmp_path / "echt" / "synapse.db"
    _database(real, 3)
    path = _write(
        places.home / ".cursor" / "mcp.json", json.dumps({"mcpServers": {"synapse-cls": _pointing_to(menu, real)}})
    )
    original = path.read_bytes()
    program = next(p for p in menu.overview()["programs"] if p["id"] == "cursor")
    assert program["state"] == "other"
    assert program["switch"] == {
        "current": {"path": str(real), "exists": True, "notes": 3},
        "target": {"path": str(engine.storage.db_path), "exists": True, "notes": 0},
        "to_empty": True,
    }

    with pytest.raises(IntegrationError, match="bestätigen") as asked:
        menu.connect("cursor")
    assert str(real) in str(asked.value) and "3 Notizen" in str(asked.value)
    with pytest.raises(IntegrationError, match="leer"):
        menu.connect("cursor", replace=str(real))
    # Eine Bestätigung für eine andere Datenbank als die eingetragene gilt nicht.
    with pytest.raises(IntegrationError, match="bestätigen"):
        menu.connect("cursor", replace=str(tmp_path / "andere.db"), accept_empty=True)
    assert path.read_bytes() == original and not _backups(path)

    assert menu.connect("cursor", replace=str(real), accept_empty=True)["state"] == "connected"
    assert _backups(path)[0].read_bytes() == original


def test_switch_between_databases_with_notes_needs_one_confirmation(
    menu: Integrations, engine: SynapseEngine, places: Places, tmp_path: Path
) -> None:
    engine.encode_episode(agent_id="claude", text="Antworten auf Deutsch", symbols=[], tags=[])
    old = tmp_path / "alt" / "synapse.db"
    _database(old, 2)
    _write(places.home / ".cursor" / "mcp.json", json.dumps({"mcpServers": {"synapse-cls": _pointing_to(menu, old)}}))
    switch = next(p for p in menu.overview()["programs"] if p["id"] == "cursor")["switch"]
    assert (switch["current"]["notes"], switch["target"]["notes"], switch["to_empty"]) == (2, 1, False)
    with pytest.raises(IntegrationError, match="bestätigen"):
        menu.connect("cursor")
    assert menu.connect("cursor", replace=str(old))["state"] == "connected"


def test_same_database_needs_no_confirmation(menu: Integrations, engine: SynapseEngine, places: Places) -> None:
    # Ein anderer Start (etwa eine ältere EXE) mit derselben Datenbank ist keine Umstellung.
    entry = _wanted(menu) | {"command": "C:\\alt\\synapse-cls.exe"}
    _write(places.home / ".cursor" / "mcp.json", json.dumps({"mcpServers": {"synapse-cls": entry}}))
    program = next(p for p in menu.overview()["programs"] if p["id"] == "cursor")
    assert (program["state"], program["switch"]) == ("other", None)
    assert menu.connect("cursor")["state"] == "connected"
    assert menu.overview()["database"] == {"path": str(engine.storage.db_path), "exists": True, "notes": 0}


def test_notes_of_a_database_in_use_are_counted(tmp_path: Path) -> None:
    """Die Datenbank eines anderen Programms kann offen sein; ihre neuesten Notizen stehen dann noch im WAL."""
    path = tmp_path / "offen" / "synapse.db"
    other = _database(path, 2, keep_open=True)
    try:
        assert module.count_notes(path) == 2
    finally:
        other.close()
    assert module.count_notes(path) == 2
    assert not path.with_name("synapse.db-wal").exists()


@pytest.mark.parametrize("flag", [{"disabled": True}, {"enabled": False}])
def test_disabled_entry_is_recognised_and_switched_on(
    menu: Integrations, places: Places, flag: dict[str, bool]
) -> None:
    entry = _wanted(menu) | flag
    _write(places.home / ".cursor" / "mcp.json", json.dumps({"mcpServers": {"synapse-cls": entry}}))
    assert _state(menu, "cursor") == "disabled"
    assert menu.connect("cursor")["state"] == "connected"


@pytest.mark.parametrize(
    "text",
    ['{\n  // Kommentar\n  "mcpServers": {}\n}', "[]", '{"mcpServers": []}', '{"a": 1, "a": 2}', "{", "\udcff"],
)
def test_unreadable_file_is_never_touched(menu: Integrations, places: Places, text: str) -> None:
    path = places.home / ".cursor" / "mcp.json"
    path.parent.mkdir(parents=True)
    raw = text.encode("utf-8", "surrogateescape")
    path.write_bytes(raw)
    assert _state(menu, "cursor") == "unreadable"
    with pytest.raises(IntegrationError):
        menu.connect("cursor")
    assert path.read_bytes() == raw
    assert _backups(path) == []


def test_odd_entries_do_not_break_the_overview(menu: Integrations, places: Places) -> None:
    servers = {"synapse-cls": {"command": 5, "args": 7, "env": ["x"]}, "b": None, "c": {"args": None}}
    _write(places.home / ".cursor" / "mcp.json", json.dumps({"mcpServers": servers}))
    assert _state(menu, "cursor") == "other"
    assert menu.connect("cursor")["state"] == "connected"


def test_change_by_the_other_program_wins(
    menu: Integrations, places: Places, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(places.home / ".cursor" / "mcp.json", "{}")
    render = module._ConfigFile._render

    def render_late(self: Any) -> bytes:
        path.write_text('{"neu": 1}')
        return render(self)

    monkeypatch.setattr(module._ConfigFile, "_render", render_late)
    with pytest.raises(IntegrationError, match="gerade von einem anderen Programm"):
        menu.connect("cursor")
    assert path.read_text() == '{"neu": 1}'


def test_failed_replace_leaves_the_file_and_no_leftover(
    menu: Integrations, places: Places, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write(places.home / ".cursor" / "mcp.json", "{}")

    def refuse(*_args: object) -> None:
        raise PermissionError("gesperrt")

    monkeypatch.setattr(module.os, "replace", refuse)
    with pytest.raises(IntegrationError, match="gesperrt"):
        menu.connect("cursor")
    assert path.read_text() == "{}"
    assert [p for p in path.parent.iterdir() if p.name.startswith(".mcp")] == []


@pytest.mark.skipif(sys.platform == "win32", reason="Verknüpfungen brauchen unter Windows Sonderrechte")
def test_linked_file_stays_a_link(menu: Integrations, places: Places, tmp_path: Path) -> None:
    target = _write(tmp_path / "dotfiles" / "mcp.json", "{}")
    link = places.home / ".cursor" / "mcp.json"
    link.parent.mkdir(parents=True)
    link.symlink_to(target)
    menu.connect("cursor")
    assert link.is_symlink()
    assert "synapse-cls" in target.read_text()


def test_existing_permissions_are_not_changed(menu: Integrations, engine: SynapseEngine, places: Places) -> None:
    engine.update_agent_policy(
        admin_agent_id="system_admin", target_agent_id="cursor", max_trust_bucket=TrustBucket.VERIFIED_AGENT, can_write=False
    )
    (places.home / ".cursor").mkdir(parents=True)
    menu.connect("cursor")
    policy = engine.get_agent_policy("cursor")
    assert policy is not None and not policy.can_write


def test_windows_locations(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HERMES_HOME", raising=False)
    places = Places(tmp_path, tmp_path / "Roaming", tmp_path / "Local", "win32")
    locate = {p.id: p.locate for p in PROGRAMS}
    assert locate["hermes"](places)[0] == tmp_path / "Local" / "hermes" / "config.yaml"
    assert locate["claude-desktop"](places)[0] == tmp_path / "Roaming" / "Claude" / "claude_desktop_config.json"
    store = tmp_path / "Local" / "Packages" / "Claude_pzs8sxrjxfjjc" / "LocalCache" / "Roaming" / "Claude"
    store.mkdir(parents=True)
    assert locate["claude-desktop"](places)[0] == store / "claude_desktop_config.json"
    data = tmp_path / "Local" / "Claude-Data" / "anthropicpbc.claude_abc"
    data.mkdir(parents=True)
    assert locate["claude-desktop"](places)[0] == data / "claude_desktop_config.json"
    old = _write(tmp_path / "Roaming" / "Claude" / "claude_desktop_config.json", "{}")
    os.utime(old, (1, 1))
    assert locate["claude-desktop"](places)[0] == old
    current = _write(data / "claude_desktop_config.json", "{}")
    assert locate["claude-desktop"](places)[0] == current
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "eigen"))
    assert locate["hermes"](places)[0] == tmp_path / "eigen" / "config.yaml"


def test_templates_are_complete_and_valid(menu: Integrations, engine: SynapseEngine) -> None:
    db = str(engine.storage.db_path)
    texts = {t["id"]: menu.template(t["id"])["text"] for t in menu.overview()["templates"]}
    assert json.loads(texts["json"])["mcpServers"]["synapse-cls"]["args"][-1] == db
    codex = tomllib.loads(texts["codex"])["mcp_servers"]["synapse-cls"]
    assert codex["args"][-1] == db and codex["env"]["SYNAPSE_MCP_AGENT_ID"] == "codex"
    assert texts["claude-code"].startswith("claude mcp add synapse-cls -s user -e ")
    assert "SYNAPSE_DATA_DIR=" in texts["command"]
    assert engine.get_agent_policy("codex") is not None


def test_connected_command_starts_a_working_mcp_server(menu: Integrations, places: Places) -> None:
    """Startet genau den Eintrag, mit der kargen Umgebung, die Hermes Unterprozessen gibt."""
    (places.home / ".cursor").mkdir(parents=True)
    menu.connect("cursor")
    path = places.home / ".cursor" / "mcp.json"
    entry = json.loads(path.read_text(encoding="utf-8"))["mcpServers"]["synapse-cls"]
    kept = {"PATH": os.environ["PATH"]}
    messages: list[dict[str, Any]] = [
        {
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        },
        {"method": "notifications/initialized"},
        {
            "id": 2,
            "method": "tools/call",
            "params": {"name": "remember", "arguments": {"text": "Der Drucker steht im Keller."}},
        },
    ]
    proc = subprocess.Popen(
        [entry["command"], *entry["args"]],
        env=kept | entry["env"],
        # Ohne SystemDrive legt das Store-Python im Arbeitsordner "%SystemDrive%\ProgramData\..." an (die EXE nicht).
        cwd=places.home,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    assert proc.stdin and proc.stdout
    try:
        for message in messages:
            proc.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
        proc.stdin.flush()
        answer = next(m for m in map(json.loads, proc.stdout) if m.get("id") == 2)
        assert not answer["result"].get("isError"), answer
        proc.stdin.close()
        proc.wait(timeout=30)
    finally:
        if proc.poll() is None:
            proc.kill()


def test_api_needs_token_and_this_computer(
    engine: SynapseEngine, places: Places, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module.Places, "current", classmethod(lambda cls: places))
    (places.home / ".cursor").mkdir(parents=True)
    app = create_app(engine, api_token="t" * 32)
    headers = {"Authorization": f"Bearer {'t' * 32}"}
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 5000)) as client:
        assert client.get("/api/integrations").status_code == 401
        assert client.post("/api/integrations", json={"id": "cursor", "action": "connect"}).status_code == 401
        client.headers.update(headers)
        assert client.get("/api/integrations").json()["programs"][0]["id"] == "antigravity"

        def post(program_id: str, action: str) -> int:
            return client.post("/api/integrations", json={"id": program_id, "action": action}).status_code

        assert post("cursor", "connect") == 200
        assert post("cursor", "disconnect") == 200
        assert post("cursor", "disconnect") == 409
        assert post("unbekannt", "connect") == 404
        assert post("cursor", "löschen") == 422
    with TestClient(app, base_url="http://127.0.0.1", client=("192.168.1.9", 5000), headers=headers) as client:
        assert client.get("/api/integrations").status_code == 403


def test_api_asks_before_switching_the_database(
    engine: SynapseEngine, places: Places, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(module.Places, "current", classmethod(lambda cls: places))
    real = tmp_path / "echt" / "synapse.db"
    _database(real, 1)
    menu = Integrations(engine, places=places)
    _write(places.home / ".cursor" / "mcp.json", json.dumps({"mcpServers": {"synapse-cls": _pointing_to(menu, real)}}))
    app = create_app(engine, api_token="t" * 32)
    with TestClient(
        app, base_url="http://127.0.0.1", client=("127.0.0.1", 5000), headers={"Authorization": f"Bearer {'t' * 32}"}
    ) as client:
        body = {"id": "cursor", "action": "connect"}
        answer = client.post("/api/integrations", json=body)
        assert answer.status_code == 409 and str(real) in answer.json()["detail"]
        assert client.post("/api/integrations", json=body | {"replace": str(real)}).status_code == 409
        confirmed = body | {"replace": str(real), "accept_empty": True}
        assert client.post("/api/integrations", json=confirmed).json()["state"] == "connected"

        _write(
            places.home / ".claude" / "settings.json",
            json.dumps({"hooks": {"SessionStart": [{"hooks": [_pointing_to(menu, real, mode="context")]}]}}),
        )
        assert client.post("/api/claude-context", json={"enabled": True}).status_code == 409
        confirmed_context = {"enabled": True, "replace": str(real), "accept_empty": True}
        assert client.post("/api/claude-context", json=confirmed_context).json()["state"] == "on"


def test_paths_come_from_the_open_database(engine: SynapseEngine) -> None:
    menu = Integrations(engine)
    assert menu._paths.db_path == engine.storage.db_path
    assert menu._paths.config_dir == resolve_runtime_paths().config_dir


def test_claude_code_reads_knowledge_at_session_start(
    menu: Integrations, places: Places, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    assert menu.overview()["claude_context"]["state"] == "missing"
    own = {"matcher": "startup", "hooks": [{"type": "command", "command": "mein-skript"}]}
    original = {"model": "opus", "hooks": {"SessionStart": [own], "Stop": []}}
    path = _write(places.home / ".claude" / "settings.json", json.dumps(original))
    assert menu.overview()["claude_context"]["state"] == "off"

    assert menu.set_claude_context(True)["state"] == "on"
    menu.set_claude_context(True)
    groups = json.loads(path.read_text(encoding="utf-8"))["hooks"]["SessionStart"]
    assert groups[0] == own and len(groups) == 2
    (hook,) = groups[1]["hooks"]
    assert hook["command"] == sys.executable and hook["args"][-4:-1] == ["--mode", "context", "--db-path"]

    assert menu.set_claude_context(False)["state"] == "off"
    assert json.loads(path.read_text(encoding="utf-8")) == original
    assert json.loads(_backups(path)[0].read_text(encoding="utf-8")) == original


def test_session_start_switch_to_an_empty_database_needs_two_confirmations(
    menu: Integrations, places: Places, tmp_path: Path
) -> None:
    real = tmp_path / "echt" / "synapse.db"
    _database(real, 2)
    hook = _pointing_to(menu, real, mode="context")
    path = _write(
        places.home / ".claude" / "settings.json",
        json.dumps({"hooks": {"SessionStart": [{"matcher": "startup", "hooks": [hook]}]}}),
    )
    context = menu.overview()["claude_context"]
    assert context["state"] == "other"
    assert (context["switch"]["current"]["notes"], context["switch"]["to_empty"]) == (2, True)
    with pytest.raises(IntegrationError, match="bestätigen"):
        menu.set_claude_context(True)
    with pytest.raises(IntegrationError, match="leer"):
        menu.set_claude_context(True, replace=str(real))
    assert not _backups(path)
    # Ausschalten fragt nicht: Es stellt nichts auf eine andere Datenbank um.
    assert menu.set_claude_context(False)["state"] == "off"
    _write(path, json.dumps({"hooks": {"SessionStart": [{"matcher": "startup", "hooks": [hook]}]}}))
    assert menu.set_claude_context(True, replace=str(real), accept_empty=True)["state"] == "on"


def test_claude_code_settings_with_an_unexpected_shape_stay(menu: Integrations, places: Places) -> None:
    path = _write(places.home / ".claude" / "settings.json", '{"hooks": {"SessionStart": "x"}}')
    assert menu.overview()["claude_context"]["state"] == "unreadable"
    with pytest.raises(IntegrationError, match="unerwarteten Aufbau"):
        menu.set_claude_context(True)
    assert path.read_text(encoding="utf-8") == '{"hooks": {"SessionStart": "x"}}'


def test_overview_tells_when_each_program_last_saved(menu: Integrations, engine: SynapseEngine) -> None:
    assert set(menu.overview()["last_saved"].values()) == {None}
    engine.encode_episode(agent_id="hermes", episode_id="hermes_abc", text="Aus MEMORY.md übernommen.")
    assert menu.overview()["last_saved"]["hermes"] is None
    before = int(time.time())
    engine.encode_episode(agent_id="hermes", text="Der Drucker steht im Keller.")
    saved = menu.overview()["last_saved"]
    assert before <= saved["hermes"] <= time.time() and saved["cursor"] is None
