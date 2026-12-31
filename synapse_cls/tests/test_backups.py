from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from synapse_cls import backups as module
from synapse_cls.api.app import create_app
from synapse_cls.backups import BackupError, Backups, DailyBackup
from synapse_cls.core import storage as storage_module
from synapse_cls.core.engine import SynapseEngine
from synapse_cls.models import TrustBucket
from synapse_cls.ops import CURRENT_SCHEMA_VERSION, run_schema_migrations


def _open(path: Path) -> SynapseEngine:
    engine = SynapseEngine(path)
    run_schema_migrations(engine.storage)
    engine.initialize()
    return engine


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[SynapseEngine]:
    engine = _open(tmp_path / "synapse.db")
    yield engine
    engine.close()


@pytest.fixture
def backups(engine: SynapseEngine) -> Backups:
    return Backups(engine)


def _note(engine: SynapseEngine, text: str) -> None:
    engine.encode_episode(agent_id="claude", text=text, symbols=[], tags=[])


def _knows(engine: SynapseEngine, word: str) -> bool:
    engine.sync_if_stale()
    return any(word in str(e) for e in engine.list_recent_episodes(100))


def _finds(engine: SynapseEngine, word: str) -> bool:
    engine.sync_if_stale()
    return word in engine.recall(query_text=f"Was ist mit {word}?").model_dump_json()


def test_restore_brings_back_notes_and_saves_the_present(engine: SynapseEngine, backups: Backups) -> None:
    _note(engine, "Der Drucker steht im Keller.")
    old = backups.create()
    _note(engine, "Der Scanner steht im Flur.")
    backups.restore(old.name)
    assert _knows(engine, "Drucker") and not _knows(engine, "Scanner")
    assert _finds(engine, "Drucker")
    safety = next(b for b in backups.list() if b.kind == "restore")
    backups.restore(safety.path.name)
    assert _knows(engine, "Scanner") and _finds(engine, "Scanner")
    _note(engine, "Danach laesst sich weiter merken.")
    assert _knows(engine, "Danach")


def test_other_open_engine_follows_the_restore(engine: SynapseEngine, backups: Backups, tmp_path: Path) -> None:
    _note(engine, "Der Drucker steht im Keller.")
    old = backups.create()
    other = _open(tmp_path / "synapse.db")
    try:
        _note(other, "Der Scanner steht im Flur.")
        backups.restore(old.name)
        assert _knows(other, "Drucker") and not _knows(other, "Scanner")
        _note(other, "Der Router steht im Regal.")
        assert _knows(engine, "Router")
    finally:
        other.close()
    with sqlite3.connect(tmp_path / "synapse.db") as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    conn.close()


