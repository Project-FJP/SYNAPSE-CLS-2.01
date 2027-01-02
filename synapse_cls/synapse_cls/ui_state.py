"""Was sich die Oberfläche merkt (Einstellungen, Fensterlayout …), als Datei im Konfigordner.

RATIONALE: Die Oberfläche hält diese Werte in localStorage, und das gilt je Ursprung, also je Port. Weicht die
Desktop-App auf einen anderen Port aus, holt die Oberfläche sie von hier zurück.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from pathlib import Path

from synapse_cls.ops import _atomic_write_text

logger = logging.getLogger(__name__)

UI_STATE_FILE = "ui-state.json"
# BOUND: Einstellungen und Layout sind wenige KB groß; die Grenzen halten nur Unfug von der Platte fern.
MAX_KEYS = 32
MAX_VALUE_CHARS = 256_000
MAX_TOTAL_CHARS = 1_000_000
_KEY = re.compile(r"synapse[._][A-Za-z0-9_.]{1,80}")


class UiState:
    def __init__(self, config_dir: Path) -> None:
        self._path = config_dir / UI_STATE_FILE
        # Windows: Solange jemand die Datei liest, scheitert das Ersetzen. Lesen und Schreiben darum nacheinander.
        self._lock = threading.Lock()

    def load(self) -> dict[str, str]:
        with self._lock:
            try:
                data = json.loads(self._path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                return {}
            except (OSError, ValueError) as exc:
                logger.warning("Gemerkte Werte der Oberfläche unlesbar, es gelten die Standardwerte: %s", exc)
                return {}
        if not isinstance(data, dict):
            return {}
        return {key: value for key, value in data.items() if isinstance(value, str)}

    def save(self, values: dict[str, str]) -> None:
        """Ersetzt alle gemerkten Werte. ValueError bei fremden Schlüsseln oder zu großen Werten."""
        if len(values) > MAX_KEYS:
            raise ValueError(f"Höchstens {MAX_KEYS} Werte.")
        for key, value in values.items():
            if not _KEY.fullmatch(key):
                raise ValueError(f"Unbekannter Schlüssel: {key[:80]!r}")
            if len(value) > MAX_VALUE_CHARS:
                raise ValueError(f"Wert für {key} ist zu groß.")
        if sum(len(value) for value in values.values()) > MAX_TOTAL_CHARS:
            raise ValueError("Die Werte sind zusammen zu groß.")
        with self._lock:
            _atomic_write_text(self._path, json.dumps(values, ensure_ascii=False))
