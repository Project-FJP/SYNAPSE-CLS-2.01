from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from synapse_cls import frozen, updates
from synapse_cls.api.app import create_app
from synapse_cls.core.engine import SynapseEngine
from synapse_cls.updates import UpdateError, Updater, parse_release, remove_leftovers, swap
from synapse_cls.version import __version__

ASSET = "synapse-cls.exe" if sys.platform == "win32" else "synapse-cls"


class ReleaseServer:
    """Echter HTTP-Server mit einer GitHub-ähnlichen Antwort und einer Download-Datei."""

    def __init__(self, base: str) -> None:
        self.base = base
        self.payload = b"neue Version"
        self.release: dict[str, Any] = {}
        self.redirect: str | None = None
        self.publish("99.0.0")

    def publish(self, version: str, **asset: Any) -> None:
        entry = {
            "name": ASSET,
            "state": "uploaded",
            "size": len(self.payload),
            "digest": f"sha256:{hashlib.sha256(self.payload).hexdigest()}",
            "browser_download_url": f"{self.base}/file",
        }
        self.release = {"tag_name": f"v{version}", "assets": [entry | asset]}


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[ReleaseServer]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/file" and source.redirect:
                self.send_response(302)
                self.send_header("Location", source.redirect)
                self.end_headers()
                return
            body = source.payload if self.path == "/file" else json.dumps(source.release).encode()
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
    names = {"old": ".old-1", "abandoned": ".new-1", "running": ".new-2"}
    paths = {key: exe.with_name(f"{exe.stem}{name}{exe.suffix}") for key, name in names.items()}
    for path in paths.values():
        path.write_bytes(b"x")
    os.utime(paths["abandoned"], (1, 1))
    remove_leftovers(exe)
    assert sorted(exe.parent.iterdir()) == sorted([exe, paths["running"]])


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
    manifests = (
        "package.json",
        "plugins/synapse-cls/plugin.json",
        "plugins/synapse-cls/.claude-plugin/plugin.json",
    )
    for name in manifests:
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
