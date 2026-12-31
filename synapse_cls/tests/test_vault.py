from __future__ import annotations

import json
import os
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from synapse_cls import vault as module
from synapse_cls.api.app import create_app
from synapse_cls.backups import Backups
from synapse_cls.core.engine import SynapseEngine
from synapse_cls.models import SemanticTriple
from synapse_cls.ops import run_schema_migrations
from synapse_cls.vault import SETTINGS_FILE, BackgroundVaultSync, VaultSync, _only_process

TEXT = "Der Router im Keller nutzt die Adresse 10.0.0.1."


def _open(path: Path) -> SynapseEngine:
    engine = SynapseEngine(path)
    run_schema_migrations(engine.storage)
    engine.initialize()
    return engine


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[SynapseEngine]:
    engine = _open(tmp_path / "data" / "synapse.db")
    yield engine
    engine.close()


@pytest.fixture
def root(tmp_path: Path) -> Path:
    root = tmp_path / "Mein Vault"
    root.mkdir()
    return root


def _sync_for(engine: SynapseEngine, root: Path, config: Path) -> VaultSync:
    config.mkdir(exist_ok=True)
    (config / SETTINGS_FILE).write_text(json.dumps({"path": str(root)}), encoding="utf-8")
    return VaultSync(engine, config)


@pytest.fixture
def sync(engine: SynapseEngine, root: Path, tmp_path: Path) -> VaultSync:
    return _sync_for(engine, root, tmp_path / "config")


def _note(engine: SynapseEngine, text: str = TEXT, triples: list[SemanticTriple] | None = None) -> str:
    result = engine.encode_episode(agent_id="claude", text=text, triples=triples, tags=["heim netz"])
    assert result.episode_id
    return result.episode_id


def _run(sync: VaultSync) -> dict[str, object]:
    sync.run(settle_s=0)
    status = sync.status()
    assert status["error"] is None
    return status


def _files(root: Path) -> list[Path]:
    return sorted((root / "00_Synapse_Memory" / "notes").rglob("*.md"))


def _conflicts(root: Path) -> list[Path]:
    return sorted((root / "00_Synapse_Memory" / "conflicts").glob("*.md"))


def _edit(path: Path, old: str, new: str) -> None:
    content = path.read_text(encoding="utf-8")
    assert old in content
    path.write_text(content.replace(old, new), encoding="utf-8")


def _text(engine: SynapseEngine, note_id: str) -> str:
    with engine.storage.read_connection() as conn:
        row = conn.execute(
            "SELECT raw_summary_ref FROM episodic_traces WHERE episode_id = ?", (note_id,)
        ).fetchone()
    return str(row[0])


def test_every_note_becomes_a_readable_file(engine: SynapseEngine, sync: VaultSync, root: Path) -> None:
    note_id = _note(engine, triples=[SemanticTriple(subject="Router", predicate="STEHT_IN", object="Keller")])
    assert _run(sync)["written"] == 1

    (path,) = _files(root)
    content = path.read_text(encoding="utf-8")
    assert "Der Router im Keller" in path.name
    assert TEXT in content
    assert "- [[Router]] STEHT_IN [[Keller]]" in content
    assert note_id in content
    assert "heim-netz" in content


def test_a_second_run_writes_nothing(engine: SynapseEngine, sync: VaultSync, root: Path) -> None:
    _note(engine)
    _run(sync)
    before = _files(root)[0].stat().st_mtime_ns
    status = _run(sync)
    assert (status["written"], status["taken_over"]) == (0, 0)
    assert _files(root)[0].stat().st_mtime_ns == before


def test_an_edit_in_obsidian_changes_the_note(engine: SynapseEngine, sync: VaultSync, root: Path) -> None:
    kept = SemanticTriple(subject="Router", predicate="STEHT_IN", object="Keller")
    outdated = SemanticTriple(subject="Router", predicate="HAT_ADRESSE", object="10.0.0.1")
    note_id = _note(engine, triples=[kept, outdated])
    _run(sync)
    _edit(_files(root)[0], f"\n{TEXT}\n", f"\n{TEXT.replace('10.0.0.1', '10.0.0.9')}\n")

    assert _run(sync)["taken_over"] == 1
    assert "10.0.0.9" in _text(engine, note_id)
    content = _files(root)[0].read_text(encoding="utf-8")
    assert "STEHT_IN" in content
    assert "10.0.0.1." not in content and "HAT_ADRESSE" not in content
    assert _run(sync)["taken_over"] == 0


def test_a_fresh_edit_waits_until_typing_has_stopped(engine: SynapseEngine, sync: VaultSync, root: Path) -> None:
    note_id = _note(engine)
    _run(sync)
    path = _files(root)[0]
    _edit(path, f"\n{TEXT}\n", "\nDer Rou\n")
    sync.run()
    assert _text(engine, note_id) == TEXT
    assert "\nDer Rou\n" in path.read_text(encoding="utf-8")


