"""Trennt den laufenden Prozess von seiner gepackten Datei. Nur Standardbibliothek, damit der Test klein bleibt."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_CHUNK = 1 << 20


def contents_dir() -> Path | None:
    """Der eigene Versionsordner `_internal-<Version>` eines Programmordners, sonst `None`.

    Die Einzeldatei entpackt sich in einen privaten `_MEI…`-Ordner unter `%TEMP%`; nur im Programmordner liegt
    `sys._MEIPASS` direkt neben der EXE.
    """
    meipass = getattr(sys, "_MEIPASS", None)
    if not getattr(sys, "frozen", False) or meipass is None:
        return None
    folder = Path(meipass).resolve()
    return folder if folder.parent == Path(sys.executable).resolve().parent else None


def keep_modules_loadable() -> None:
    """Macht den laufenden Prozess unabhängig von seiner EXE-Datei.

    RATIONALE: PyInstaller lädt Module bei Bedarf aus der EXE nach. Nach einem Austausch läse ein noch laufender
    Prozess, etwa der MCP-Server von Hermes, an falschen Stellen der neuen Datei und bräche ab. Die Einzeldatei
    kopiert das Modul-Archiv darum in ihren privaten Ordner. Im Programmordner teilen sich alle Prozesse einer
    Version `modules.pyz` im Versionsordner: Sie wird höchstens einmal geschrieben, und kein Leser sieht je eine
    halbe Datei.
    """
    try:
        from pyimod02_importers import pyz_archive  # type: ignore[import-not-found]

        end = max(offset + length for _kind, offset, length in pyz_archive.toc.values())
        folder = contents_dir()
        if folder is None:
            target = Path(sys._MEIPASS) / "modules.pyz"  # type: ignore[attr-defined]
            _copy_archive(pyz_archive, target, end)
        else:
            target = _shared_archive(pyz_archive, folder / "modules.pyz", end)
        pyz_archive._filename, pyz_archive._start_offset = str(target), 0
    except Exception as exc:
        # Der Start darf daran nicht scheitern; nur ein späterer Austausch der EXE wäre betroffen.
        logger.warning("Module konnten nicht von der EXE getrennt werden: %s", exc)


def _shared_archive(archive: Any, target: Path, end: int) -> Path:
    """Die gemeinsame Kopie im Versionsordner; geschrieben wird nur, wenn sie fehlt oder die Größe nicht passt."""
    if _size(target) == end:
        return target
    own = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    try:
        _copy_archive(archive, own, end)
    except BaseException:
        own.unlink(missing_ok=True)
        raise
    try:
        # Alle Schreiber schreiben denselben Inhalt; das Ersetzen ist atomar.
        os.replace(own, target)
    except OSError:
        # Ein anderer Prozess liest gerade die gemeinsame Datei: Dieser Prozess behält seine eigene Kopie.
        return own
    return target


def _size(path: Path) -> int | None:
    try:
        return path.stat().st_size
    except OSError:
        return None


def _copy_archive(archive: Any, target: Path, end: int) -> None:
    with open(archive._filename, "rb") as source, open(target, "wb") as copy:
        source.seek(archive._start_offset)
        while end > 0 and (chunk := source.read(min(_CHUNK, end))):
            copy.write(chunk)
            end -= len(chunk)
    if end > 0:
        raise OSError("Modularchiv ist unvollständig.")
