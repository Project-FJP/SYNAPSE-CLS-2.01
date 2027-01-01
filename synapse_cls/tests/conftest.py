"""Gemeinsame Fixtures für alle Tests."""

from __future__ import annotations

import os
import site
from collections.abc import Iterator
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
