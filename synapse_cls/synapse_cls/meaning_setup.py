"""Einrichtung des lokalen Sprachmodells über Kommandozeile und Oberfläche."""

from __future__ import annotations

import logging
import sys
import threading
from typing import Any

from synapse_cls.config import SynapseConfig
from synapse_cls.core import meaning
from synapse_cls.core.engine import SynapseEngine
from synapse_cls.core.meaning import ModelInstallError, install_model, model_dir
from synapse_cls.ops import RuntimePaths, run_schema_migrations

logger = logging.getLogger(__name__)


class MeaningSetup:
    """Installiert das Modell im Hintergrund und schaltet die Suche für alle Prozesse um."""

    def __init__(self, engine: SynapseEngine) -> None:
        self._engine = engine
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._loaded_bytes = 0
        self._error: str | None = None

    def status(self) -> dict[str, Any]:
        indexed, total = self._engine.meaning.note_counts()
        return {
            "state": self._state(),
            "error": self._error or self._engine.meaning.failure,
            "loaded_bytes": self._loaded_bytes,
            "total_bytes": sum(f.size for f in meaning.MODEL_FILES),
            "notes_indexed": indexed,
            "notes_total": total,
        }

    def _state(self) -> str:
        directory = self._engine.meaning.directory
        if meaning.is_switched_off():
            return "blocked"
        if directory is None or not meaning.runtime_available():
            return "unavailable"
        installed = meaning.is_installed(directory)
        if self._thread is not None and self._thread.is_alive():
            return "indexing" if installed else "installing"
        if self._error is not None:
            return "error"
        if not installed:
            return "missing"
        if not meaning.is_enabled(directory):
            return "off"
        return "on" if self._engine.meaning.active else "error"

    def set_enabled(self, enabled: bool) -> None:
        """Einschalten lädt ein fehlendes Modell und erfasst vorhandene Notizen im Hintergrund."""
        directory = self._engine.meaning.directory
        if directory is None or self._state() in {"blocked", "unavailable"}:
            raise ValueError("Die Suche nach Bedeutung ist in dieser Umgebung nicht verfügbar.")
        with self._lock:
            meaning.set_enabled(directory, enabled)
            if not enabled or (self._thread is not None and self._thread.is_alive()):
                return
            self._error = None
            self._loaded_bytes = 0
            self._engine.meaning.failure = None
            self._thread = threading.Thread(target=self._run, name="meaning-setup", daemon=True)
            self._thread.start()

    def wait(self, timeout: float) -> bool:
        if self._thread is not None:
            self._thread.join(timeout)
            return not self._thread.is_alive()
        return True

    def _add_bytes(self, count: int) -> None:
        self._loaded_bytes += count

    def _run(self) -> None:
        directory = self._engine.meaning.directory
        assert directory is not None
        try:
            install_model(directory, on_bytes=self._add_bytes)
            self._engine.meaning.index_pending()
        except Exception as exc:
            # RATIONALE: Der Thread hat keinen Aufrufer; die Oberfläche zeigt den Fehler aus status().
            logger.warning("Einrichtung der Bedeutungssuche fehlgeschlagen: %s", exc)
            self._error = str(exc)


def install_meaning_model(paths: RuntimePaths) -> int:
    """Lädt das Sprachmodell und erfasst vorhandene Notizen; liefert den Exit-Code für die Kommandozeile."""
    if not meaning.runtime_available():
        print('Fehler: onnxruntime oder tokenizers fehlt. Bitte `pip install -e "./synapse_cls[meaning]"`.', file=sys.stderr)
        return 1
    target = model_dir(paths.data_dir)
    try:
        install_model(target, progress=lambda msg: print(msg, flush=True))
        meaning.set_enabled(target, True)
    except ModelInstallError as exc:
        print(f"Fehler: {exc}", file=sys.stderr)
        return 1
    engine = SynapseEngine(db_path=paths.db_path, config=SynapseConfig(meaning_model_dir=str(target)))
    try:
        run_schema_migrations(engine.storage, backup_dir=paths.backup_dir)
        engine.initialize(hydrate=True)
        count = engine.meaning.index_pending()
        if not engine.meaning.active:
            print("Fehler: Das Sprachmodell ließ sich nicht starten.", file=sys.stderr)
            return 1
    finally:
        engine.close()
    print(f"Suche nach Bedeutung ist bereit ({count} Notizen erfasst).")
    return 0
