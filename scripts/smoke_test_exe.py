"""Startet die gepackte SYNAPSE-CLS-Datei in allen drei Modi und prüft, ob sie wirklich funktioniert.

Aufruf: python scripts/smoke_test_exe.py dist/synapse-cls.exe
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

TIMEOUT_S = 90


def check(label: str, ok: bool, detail: object = "") -> None:
    if not ok:
        raise SystemExit(f"FEHLER {label}: {detail}")
    print(f"ok     {label}")


def test_selftest(exe: str, env: dict[str, str]) -> None:
    out = subprocess.run(
        [exe, "--mode", "selftest"], env=env, capture_output=True, timeout=TIMEOUT_S, check=False
    )
    check("selftest", out.returncode == 0 and b'"status": "ok"' in out.stdout, out.stderr[-2000:])
    check("Laufzeit für das Sprachmodell", b'"meaning_runtime": true' in out.stdout, out.stdout[-2000:])


def _request(url: str, body: dict[str, Any] | None = None, token: str = "") -> str:
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=10) as res:
        return res.read().decode("utf-8")


def test_api(exe: str, env: dict[str, str], db_path: Path) -> None:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(
        [exe, "--mode", "api", "--port", str(port), "--db-path", str(db_path)], env=env
    )
    try:
        deadline = time.monotonic() + TIMEOUT_S
        while True:
            try:
                health = json.loads(_request(f"{base}/health"))
                break
            except OSError as exc:
                if proc.poll() is not None or time.monotonic() >= deadline:
                    raise SystemExit(f"FEHLER API startet nicht: {exc}") from exc
                time.sleep(0.5)
        check("API /health", health["status"] == "ok", health)
        check("Observatory-Oberfläche", '<div id="root">' in _request(f"{base}/"))
        try:
            _request(f"{base}/api/state")
            status = 200
        except urllib.error.HTTPError as exc:
            status = exc.code
        check("API ohne Token gesperrt", status == 401, status)
        env_text = (Path(env["SYNAPSE_CONFIG_DIR"]) / ".env").read_text(encoding="utf-8")
        token = env_text.split("SYNAPSE_API_TOKEN=", 1)[1].split()[0]
        note = {"agent_id": "hermes", "text": "The login service uses port 9443."}
        _request(f"{base}/remember", note, token)
        recall = json.loads(
            _request(
                f"{base}/recall", {"query_text": "Which port does the login service use?"}, token
            )
        )
        check("API merken und abrufen", recall["semantic_triples"][0]["object"] == "9443", recall)
        _request(f"{base}/api/shutdown", {}, token)
        proc.wait(timeout=30)
        check("API beendet sich", True)
    finally:
        if proc.poll() is None:
            proc.kill()


def test_desktop(exe: str, env: dict[str, str], db_path: Path) -> None:
    """Startet wie beim Doppelklick; der Browser wird durch einen harmlosen Befehl ersetzt."""
    env = env | {"BROWSER": f'"{sys.executable}" -c pass %s'}
    command = [exe, "--desktop", "--db-path", str(db_path)]
    instance_file = Path(env["SYNAPSE_CONFIG_DIR"]) / "running-ui.json"
    proc = subprocess.Popen(command, env=env)
    try:
        deadline = time.monotonic() + TIMEOUT_S
        while not instance_file.is_file():
            if proc.poll() is not None or time.monotonic() >= deadline:
                raise SystemExit("FEHLER Desktop-Start: keine laufende Oberfläche")
            time.sleep(0.5)
        time.sleep(0.5)
        instance = json.loads(instance_file.read_text(encoding="utf-8"))
        url = instance["url"]
        code = json.loads(_request(f"{url}/api/launch-code", {"secret": instance["secret"]}))["code"]
        token = json.loads(_request(f"{url}/api/launch", {"code": code}))["token"]
        meaning = json.loads(_request(f"{url}/api/meaning", token=token))
        check("Desktop-Start meldet an", meaning["state"] == "missing", meaning)
        second = subprocess.run(command, env=env, timeout=TIMEOUT_S, check=False)
        check("Zweiter Start öffnet die laufende Oberfläche", second.returncode == 0)
        _request(f"{url}/api/shutdown", {}, token)
        proc.wait(timeout=30)
        check("Vermerk der Oberfläche entfernt", not instance_file.exists())
    finally:
        if proc.poll() is None:
            proc.kill()


def test_mcp(exe: str, env: dict[str, str], db_path: Path) -> None:
    proc = subprocess.Popen(
        [exe, "--mode", "mcp", "--db-path", str(db_path)],
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    assert proc.stdin is not None and proc.stdout is not None
    watchdog = threading.Timer(TIMEOUT_S, proc.kill)
    watchdog.start()

    def send(message: dict[str, Any]) -> None:
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
        proc.stdin.flush()

    def answer(request_id: int) -> dict[str, Any]:
        for line in proc.stdout:
            message = json.loads(line)
            if message.get("id") == request_id:
                return message
        raise SystemExit("FEHLER MCP: Server hat sich ohne Antwort beendet.")

    try:
        client = {"name": "smoke-test", "version": "1"}
        params = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": client}
        send({"id": 1, "method": "initialize", "params": params})
        check("MCP initialize", "result" in answer(1))
        send({"method": "notifications/initialized"})
        send({"id": 2, "method": "tools/list"})
        tools = {t["name"] for t in answer(2)["result"]["tools"]}
        check("MCP Werkzeuge", {"remember", "recall"} <= tools, tools)
        arguments = {"query_text": "Which port does the login service use?", "agent_id": "claude"}
        send({"id": 3, "method": "tools/call", "params": {"name": "recall", "arguments": arguments}})
        result = answer(3)
        check("MCP abrufen", "9443" in json.dumps(result), result)
        proc.stdin.close()
        proc.wait(timeout=30)
    finally:
        watchdog.cancel()
        if proc.poll() is None:
            proc.kill()


def main() -> None:
    exe = str(Path(sys.argv[1]).resolve())
    with tempfile.TemporaryDirectory(prefix="synapse-smoke-", ignore_cleanup_errors=True) as tmp:
        env = {k: v for k, v in os.environ.items() if not k.startswith("SYNAPSE_")}
        env |= {"SYNAPSE_DATA_DIR": tmp, "SYNAPSE_CONFIG_DIR": str(Path(tmp) / "config")}
        # Fremdes Arbeitsverzeichnis: Die Oberfläche muss aus der EXE kommen, nicht aus ./dist.
        os.chdir(tmp)
        try:
            test_selftest(exe, env)
            test_api(exe, env, Path(tmp) / "smoke.db")
            test_desktop(exe, env, Path(tmp) / "smoke.db")
            test_mcp(exe, env, Path(tmp) / "smoke.db")
        finally:
            os.chdir(Path(exe).parent)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()
