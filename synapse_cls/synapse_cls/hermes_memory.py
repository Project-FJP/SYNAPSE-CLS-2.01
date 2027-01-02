"""Übernimmt die Gedächtnisdateien von Hermes Agent als Notizen; die Dateien selbst bleiben unverändert."""

from __future__ import annotations

import hashlib
import re
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

from synapse_cls.core.errors import GovernanceDeniedError, SecretDetectedError
from synapse_cls.session_context import PROFILE_TAG

if TYPE_CHECKING:
    from synapse_cls.core.engine import SynapseEngine

AGENT_ID = "hermes"
IMPORT_PREFIX = "hermes_"
_FILES = {"USER.md": [PROFILE_TAG], "MEMORY.md": []}
_MAX_BYTES = 1024 * 1024


class _Entry(NamedTuple):
    file: str
    text: str

    @property
    def id(self) -> str:
        # Am Inhalt erkennbar, auch wenn die Notiz später in SYNAPSE oder Obsidian geändert wurde.
        return f"{IMPORT_PREFIX}{hashlib.sha256(self.text.encode()).hexdigest()[:16]}"


class HermesMemory:
    def __init__(self, engine: SynapseEngine, folder: Path) -> None:
        self._engine = engine
        self._folder = folder
        self._lock = threading.Lock()

    def status(self) -> dict[str, Any]:
        entries, problems = self._read()
        return {
            "folder": str(self._folder),
            "found": len(entries),
            "new": len(self._unknown(entries)),
            "imported": 0,
            "problems": problems,
        }

    def import_new(self) -> dict[str, Any]:
        with self._lock:
            entries, problems = self._read()
            imported = 0
            for number, entry in self._unknown(entries):
                where = f"{entry.file}, Abschnitt {number}"
                try:
                    result = self._engine.encode_episode(
                        agent_id=AGENT_ID, episode_id=entry.id, text=entry.text, tags=[AGENT_ID, *_FILES[entry.file]]
                    )
                except SecretDetectedError:
                    problems.append(f"{where}: Enthält ein Passwort oder einen Schlüssel, nicht übernommen.")
                except GovernanceDeniedError as exc:
                    problems.append(f"{where}: Nicht übernommen: {exc}")
                else:
                    if result.accepted:
                        imported += 1
                    else:
                        problems.append(f"{where}: Steht sinngemäß schon in SYNAPSE.")
            return {**self.status(), "imported": imported, "problems": problems}

    def _read(self) -> tuple[list[tuple[int, _Entry]], list[str]]:
        entries: dict[str, tuple[int, _Entry]] = {}
        problems: list[str] = []
        for name in _FILES:
            path = self._folder / name
            try:
                if not path.is_file():
                    continue
                if path.stat().st_size > _MAX_BYTES:
                    problems.append(f"{name}: Die Datei ist zu groß.")
                    continue
                text = path.read_text(encoding="utf-8-sig")
            except (OSError, UnicodeDecodeError):
                problems.append(f"{name}: Die Datei ist nicht lesbar.")
                continue
            # Nur ein § allein in seiner Zeile trennt; "§ 5 BGB" gehört zum Text.
            for number, part in enumerate(re.split(r"^[ \t]*§[ \t]*$", text, flags=re.MULTILINE), start=1):
                if part.strip():
                    entry = _Entry(name, part.strip())
                    entries.setdefault(entry.id, (number, entry))
        return list(entries.values()), problems

    def _unknown(self, entries: list[tuple[int, _Entry]]) -> list[tuple[int, _Entry]]:
        with self._engine.storage.read_connection() as conn:
            rows = conn.execute("SELECT episode_id, raw_summary_ref FROM episodic_traces").fetchall()
        ids = {str(row["episode_id"]) for row in rows}
        texts = {" ".join(str(row["raw_summary_ref"] or "").split()).casefold() for row in rows}
        return [
            (number, entry)
            for number, entry in entries
            if entry.id not in ids and " ".join(entry.text.split()).casefold() not in texts
        ]
