from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from synapse_cls.api.app import create_app
from synapse_cls.bridges.coding_agent_md import extract_markdown_facts
from synapse_cls.core.engine import SynapseEngine
from synapse_cls.integrations import RULES_FILES, IntegrationError, Integrations, Places, RulesFile
from synapse_cls.mcp.server import _INSTRUCTIONS
from synapse_cls.memory_rules import RULES, rules_text, with_rules, without_rules


@pytest.fixture
def places(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Places:
    for name in ("HERMES_HOME", "CLAUDE_CONFIG_DIR", "CODEX_HOME"):
        monkeypatch.delenv(name, raising=False)
    home = tmp_path / "home"
    return Places(home, home / ".config", home / ".config", "linux")


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[SynapseEngine]:
    engine = SynapseEngine(tmp_path / "data" / "synapse.db")
    engine.initialize()
    yield engine
    engine.close()


@pytest.fixture
def menu(engine: SynapseEngine, places: Places) -> Integrations:
    return Integrations(engine, places=places)


def _install(places: Places, file: RulesFile, content: bytes | None) -> Path:
    path, marks = file.locate(places)
    if marks[0].suffix:
        marks[0].parent.mkdir(parents=True, exist_ok=True)
        marks[0].write_text("{}")
    else:
        marks[0].mkdir(parents=True, exist_ok=True)
    if content is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return path


def _state(menu: Integrations, file_id: str) -> str:
    return next(f["state"] for f in menu.overview()["rules"]["files"] if f["id"] == file_id)


OWN_TEXTS = ["# Meine Regeln\n\n- Kurz antworten\n", "# Regeln\r\n- Größe in cm\r\n", "\ufeff# Mit BOM\n"]


@pytest.mark.parametrize("own", OWN_TEXTS, ids=["lf", "crlf", "bom"])
@pytest.mark.parametrize("file", RULES_FILES, ids=lambda f: f.id)
def test_writing_and_removing_leaves_the_own_text_alone(
    menu: Integrations, places: Places, file: RulesFile, own: str
) -> None:
    path = _install(places, file, own.encode())
    assert _state(menu, file.id) == "off"

    changed = menu.set_rules(file.id, True)
    text = path.read_bytes().decode()
    assert changed["state"] == "on" and text.startswith(own)
    assert ("\r\n" in own) == ("\r\n" in text) and text.count("\n") - text.count("\r\n") in (0, text.count("\n"))
    assert all(rule in text for rule in RULES)
    assert Path(changed["backup"]).read_bytes() == own.encode()

    assert menu.set_rules(file.id, True)["backup"] is None
    assert path.read_bytes().decode() == text
    assert menu.set_rules(file.id, False)["state"] == "off"
    assert path.read_bytes() == own.encode()


def test_nothing_is_written_for_missing_programs(menu: Integrations, places: Places) -> None:
    assert {f["state"] for f in menu.overview()["rules"]["files"]} == {"missing"}
    for file in RULES_FILES:
        with pytest.raises(IntegrationError, match="nicht gefunden"):
            menu.set_rules(file.id, True)
    assert not places.home.exists()


def test_a_missing_file_is_created_except_for_hermes(menu: Integrations, places: Places) -> None:
    for file in RULES_FILES:
        path = _install(places, file, None)
        if file.must_exist:
            # Nur mit den Regeln darin verlöre Hermes seine eingebaute Rolle.
            with pytest.raises(IntegrationError, match="einmal starten"):
                menu.set_rules(file.id, True)
            assert not path.exists()
        else:
            assert menu.set_rules(file.id, True) == menu._describe_rules(file) | {"backup": None}
            assert rules_text() in path.read_text(encoding="utf-8")


def test_an_older_version_is_replaced_in_place(menu: Integrations, places: Places) -> None:
    file = RULES_FILES[0]
    path = _install(places, file, b"")
    path.write_text(with_rules("Oben\n").replace("call recall.", "alt.") + "Unten\n", encoding="utf-8")
    assert _state(menu, file.id) == "outdated"
    menu.set_rules(file.id, True)
    assert path.read_text(encoding="utf-8") == with_rules("Oben\n") + "Unten\n"


@pytest.mark.parametrize(
    "content",
    [b"<!-- SYNAPSE-REGELN:ANFANG -->\nText", with_rules(with_rules("")[:-1] + "x").encode() * 2, b"\xff\xfe\x00"],
    ids=["offen", "doppelt", "kein-utf8"],
)
def test_a_broken_file_stays_untouched(menu: Integrations, places: Places, content: bytes) -> None:
    path = _install(places, RULES_FILES[0], content)
    assert _state(menu, "claude-code") == "unreadable"
    with pytest.raises(IntegrationError):
        menu.set_rules("claude-code", True)
    assert path.read_bytes() == content


def test_rules_reach_mcp_and_do_not_come_back_as_facts() -> None:
    assert all(rule in _INSTRUCTIONS for rule in RULES)
    facts = extract_markdown_facts(with_rules("# Ich\n- Mag kurze Antworten\n"))
    assert [text for _, _, text in facts] == ["[Ich] Mag kurze Antworten"]
    assert without_rules("ohne Abschnitt") == "ohne Abschnitt"


def test_http(engine: SynapseEngine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cc"))
    (tmp_path / "cc").mkdir()
    with TestClient(create_app(engine), base_url="http://127.0.0.1", client=("127.0.0.1", 5000)) as client:
        answer = client.post("/api/memory-rules", json={"id": "claude-code", "enabled": True})
        assert answer.json()["state"] == "on"
        assert client.post("/api/memory-rules", json={"id": "nein", "enabled": True}).status_code == 404
    assert (tmp_path / "cc" / "CLAUDE.md").is_file()
