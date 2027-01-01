"""run_api_server: Das Beenden darf nicht an einer Verbindung hängen, die das Gegenüber zurückgesetzt hat."""

from __future__ import annotations

import socket
import struct
import threading
from pathlib import Path

import pytest

from synapse_cls import SynapseEngine
from synapse_cls.api_server import ServerHooks, run_api_server
from synapse_cls.desktop import INSTANCE_FILE


def _reset_by_peer(_sock: socket.socket, _how: int) -> None:
    raise ConnectionResetError(10054, "Eine vorhandene Verbindung wurde vom Remotehost geschlossen")


def test_server_ends_although_a_reset_connection_stays_attached(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unter Windows blieb der Prozess nach dem Schließen des Fensters manchmal für immer stehen.

    Nach einem RST warf `sock.shutdown()` in asyncios `_call_connection_lost` (WinError 10054). Der Transport löst
    sich dann nie vom Server, und uvicorn wartet beim Beenden ohne Zeitgrenze in `Server.wait_closed()`.
    Ein RST allein löst das nicht verlässlich aus (in Probeläufen nie), darum wirft `shutdown()` hier so wie in den
    Protokollen der Hänger.
    """
    config_dir, static_dir = tmp_path / "config", tmp_path / "dist"
    config_dir.mkdir()
    static_dir.mkdir()
    (static_dir / "index.html").write_text('<div id="root"></div>', encoding="utf-8")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = int(probe.getsockname()[1])
    engine = SynapseEngine(tmp_path / "s.db")
    engine.initialize()
    ready = threading.Event()
    hooks = ServerHooks(on_ready=lambda _url, _codes: ready.set())
    outcome: dict[str, bool] = {}

    def serve() -> None:
        outcome["restart"] = run_api_server(
            engine,
            host="127.0.0.1",
            port=port,
            api_token="test-token",
            config_dir=config_dir,
            backup_dir=tmp_path / "backups",
            vault_dir=None,
            static_dir=static_dir,
            hooks=hooks,
        )

    # daemon: Hängt der Server doch, hält er wenigstens die Testsuite nicht auf.
    server = threading.Thread(target=serve, name="api-server", daemon=True)
    server.start()
    assert ready.wait(30)
    assert (config_dir / INSTANCE_FILE).exists()

    with socket.create_connection(("127.0.0.1", port)) as client:
        client.sendall(b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert client.recv(65536).startswith(b"HTTP/1.1 200")
        monkeypatch.setattr(socket.socket, "shutdown", _reset_by_peer)
        # SO_LINGER 0: close() schickt RST statt FIN.
        client.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))

    hooks.stop()
    server.join(timeout=10)

    assert not server.is_alive(), "run_api_server ist nach dem Beenden nicht zurückgekehrt"
    assert outcome == {"restart": False}
    assert not (config_dir / INSTANCE_FILE).exists()
    assert engine.storage._closed
