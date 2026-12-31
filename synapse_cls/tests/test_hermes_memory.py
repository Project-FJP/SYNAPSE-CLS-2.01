from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from synapse_cls.api.app import create_app
from synapse_cls.backups import Backups
from synapse_cls.core.engine import SynapseEngine
from synapse_cls.hermes_memory import HermesMemory


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[SynapseEngine]:
    engine = SynapseEngine(tmp_path / "synapse.db")
    engine.initialize()
    yield engine
    engine.close()


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    folder = tmp_path / "hermes" / "memories"
    folder.mkdir(parents=True)
    (folder / "MEMORY.md").write_bytes(
        "Der Medienserver läuft auf Port 8096.\r\n§\r\nSicherungen laufen nachts,\r\nsiehe § 5 der Hausordnung.\r\n".encode()
    )
    (folder / "USER.md").write_text("Bevorzugt kurze Antworten auf Deutsch.\n§\n", encoding="utf-8")
    return folder


def _notes(engine: SynapseEngine) -> dict[str, tuple[str, str]]:
    with engine.storage.read_connection() as conn:
        rows = conn.execute("SELECT raw_summary_ref, agent_id, tags_json FROM episodic_traces").fetchall()
    return {row[0].replace("\r\n", "\n"): (row[1], row[2]) for row in rows}


def test_every_section_becomes_one_note(engine: SynapseEngine, folder: Path) -> None:
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    memory = HermesMemory(engine, folder)
    assert (memory.status()["found"], memory.status()["new"]) == (3, 3)
    result = memory.import_new()
    assert (result["imported"], result["new"], result["problems"]) == (3, 0, [])
    notes = _notes(engine)
    assert "Sicherungen laufen nachts,\nsiehe § 5 der Hausordnung." in notes
    assert "profil" in notes["Bevorzugt kurze Antworten auf Deutsch."][1]
    assert "profil" not in notes["Der Medienserver läuft auf Port 8096."][1]
    assert {agent for agent, _ in notes.values()} == {"hermes"}
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == before


def test_a_second_import_adds_only_what_is_new(engine: SynapseEngine, folder: Path) -> None:
    memory = HermesMemory(engine, folder)
    memory.import_new()
    with engine.storage.read_connection() as conn:
        note_id = conn.execute(
            "SELECT episode_id FROM episodic_traces WHERE raw_summary_ref LIKE '%8096%'"
        ).fetchone()[0]
    engine.reconsolidate(agent_id="system_admin", target_episode_id=note_id, new_triples=[], new_text="Port ist 8097.")
    with (folder / "USER.md").open("a", encoding="utf-8") as handle:
        handle.write("Trinkt morgens Tee.")
    assert memory.import_new()["imported"] == 1
    assert len(_notes(engine)) == 4


def test_a_note_that_exists_already_is_not_doubled(engine: SynapseEngine, folder: Path) -> None:
    engine.encode_episode(agent_id="claude", text="bevorzugt kurze  Antworten auf Deutsch.")
    assert HermesMemory(engine, folder).status()["new"] == 2


def test_a_secret_is_reported_without_showing_it(engine: SynapseEngine, folder: Path) -> None:
    secret = "AKIA" + "IOSFODNN7EXAMPLQ"
    (folder / "USER.md").write_text(f"Zugang: {secret}", encoding="utf-8")
    result = HermesMemory(engine, folder).import_new()
    assert result["imported"] == 2 and "USER.md, Abschnitt 1" in result["problems"][0]
    assert secret not in str(result)


def test_without_hermes_there_is_nothing(engine: SynapseEngine, tmp_path: Path) -> None:
    status = HermesMemory(engine, tmp_path / "fehlt").status()
    assert (status["found"], status["new"], status["problems"]) == (0, 0, [])


def test_api_backs_up_before_the_import(
    engine: SynapseEngine, folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HERMES_HOME", str(folder.parent))
    backups = Backups(engine)
    app = create_app(engine, api_token="t" * 32, backups=backups)
    with TestClient(app, client=("127.0.0.1", 1), headers={"Authorization": f"Bearer {'t' * 32}"}) as client:
        assert client.get("/api/hermes-memory").json()["new"] == 3
        assert client.post("/api/hermes-memory").json()["imported"] == 3
    assert backups.status()["backups"][0]["notes"] == 0