def test_own_properties_and_file_names_survive(engine: SynapseEngine, sync: VaultSync, root: Path) -> None:
    _note(engine)
    _run(sync)
    path = _files(root)[0]
    moved = path.parent / "Technik" / "Mein Router.md"
    moved.parent.mkdir()
    path.rename(moved)
    _edit(moved, "agent: claude", "agent: claude\nstatus: wichtig  # meins")
    _edit(moved, f"\n{TEXT}\n", "\nDer Router steht jetzt im Flur.\n")
    _run(sync)
    assert _files(root) == [moved]
    assert "status: wichtig  # meins" in moved.read_text(encoding="utf-8")


def test_a_file_written_by_hand_becomes_a_note(engine: SynapseEngine, sync: VaultSync, root: Path) -> None:
    _run(sync)
    own = root / "00_Synapse_Memory" / "notes" / "Drucker.md"
    own.write_text("---\ntags: [büro]\n---\nDer Drucker im Büro braucht Toner von Kyocera.\n", encoding="utf-8")
    assert _run(sync)["imported"] == 1
    assert any("Kyocera" in str(e) for e in engine.list_recent_episodes(10))
    assert _files(root) == [own]
    assert "büro" in own.read_text(encoding="utf-8")
    status = _run(sync)
    assert (status["imported"], status["written"]) == (0, 0)


def test_changes_on_both_sides_keep_both(engine: SynapseEngine, sync: VaultSync, root: Path) -> None:
    note_id = _note(engine)
    _run(sync)
    _edit(_files(root)[0], f"\n{TEXT}\n", "\nMeine Fassung.\n")
    engine.reconsolidate(
        agent_id="system_admin", target_episode_id=note_id, new_triples=[], new_text="Fassung des Agenten."
    )
    status = _run(sync)
    assert status["conflicts"] == 1 and status["problems"]
    assert _text(engine, note_id) == "Fassung des Agenten."
    assert "Fassung des Agenten." in _files(root)[0].read_text(encoding="utf-8")
    assert _conflicts(root)[0].read_text(encoding="utf-8") == "Meine Fassung.\n"


def test_a_deleted_file_comes_back_and_the_note_stays(engine: SynapseEngine, sync: VaultSync, root: Path) -> None:
    note_id = _note(engine)
    _run(sync)
    _files(root)[0].unlink()
    assert _run(sync)["written"] == 1
    assert _text(engine, note_id) == TEXT


def test_a_forgotten_note_loses_its_file(engine: SynapseEngine, sync: VaultSync, root: Path) -> None:
    _note(engine)
    _run(sync)
    engine.unlearn_tag(agent_id="system_admin", tag="heim netz")
    assert _run(sync)["removed"] == 1
    assert _files(root) == [] and _conflicts(root) == []


def test_a_broken_header_is_reported_and_left_alone(engine: SynapseEngine, sync: VaultSync, root: Path) -> None:
    _note(engine)
    _run(sync)
    path = _files(root)[0]
    moved = path.with_name("Umbenannt.md")
    path.rename(moved)
    _edit(moved, "agent: claude", "agent: [claude")
    broken = moved.read_text(encoding="utf-8")
    assert "YAML" in str(_run(sync)["problems"])
    assert _files(root) == [moved]
    assert moved.read_text(encoding="utf-8") == broken


def test_secrets_do_not_get_in(engine: SynapseEngine, sync: VaultSync, root: Path) -> None:
    _run(sync)
    own = root / "00_Synapse_Memory" / "notes" / "Zugang.md"
    secret = "AKIA" + "IOSFODNN7EXAMPLQ"
    own.write_text(f"Der Schlüssel lautet {secret}", encoding="utf-8")
    status = _run(sync)
    assert status["imported"] == 0 and "Passwort" in str(status["problems"])
    assert secret not in str(status["problems"])
    assert own.read_text(encoding="utf-8").endswith(secret)


def test_restoring_an_old_backup_does_not_undo_itself(
    engine: SynapseEngine, sync: VaultSync, root: Path
) -> None:
    note_id = _note(engine)
    backups = Backups(engine)
    backups.create()  # Vor dem ersten Abgleich, also noch ohne Kennung der Datenbank.
    name = backups.status()["backups"][0]["name"]
    _run(sync)
    engine.reconsolidate(agent_id="system_admin", target_episode_id=note_id, new_triples=[], new_text="Neuer Stand.")
    own = root / "00_Synapse_Memory" / "notes" / "Eigene.md"
    own.write_text("Der Drucker im Büro braucht Toner von Kyocera.", encoding="utf-8")
    _run(sync)

    backups.restore(name)
    status = _run(sync)
    assert _text(engine, note_id) == TEXT
    assert status["taken_over"] == 0 and status["foreign"] == 0
    assert TEXT in _files(root)[0].read_text(encoding="utf-8")
    # Selbst Geschriebenes verschwindet nie ganz.
    assert "Kyocera" in _conflicts(root)[0].read_text(encoding="utf-8")


