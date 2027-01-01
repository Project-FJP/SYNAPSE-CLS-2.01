"""Updates der gepackten EXE: suchen, prüfen, austauschen und neu starten. Alles nur auf ausdrücklichen Klick."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any, NamedTuple
from urllib.parse import urlsplit

from synapse_cls.ops import is_loopback_host
from synapse_cls.version import __version__

if TYPE_CHECKING:
    # Zur Laufzeit erst beim Einsetzen einer ZIP geladen: --mode mcp lädt dieses Modul, aber nie diese beiden.
    import zipfile

    from synapse_cls.update_archive import Layout

logger = logging.getLogger(__name__)

# RATIONALE: Die Nummer bleibt bei jeder Umbenennung des Repositorys gleich, der Name nicht.
RELEASE_URL = "https://api.github.com/repositories/1504960833/releases/latest"
TEST_SOURCE_ENV = "SYNAPSE_UPDATE_TEST_SOURCE"
AFTER_UPDATE_FLAG = "--after-update"
# Das Windows-Release als Programmordner; die Einzeldatei bleibt für alte Updater (bis v6.9.0) im Release.
ZIP_ASSET = "synapse-cls-windows-x64.zip"
EXE_ASSET = "synapse-cls.exe" if sys.platform == "win32" else "synapse-cls"

_CHUNK = 1 << 20
_MAX_RELEASE_JSON = 2 << 20
_MAX_EXE_BYTES = 1 << 30
_PROBE_TIMEOUT_S = 180
_ABANDONED_AFTER_S = 86_400
_SPARE_BYTES = 64 << 20
_VERSION = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")


class UpdateError(RuntimeError):
    """Das Update konnte nicht gefunden, geprüft oder eingesetzt werden."""


class Release(NamedTuple):
    version: str
    url: str
    size: int
    sha256: str
    archive: bool = False  # die ZIP des Programmordners statt der Einzeldatei


def _version_key(text: str) -> tuple[int, int, int]:
    match = _VERSION.fullmatch(text)
    if match is None:
        raise UpdateError(f"Unverständliche Versionsnummer: {text!r}")
    return int(match[1]), int(match[2]), int(match[3])


def parse_release(data: Any, asset_name: str) -> Release | None:
    """Liest die GitHub-Antwort; None, solange die Datei `asset_name` noch nicht im Release liegt."""
    try:
        version = str(data["tag_name"]).removeprefix("v")
        _version_key(version)
        asset = next((a for a in data["assets"] if a["name"] == asset_name and a["state"] == "uploaded"), None)
        if asset is None:
            return None
        size = int(asset["size"])
        algorithm, _, digest = str(asset["digest"]).partition(":")
        url = str(asset["browser_download_url"])
    except (KeyError, TypeError, ValueError) as exc:
        raise UpdateError("Die Antwort von GitHub ist unvollständig.") from exc
    if algorithm != "sha256" or re.fullmatch(r"[0-9a-f]{64}", digest) is None or not 0 < size <= _MAX_EXE_BYTES:
        raise UpdateError("Zum Download fehlt eine gültige Prüfsumme oder Größe.")
    return Release(version, url, size, digest, archive=asset_name.endswith(".zip"))


class _HttpsRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        _require_safe_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _test_source() -> str | None:
    """Ersatzquelle für den Test der gepackten EXE; ausschließlich auf dem eigenen Rechner."""
    url = os.environ.get(TEST_SOURCE_ENV, "")
    return url if url and is_loopback_host(urlsplit(url).hostname or "") else None


def _require_safe_url(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme != "https" and not (_test_source() and is_loopback_host(parts.hostname or "")):
        raise UpdateError("Updates werden nur über eine verschlüsselte Verbindung geladen.")


def _open(url: str) -> IO[bytes]:
    _require_safe_url(url)
    request = urllib.request.Request(url, headers={"User-Agent": "synapse-cls-updater"})
    response: IO[bytes] = urllib.request.build_opener(_HttpsRedirects()).open(request, timeout=30)
    return response


def _uses_zip() -> bool:
    """Nur das Windows-Release gibt es als Programmordner; Tests ersetzen diese Funktion."""
    return sys.platform == "win32"


def _child_env() -> dict[str, str]:
    # Ohne diese Angabe hielte sich die neue EXE für einen Unterprozess der alten.
    return os.environ | {"PYINSTALLER_RESET_ENVIRONMENT": "1"}


def _replace(source: Path, target: Path) -> None:
    """Umbenennen mit Geduld: Virenscanner halten frische Dateien unter Windows kurz offen."""
    for _attempt in range(20):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            time.sleep(0.25)
    os.replace(source, target)


def remove_leftovers(executable: Path, contents: Path | None = None) -> None:
    """Löscht frühere Versionen; was noch läuft, sperrt Windows, und der nächste Start versucht es erneut.

    Dazu gehören abgebrochene Downloads (EXE und ZIP, nach 24 h) und Versionsordner `_internal-*`, die niemand mehr
    benutzt; `contents` ist der eigene. `--mode mcp` ruft das nie auf.
    """
    for path in executable.parent.glob(f"{executable.stem}.old-*{executable.suffix}"):
        with contextlib.suppress(OSError):
            path.unlink()
    for pattern in (f"{executable.stem}.new-*{executable.suffix}", f"{executable.stem}.new-*.zip"):
        for path in executable.parent.glob(pattern):
            with contextlib.suppress(OSError):
                if time.time() - path.stat().st_mtime > _ABANDONED_AFTER_S:
                    path.unlink()
    # RATIONALE: Ob ein Ordner noch benutzt wird, verrät nur Windows: Es verweigert das Umbenennen, solange ein
    # Prozess eine Datei darin offen hält, und jeder SYNAPSE-Prozess im Programmordner hält eine
    # (frozen.hold_contents_dir). Anderswo legt SYNAPSE keine Versionsordner an und lässt fremde darum in Ruhe.
    if _uses_zip():
        from synapse_cls import update_archive

        update_archive.remove_unused_folders(
            executable.parent, contents, __version__, abandoned_after_s=_ABANDONED_AFTER_S
        )


def restart(executable: Path, argv: Sequence[str]) -> None:
    command = [str(executable), *argv]
    if sys.platform == "win32":
        subprocess.Popen(command, env=_child_env(), creationflags=subprocess.CREATE_NEW_CONSOLE)
    else:
        os.execve(command[0], command, _child_env())


class Updater:
    def __init__(
        self,
        executable: Path | None,
        *,
        contents: Path | None = None,
        on_restart: Callable[[], None] | None = None,
        before_swap: Callable[[], object] | None = None,
    ) -> None:
        self._executable = executable
        # Versionsordner des Programmordners (frozen.contents_dir()); None bei der Einzeldatei.
        self._contents = contents
        self._on_restart = on_restart
        self._before_swap = before_swap
        # Daran erkennt die Oberfläche, dass nach dem Neustart ein anderer Prozess antwortet.
        self._instance = secrets.token_hex(8)
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._state = "idle" if executable is not None and on_restart is not None else "unavailable"
        self._release: Release | None = None
        self._migrates = False
        self._latest: str | None = None
        self._loaded_bytes = 0
        self._error: str | None = None

    def status(self) -> dict[str, Any]:
        return {
            "state": self._state,
            "instance": self._instance,
            "current_version": __version__,
            "latest_version": self._latest,
            "loaded_bytes": self._loaded_bytes,
            "total_bytes": self._release.size if self._release else 0,
            # Das Update stellt eine Einzeldatei auf den Programmordner um.
            "migrates": self._migrates,
            "error": self._error,
        }

    def check(self) -> None:
        with self._claim({"idle", "current", "pending", "available", "error"}, "checking"):
            pass
        self._release = None
        self._migrates = False
        self._error = None
        try:
            self._state = self._look_up()
        except Exception as exc:
            self._fail("Suche nach Updates", exc)

    def _look_up(self) -> str:
        """Wählt die Datei des Releases: ZIP für den Programmordner, zur Umstellung auch für die Einzeldatei.

        RATIONALE: Ein Programmordner wartet auf seine ZIP („pending“), statt sich in eine Einzeldatei
        zurückzuverwandeln. Eine Einzeldatei nimmt ohne ZIP die neue Einzeldatei wie bisher.
        """
        assert self._executable is not None
        test_source = _test_source()
        with _open(test_source or RELEASE_URL) as response:
            data = json.loads(response.read(_MAX_RELEASE_JSON))
        release = parse_release(data, ZIP_ASSET) if _uses_zip() else None
        migrates = release is not None and self._contents is None
        if release is None and (self._contents is None or not _uses_zip()):
            release = parse_release(data, EXE_ASSET)
        self._latest = str(data["tag_name"]).removeprefix("v")
        installed = "0.0.0" if test_source else __version__
        latest, current = _version_key(self._latest), _version_key(installed)
        # Bei gleicher Version bleibt nur das Angebot, auf den Programmordner umzustellen.
        if latest < current or (latest == current and not migrates):
            return "current"
        self._release, self._migrates = release, migrates
        return "available" if release else "pending"

    def install(self) -> None:
        with self._claim({"available"}, "downloading"):
            self._loaded_bytes = 0
            self._thread = threading.Thread(target=self._run, name="update", daemon=True)
            self._thread.start()

    def request_restart(self) -> None:
        with self._claim({"ready"}, "restarting"):
            assert self._on_restart is not None
            self._on_restart()

    def wait(self, timeout: float) -> bool:
        if self._thread is not None:
            self._thread.join(timeout)
            return not self._thread.is_alive()
        return True

    @contextlib.contextmanager
    def _claim(self, allowed: set[str], state: str) -> Any:
        with self._lock:
            if self._state not in allowed:
                raise ValueError("Dieser Schritt ist gerade nicht möglich.")
            self._state = state
            yield

    def _fail(self, step: str, exc: Exception) -> None:
        # RATIONALE: Der Hintergrund-Thread hat keinen Aufrufer; die Oberfläche zeigt den Fehler aus status().
        logger.warning("%s fehlgeschlagen: %s", step, exc)
        self._error = f"{step} fehlgeschlagen: {exc}"
        self._state = "error"

    def _run(self) -> None:
        executable, release = self._executable, self._release
        assert executable is not None and release is not None
        try:
            if release.archive:
                self._install_archive(executable, release)
            else:
                self._install_file(executable, release)
            self._state = "ready"
        except Exception as exc:
            self._fail("Update", exc)

    def _install_file(self, executable: Path, release: Release) -> None:
        staged = executable.with_name(f"{executable.stem}.new-{secrets.token_hex(4)}{executable.suffix}")
        try:
            self._download(release, staged)
            staged.chmod(0o755)
            self._state = "verifying"
            _probe(staged, release.version)
            self._swap(executable, staged)
        finally:
            with contextlib.suppress(OSError):
                staged.unlink(missing_ok=True)

    def _install_archive(self, executable: Path, release: Release) -> None:
        """Setzt den Programmordner aus der ZIP ein; derselbe Ablauf für Update und Umstellung.

        Der Versionsordner kommt neben den alten, dann wird nur die EXE getauscht wie bei der Einzeldatei. Laufende
        Prozesse behalten ihren Ordner. Bei jedem Fehler vor dem Tausch bleibt die alte Installation unverändert.
        """
        import zipfile

        from synapse_cls import update_archive

        token = secrets.token_hex(4)
        download = executable.with_name(f"{executable.stem}.new-{token}.zip")
        staged = executable.with_name(f"{executable.stem}.new-{token}{executable.suffix}")
        created: Path | None = None  # nur einen Ordner, den dieser Lauf angelegt hat, räumt er wieder weg
        try:
            self._download(release, download, reserve=4)
            self._state = "unpacking"
            with zipfile.ZipFile(download) as archive:
                layout = update_archive.read_layout(archive, release.version, EXE_ASSET)
                if shutil.disk_usage(executable.parent).free < layout.unpacked_bytes + _SPARE_BYTES:
                    raise UpdateError("Zu wenig freier Speicherplatz.")
                folder = executable.parent / update_archive.folder_name(release.version)
                created = _place_folder(archive, layout, folder, token)
                update_archive.unpack_exe(archive, layout, staged)
            staged.chmod(0o755)
            self._state = "verifying"
            _probe(staged, release.version)
            self._swap(executable, staged)
            created = None  # ab jetzt braucht die neue EXE den Ordner
        finally:
            if created is not None:
                update_archive.discard(created)
            for path in (download, staged):
                with contextlib.suppress(OSError):
                    path.unlink(missing_ok=True)

    def _swap(self, executable: Path, staged: Path) -> None:
        if self._before_swap is not None:
            self._before_swap()
        swap(executable, staged)

    def _download(self, release: Release, target: Path, *, reserve: int = 2) -> None:
        if shutil.disk_usage(target.parent).free < reserve * release.size:
            raise UpdateError("Zu wenig freier Speicherplatz.")
        digest = hashlib.sha256()
        with _open(release.url) as response, open(target, "xb") as handle:
            while chunk := response.read(_CHUNK):
                self._loaded_bytes += len(chunk)
                if self._loaded_bytes > release.size:
                    break
                digest.update(chunk)
                handle.write(chunk)
        if self._loaded_bytes != release.size or digest.hexdigest() != release.sha256:
            raise UpdateError("Die geladene Datei stimmt nicht mit der Prüfsumme überein.")


def _place_folder(archive: zipfile.ZipFile, layout: Layout, folder: Path, token: str) -> Path | None:
    """Legt `_internal-<Version>` an; gibt den Ordner zurück, wenn dieser Lauf ihn angelegt hat.

    Ein vorhandener Ordner mit passendem Inhalt wird benutzt, ein anderer ersetzt, solange ihn niemand benutzt.
    Ausgepackt wird erst nach `….new-<token>`; den endgültigen Namen bekommt nur ein vollständiger Ordner.
    """
    from synapse_cls import update_archive

    if folder.exists():
        if update_archive.matches(folder, layout):
            # Frisch markieren: Das Aufräumen anderer Prozesse hält ihn sonst womöglich für verwaist.
            os.utime(folder)
            return None
        if not update_archive.discard(folder):
            raise UpdateError(
                f"Der Ordner {folder.name} wird noch von einem laufenden SYNAPSE benutzt. "
                "Bitte Claude und Hermes neu starten und erneut versuchen."
            )
    fresh = folder.with_name(f"{folder.name}.new-{token}")
    try:
        update_archive.unpack_files(archive, layout, fresh)
        _replace(fresh, folder)
    except BaseException:
        shutil.rmtree(fresh, ignore_errors=True)
        raise
    return folder


def _probe(candidate: Path, version: str) -> None:
    """Startet die neue EXE einmal zur Probe, bevor sie die alte ersetzt."""
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    try:
        result = subprocess.run(
            [str(candidate), "--mode", "selftest"],
            env=_child_env(),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=_PROBE_TIMEOUT_S,
            check=True,
            creationflags=flags,
        )
        report = json.loads(result.stdout)
        ok = report["status"] == "ok" and report["version"] == version
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
        raise UpdateError("Die neue Version ließ sich nicht starten. Die alte bleibt eingesetzt.") from exc
    if not ok:
        raise UpdateError("Die neue Version hat den Selbsttest nicht bestanden. Die alte bleibt eingesetzt.")


def swap(executable: Path, staged: Path) -> None:
    """Tauscht die EXE am selben Ort aus. Eine laufende EXE lässt sich unter Windows umbenennen, nicht löschen."""
    previous = executable.with_name(f"{executable.stem}.old-{secrets.token_hex(4)}{executable.suffix}")
    _replace(executable, previous)
    try:
        _replace(staged, executable)
    except OSError:
        _replace(previous, executable)
        raise
