"""Programmordner aus der Update-ZIP einsetzen und alte Versionsordner aufräumen. Nur Standardbibliothek.

Die ZIP eines Releases enthält an der Wurzel die EXE und daneben `_internal-<Version>/…`, sonst nichts. Der
Updater (`updates.py`) lädt dieses Modul erst, wenn er eine ZIP einsetzt; `--mode mcp` lädt es nie.
"""

from __future__ import annotations

import re
import secrets
import shutil
import time
import zlib
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    # Nur für Typangaben: Das Aufräumen beim Start von Desktop und API braucht zipfile nicht.
    import zipfile

FOLDER_PREFIX = "_internal-"
MAX_ENTRIES = 20_000
MAX_UNPACKED_BYTES = 2 << 30

_CHUNK = 1 << 20
_LINK = 0o120000
_FILE_TYPE = 0o170000
_VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)")


class ArchiveError(RuntimeError):
    """Die ZIP hat nicht den Aufbau eines Releases; an der Installation wurde nichts geändert."""


class Layout(NamedTuple):
    exe: zipfile.ZipInfo
    files: tuple[zipfile.ZipInfo, ...]
    prefix: str  # "_internal-<Version>/"
    unpacked_bytes: int  # alle Dateien einschließlich der EXE


def folder_name(version: str) -> str:
    return f"{FOLDER_PREFIX}{version}"


def read_layout(archive: zipfile.ZipFile, version: str, exe_name: str) -> Layout:
    """Prüft den Aufbau der ZIP, bevor irgendetwas ausgepackt wird.

    RATIONALE: Geprüft wird der rohe Name (`orig_filename`): `zipfile` wandelt unter Windows Backslashes still in
    `/` um, ein Eintrag `..\\x` sähe sonst anders aus, als er in der ZIP steht.
    """
    entries = archive.infolist()
    if len(entries) > MAX_ENTRIES:
        raise ArchiveError("Die ZIP hat zu viele Einträge.")
    prefix = f"{folder_name(version)}/"
    exe: zipfile.ZipInfo | None = None
    files: list[zipfile.ZipInfo] = []
    seen: set[str] = set()
    for info in entries:
        name = info.orig_filename
        key = name.casefold()  # Windows unterscheidet Groß- und Kleinschreibung nicht
        if not _is_plain(name) or _is_link(info) or key in seen:
            raise _refused(name)
        seen.add(key)
        if name == exe_name:
            exe = info
        elif name.startswith(prefix):
            if not info.is_dir():
                files.append(info)
        else:
            raise _refused(name)
    if exe is None or not files:
        raise ArchiveError(f"Die ZIP passt nicht zu Version {version}.")
    unpacked = exe.file_size + sum(info.file_size for info in files)
    if unpacked > MAX_UNPACKED_BYTES:
        raise ArchiveError("Die ZIP ist entpackt zu groß.")
    return Layout(exe, tuple(files), prefix, unpacked)


def unpack_files(archive: zipfile.ZipFile, layout: Layout, target: Path) -> None:
    """Packt den Versionsordner nach `target` aus (`_internal-<V>/a/b` wird `target/a/b`)."""
    root = target.resolve()
    for info in layout.files:
        _unpack(archive, info, target / info.orig_filename[len(layout.prefix) :], root)


def unpack_exe(archive: zipfile.ZipFile, layout: Layout, target: Path) -> None:
    """Packt die EXE als Datei `target` aus."""
    _unpack(archive, layout.exe, target, target.parent.resolve())


def matches(folder: Path, layout: Layout) -> bool:
    """True, wenn jede Datei der ZIP in `folder` mit gleicher Größe und gleicher CRC32 liegt."""
    for info in layout.files:
        path = folder / info.orig_filename[len(layout.prefix) :]
        try:
            if path.stat().st_size != info.file_size or _crc32(path) != info.CRC:
                return False
        except OSError:
            return False
    return True


def discard(folder: Path) -> bool:
    """Löscht einen Versionsordner, den kein Prozess mehr benutzt; gibt False zurück, wenn er noch benutzt wird.

    RATIONALE: Erst umbenennen, dann löschen. Windows verweigert das Umbenennen, solange ein Prozess eine Datei darin
    geöffnet hat; geladene DLLs zählen nicht. Darum hält jeder SYNAPSE-Prozess im Programmordner eine Datei seines
    Versionsordners offen (`frozen.hold_contents_dir`). So wird nie ein Ordner gelöscht, den jemand braucht.
    """
    trash = folder.with_name(f"{folder.name}.trash-{secrets.token_hex(4)}")
    try:
        folder.rename(trash)
    except OSError:
        return False
    shutil.rmtree(trash, ignore_errors=True)
    return True


def remove_unused_folders(
    install_dir: Path, current: Path | None, running_version: str, *, abandoned_after_s: float
) -> None:
    """Entfernt Versionsordner neben der EXE, die niemand mehr braucht; `current` bleibt immer.

    Ältere Versionen gehen sofort, sobald sie unbenutzt sind. Gleiche und neuere Versionen sowie `.new-`-Ordner
    erst nach `abandoned_after_s`: Sie könnten von einem laufenden Update oder einer Umstellung stammen.
    """
    own = current.resolve() if current is not None else None
    running = _version_key(running_version)
    now = time.time()
    try:
        candidates = [path for path in install_dir.iterdir() if path.name.startswith(FOLDER_PREFIX)]
    except OSError:
        return
    for path in candidates:
        try:
            if not path.is_dir() or path.resolve() == own:
                continue
            abandoned = now - path.stat().st_mtime > abandoned_after_s
        except OSError:
            continue
        name = path.name
        if ".trash-" in name:
            shutil.rmtree(path, ignore_errors=True)
        elif ".new-" in name:
            if abandoned:
                discard(path)
        else:
            version = _version_key(name[len(FOLDER_PREFIX) :])
            if version is not None and (abandoned or (running is not None and version < running)):
                discard(path)


def _is_plain(name: str) -> bool:
    """Ein relativer Name aus einfachen Teilen: kein Laufwerk, kein Backslash, kein `.`/`..`, keine leeren Teile."""
    if not name or name.startswith("/") or any(char in name for char in "\\:\x00"):
        return False
    return all(part not in ("", ".", "..") for part in name.removesuffix("/").split("/"))


def _is_link(info: zipfile.ZipInfo) -> bool:
    return (info.external_attr >> 16) & _FILE_TYPE == _LINK


def _refused(name: str) -> ArchiveError:
    return ArchiveError(f"Unerlaubter Eintrag in der ZIP: {name}")


def _unpack(archive: zipfile.ZipFile, info: zipfile.ZipInfo, dest: Path, root: Path) -> None:
    if not dest.resolve().is_relative_to(root):
        raise _refused(info.orig_filename)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with archive.open(info) as source, open(dest, "xb") as copy:
        shutil.copyfileobj(source, copy, _CHUNK)


def _crc32(path: Path) -> int:
    crc = 0
    with open(path, "rb") as source:
        while chunk := source.read(_CHUNK):
            crc = zlib.crc32(chunk, crc)
    return crc


def _version_key(text: str) -> tuple[int, int, int] | None:
    found = _VERSION.fullmatch(text)
    return (int(found[1]), int(found[2]), int(found[3])) if found else None
