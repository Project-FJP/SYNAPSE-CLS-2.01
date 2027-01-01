from __future__ import annotations

import os
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

# Variablen, über die SYNAPSE die echten Ordner (und damit die echte Datenbank) des Nutzers finden würde.
_USER_ENV = (
    "SYNAPSE_API_TOKEN",
    "SYNAPSE_DB_PATH",
    "SYNAPSE_DATA_DIR",
    "SYNAPSE_CONFIG_DIR",
    "SYNAPSE_BACKUP_DIR",
    "SYNAPSE_VAULT_DIR",
)


@pytest.fixture(autouse=True)
def _isolated_user_dirs(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """Jeder Test bekommt eigene Konfigurations- und Datenordner.

    `load_user_env()` liest sonst die echte `~/.config/synapse-cls/.env` und schreibt sie in `os.environ`
    (Token, Datenbankpfad); danach würde ein Test womöglich die gemeinsame Datenbank benutzen oder einen
    echten Server starten. Die Umgebung wird nach jedem Test vollständig zurückgesetzt, weil
    `load_user_env()` an monkeypatch vorbei schreibt.
    """
    saved = dict(os.environ)
    root = tmp_path_factory.mktemp("synapse-home")
    for key in _USER_ENV:
        os.environ.pop(key, None)
    os.environ["SYNAPSE_CONFIG_DIR"] = str(root / "config")
    os.environ["SYNAPSE_DATA_DIR"] = str(root / "data")
    os.environ["XDG_CONFIG_HOME"] = str(root / "xdg-config")
    os.environ["XDG_DATA_HOME"] = str(root / "xdg-data")
    try:
        yield root
    finally:
        os.environ.clear()
        os.environ.update(saved)


@pytest.fixture
def program_zip(tmp_path_factory: pytest.TempPathFactory) -> Callable[..., Path]:
    """Baut eine Release-ZIP des Programmordners: an der Wurzel die EXE, darunter `_internal-<Version>/…`.

    Die ZIP liegt in einem eigenen Temp-Ordner, nicht im Installationsordner der Tests (`tmp_path`).
    """
    folder = tmp_path_factory.mktemp("zips")

    def build(
        version: str = "99.0.0",
        *,
        exe_name: str = "synapse-cls.exe",
        exe: bytes | None = b"neue Version",
        files: dict[str, bytes] | None = None,
        extra: dict[str, bytes] | None = None,
        name: str = "release.zip",
    ) -> Path:
        if files is None:
            files = {"base_library.zip": b"stdlib", "dist/index.html": b'<div id="root"></div>'}
        path = folder / name
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            if exe is not None:
                archive.writestr(exe_name, exe)
            for relative, data in files.items():
                archive.writestr(f"_internal-{version}/{relative}", data)
            for raw, data in (extra or {}).items():
                info = zipfile.ZipInfo("x")
                info.filename = raw  # roher Name: ZipInfo() wandelt unter Windows Backslashes um
                archive.writestr(info, data)
        return path

    return build