def test_restore_reaches_a_running_process(engine: SynapseEngine, backups: Backups, tmp_path: Path) -> None:
    """Hermes hält die Datenbank in einem eigenen Prozess offen; unter Windows wäre die Datei damit gesperrt."""
    _note(engine, "Der Drucker steht im Keller.")
    old = backups.create()
    _note(engine, "Der Scanner steht im Flur.")
    code = (
        "import sys\n"
        "from synapse_cls.core.engine import SynapseEngine\n"
        "e = SynapseEngine(sys.argv[1]); e.initialize()\n"
        "print(len(e.list_recent_episodes(9)), flush=True); sys.stdin.readline()\n"
        "e.ensure_ready(); print(len(e.list_recent_episodes(9)), flush=True); e.close()\n"
    )
    with subprocess.Popen(
        [sys.executable, "-c", code, str(tmp_path / "synapse.db")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as proc:
        assert proc.stdin and proc.stdout
        assert proc.stdout.readline().strip() == "2"
        backups.restore(old.name)
        proc.stdin.write("\n")
        proc.stdin.flush()
        assert proc.stdout.readline().strip() == "1"


def test_restore_keeps_todays_permissions(engine: SynapseEngine, backups: Backups) -> None:
    old = backups.create()
    engine.update_agent_policy(
        admin_agent_id="system_admin", target_agent_id="codex", max_trust_bucket=TrustBucket.VERIFIED_AGENT, can_write=True
    )
    engine.update_agent_policy(
        admin_agent_id="system_admin", target_agent_id="hermes", max_trust_bucket=TrustBucket.VERIFIED_AGENT, can_write=False
    )
    backups.restore(old.name)
    codex, hermes = engine.get_agent_policy("codex"), engine.get_agent_policy("hermes")
    assert codex is not None and codex.can_write
    assert hermes is not None and not hermes.can_write


def test_backup_of_an_older_layout_is_raised_first(engine: SynapseEngine, backups: Backups) -> None:
    _note(engine, "Der Drucker steht im Keller.")
    old = backups.create()
    with sqlite3.connect(old) as conn:
        conn.execute("DROP TABLE episode_fts")
        conn.execute("DROP TABLE episode_fts_ids")
        conn.execute("PRAGMA user_version = 7")
    conn.close()
    backups.restore(old.name)
    assert _finds(engine, "Drucker")
    with engine.storage.read_connection() as live:
        assert live.execute("PRAGMA user_version").fetchone()[0] == CURRENT_SCHEMA_VERSION


def test_unusable_backups_change_nothing(engine: SynapseEngine, backups: Backups) -> None:
    _note(engine, "Der Drucker steht im Keller.")
    newer = backups.create()
    with sqlite3.connect(newer) as conn:
        conn.execute("PRAGMA user_version = 999")
    conn.close()
    broken = backups.folder / "synapse-20200101T000000Z.db"
    broken.write_bytes(b"kein sqlite" * 500)
    for name in (newer.name, broken.name):
        with pytest.raises(BackupError):
            backups.restore(name)
    outside = backups.folder.parent / "synapse-20200101T000000Z.db"
    outside.write_bytes(newer.read_bytes())
    for name in ("../synapse-20200101T000000Z.db", str(outside), "synapse.db", ""):
        with pytest.raises(KeyError):
            backups.restore(name)
    assert _knows(engine, "Drucker")
    assert [b.kind for b in backups.list()] == ["manual", "manual"]
    assert next(b for b in backups.status()["backups"] if b["name"] == broken.name)["notes"] is None


def test_restore_gives_up_while_another_program_writes(
    engine: SynapseEngine, backups: Backups, monkeypatch: pytest.MonkeyPatch
) -> None:
    _note(engine, "Der Drucker steht im Keller.")
    old = backups.create()
    monkeypatch.setattr(storage_module, "_REPLACE_TIMEOUT_S", 0.5)
    blocker = sqlite3.connect(engine.storage.db_path, isolation_level=None)
    blocker.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(BackupError, match="belegt"):
            backups.restore(old.name)
    finally:
        blocker.execute("ROLLBACK")
        blocker.close()
    assert _knows(engine, "Drucker")


def test_daily_backup_runs_once_a_day_and_kinds_do_not_displace_each_other(
    backups: Backups, monkeypatch: pytest.MonkeyPatch
) -> None:
    for day in range(1, 21):
        path = backups.folder / f"synapse-daily-202001{day:02d}.db"
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"")
        os.utime(path, (day, day))
    assert backups.create_daily() is not None
    assert backups.create_daily() is None
    for _ in range(7):
        backups.create()
    backups.create("update")
    kinds = [b.kind for b in backups.list()]
    assert (kinds.count("daily"), kinds.count("manual"), kinds.count("update")) == (14, 5, 1)


def test_failed_backup_is_reported_and_removes_nothing(
    backups: Backups, monkeypatch: pytest.MonkeyPatch
) -> None:
    kept = backups.create()

    def fail(*_args: object, **_kw: object) -> Path:
        raise OSError("Datenträger voll")

    monkeypatch.setattr(module, "create_online_backup", fail)
    with DailyBackup(backups):
        deadline = time.monotonic() + 10
        while backups.status()["error"] is None and time.monotonic() < deadline:
            time.sleep(0.02)
    assert "Datenträger voll" in backups.status()["error"]
    assert kept.exists()


def test_daily_backup_starts_and_stops_with_the_process(backups: Backups) -> None:
    before = threading.active_count()
    with DailyBackup(backups):
        deadline = time.monotonic() + 10
        while not backups.list() and time.monotonic() < deadline:
            time.sleep(0.02)
    assert [b.kind for b in backups.list()] == ["daily"]
    assert threading.active_count() == before


def test_listing_leaves_no_files_behind(engine: SynapseEngine, backups: Backups) -> None:
    _note(engine, "Der Drucker steht im Keller.")
    path = backups.create()
    assert backups.status()["backups"][0]["notes"] == 1
    assert list(backups.folder.iterdir()) == [path]


def test_api(engine: SynapseEngine) -> None:
    app = create_app(engine, api_token="t" * 32)
    headers = {"Authorization": f"Bearer {'t' * 32}"}
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 5000)) as client:
        assert client.get("/api/backups").status_code == 401
        assert client.post("/api/backups", json={"action": "create"}).status_code == 401
        client.headers.update(headers)
        name = client.post("/api/backups", json={"action": "create"}).json()["backups"][0]["name"]
        _note(engine, "Der Scanner steht im Flur.")
        assert client.post("/api/backups", json={"action": "restore", "name": name}).status_code == 200
        assert not _knows(engine, "Scanner")
        assert client.post("/api/backups", json={"action": "restore", "name": "../x"}).status_code == 404
    with TestClient(app, base_url="http://127.0.0.1", client=("192.168.1.9", 5000), headers=headers) as client:
        assert client.post("/api/backups", json={"action": "create"}).status_code == 403
