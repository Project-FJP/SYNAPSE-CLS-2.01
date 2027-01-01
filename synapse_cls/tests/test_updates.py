from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import zipfile
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from synapse_cls import frozen, update_archive, updates
from synapse_cls.api.app import create_app
from synapse_cls.core.engine import SynapseEngine
from synapse_cls.updates import UpdateError, Updater, parse_release, remove_leftovers, swap
from synapse_cls.version import __version__

ASSET = "synapse-cls.exe" if sys.platform == "win32" else "synapse-cls"


class ReleaseServer:
    """Echter HTTP-Server mit einer GitHub-ähnlichen Antwort und den Dateien des Releases."""

    def __init__(self, base: str) -> None:
        self.base = base
        self.files: dict[str, bytes] = {ASSET: b"neue Version"}
        self.release: dict[str, Any] = {}
        self.redirect: str | None = None
        self.publish("99.0.0")

    @property
    def payload(self) -> bytes:
        return self.files[ASSET]

    @payload.setter
    def payload(self, data: bytes) -> None:
        self.files[ASSET] = data

    def publish(self, version: str, **asset: Any) -> None:
        """Veröffentlicht je Datei ein Asset; `asset` ändert Angaben aller Assets."""
        entries = [
            {
                "name": name,
                "state": "uploaded",
                "size": len(data),
                "digest": f"sha256:{hashlib.sha256(data).hexdigest()}",
                "browser_download_url": f"{self.base}/file/{name}",
            }
            | asset
            for name, data in self.files.items()
        ]
        self.release = {"tag_name": f"v{version}", "assets": entries}


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[ReleaseServer]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            download = self.path.startswith("/file/")
            if download and source.redirect:
                self.send_response(302)
                self.send_header("Location", source.redirect)
                self.end_headers()
                return
            body = source.files.get(self.path.removeprefix("/file/")) if download else json.dumps(source.release).encode()
            if body is None:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: object) -> None:
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    source = ReleaseServer(f"http://127.0.0.1:{httpd.server_port}")
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    monkeypatch.setenv(updates.TEST_SOURCE_ENV, f"{source.base}/latest")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    yield source
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture
def exe(tmp_path: Path) -> Path:
    path = tmp_path / ASSET
    path.write_bytes(b"alte Version")
    return path


def _updater(exe: Path) -> Updater:
    return Updater(exe, on_restart=lambda: None)


def _install(updater: Updater) -> dict[str, Any]:
    updater.check()
    assert updater.status()["state"] == "available", updater.status()
    updater.install()
    assert updater.wait(30)
    return updater.status()


