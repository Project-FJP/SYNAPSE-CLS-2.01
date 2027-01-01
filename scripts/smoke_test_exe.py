"""Startet die gepackte SYNAPSE-CLS-Datei in allen Modi, aktualisiert sie einmal und prüft, ob sie wirklich funktioniert.

Aufruf für beide Formen der Windows-Release:

    python scripts/smoke_test_exe.py dist/synapse-cls.exe --zip dist/synapse-cls-windows-x64.zip
    python scripts/smoke_test_exe.py dist/synapse-cls-windows-x64.zip

- Einzeldatei: Ohne `--zip` bietet das Update die Einzeldatei selbst an, mit `--zip` dazu den Programmordner; dann
  ist das Update die Umstellung auf den Programmordner.
- Programmordner: Die ZIP wird in einen Temp-Ordner entpackt wie von Hand; das Update bietet dieselbe ZIP an.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

TIMEOUT_S = 90
EXE_ASSET = "synapse-cls.exe"
ZIP_ASSET = "synapse-cls-windows-x64.zip"
# Die Einzeldatei ist gut 50 MB groß, die EXE des Programmordners nur wenige MB.
PROGRAM_FOLDER_EXE_MAX_BYTES = 40_000_000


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


def _sign_in(instance_file: Path, previous_secret: str = "") -> tuple[str, str]:
    """Wartet auf eine (neue) laufende Oberfläche und meldet sich wie der Browser an."""
    deadline = time.monotonic() + TIMEOUT_S
    while time.monotonic() < deadline:
        try:
            instance = json.loads(instance_file.read_text(encoding="utf-8"))
            if instance["secret"] != previous_secret:
                url = instance["url"]
                code = json.loads(_request(f"{url}/api/launch-code", {"secret": instance["secret"]}))["code"]
                return url, json.loads(_request(f"{url}/api/launch", {"code": code}))["token"]
        except (OSError, ValueError):
            pass
        time.sleep(0.5)
    raise SystemExit("FEHLER Desktop-Start: keine laufende Oberfläche")


def test_desktop(exe: str, env: dict[str, str], db_path: Path) -> None:
    """Startet wie beim Doppelklick; der Browser wird durch einen harmlosen Befehl ersetzt."""
    vault_dir = db_path.parent / "Mein Vault"
    vault_dir.mkdir()
    env = env | {"BROWSER": f'"{sys.executable}" -c pass %s', "SYNAPSE_VAULT_DIR": str(vault_dir)}
    command = [exe, "--mode", "api", "--browser", "--db-path", str(db_path)]
    instance_file = Path(env["SYNAPSE_CONFIG_DIR"]) / "running-ui.json"
    proc = subprocess.Popen(command, env=env)
    try:
        url, token = _sign_in(instance_file)
        meaning = json.loads(_request(f"{url}/api/meaning", token=token))
        check("Desktop-Start meldet an", meaning["state"] == "missing", meaning)
        second = subprocess.run(command, env=env, timeout=TIMEOUT_S, check=False)
        check("Zweiter Start öffnet die laufende Oberfläche", second.returncode == 0)
        backups = f"{url}/api/backups"
        created = json.loads(_request(backups, {"action": "create"}, token))["backups"][0]
        check("Sicherung enthält die Notiz", created["notes"] == 1, created)
        _request(f"{url}/remember", {"agent_id": "hermes", "text": "Diese Notiz soll wieder verschwinden."}, token)
        restored = json.loads(_request(backups, {"action": "restore", "name": created["name"]}, token))
        kinds = {b["kind"]: b["notes"] for b in restored["backups"]}
        check("Jetziger Stand vor dem Wiederherstellen gesichert", kinds.get("restore") == 2, restored)
        check("Tägliche Sicherung angelegt", "daily" in kinds, restored)
        episodes = _request(f"{url}/api/state", token=token)
        check("Alter Stand wiederhergestellt", "wieder verschwinden" not in episodes)
        context = subprocess.run(
            [exe, "--mode", "context", "--db-path", str(db_path)], env=env, capture_output=True, timeout=TIMEOUT_S, check=False
        )
        check("Wissen für den Sitzungsbeginn", "9443" in context.stdout.decode("utf-8"), context)
        vault = json.loads(_request(f"{url}/api/vault", {"action": "connect", "path": str(vault_dir)}, token))
        files = list((vault_dir / "00_Synapse_Memory" / "notes").glob("*.md"))
        check("Notiz liegt lesbar im Obsidian-Vault", len(files) == 1 and vault["error"] is None, vault)
        _request(f"{url}/api/shutdown", {}, token)
        proc.wait(timeout=30)
        check("Vermerk der Oberfläche entfernt", not instance_file.exists())
    finally:
        if proc.poll() is None:
            proc.kill()


class McpProcess:
    """Startet die EXE als MCP-Server, wie Claude und Hermes es tun."""

    def __init__(self, command: list[str], env: dict[str, str]) -> None:
        self.proc = subprocess.Popen(
            command,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        self._watchdog = threading.Timer(4 * TIMEOUT_S, self.proc.kill)
        self._watchdog.start()
        self._last_id = 0

    def __enter__(self) -> McpProcess:
        client = {"name": "smoke-test", "version": "1"}
        params = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": client}
        check("MCP initialize", "result" in self.call("initialize", params))
        self._send({"method": "notifications/initialized"})
        return self

    def __exit__(self, *_exc: object) -> None:
        self._watchdog.cancel()
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=30)
        finally:
            if self.proc.poll() is None:
                self.proc.kill()

    def _send(self, message: dict[str, Any]) -> None:
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
        self.proc.stdin.flush()

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._last_id += 1
        self._send({"id": self._last_id, "method": method, "params": params or {}})
        for line in self.proc.stdout:
            message = json.loads(line)
            if message.get("id") == self._last_id:
                return message
        raise SystemExit("FEHLER MCP: Server hat sich ohne Antwort beendet.")

    def recall(self) -> str:
        arguments = {"query_text": "Which port does the login service use?", "agent_id": "claude"}
        return json.dumps(self.call("tools/call", {"name": "recall", "arguments": arguments}))


def _mcp_command(exe: str, db_path: Path) -> list[str]:
    return [exe, "--mode", "mcp", "--db-path", str(db_path)]


def test_integration(exe: str, env: dict[str, str], db_path: Path) -> None:
    """Verbindet ein nachgestelltes Hermes und startet danach genau den eingetragenen Befehl."""
    folder = db_path.parent / "hermes"
    folder.mkdir()
    config = folder / "config.yaml"
    original = "# eigene Einstellungen\nmodel: gemma\n"
    config.write_text(original, encoding="utf-8")
    env = env | {"BROWSER": f'"{sys.executable}" -c pass %s', "HERMES_HOME": str(folder)}
    proc = subprocess.Popen([exe, "--mode", "api", "--browser", "--db-path", str(db_path)], env=env)
    try:
        url, token = _sign_in(Path(env["SYNAPSE_CONFIG_DIR"]) / "running-ui.json")
        api = f"{url}/api/integrations"
        changed = json.loads(_request(api, {"id": "hermes", "action": "connect"}, token))
        check("Hermes verbunden", changed["state"] == "connected", changed)
        check("Übrige Einstellungen erhalten", config.read_text(encoding="utf-8").startswith(original))
        check("Sicherung angelegt", Path(changed["backup"]).read_text(encoding="utf-8") == original)
        template = json.loads(_request(api, {"id": "json", "action": "template"}, token))
        entry = json.loads(template["text"])["mcpServers"]["synapse-cls"]
        kept = {"PATH": os.environ["PATH"]}
        with McpProcess([entry["command"], *entry["args"]], kept | entry["env"]) as mcp:
            answer = mcp.call("tools/call", {"name": "remember", "arguments": {"text": "Der Drucker steht im Keller."}})
            check("Eingetragener Befehl startet und darf merken", not answer["result"].get("isError"), answer)
        _request(api, {"id": "hermes", "action": "disconnect"}, token)
        check("Hermes getrennt", "synapse" not in config.read_text(encoding="utf-8"))
        _request(f"{url}/api/shutdown", {}, token)
        proc.wait(timeout=30)
    finally:
        if proc.poll() is None:
            proc.kill()


def test_mcp(exe: str, env: dict[str, str], db_path: Path) -> None:
    with McpProcess(_mcp_command(exe, db_path), env) as mcp:
        tools = {t["name"] for t in mcp.call("tools/list")["result"]["tools"]}
        check("MCP Werkzeuge", {"remember", "recall"} <= tools, tools)
        result = mcp.recall()
        check("MCP abrufen", "9443" in result, result)


def _unpack(archive: Path, into: Path) -> Path:
    """Entpackt die ZIP des Programmordners, wie es ein Nutzer von Hand tut; gibt den Pfad der EXE darin zurück."""
    with zipfile.ZipFile(archive) as zf:
        zf.extractall(into)
    exe = into / EXE_ASSET
    check("ZIP enthält die EXE", exe.is_file(), sorted(path.name for path in into.iterdir()))
    return exe


def _renamable(folder: Path) -> bool:
    """Lässt sich der Ordner umbenennen? Benennt bei Erfolg sofort zurück. Ein benutzter Versionsordner darf es nicht."""
    moved = folder.with_name(f"{folder.name}.probe")
    try:
        folder.rename(moved)
    except OSError:
        return False
    moved.rename(folder)
    return True


def _serve_release(exe: Path, archive: Path | None) -> tuple[ThreadingHTTPServer, str]:
    """Bietet die EXE selbst und, wenn gegeben, die ZIP als neue Version an, in der Form der GitHub-Antwort."""
    version = json.loads(subprocess.run([exe, "--mode", "selftest"], capture_output=True, check=True).stdout)["version"]
    files = {EXE_ASSET: exe.read_bytes()}
    if archive is not None:
        files[ZIP_ASSET] = archive.read_bytes()
    digests = {name: hashlib.sha256(payload).hexdigest() for name, payload in files.items()}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path.startswith("/file/"):
                payload = files.get(self.path.removeprefix("/file/"))
                if payload is None:
                    self.send_error(404)
                    return
                body = payload
            else:
                base = f"http://127.0.0.1:{self.server.server_port}"
                assets = [
                    {
                        "name": name,
                        "state": "uploaded",
                        "size": len(payload),
                        "digest": f"sha256:{digests[name]}",
                        "browser_download_url": f"{base}/file/{name}",
                    }
                    for name, payload in files.items()
                ]
                body = json.dumps({"tag_name": f"v{version}", "assets": assets}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, version


def test_update(exe: str, env: dict[str, str], db_path: Path, archive: Path | None) -> None:
    """Tauscht eine Kopie per Update aus, während ein MCP-Prozess aus derselben Datei läuft.

    Mit `archive` bietet das Update die ZIP des Programmordners an: Eine Einzeldatei stellt damit auf den
    Programmordner um, ein Programmordner setzt seinen Versionsordner wieder ein und tauscht nur die EXE.
    """
    source = Path(exe)
    onedir = any(path.is_dir() and path.name.startswith("_internal-") for path in source.parent.iterdir())
    folder = db_path.parent / "Programm mit Leerzeichen"
    if onedir:
        shutil.copytree(source.parent, folder)
        program = folder / source.name
    else:
        folder.mkdir()
        program = Path(shutil.copy2(source, folder))
    identity = program.stat().st_ino
    server, version = _serve_release(program, archive)
    env = env | {
        "BROWSER": f'"{sys.executable}" -c pass %s',
        "SYNAPSE_UPDATE_TEST_SOURCE": f"http://127.0.0.1:{server.server_port}/latest",
        "NO_PROXY": "127.0.0.1",
    }
    instance_file = Path(env["SYNAPSE_CONFIG_DIR"]) / "running-ui.json"
    with McpProcess(_mcp_command(str(program), db_path), env) as mcp:
        if onedir:
            contents = next(folder.glob("_internal-*"))
            check("Laufender MCP-Prozess sperrt seinen Versionsordner", not _renamable(contents))
        proc = subprocess.Popen([program, "--mode", "api", "--browser", "--db-path", str(db_path)], env=env)
        try:
            url, token = _sign_in(instance_file)
            secret = json.loads(instance_file.read_text(encoding="utf-8"))["secret"]
            api = f"{url}/api/update"
            before = json.loads(_request(api, {"action": "check"}, token))
            check("Update gefunden", before["state"] == "available", before)
            check("Umstellung angekündigt", before["migrates"] is (archive is not None and not onedir), before)
            _request(api, {"action": "install"}, token)
            deadline = time.monotonic() + 2 * TIMEOUT_S
            busy = {"downloading", "unpacking", "verifying"}
            while (status := json.loads(_request(api, token=token)))["state"] in busy:
                if time.monotonic() >= deadline:
                    raise SystemExit(f"FEHLER Update dauert zu lange: {status}")
                time.sleep(0.5)
            check("Update eingesetzt", status["state"] == "ready", status)
            saved = json.loads(_request(f"{url}/api/backups", token=token))["backups"]
            check("Notizen vor dem Update gesichert", "update" in {b["kind"] for b in saved}, saved)
            check("EXE am selben Ort ausgetauscht", program.stat().st_ino != identity)
            if archive is not None:
                check("Programmordner neben der EXE", (folder / f"_internal-{version}").is_dir())
            result = mcp.recall()
            check("Laufender MCP-Prozess arbeitet nach dem Austausch weiter", "9443" in result, result)
            _request(api, {"action": "restart"}, token)
            new_url, token = _sign_in(instance_file, secret)
            after = json.loads(_request(f"{new_url}/api/update", token=token))
            check("Neustart unter derselben Adresse", new_url == url, new_url)
            check("Neuer Prozess antwortet", after["instance"] != before["instance"], after)
            if archive is not None:
                size = program.stat().st_size
                check("Neustart läuft als Programmordner", size < PROGRAM_FOLDER_EXE_MAX_BYTES, size)
                check("Neuer Prozess sperrt seinen Versionsordner", not _renamable(folder / f"_internal-{version}"))
            result = mcp.recall()
            check("Laufender MCP-Prozess arbeitet nach dem Neustart weiter", "9443" in result, result)
            _request(f"{new_url}/api/shutdown", {}, token)
            proc.wait(timeout=30)
        finally:
            if proc.poll() is None:
                proc.kill()
            server.shutdown()


def main() -> None:
    parser = argparse.ArgumentParser(description="Rauchtest der gepackten SYNAPSE-CLS-Datei (Einzeldatei oder ZIP).")
    parser.add_argument("target", type=Path, help=f"{EXE_ASSET} (Einzeldatei) oder {ZIP_ASSET} (Programmordner)")
    parser.add_argument("--zip", type=Path, help=f"{ZIP_ASSET}, die das Update der Einzeldatei zusätzlich anbietet")
    args = parser.parse_args()
    target = args.target.resolve()
    is_zip = target.suffix.lower() == ".zip"
    if is_zip and args.zip is not None:
        parser.error("--zip gehört zur Einzeldatei; eine ZIP als Ziel bietet sich selbst an.")
    archive = target if is_zip else (args.zip.resolve() if args.zip is not None else None)
    start = Path.cwd()
    with tempfile.TemporaryDirectory(prefix="synapse-smoke-", ignore_cleanup_errors=True) as tmp:
        exe = str(_unpack(target, Path(tmp) / "Programmordner")) if is_zip else str(target)
        env = {k: v for k, v in os.environ.items() if not k.startswith("SYNAPSE_")}
        env |= {"SYNAPSE_DATA_DIR": tmp, "SYNAPSE_CONFIG_DIR": str(Path(tmp) / "config")}
        # Fremdes Arbeitsverzeichnis: Die Oberfläche muss aus der EXE kommen, nicht aus ./dist.
        os.chdir(tmp)
        try:
            test_selftest(exe, env)
            test_api(exe, env, Path(tmp) / "smoke.db")
            test_desktop(exe, env, Path(tmp) / "smoke.db")
            test_mcp(exe, env, Path(tmp) / "smoke.db")
            test_integration(exe, env, Path(tmp) / "smoke.db")
            test_update(exe, env, Path(tmp) / "smoke.db", archive)
        finally:
            # Zurück ins Startverzeichnis: Der Ordner der EXE liegt bei einer ZIP im Temp-Ordner, der gleich verschwindet.
            os.chdir(start)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()
