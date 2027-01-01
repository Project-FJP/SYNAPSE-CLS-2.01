"""Gemeinsame Fixtures für alle Tests."""

from __future__ import annotations

import os
import site
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

# Variablen, über die der Code die Ordner angebundener Programme findet.
_PROGRAM_HOMES = ("HERMES_HOME", "CLAUDE_CONFIG_DIR")


@pytest.fixture(autouse=True)
def _isolated_user_profile(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Path]:
    """Trennt jeden Test vom Benutzerprofil des Rechners, auf dem er läuft.

    Ohne diese Trennung legen CLI-Tests Ordner unter ~/.config und ~/.local/share an.
    Auf einem Rechner mit echter Installation liest ``load_user_env()`` außerdem
    ``~/.config/synapse-cls/.env`` und übernimmt Token und Pfade dauerhaft in
    ``os.environ``. Spätere Tests schreiben dann in den echten Vault, und der
    ``serve``-Test startet einen Server auf 0.0.0.0, statt abzubrechen.
    """
    saved = dict(os.environ)
    # Vor dem Umbiegen von HOME ermitteln: So finden Unterprozesse weiterhin Pakete,
    # die mit ``pip install --user`` installiert wurden.
    user_base = os.environ.get("PYTHONUSERBASE") or site.getuserbase()
    for key in [k for k in os.environ if k.startswith("SYNAPSE_") or k in _PROGRAM_HOMES]:
        monkeypatch.delenv(key)
    home = tmp_path_factory.mktemp("home")
    for key in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(key, str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(home / ".local" / "share"))
    monkeypatch.setenv("APPDATA", str(home / "AppData" / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(home / "AppData" / "Local"))
    monkeypatch.setenv("PYTHONUSERBASE", user_base)
    yield home
    # Auch Variablen zurücksetzen, die der getestete Code selbst gesetzt hat.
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
