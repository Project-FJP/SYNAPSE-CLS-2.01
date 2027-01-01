"""Start per Doppelklick: einmaliger Anmeldecode, laufende Instanz wiederfinden, freier Port."""

from __future__ import annotations

import json
import socket
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from synapse_cls import SynapseEngine, desktop
from synapse_cls.api.app import create_app
from synapse_cls.desktop import LaunchCodes

TOKEN = "test-token"


@pytest.fixture
def codes() -> LaunchCodes:
    return LaunchCodes()


@pytest.fixture
def client(tmp_path: Path, codes: LaunchCodes):
    eng = SynapseEngine(tmp_path / "s.db")
    yield TestClient(create_app(eng, api_token=TOKEN, require_auth=True, launch_codes=codes))
    eng.close()


def test_code_gives_token_exactly_once(client: TestClient, codes: LaunchCodes) -> None:
    code = codes.issue()
    assert client.post("/api/launch", json={"code": code}).json() == {"token": TOKEN}
    assert client.post("/api/launch", json={"code": code}).status_code == 403
    assert client.post("/api/launch", json={"code": "falsch"}).status_code == 403


def test_code_expires(client: TestClient, codes: LaunchCodes, monkeypatch: pytest.MonkeyPatch) -> None:
    code = codes.issue()
    now = desktop.time.monotonic()
    monkeypatch.setattr(desktop.time, "monotonic", lambda: now + desktop.CODE_LIFETIME_S + 1)
    assert client.post("/api/launch", json={"code": code}).status_code == 403


def test_new_code_needs_secret_of_this_run(client: TestClient, codes: LaunchCodes) -> None:
    assert client.post("/api/launch-code", json={"secret": "x"}).status_code == 403
    code = client.post("/api/launch-code", json={"secret": codes.secret}).json()["code"]
    assert client.post("/api/launch", json={"code": code}).json() == {"token": TOKEN}


def test_launch_routes_do_not_exist_without_desktop_support(tmp_path: Path) -> None:
    eng = SynapseEngine(tmp_path / "s.db")
    try:
        client = TestClient(create_app(eng, api_token=TOKEN, require_auth=True))
        assert client.post("/api/launch", json={"code": "x"}).status_code == 401
    finally:
        eng.close()


def test_instance_file_is_private_and_removed_only_by_its_owner(tmp_path: Path, codes: LaunchCodes) -> None:
    desktop.write_instance(tmp_path, "http://127.0.0.1:8001", codes)
    path = tmp_path / desktop.INSTANCE_FILE
    assert json.loads(path.read_text()) == {"url": "http://127.0.0.1:8001", "secret": codes.secret}
    if desktop.os.name == "posix":
        assert path.stat().st_mode & 0o077 == 0
    desktop.remove_instance(tmp_path, LaunchCodes())
    assert path.exists()
    desktop.remove_instance(tmp_path, codes)
    assert not path.exists()


def test_stale_or_foreign_instance_file_is_ignored(tmp_path: Path) -> None:
    assert desktop.link_to_running_instance(tmp_path) is None
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        dead = sock.getsockname()[1]
    path = tmp_path / desktop.INSTANCE_FILE
    for content in ("kaputt", json.dumps({"url": f"http://127.0.0.1:{dead}", "secret": "x"}),
                    json.dumps({"url": "http://example.com", "secret": "x"})):
        path.write_text(content)
        assert desktop.link_to_running_instance(tmp_path) is None


def test_busy_port_is_skipped() -> None:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        busy = sock.getsockname()[1]
        assert desktop.free_port("127.0.0.1", busy) != busy


@pytest.mark.parametrize(
    ("argv", "frozen", "tty", "expected"),
    [([], True, True, True), ([], True, False, False), ([], False, True, False), (["--mode", "mcp"], True, True, False)],
)
def test_only_double_click_starts_desktop_mode(argv, frozen, tty, expected) -> None:
    assert desktop.is_double_click(argv, frozen=frozen, interactive=tty) is expected


@pytest.mark.parametrize(
    ("console", "unpacker", "expected"),
    [([10], False, True), ([20, 10], False, False), ([20, 10], True, True), ([30, 20, 10], True, False)],
)
def test_console_belongs_to_us_only_after_a_double_click(
    monkeypatch: pytest.MonkeyPatch, console: list[int], unpacker: bool, expected: bool
) -> None:
    # 10 = dieser Prozess, 20 = Elternprozess (Entpacker der Einzeldatei oder cmd.exe), 30 = fremde Konsole
    monkeypatch.setattr(desktop.os, "getpid", lambda: 10)
    monkeypatch.setattr(desktop.os, "getppid", lambda: 20)
    assert desktop.console_is_ours(console, unpacker=unpacker) is expected


@pytest.mark.skipif(sys.platform != "win32", reason="GetConsoleProcessList gibt es nur unter Windows")
def test_program_folder_leaves_the_console_of_its_parent_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    def fill(buffer, _size: int) -> int:
        buffer[0], buffer[1] = 20, 10
        return 2

    kernel32 = SimpleNamespace(GetConsoleProcessList=fill)
    monkeypatch.setattr(desktop.ctypes, "windll", SimpleNamespace(kernel32=kernel32))
    monkeypatch.setattr(desktop.os, "getpid", lambda: 10)
    monkeypatch.setattr(desktop.os, "getppid", lambda: 20)
    monkeypatch.setattr(desktop, "contents_dir", lambda: Path("C:/SYNAPSE/_internal-1.0.0"))
    assert desktop.owns_console(frozen=True) is False
    monkeypatch.setattr(desktop, "contents_dir", lambda: None)
    assert desktop.owns_console(frozen=True) is True
