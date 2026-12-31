"""Trennt den laufenden Prozess von seiner gepackten Datei. Nur Standardbibliothek, damit der Test klein bleibt."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

logger = logging.getLogger(__name__)

_CHUNK = 1 << 20


def keep_modules_loadable() -> None:
    """Macht den laufenden Prozess unabhängig von seiner EXE-Datei.

    RATIONALE: PyInstaller lädt Module bei Bedarf aus der EXE nach. Nach einem Austausch läse ein noch laufender
    Prozess, etwa der MCP-Server von Hermes, an falschen Stellen der neuen Datei und bräche ab.
    """
    try:
        from pyimod02_importers import pyz_archive  # type: ignore[import-not-found]

        end = max(offset + length for _kind, offset, length in pyz_archive.toc.values())
        target = Path(sys._MEIPASS) / "modules.pyz"  # type: ignore[attr-defined]
        with open(pyz_archive._filename, "rb") as source, open(target, "wb") as copy:
            source.seek(pyz_archive._start_offset)
            while end > 0 and (chunk := source.read(min(_CHUNK, end))):
                copy.write(chunk)
                end -= len(chunk)
        if end > 0:
            raise OSError("Modularchiv ist unvollständig.")
        pyz_archive._filename, pyz_archive._start_offset = str(target), 0
    except Exception as exc:
        # Der Start darf daran nicht scheitern; nur ein späterer Austausch der EXE wäre betroffen.
        logger.warning("Module konnten nicht von der EXE getrennt werden: %s", exc)
