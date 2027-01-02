"""Obsidian-Vault: jede Notiz als lesbare Datei, Änderungen dort kommen in SYNAPSE an.

Der Abgleich merkt sich seinen Stand in den Dateien selbst (`synapse_hash`), nicht in der Datenbank. Sonst sähe nach
dem Wiederherstellen einer Sicherung jede inzwischen geschriebene Datei wie eine Änderung durch den Menschen aus.
"""

from __future__ import annotations

import contextlib
import copy
import datetime as dt
import hashlib
import io
import json
import logging
import os
import re
import secrets
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any, NamedTuple

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from synapse_cls.core.errors import GovernanceDeniedError, SecretDetectedError
from synapse_cls.models import SemanticTriple
from synapse_cls.ops import DATABASE_ID_KEY, _atomic_write_text, find_memory_dir

if TYPE_CHECKING:
    from synapse_cls.core.engine import SynapseEngine

logger = logging.getLogger(__name__)

NOTES_DIRNAME = "notes"
CONFLICTS_DIRNAME = "conflicts"
SETTINGS_FILE = "vault.json"
_LOCK_FILE = "vault.lock"
_AGENT = "system_admin"
_IMPORT_TAG = "bridge:obsidian"
_FACTS_MARK = "%% SYNAPSE: Ab hier automatisch erzeugt, Änderungen gehen verloren. %%"
_INTERVAL_S = 20.0
_SETTLE_S = 20.0  # Obsidian speichert beim Tippen laufend; halbe Sätze sollen nicht ankommen.
_MAX_NOTE_BYTES = 256 * 1024
_UNSAFE = re.compile(r'[\\/:*?"<>|#^\[\]\x00-\x1f]+')


class VaultError(RuntimeError):
    """Der Vault ist nicht erreichbar oder nicht erlaubt."""


class _Note(NamedTuple):
    """Eine Notiz, wie sie in der Datenbank steht."""

    id: str
    text: str
    agent: str
    created: str
    tags: list[str]
    triples: list[dict[str, Any]]