def test_update_replaces_the_file_in_place(
    server: ReleaseServer, exe: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    probed: list[tuple[bytes, str]] = []
    monkeypatch.setattr(updates, "_probe", lambda path, version: probed.append((path.read_bytes(), version)))
    status = _install(_updater(exe))
    assert status["state"] == "ready", status
    assert exe.read_bytes() == server.payload
    assert probed == [(server.payload, "99.0.0")]
    assert [p.read_bytes() for p in exe.parent.glob("*.old-*")] == [b"alte Version"]


@pytest.mark.parametrize("fault", ["digest", "too_short", "too_long"])
def test_changed_download_never_replaces_the_file(server: ReleaseServer, exe: Path, fault: str) -> None:
    asset = {
        "digest": {"digest": "sha256:" + "0" * 64},
        "too_short": {"size": len(server.payload) + 1},
        "too_long": {"size": len(server.payload) - 1},
    }[fault]
    server.publish("99.0.0", **asset)
    status = _install(_updater(exe))
    assert status["state"] == "error"
    assert "Prüfsumme" in status["error"]
    assert exe.read_bytes() == b"alte Version"
    assert list(exe.parent.iterdir()) == [exe]


def test_version_that_does_not_start_never_replaces_the_file(server: ReleaseServer, exe: Path) -> None:
    status = _install(_updater(exe))
    assert status["state"] == "error"
    assert "alte bleibt" in status["error"]
    assert exe.read_bytes() == b"alte Version"
    assert list(exe.parent.iterdir()) == [exe]


@pytest.mark.skipif(sys.platform == "win32", reason="Skript als Programm nur unter POSIX")
@pytest.mark.parametrize(("reported", "accepted"), [("99.0.0", True), ("98.0.0", False)])
def test_probe_compares_the_version_the_program_reports(
    server: ReleaseServer, exe: Path, reported: str, accepted: bool
) -> None:
    report = json.dumps({"status": "ok", "version": reported})
    server.payload = f"#!/bin/sh\necho '{report}'\n".encode()
    server.publish("99.0.0")
    status = _install(_updater(exe))
    assert (status["state"] == "ready") is accepted, status
    assert (exe.read_bytes() == server.payload) is accepted


def test_redirect_to_unencrypted_host_is_refused(server: ReleaseServer, exe: Path) -> None:
    server.redirect = "http://example.com/file"
    status = _install(_updater(exe))
    assert status["state"] == "error"
    assert "verschlüsselte" in status["error"]


def test_test_source_only_works_on_the_own_machine(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(updates.TEST_SOURCE_ENV, "http://example.com/latest")
    assert updates._test_source() is None
    monkeypatch.setenv(updates.TEST_SOURCE_ENV, "http://127.0.0.1:1/latest")
    assert updates._test_source() is not None


@pytest.mark.parametrize("version", [__version__, "1.0.0"])
def test_same_or_older_version_is_no_update(
    server: ReleaseServer, exe: Path, monkeypatch: pytest.MonkeyPatch, version: str
) -> None:
    server.publish(version)
    monkeypatch.setattr(updates, "_open", lambda _url, _open=updates._open: _open(f"{server.base}/latest"))
    monkeypatch.setattr(updates, "_test_source", lambda: None)
    monkeypatch.setattr(updates, "_require_safe_url", lambda _url: None)
    updater = _updater(exe)
    updater.check()
    assert updater.status()["state"] == "current"
    with pytest.raises(ValueError):
        updater.install()


def test_release_without_finished_exe_is_pending(server: ReleaseServer, exe: Path) -> None:
    server.publish("99.0.0", state="new")
    updater = _updater(exe)
    updater.check()
    assert updater.status()["state"] == "pending"


@pytest.mark.parametrize("asset", [{"digest": None}, {"digest": "md5:abc"}, {"size": 0}, {"size": 1 << 40}])
def test_release_without_valid_checksum_or_size_is_refused(server: ReleaseServer, asset: dict[str, Any]) -> None:
    server.publish("99.0.0", **asset)
    with pytest.raises(UpdateError):
        parse_release(server.release, ASSET)


def test_failed_swap_restores_the_old_file(exe: Path) -> None:
    with pytest.raises(OSError):
        swap(exe, exe.with_name("missing"))
    assert exe.read_bytes() == b"alte Version"


def test_leftovers_are_removed_but_a_running_download_stays(exe: Path) -> None:
    names = {
        "old": f".old-1{exe.suffix}",
        "abandoned": f".new-1{exe.suffix}",
        "running": f".new-2{exe.suffix}",
        "abandoned_zip": ".new-3.zip",
        "running_zip": ".new-4.zip",
    }
    paths = {key: exe.with_name(f"{exe.stem}{name}") for key, name in names.items()}
    for path in paths.values():
        path.write_bytes(b"x")
    for key in ("abandoned", "abandoned_zip"):
        os.utime(paths[key], (1, 1))
    remove_leftovers(exe)
    assert sorted(exe.parent.iterdir()) == sorted([exe, paths["running"], paths["running_zip"]])


def test_leftovers_include_unused_version_folders(exe: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(updates, "_uses_zip", lambda: True)
    own = exe.parent / f"_internal-{__version__}"
    own.mkdir()
    (exe.parent / "_internal-0.0.1").mkdir()
    remove_leftovers(exe, own)
    assert sorted(p.name for p in exe.parent.iterdir()) == sorted([exe.name, own.name])


def test_other_systems_leave_version_folders_alone(exe: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Nur Windows sperrt einen benutzten Ordner gegen Umbenennen; anderswo ließe sich Benutzung nicht erkennen.
    monkeypatch.setattr(updates, "_uses_zip", lambda: False)
    (exe.parent / "_internal-0.0.1").mkdir()
    remove_leftovers(exe, None)
    assert (exe.parent / "_internal-0.0.1").is_dir()


def test_update_api_needs_token_and_a_local_caller(tmp_path: Path) -> None:
    engine = SynapseEngine(tmp_path / "synapse.db")
    engine.initialize(hydrate=True)
    try:
        app = create_app(engine, api_token="geheim", require_auth=True)
        auth = {"Authorization": "Bearer geheim"}
        with TestClient(app) as client:
            assert client.get("/api/update").status_code == 401
            assert client.post("/api/update", json={"action": "check"}).status_code == 401
            status = client.get("/api/update", headers=auth).json()
            assert (status["state"], status["current_version"]) == ("unavailable", __version__)
            assert client.post("/api/update", json={"action": "check"}, headers=auth).status_code == 409
        remote = TestClient(app, client=("192.0.2.7", 1234))
        assert remote.post("/api/update", json={"action": "check"}, headers=auth).status_code == 403
    finally:
        engine.close()


def test_all_version_numbers_agree() -> None:
    root = Path(__file__).resolve().parents[2]
    for name in ("package.json", "plugins/synapse-cls/plugin.json"):
        assert json.loads((root / name).read_text(encoding="utf-8"))["version"] == __version__, name
    readme = (root / "README.md").read_text(encoding="utf-8")
    found = re.search(r"\*\*Release:\*\* `v([\d.]+)`", readme)
    assert found is not None and found[1] == __version__


def test_running_program_survives_the_replacement_of_its_file(tmp_path: Path) -> None:
    pytest.importorskip("PyInstaller")
    shutil.copy2(frozen.__file__, tmp_path / "frozen.py")
    (tmp_path / "late.py").write_text("ANSWER = 42\n", encoding="utf-8")
    (tmp_path / "app.py").write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "from frozen import keep_modules_loadable\n"
        "if 'keep' in sys.argv:\n"
        "    keep_modules_loadable()\n"
        "exe = Path(sys.executable)\n"
        "exe.rename(exe.with_name('old'))\n"
        "exe.write_bytes(bytes(1024))\n"
        "from late import ANSWER\n"
        "print(ANSWER)\n",
        encoding="utf-8",
    )
    build = [sys.executable, "-m", "PyInstaller", "--onefile", "--name", ASSET.removesuffix(".exe"), "app.py"]
    subprocess.run(build, cwd=tmp_path, check=True, capture_output=True, timeout=300)
    built = tmp_path / "dist" / ASSET

    def run(argument: str) -> subprocess.CompletedProcess[str]:
        folder = tmp_path / argument
        folder.mkdir()
        program = shutil.copy2(built, folder)
        return subprocess.run([program, argument], capture_output=True, text=True, timeout=120, check=False)

    assert run("keep").stdout.strip() == "42"
    # Gegenprobe: Ohne die Trennung scheitert das Nachladen wirklich.
    assert run("without").returncode != 0


def test_notes_are_saved_before_the_swap_and_a_failed_backup_stops_it(server: ReleaseServer, exe: Path) -> None:
    seen: list[bytes] = []

    def save() -> None:
        seen.append(exe.read_bytes())
        raise RuntimeError("Datenträger voll")

    updater = Updater(exe, on_restart=lambda: None, before_swap=save)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(updates, "_probe", lambda *_args: None)
        status = _install(updater)
    assert seen == [b"alte Version"]
    assert status["state"] == "error" and "Datenträger voll" in status["error"]
    assert exe.read_bytes() == b"alte Version"


# --- Programmordner: Auswahl der Datei, Einsetzen der ZIP, Umstellung der Einzeldatei ---


@pytest.fixture
def with_zip(server: ReleaseServer, program_zip: Callable[..., Path], monkeypatch: pytest.MonkeyPatch) -> Path:
    """Release v99.0.0 mit Einzeldatei und ZIP; die ZIP wird gewählt wie unter Windows."""
    monkeypatch.setattr(updates, "_uses_zip", lambda: True)
    archive = program_zip(exe_name=updates.EXE_ASSET)
    server.files[updates.ZIP_ASSET] = archive.read_bytes()
    server.publish("99.0.0")
    return archive


def _folder_updater(exe: Path, version: str = "6.9.0") -> Updater:
    return Updater(exe, contents=exe.parent / f"_internal-{version}", on_restart=lambda: None)


def _names(folder: Path) -> list[str]:
    return sorted(path.name for path in folder.iterdir())


def _no_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(updates, "_probe", lambda *_args: None)


def test_program_folder_loads_the_zip(server: ReleaseServer, with_zip: Path, exe: Path) -> None:
    updater = _folder_updater(exe)
    updater.check()
    status = updater.status()
    assert (status["state"], status["migrates"], status["total_bytes"]) == ("available", False, with_zip.stat().st_size)


def test_single_file_switches_with_the_zip(server: ReleaseServer, with_zip: Path, exe: Path) -> None:
    updater = _updater(exe)
    updater.check()
    status = updater.status()
    assert (status["state"], status["migrates"], status["total_bytes"]) == ("available", True, with_zip.stat().st_size)


def test_single_file_without_zip_updates_as_before(
    server: ReleaseServer, exe: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(updates, "_uses_zip", lambda: True)
    updater = _updater(exe)
    updater.check()
    status = updater.status()
    assert (status["state"], status["migrates"], status["total_bytes"]) == ("available", False, len(b"neue Version"))


def test_other_systems_keep_the_single_file(
    server: ReleaseServer, with_zip: Path, exe: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(updates, "_uses_zip", lambda: False)
    updater = _updater(exe)
    updater.check()
    status = updater.status()
    assert (status["state"], status["migrates"], status["total_bytes"]) == ("available", False, len(b"neue Version"))


def test_program_folder_waits_for_its_zip(server: ReleaseServer, exe: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(updates, "_uses_zip", lambda: True)
    updater = _folder_updater(exe)
    updater.check()
    assert updater.status()["state"] == "pending"


@pytest.mark.parametrize(
    ("version", "folder", "expected"),
    [(__version__, False, ("available", True)), (__version__, True, ("current", False)), ("0.0.1", False, ("current", False))],
)
def test_same_version_offers_only_the_switch(
    server: ReleaseServer,
    with_zip: Path,
    exe: Path,
    monkeypatch: pytest.MonkeyPatch,
    version: str,
    folder: bool,
    expected: tuple[str, bool],
) -> None:
    # wie test_same_or_older_version_is_no_update: echte Versionsprüfung statt Testquelle
    server.publish(version)
    monkeypatch.setattr(updates, "_open", lambda _url, _open=updates._open: _open(f"{server.base}/latest"))
    monkeypatch.setattr(updates, "_test_source", lambda: None)
    monkeypatch.setattr(updates, "_require_safe_url", lambda _url: None)
    updater = _folder_updater(exe, __version__) if folder else _updater(exe)
    updater.check()
    assert (updater.status()["state"], updater.status()["migrates"]) == expected


def test_check_forgets_an_earlier_switch(server: ReleaseServer, with_zip: Path, exe: Path) -> None:
    updater = _updater(exe)
    updater.check()
    assert updater.status()["migrates"] is True
    server.release = {"tag_name": "v99.0.0"}  # unvollständige Antwort
    updater.check()
    assert (updater.status()["state"], updater.status()["migrates"]) == ("error", False)


def test_zip_update_unpacks_the_folder_and_swaps_the_exe(
    server: ReleaseServer, with_zip: Path, exe: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[str] = []
    updater = _updater(exe)

    def probe(path: Path, version: str) -> None:
        seen.append(updater.status()["state"])
        assert (path.read_bytes(), version) == (b"neue Version", "99.0.0")
        assert (path.parent / "_internal-99.0.0" / "base_library.zip").read_bytes() == b"stdlib"

    original = update_archive.unpack_files

    def unpack(*args: Any) -> None:
        seen.append(updater.status()["state"])
        original(*args)

    monkeypatch.setattr(update_archive, "unpack_files", unpack)
    monkeypatch.setattr(updates, "_probe", probe)
    status = _install(updater)
    assert status["state"] == "ready", status
    assert seen == ["unpacking", "verifying"]
    assert exe.read_bytes() == b"neue Version"
    assert (exe.parent / "_internal-99.0.0" / "dist" / "index.html").read_bytes() == b'<div id="root"></div>'
    assert [p.read_bytes() for p in exe.parent.glob("*.old-*")] == [b"alte Version"]
    assert _names(exe.parent) == sorted(["_internal-99.0.0", exe.name, *(p.name for p in exe.parent.glob("*.old-*"))])


def test_folder_is_named_after_the_version_of_the_release(
    server: ReleaseServer, exe: Path, program_zip: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(updates, "_uses_zip", lambda: True)
    server.files[updates.ZIP_ASSET] = program_zip("100.2.3", exe_name=updates.EXE_ASSET).read_bytes()
    server.publish("100.2.3")
    _no_probe(monkeypatch)
    status = _install(_updater(exe))
    assert status["state"] == "ready", status
    assert (exe.parent / "_internal-100.2.3" / "base_library.zip").read_bytes() == b"stdlib"


def test_failed_probe_removes_the_new_folder_and_keeps_the_old_exe(
    server: ReleaseServer, with_zip: Path, exe: Path
) -> None:
    status = _install(_updater(exe))  # echter Probestart: b"neue Version" ist kein Programm
    assert status["state"] == "error" and "alte bleibt" in status["error"]
    assert exe.read_bytes() == b"alte Version"
    assert _names(exe.parent) == [exe.name]


def test_zip_for_another_version_never_touches_the_installation(
    server: ReleaseServer, exe: Path, program_zip: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(updates, "_uses_zip", lambda: True)
    server.files[updates.ZIP_ASSET] = program_zip("98.0.0", exe_name=updates.EXE_ASSET).read_bytes()
    server.publish("99.0.0")
    _no_probe(monkeypatch)
    status = _install(_updater(exe))
    assert status["state"] == "error" and "Unerlaubter Eintrag" in status["error"]
    assert exe.read_bytes() == b"alte Version"
    assert _names(exe.parent) == [exe.name]


def _prepared_folder(exe: Path, archive_path: Path) -> Path:
    folder = exe.parent / "_internal-99.0.0"
    with zipfile.ZipFile(archive_path) as archive:
        layout = update_archive.read_layout(archive, "99.0.0", updates.EXE_ASSET)
        update_archive.unpack_files(archive, layout, folder)
    return folder


def test_existing_identical_folder_is_reused(
    server: ReleaseServer, with_zip: Path, exe: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = _prepared_folder(exe, with_zip)
    (folder / "modules.pyz").write_bytes(b"von einem laufenden Prozess")
    _no_probe(monkeypatch)
    with open(folder / "base_library.zip", "rb"):  # ein laufender Prozess benutzt den Ordner
        status = _install(_updater(exe))
    assert status["state"] == "ready", status
    assert (folder / "modules.pyz").read_bytes() == b"von einem laufenden Prozess"
    assert exe.read_bytes() == b"neue Version"


def test_reused_old_folder_survives_the_cleanup_of_another_process(
    server: ReleaseServer, with_zip: Path, exe: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Ein passender Ordner von vorgestern, etwa aus einem abgebrochenen Update. Während des Probestarts startet ein
    # anderer SYNAPSE und räumt auf; danach braucht die neue EXE den Ordner.
    folder = _prepared_folder(exe, with_zip)
    os.utime(folder, (1, 1))

    def probe_while_another_process_cleans_up(*_args: object) -> None:
        update_archive.remove_unused_folders(exe.parent, None, "6.9.0", abandoned_after_s=86_400)

    monkeypatch.setattr(updates, "_probe", probe_while_another_process_cleans_up)
    status = _install(_updater(exe))
    assert status["state"] == "ready", status
    assert (folder / "base_library.zip").read_bytes() == b"stdlib"


@pytest.mark.skipif(sys.platform != "win32", reason="Nur Windows sperrt einen benutzten Ordner gegen Umbenennen")
def test_different_folder_in_use_stops_the_update(
    server: ReleaseServer, with_zip: Path, exe: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = exe.parent / "_internal-99.0.0"
    folder.mkdir()
    (folder / "base_library.zip").write_bytes(b"anders")
    _no_probe(monkeypatch)
    with open(folder / "base_library.zip", "rb"):
        status = _install(_updater(exe))
    assert status["state"] == "error"
    assert "Der Ordner _internal-99.0.0 wird noch von einem laufenden SYNAPSE benutzt" in status["error"]
    assert (folder / "base_library.zip").read_bytes() == b"anders"
    assert exe.read_bytes() == b"alte Version"
    assert _names(exe.parent) == sorted([exe.name, folder.name])


def test_different_unused_folder_is_replaced(
    server: ReleaseServer, with_zip: Path, exe: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = exe.parent / "_internal-99.0.0"
    folder.mkdir()
    (folder / "base_library.zip").write_bytes(b"anders")
    _no_probe(monkeypatch)
    status = _install(_updater(exe))
    assert status["state"] == "ready", status
    assert (folder / "base_library.zip").read_bytes() == b"stdlib"
    assert list(exe.parent.glob("*.trash-*")) == []


@pytest.mark.parametrize(("spare", "downloaded"), [(-1, False), (0, True)])
def test_too_little_space_is_refused_before_download_and_before_unpacking(
    server: ReleaseServer, with_zip: Path, exe: Path, monkeypatch: pytest.MonkeyPatch, spare: int, downloaded: bool
) -> None:
    # Vor dem Laden braucht es das Vierfache der ZIP, danach die entpackte Größe plus Reserve.
    free = 4 * with_zip.stat().st_size + spare
    monkeypatch.setattr(updates.shutil, "disk_usage", lambda _path: SimpleNamespace(free=free))
    _no_probe(monkeypatch)
    status = _install(_updater(exe))
    assert status["state"] == "error" and "Zu wenig freier Speicherplatz" in status["error"]
    assert (status["loaded_bytes"] == with_zip.stat().st_size) is downloaded
    assert exe.read_bytes() == b"alte Version"
    assert _names(exe.parent) == [exe.name]


# --- Review Focus ---


def test_virus_scanner_lock_on_the_new_folder_is_waited_out(
    server: ReleaseServer, with_zip: Path, exe: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_replace = os.replace
    locked: list[str] = []

    def replace(source: Any, target: Any) -> None:
        if ".new-" in Path(source).name and Path(source).is_dir() and len(locked) < 2:
            locked.append(str(source))
            raise PermissionError("Ein Virenscanner prüft den Ordner gerade.")
        real_replace(source, target)

    monkeypatch.setattr(updates.os, "replace", replace)
    monkeypatch.setattr(updates.time, "sleep", lambda _seconds: None)
    _no_probe(monkeypatch)
    status = _install(_updater(exe))
    assert status["state"] == "ready", status
    assert len(locked) == 2
    assert (exe.parent / "_internal-99.0.0" / "base_library.zip").read_bytes() == b"stdlib"


def test_full_disk_while_unpacking_leaves_nothing_behind(
    server: ReleaseServer, with_zip: Path, exe: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(_archive: Any, _layout: Any, target: Path) -> None:
        target.mkdir(parents=True)
        (target / "teil").write_bytes(b"x")
        raise OSError(28, "No space left on device")

    probed: list[object] = []
    monkeypatch.setattr(update_archive, "unpack_files", full)
    monkeypatch.setattr(updates, "_probe", lambda *args: probed.append(args))
    status = _install(_updater(exe))
    assert status["state"] == "error" and "No space left on device" in status["error"]
    assert probed == []
    assert exe.read_bytes() == b"alte Version"
    assert _names(exe.parent) == [exe.name]


def test_update_in_a_folder_with_spaces_and_umlauts(
    server: ReleaseServer, with_zip: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "Prögramme mit Leerzeichen"
    folder.mkdir()
    exe = folder / ASSET
    exe.write_bytes(b"alte Version")
    _no_probe(monkeypatch)
    status = _install(_folder_updater(exe))
    assert status["state"] == "ready", status
    assert exe.read_bytes() == b"neue Version"
    assert (folder / "_internal-99.0.0" / "dist" / "index.html").is_file()


def test_renamed_exe_is_updated_in_place(
    server: ReleaseServer, with_zip: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    exe = tmp_path / ("synapse.exe" if sys.platform == "win32" else "synapse")
    exe.write_bytes(b"alte Version")
    _no_probe(monkeypatch)
    status = _install(_updater(exe))
    assert status["state"] == "ready", status
    assert exe.read_bytes() == b"neue Version"
    assert (tmp_path / "_internal-99.0.0").is_dir()
    assert not (tmp_path / ASSET).exists()


def test_interrupted_update_does_not_block_the_next_one(
    server: ReleaseServer, with_zip: Path, exe: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    leftover = exe.parent / "_internal-99.0.0.new-deadbeef"
    leftover.mkdir()
    (leftover / "teil").write_bytes(b"x")
    exe.with_name(f"{exe.stem}.new-deadbeef.zip").write_bytes(b"halb")
    _no_probe(monkeypatch)
    status = _install(_updater(exe))
    assert status["state"] == "ready", status
    assert (exe.parent / "_internal-99.0.0" / "base_library.zip").read_bytes() == b"stdlib"