def test_two_installations_leave_each_other_alone(
    engine: SynapseEngine, sync: VaultSync, root: Path, tmp_path: Path
) -> None:
    _note(engine)
    _run(sync)
    other = _open(tmp_path / "other" / "synapse.db")
    try:
        other_sync = _sync_for(other, root, tmp_path / "other-config")
        status = _run(other_sync)
        assert (status["foreign"], status["removed"], status["imported"]) == (1, 0, 0)
    finally:
        other.close()
    assert len(_files(root)) == 1


def test_an_unreachable_vault_is_not_created(engine: SynapseEngine, sync: VaultSync, root: Path) -> None:
    _note(engine)
    root.rmdir()
    sync.run()
    assert "nicht erreichbar" in str(sync.status()["error"])
    assert not root.exists()


def test_an_existing_synapse_folder_is_used(engine: SynapseEngine, sync: VaultSync, root: Path) -> None:
    existing = root / "SYNAPSE-CLS" / "00_Synapse_Memory"
    existing.mkdir(parents=True)
    _note(engine)
    _run(sync)
    assert len(list((existing / "notes").glob("*.md"))) == 1
    assert not (root / "00_Synapse_Memory").exists()


def test_a_failed_write_does_not_bring_back_the_old_text(
    engine: SynapseEngine, sync: VaultSync, monkeypatch: pytest.MonkeyPatch
) -> None:
    note_id = _note(engine)
    _run(sync)
    engine.reconsolidate(agent_id="system_admin", target_episode_id=note_id, new_triples=[], new_text="Neuer Stand.")
    with monkeypatch.context() as patch:

        def full(*_args: object) -> None:
            raise OSError("Datenträger voll")

        patch.setattr(module, "_atomic_write_text", full)
        sync.run(settle_s=0)
        assert "Datenträger voll" in str(sync.status()["error"])
    _run(sync)
    assert _text(engine, note_id) == "Neuer Stand."


def test_only_one_process_syncs(engine: SynapseEngine, sync: VaultSync, root: Path, tmp_path: Path) -> None:
    _note(engine)
    with _only_process(tmp_path / "config") as mine:
        assert mine
        sync.run(settle_s=0)
    assert _files(root) == []
    _run(sync)
    assert len(_files(root)) == 1


def test_the_background_sync_follows_the_choice(engine: SynapseEngine, sync: VaultSync, root: Path) -> None:
    _note(engine)
    with BackgroundVaultSync(sync):
        deadline = time.monotonic() + 10
        while not _files(root) and time.monotonic() < deadline:
            time.sleep(0.02)
    assert len(_files(root)) == 1


def test_api_offers_only_known_vaults(
    engine: SynapseEngine, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "known_vaults", lambda: [root])
    monkeypatch.delenv("SYNAPSE_VAULT_DIR", raising=False)
    _note(engine)
    backups = Backups(engine)
    app = create_app(engine, api_token="t" * 32, backups=backups, vault=VaultSync(engine, tmp_path / "config"))
    with TestClient(app, client=("127.0.0.1", 1), headers={"Authorization": f"Bearer {'t' * 32}"}) as client:
        assert client.get("/api/vault").json()["vaults"] == [str(root)]
        denied = client.post("/api/vault", json={"action": "connect", "path": str(tmp_path)})
        assert denied.status_code == 409
        assert not (tmp_path / "00_Synapse_Memory").exists()
        assert not backups.status()["backups"]

        connected = client.post("/api/vault", json={"action": "connect", "path": str(root)}).json()
        assert (connected["path"], connected["written"], connected["error"]) == (str(root), 1, None)
        assert backups.status()["backups"]

        assert client.post("/api/vault", json={"action": "disconnect"}).json()["path"] is None
        assert len(_files(root)) == 1
        assert client.get("/api/vault", headers={"Authorization": ""}).status_code == 401


def test_known_vaults_come_from_obsidian(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module.sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert module.known_vaults() == []
    (tmp_path / "obsidian").mkdir()
    listing = {"vaults": {"a1": {"path": str(tmp_path / "Wissen"), "ts": 1, "open": True}}}
    (tmp_path / "obsidian" / "obsidian.json").write_text(json.dumps(listing), encoding="utf-8")
    assert module.known_vaults() == [tmp_path / "Wissen"]


def test_a_link_out_of_the_vault_is_refused(engine: SynapseEngine, sync: VaultSync, root: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        os.symlink(outside, root / "00_Synapse_Memory", target_is_directory=True)
    except OSError:
        pytest.skip("Symlinks sind hier nicht erlaubt.")
    _note(engine)
    sync.run(settle_s=0)
    assert "aus dem Vault heraus" in str(sync.status()["error"])
    assert not list(outside.iterdir())