class _File(NamedTuple):
    """Eine Notiz, wie sie im Vault steht."""

    path: Path
    meta: dict[str, Any]
    text: str
    raw: str
    stamp: tuple[int, int]
    settled: bool

    @property
    def id(self) -> str:
        return str(self.meta.get("synapse_id") or "")

    @property
    def edited(self) -> bool:
        return _hash(self.text) != self.meta.get("synapse_hash")


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _clean(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


def _yaml() -> YAML:
    yaml = YAML()
    yaml.allow_unicode = True
    yaml.width = 1 << 20
    return yaml


def _split(raw: str) -> tuple[dict[str, Any] | None, str]:
    """Trennt Kopf und Text; None als Kopf heißt, dass er sich nicht lesen lässt."""
    head = re.match(r"---\n(.*?)(?:\n|^)---[ \t]*(?:\n|$)", raw, re.DOTALL | re.MULTILINE)
    meta: dict[str, Any] | None = {}
    if head:
        try:
            loaded = _yaml().load(head[1])
            meta = loaded if isinstance(loaded, dict) else ({} if loaded is None else None)
        except YAMLError:
            meta = None
        raw = raw[head.end() :]
    return meta, _clean(raw.rpartition(_FACTS_MARK)[0] if _FACTS_MARK in raw else raw)


def _link(value: str) -> str:
    """Verlinkt Begriffe, damit Notizen über dasselbe Thema im Graphen verbunden sind."""
    value = " ".join(value.split())
    return value if len(value) > 60 or _UNSAFE.search(value) else f"[[{value}]]"


def _render(note: _Note, database_id: str, meta: dict[str, Any] | None = None) -> str:
    # Eigene Felder des Menschen im Kopf bleiben stehen.
    meta = {} if meta is None else copy.deepcopy(meta)
    meta["synapse_id"] = note.id
    meta["synapse_db"] = database_id
    meta["synapse_hash"] = _hash(note.text)
    meta["agent"] = note.agent
    meta["created"] = note.created
    if note.tags and "tags" not in meta:
        # Obsidian erlaubt in Tags weder Leerzeichen noch Doppelpunkte.
        meta["tags"] = [re.sub(r"[^\w/-]+", "-", tag) for tag in note.tags]
    head = io.StringIO()
    _yaml().dump(meta, head)
    facts = [f"- {_link(t['subject'])} {t['predicate']} {_link(t['object'])}" for t in note.triples]
    tail = ["", _FACTS_MARK, "", "## Fakten", "", *facts] if facts or _FACTS_MARK in note.text else []
    return "\n".join(["---", head.getvalue().rstrip("\n"), "---", "", note.text, *tail, ""])


def _file_name(note: _Note) -> str:
    title = _UNSAFE.sub(" ", note.text.splitlines()[0] if note.text else "Notiz")
    title = " ".join(title.split())[:60].strip(" .") or "Notiz"
    # Der Hash im Namen hält gleichlautende Notizen auseinander.
    return f"{note.created[:10]} {title} ({_hash(note.id)[:6]}).md"


def known_vaults() -> list[Path]:
    """Vaults, die Obsidian auf diesem Rechner schon einmal geöffnet hat."""
    home = Path.home()
    if sys.platform == "win32":
        folder = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        folder = home / "Library" / "Application Support"
    else:
        folder = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    try:
        entries = json.loads((folder / "obsidian" / "obsidian.json").read_text(encoding="utf-8"))["vaults"].values()
        return sorted({Path(str(entry["path"])) for entry in entries})
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []


class VaultSync:
    def __init__(self, engine: SynapseEngine, config_dir: Path) -> None:
        self._engine = engine
        self._config_dir = config_dir
        self._lock = threading.Lock()
        self._cache: dict[Path, _File] = {}
        self._last: dict[str, Any] = {}
        self._error: str | None = None
        self._problems: list[str] = []

    @property
    def root(self) -> Path | None:
        """Liest die Wahl jedes Mal neu, weil sie für alle SYNAPSE-Prozesse gilt."""
        try:
            chosen = json.loads((self._config_dir / SETTINGS_FILE).read_text(encoding="utf-8"))["path"]
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return Path(chosen) if isinstance(chosen, str) and chosen else None

    def status(self) -> dict[str, Any]:
        root = self.root
        offered = {*known_vaults(), *([root] if root else [])}
        configured = os.environ.get("SYNAPSE_VAULT_DIR", "").strip()
        if configured:
            offered.add(Path(configured))
        return {
            "vaults": [str(path) for path in sorted(offered)],
            "path": str(root) if root else None,
            "folder": str(find_memory_dir(root) / NOTES_DIRNAME) if root and root.is_dir() else None,
            "error": self._error,
            "problems": self._problems,
            **self._last,
        }

    def connect(self, path: str, before: Callable[[], object]) -> None:
        """`before` läuft nach der Prüfung und bevor irgendein Prozess den Vault anfasst."""
        # Nur Angebotenes: Die Oberfläche soll nicht in beliebige Ordner schreiben können.
        if path not in self.status()["vaults"]:
            raise VaultError("Diesen Vault kennt Obsidian auf diesem Rechner nicht.")
        if not Path(path).is_dir():
            raise VaultError("Der Ordner dieses Vaults ist nicht erreichbar.")
        before()
        self._config_dir.mkdir(parents=True, exist_ok=True)
        _atomic_write_text(self._config_dir / SETTINGS_FILE, json.dumps({"path": path}, ensure_ascii=False))

    def disconnect(self) -> None:
        (self._config_dir / SETTINGS_FILE).unlink(missing_ok=True)
        self._last, self._error, self._problems = {}, None, []

    def run(self, *, settle_s: float = _SETTLE_S) -> None:
        """Ein vollständiger Abgleich; Fehler stehen danach in status()."""
        root = self.root
        if root is None:
            return
        with self._lock, _only_process(self._config_dir) as mine:
            if not mine:
                return
            self._problems = []
            try:
                self._last = self._run(root, settle_s)
                self._error = None
            except Exception as exc:
                # RATIONALE: Der Hintergrund-Thread hat keinen Aufrufer; die Oberfläche zeigt den Fehler aus status().
                logger.warning("Obsidian-Abgleich fehlgeschlagen: %s", exc)
                self._error = f"Abgleich fehlgeschlagen: {exc}"

    def _run(self, root: Path, settle_s: float) -> dict[str, Any]:
        # Nie anlegen: Ein abgezogenes Laufwerk sähe sonst wie ein leerer Vault aus.
        if not root.is_dir():
            raise VaultError(f"Der Vault {root} ist nicht erreichbar.")
        folder = find_memory_dir(root) / NOTES_DIRNAME
        if not folder.resolve().is_relative_to(root.resolve()):
            raise VaultError("Der Notizordner zeigt aus dem Vault heraus.")
        folder.mkdir(parents=True, exist_ok=True)
        self._engine.ensure_ready()
        database_id = self._database_id()
        counts = {"written": 0, "taken_over": 0, "imported": 0, "conflicts": 0, "removed": 0, "foreign": 0}

        known_ids = self._notes().keys()
        files: dict[str, _File] = {}
        for file in self._read_files(folder, settle_s):
            if not file.id:
                if file.text and file.settled:
                    self._import(file, database_id, counts)
            elif file.meta.get("synapse_db") != database_id and file.id not in known_ids:
                counts["foreign"] += 1
            elif file.id in files:
                self._problems.append(f"{file.path.name}: Doppelte Datei zu derselben Notiz.")
            else:
                files[file.id] = file

        # Erst nach dem Einlesen, damit gerade übernommene Dateien schon als Notiz bekannt sind.
        notes = self._notes()
        for note in notes.values():
            file = files.get(note.id)
            if file is None:
                target = folder / _file_name(note)
                if note.id not in self._imported_now | self._unreadable and not target.exists():
                    _atomic_write_text(target, _render(note, database_id))
                    counts["written"] += 1
            elif file.edited:
                if file.settled:
                    self._take_over(note, file, database_id, folder, counts)
            else:
                wanted = _render(note, database_id, file.meta)
                if wanted != file.raw and self._rewrite(file, wanted):
                    counts["written"] += 1
        for file in files.values():
            if file.id not in notes and file.settled:
                if file.edited or file.meta.get("synapse_origin") == "obsidian":
                    self._keep_aside(file, folder, "Die Notiz wurde in SYNAPSE gelöscht oder korrigiert")
                    counts["conflicts"] += 1
                file.path.unlink(missing_ok=True)
                counts["removed"] += 1
        return {"notes": len(notes), "synced_at": time.time(), **counts}

    def _read_files(self, folder: Path, settle_s: float) -> list[_File]:
        self._imported_now: set[str] = set()
        self._unreadable: set[str] = set()
        found: list[_File] = []
        cache: dict[Path, _File] = {}
        for path in sorted(folder.rglob("*.md")):
            if any(part.startswith(".") for part in path.relative_to(folder).parts) or path.is_symlink():
                continue
            info = path.stat()
            stamp = (info.st_mtime_ns, info.st_size)
            settled = time.time() - info.st_mtime >= settle_s
            known = self._cache.get(path)
            if known and known.stamp == stamp:
                file = known._replace(settled=settled)
            else:
                data = path.read_bytes()
                try:
                    if len(data) > _MAX_NOTE_BYTES:
                        raise VaultError("Die Datei ist zu groß.")
                    raw = data.decode("utf-8-sig").replace("\r\n", "\n")
                    meta, text = _split(raw)
                    if meta is None:
                        raise VaultError("Der Kopf der Datei ist kein gültiges YAML.")
                except (UnicodeDecodeError, VaultError) as exc:
                    reason = "Die Datei ist kein UTF-8-Text." if isinstance(exc, UnicodeDecodeError) else exc
                    self._problems.append(f"{path.name}: {reason}")
                    # Die Notiz hat ihre Datei; eine zweite daneben oder darüber wäre falsch.
                    if owner := re.search(rb"^synapse_id:\s*(\S+)", data, re.MULTILINE):
                        self._unreadable.add(owner[1].decode("utf-8", "replace"))
                    continue
                file = _File(path, meta, text, raw, stamp, settled)
            cache[path] = file
            found.append(file)
        self._cache = cache
        return found

    def _notes(self) -> dict[str, _Note]:
        with self._engine.storage.read_connection() as conn:
            rows = conn.execute(
                """
                SELECT episode_id, raw_summary_ref, canonical_triples, tags_json, agent_id, created_at
                FROM episodic_traces
                WHERE tenant_id = 'default' AND project_id = 'default' AND status = 'ACTIVE'
                  AND superseded_at_iso IS NULL AND soft_deleted_at_iso IS NULL AND (expires_at_iso IS NULL OR expires_at_iso > ?)
                ORDER BY created_at
                """,
                (self._engine.now_iso(),),
            ).fetchall()
        notes = {}
        for row in rows:
            triples = json.loads(row["canonical_triples"] or "[]")
            text = _clean(row["raw_summary_ref"] or "") or "\n".join(
                f"{t['subject']} {t['predicate']} {t['object']}" for t in triples
            )
            created = dt.datetime.fromtimestamp(int(row["created_at"]), dt.UTC)
            notes[str(row["episode_id"])] = _Note(
                str(row["episode_id"]),
                text,
                str(row["agent_id"]),
                f"{created:%Y-%m-%dT%H:%M:%SZ}",
                [str(tag) for tag in json.loads(row["tags_json"] or "[]")],
                triples,
            )
        return notes

    def _import(self, file: _File, database_id: str, counts: dict[str, int]) -> None:
        tags = file.meta.get("tags") or []
        try:
            result = self._engine.encode_episode(
                agent_id=_AGENT,
                text=file.text,
                tags=[_IMPORT_TAG, *([tags] if isinstance(tags, str) else [str(tag) for tag in tags])],
            )
        except SecretDetectedError:
            self._problems.append(f"{file.path.name}: Enthält ein Passwort oder einen Schlüssel, nicht übernommen.")
            return
        except GovernanceDeniedError as exc:
            self._problems.append(f"{file.path.name}: Nicht übernommen: {exc}")
            return
        if not result.accepted or not result.episode_id:
            self._problems.append(f"{file.path.name}: Steht sinngemäß schon in SYNAPSE, nicht übernommen.")
            return
        self._imported_now.add(result.episode_id)
        meta = {**file.meta, "synapse_origin": "obsidian"}
        self._rewrite(file, _render(self._notes()[result.episode_id], database_id, meta))
        counts["imported"] += 1

    def _take_over(
        self, note: _Note, file: _File, database_id: str, folder: Path, counts: dict[str, int]
    ) -> None:
        if _hash(note.text) != file.meta.get("synapse_hash"):
            # Beide Seiten geändert: SYNAPSE behält seinen Stand, die Fassung des Menschen bleibt daneben liegen.
            self._keep_aside(file, folder, "In beiden geändert")
            self._rewrite(file, _render(note, database_id, file.meta))
            counts["conflicts"] += 1
            return
        if not file.text:
            self._problems.append(f"{file.path.name}: Die Datei ist leer, die Notiz bleibt in SYNAPSE erhalten.")
            return
        try:
            self._engine.reconsolidate(
                agent_id=_AGENT,
                target_episode_id=note.id,
                new_triples=self._facts_after_edit(note, file.text),
                new_text=file.text,
            )
        except SecretDetectedError:
            self._problems.append(f"{file.path.name}: Enthält ein Passwort oder einen Schlüssel, nicht übernommen.")
            return
        except GovernanceDeniedError as exc:
            self._problems.append(f"{file.path.name}: Nicht übernommen: {exc}")
            return
        self._rewrite(file, _render(self._notes()[note.id], database_id, file.meta))
        counts["taken_over"] += 1

    def _facts_after_edit(self, note: _Note, text: str) -> list[SemanticTriple]:
        """Fakten aus dem neuen Text; vom Agenten mitgegebene bleiben, solange der Text ihnen nicht widerspricht."""

        def extracted(source: str) -> list[SemanticTriple]:
            return [
                SemanticTriple(subject=t.subject, predicate=t.predicate, object=t.object)
                for t in self._engine.extractor.extract(source).triples
            ]

        def key(subject: str, predicate: str, obj: str) -> tuple[str, str, str]:
            return subject.lower(), predicate.lower(), obj.lower()

        fresh = extracted(text)
        known = {key(t.subject, t.predicate, t.object) for t in [*extracted(note.text), *fresh]}
        kept = [
            SemanticTriple.model_validate(t)
            for t in note.triples
            if key(t["subject"], t["predicate"], t["object"]) not in known
            and not (
                t["object"].lower() in note.text.lower()
                and t["object"].lower() not in text.lower()
            )
        ]
        return [*fresh, *kept]

    def _keep_aside(self, file: _File, folder: Path, reason: str) -> None:
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        # Ohne Kopf, damit die Fassung nicht als Notiz gilt; der Ordner liegt außerhalb des Abgleichs.
        target = folder.parent / CONFLICTS_DIRNAME / f"{file.path.stem} {stamp}-{secrets.token_hex(2)}.md"
        _atomic_write_text(target, file.text + "\n")
        self._problems.append(f"{file.path.name}: {reason}, deine Fassung liegt im Ordner {CONFLICTS_DIRNAME}.")

    def _rewrite(self, file: _File, content: str) -> bool:
        """Überschreibt nur den gelesenen Stand; wer inzwischen gespeichert hat, ist beim nächsten Lauf dran."""
        info = file.path.stat()
        if (info.st_mtime_ns, info.st_size) != file.stamp:
            return False
        _atomic_write_text(file.path, content)
        return True

    def _database_id(self) -> str:
        """Kennung dieser Datenbank, damit eine zweite Installation nicht die Dateien der ersten aufräumt."""
        with self._engine.storage.read_connection() as conn:
            row = conn.execute("SELECT value_json FROM system_kv_state WHERE key = ?", (DATABASE_ID_KEY,)).fetchone()
        if row is not None:
            return str(json.loads(row["value_json"]))
        with self._engine.storage.write_transaction() as tx:
            tx.conn.execute(
                "INSERT OR IGNORE INTO system_kv_state (key, value_json, updated_at) VALUES (?, ?, ?)",
                (DATABASE_ID_KEY, json.dumps(secrets.token_hex(6)), int(time.time())),
            )
        return self._database_id()


@contextlib.contextmanager
def _only_process(config_dir: Path) -> Iterator[bool]:
    """Nur ein SYNAPSE-Prozess gleicht ab; das Betriebssystem gibt die Sperre auch nach einem Absturz frei."""
    config_dir.mkdir(parents=True, exist_ok=True)
    handle: IO[bytes]
    with open(config_dir / _LOCK_FILE, "a+b") as handle:
        try:
            if sys.platform == "win32":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True


class BackgroundVaultSync:
    """Gleicht ab, solange SYNAPSE läuft; ohne gewählten Vault geschieht nichts."""

    def __init__(self, vault: VaultSync) -> None:
        self._vault = vault
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="vault-sync", daemon=True)

    def __enter__(self) -> BackgroundVaultSync:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stop.set()
        self._thread.join(timeout=30)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self._vault.run()
            except OSError as exc:
                logger.warning("Obsidian-Abgleich nicht möglich: %s", exc)
            self._stop.wait(_INTERVAL_S)
