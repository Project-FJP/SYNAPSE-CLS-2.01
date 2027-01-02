"""Sicherung und Wiederherstellung der Notizen: täglich, vor Updates und auf Klick."""

from __future__ import annotations

import contextlib
import datetime as dt
import logging
import re
import shutil
import sqlite3
import tempfile
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

from synapse_cls.core.storage import SQLiteWALManager
from synapse_cls.ops import CURRENT_SCHEMA_VERSION, DATABASE_ID_KEY, create_online_backup

if TYPE_CHECKING:
    from synapse_cls.core.engine import SynapseEngine

logger = logging.getLogger(__name__)

KEEP_DAILY = 14
KEEP_OTHER = 5
_CHECK_EVERY_S = 3600.0
_NAME = re.compile(r"synapse-(?:(daily|update|restore)-)?\d{8}(?:T\d{6}Z(?:-\d+)?)?\.db")
# Rechte beschreiben, wer heute zugreifen darf, nicht den Wissensstand von damals.
_KEPT_TABLES = ("agent_policies", "scope_acls")


class BackupError(RuntimeError):
    """Eine Sicherung konnte nicht angelegt oder wiederhergestellt werden."""


class Backup(NamedTuple):
    path: Path
    kind: str
    created_at: float
    size: int


class Backups:
    def __init__(self, engine: SynapseEngine, folder: Path | None = None) -> None:
        self._engine = engine
        self.folder = folder or engine.storage.db_path.parent / "backups"
        self._lock = threading.Lock()
        self._error: str | None = None

    def list(self) -> list[Backup]:
        found = []
        for path in self.folder.glob("synapse-*.db"):
            match = _NAME.fullmatch(path.name)
            with contextlib.suppress(OSError):
                if match and path.is_file():
                    info = path.stat()
                    found.append(Backup(path, match[1] or "manual", info.st_mtime, info.st_size))
        return sorted(found, key=lambda b: (b.created_at, b.path.name), reverse=True)

    def status(self) -> dict[str, Any]:
        return {
            "folder": str(self.folder),
            "error": self._error,
            "backups": [
                {"name": b.path.name, "kind": b.kind, "created_at": b.created_at, "size_bytes": b.size, "notes": n}
                for b, n in ((b, count_notes(b.path)) for b in self.list())
            ],
        }

    def create(self, kind: str = "manual") -> Path:
        with self._lock:
            return self._create(kind)

    def create_daily(self) -> Path | None:
        """Legt höchstens eine Sicherung pro Tag an, auch wenn mehrere SYNAPSE-Prozesse laufen."""
        with self._lock:
            today = f"synapse-daily-{dt.date.today():%Y%m%d}.db"
            if (self.folder / today).exists():
                return None
            return self._create("daily", name=today)

    def _create(self, kind: str, name: str | None = None) -> Path:
        try:
            path = create_online_backup(
                self._engine.storage.db_path,
                self.folder,
                keep_last=KEEP_DAILY if kind == "daily" else KEEP_OTHER,
                kind=kind,
                name=name,
            )
        except (OSError, RuntimeError, sqlite3.Error) as exc:
            self._error = f"Sicherung fehlgeschlagen: {exc}"
            raise BackupError(self._error) from exc
        self._error = None
        return path

    def restore(self, name: str) -> None:
        """Ersetzt den Inhalt der Datenbank im laufenden Betrieb und sichert vorher den jetzigen Stand."""
        with self._lock:
            backup = next((b for b in self.list() if b.path.name == name), None)
            if backup is None:
                raise KeyError(name)
            with tempfile.TemporaryDirectory(prefix="synapse-restore-") as tmp:
                prepared = Path(tmp) / "synapse.db"
                try:
                    shutil.copyfile(backup.path, prepared)
                    self._prepare(prepared)
                    self._create("restore")
                    self._engine.storage.replace_content(prepared)
                except (OSError, RuntimeError, sqlite3.Error) as exc:
                    raise BackupError(f"Wiederherstellen fehlgeschlagen: {exc}") from exc
            self._engine.sync_if_stale()

    def _prepare(self, path: Path) -> None:
        """Prüft die Kopie, hebt sie auf den heutigen Aufbau und übernimmt die heutigen Rechte."""
        with contextlib.closing(sqlite3.connect(path)) as conn:
            if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise BackupError("Diese Sicherung ist beschädigt.")
            if conn.execute("PRAGMA user_version").fetchone()[0] > CURRENT_SCHEMA_VERSION:
                raise BackupError("Diese Sicherung stammt aus einer neueren Version von SYNAPSE.")
        manager = SQLiteWALManager(path, self._engine.config)
        try:
            manager.initialize()
        finally:
            manager.close()
        with (
            contextlib.closing(sqlite3.connect(path)) as conn,
            self._engine.storage.read_connection() as live,
        ):
            for table in _KEPT_TABLES:
                rows = live.execute(f"SELECT * FROM {table}").fetchall()
                columns = [str(c["name"]) for c in live.execute(f"PRAGMA table_info({table})")]
                conn.execute(f"DELETE FROM {table}")
                conn.executemany(
                    f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
                    [tuple(row) for row in rows],
                )
            # Sonst hielte der Obsidian-Abgleich seine eigenen Dateien für die einer fremden Installation.
            conn.executemany(
                "INSERT OR REPLACE INTO system_kv_state (key, value_json, updated_at) VALUES (?, ?, ?)",
                [
                    tuple(row)
                    for row in live.execute(
                        "SELECT key, value_json, updated_at FROM system_kv_state WHERE key = ?", (DATABASE_ID_KEY,)
                    )
                ],
            )
            conn.execute(f"PRAGMA user_version = {CURRENT_SCHEMA_VERSION}")
            conn.commit()


def count_notes(path: Path) -> int | None:
    """Zählt die aktiven Notizen einer Datenbankdatei, ohne etwas zu schreiben; None, wenn sie nicht lesbar ist."""
    # Ohne WAL-Datei steht alles in der Hauptdatei, und immutable legt keine Nebendateien an. Mit WAL-Datei ist die
    # Datenbank in Benutzung oder nicht sauber geschlossen: Dann gehören deren Seiten zum Stand.
    wal = path.with_name(f"{path.name}-wal")
    mode = "mode=ro" if wal.exists() else "mode=ro&immutable=1"
    try:
        with contextlib.closing(sqlite3.connect(f"{path.absolute().as_uri()}?{mode}", uri=True)) as conn:
            return int(conn.execute("SELECT COUNT(*) FROM episodic_traces WHERE status = 'ACTIVE'").fetchone()[0])
    except (sqlite3.Error, ValueError):
        return None


class DailyBackup:
    """Sichert beim Start und danach stündlich geprüft, solange SYNAPSE läuft."""

    def __init__(self, backups: Backups) -> None:
        self._backups = backups
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="daily-backup", daemon=True)

    def __enter__(self) -> DailyBackup:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stop.set()
        self._thread.join(timeout=30)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self._backups.create_daily()
            except BackupError as exc:
                # RATIONALE: Der Hintergrund-Thread hat keinen Aufrufer; die Oberfläche zeigt den Fehler aus status().
                logger.warning("%s", exc)
            self._stop.wait(_CHECK_EVERY_S)
