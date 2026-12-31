"""Start per Doppelklick: öffnet die Oberfläche angemeldet im Browser und findet eine laufende Instanz wieder."""

from __future__ import annotations

import hmac
import json
import logging
import os
import secrets
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from synapse_cls.ops import is_loopback_host

if TYPE_CHECKING:
    import uvicorn

logger = logging.getLogger(__name__)

LAUNCH_PATH = "/api/launch"
LAUNCH_CODE_PATH = "/api/launch-code"
INSTANCE_FILE = "running-ui.json"
CODE_LIFETIME_S = 120.0
_PORT_ATTEMPTS = 20


class LaunchCodes:
    """Einmalige Anmeldecodes für den Browser.

    RATIONALE: Der Link landet im Browserverlauf und in der Prozessliste. Deshalb enthält er statt des dauerhaften
    API-Tokens einen Code, der nach einer Nutzung oder zwei Minuten wertlos ist.
    """

    def __init__(self) -> None:
        self.secret = secrets.token_urlsafe(32)
        self._lock = threading.Lock()
        self._expiry: dict[str, float] = {}

    def issue(self) -> str:
        code = secrets.token_urlsafe(32)
        now = time.monotonic()
        with self._lock:
            self._expiry = {c: t for c, t in self._expiry.items() if t > now}
            self._expiry[code] = now + CODE_LIFETIME_S
        return code

    def redeem(self, code: str) -> bool:
        with self._lock:
            return self._expiry.pop(code, 0.0) > time.monotonic()

    def knows(self, secret: str) -> bool:
        return hmac.compare_digest(secret.encode("utf-8"), self.secret.encode("utf-8"))


def is_double_click(argv: Sequence[str], *, frozen: bool, interactive: bool) -> bool:
    return frozen and interactive and not argv


def write_instance(config_dir: Path, url: str, codes: LaunchCodes) -> None:
    path = config_dir / INSTANCE_FILE
    path.unlink(missing_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump({"url": url, "secret": codes.secret}, handle)


def _read_instance(config_dir: Path) -> tuple[str, str] | None:
    try:
        data = json.loads((config_dir / INSTANCE_FILE).read_text(encoding="utf-8"))
        url, secret = str(data["url"]), str(data["secret"])
        host = urlsplit(url).hostname
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return (url, secret) if host is not None and is_loopback_host(host) else None


def remove_instance(config_dir: Path, codes: LaunchCodes) -> None:
    found = _read_instance(config_dir)
    if found is not None and codes.knows(found[1]):
        (config_dir / INSTANCE_FILE).unlink(missing_ok=True)


def link_to_running_instance(config_dir: Path) -> str | None:
    """Fragt eine bereits laufende Instanz nach einem Anmeldelink; None, wenn keine antwortet."""
    found = _read_instance(config_dir)
    if found is None:
        return None
    url, secret = found
    request = urllib.request.Request(
        f"{url}{LAUNCH_CODE_PATH}",
        data=json.dumps({"secret": secret}).encode(),
        headers={"Content-Type": "application/json"},
    )
    # Ohne Proxy: Die Anfrage darf den eigenen Rechner nicht verlassen.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=5) as response:
            return f"{url}/#code={json.load(response)['code']}"
    except (OSError, ValueError, KeyError, TypeError):
        return None


def free_port(host: str, preferred: int, *, patience_s: float = 0.0) -> int:
    deadline = time.monotonic() + patience_s
    while not _is_free(host, preferred) and time.monotonic() < deadline:
        time.sleep(0.25)
    for port in range(preferred, min(preferred + _PORT_ATTEMPTS, 65_536)):
        if _is_free(host, port):
            return port
    raise OSError(f"Kein freier Port zwischen {preferred} und {preferred + _PORT_ATTEMPTS - 1}.")


def _is_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET) as sock:
        if os.name == "posix":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        else:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            sock.bind((host, port))
        except OSError:
            return False
        return True


def show(link: str) -> None:
    if not webbrowser.open(link):
        print(f"Bitte diesen Link innerhalb von zwei Minuten im Browser öffnen: {link}", file=sys.stderr, flush=True)


def announce_when_ready(
    server: uvicorn.Server, config_dir: Path, url: str, codes: LaunchCodes, *, open_browser: bool
) -> None:
    """Meldet die Instanz erst, wenn der Server wirklich antwortet, und öffnet dann den Browser."""

    def run() -> None:
        while not server.started:
            if server.should_exit:
                return
            time.sleep(0.05)
        try:
            write_instance(config_dir, url, codes)
        except OSError as exc:
            logger.warning("Laufende Oberfläche konnte nicht vermerkt werden: %s", exc)
        if open_browser:
            show(f"{url}/#code={codes.issue()}")
            print(
                "SYNAPSE läuft. Dieses Fenster offen lassen; Schließen beendet SYNAPSE.", file=sys.stderr, flush=True
            )

    threading.Thread(target=run, name="announce-ui", daemon=True).start()
