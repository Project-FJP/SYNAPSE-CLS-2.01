"""Start per Doppelklick: Anmeldecodes, laufende Instanz wiederfinden, freier Port, eigene Konsole ausblenden.

Nur Standardbibliothek: Das Modul wird auch im MCP-Modus geladen, dessen stdout dem Protokoll gehört.
"""

from __future__ import annotations

import ctypes
import hashlib
import hmac
import json
import logging
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from synapse_cls.frozen import contents_dir
from synapse_cls.ops import is_loopback_host

if TYPE_CHECKING:
    import uvicorn

logger = logging.getLogger(__name__)

LAUNCH_PATH = "/api/launch"
LAUNCH_CODE_PATH = "/api/launch-code"
LAUNCH_FOCUS_PATH = "/api/launch-focus"
INSTANCE_FILE = "running-ui.json"
CODE_LIFETIME_S = 120.0
_PORT_ATTEMPTS = 20
_ERROR_ALREADY_EXISTS = 183
_ASFW_ANY = -1
_SW_HIDE = 0
# Gesetzt, wenn ein Fensterprozess sich ohne Konsole neu gestartet hat; der neue Prozess löscht sie sofort.
DETACHED_ENV = "SYNAPSE_DESKTOP_DETACHED"
_hidden = threading.Event()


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


def _post_local(url: str, body: dict[str, str]) -> Any:
    request = urllib.request.Request(
        url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}
    )
    # Ohne Proxy: Die Anfrage darf den eigenen Rechner nicht verlassen.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=5) as response:
        return json.load(response)


def link_to_running_instance(config_dir: Path) -> str | None:
    """Fragt eine bereits laufende Instanz nach einem Anmeldelink; None, wenn keine antwortet."""
    found = _read_instance(config_dir)
    if found is None:
        return None
    url, secret = found
    try:
        return f"{url}/#code={_post_local(f'{url}{LAUNCH_CODE_PATH}', {'secret': secret})['code']}"
    except (OSError, ValueError, KeyError, TypeError):
        return None


def focus_running_instance(config_dir: Path) -> bool:
    """Holt das Fenster einer laufenden Instanz nach vorne; False, wenn keine Instanz mit Fenster antwortet."""
    found = _read_instance(config_dir)
    if found is None:
        return False
    url, secret = found
    if sys.platform == "win32":
        # Nur der Prozess, den der Nutzer gerade gestartet hat, darf ein Fenster nach vorne holen; er gibt das weiter.
        ctypes.windll.user32.AllowSetForegroundWindow(_ASFW_ANY)  # type: ignore[attr-defined]
    try:
        return bool(_post_local(f"{url}{LAUNCH_FOCUS_PATH}", {"secret": secret}).get("focused"))
    except (OSError, ValueError, AttributeError, TypeError):
        return False


def wait_for_running_window(config_dir: Path, timeout_s: float) -> bool:
    """Wartet, bis ein noch startendes Fenster antwortet, und holt es dann nach vorne."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if focus_running_instance(config_dir):
            return True
        time.sleep(0.25)
    return False


class DesktopLock:
    """Ein Fensterprozess pro Datenordner (benannter Mutex unter Windows). MCP-Prozesse nehmen ihn nie.

    RATIONALE: Die Instanzdatei entsteht erst, wenn der Server antwortet. Zwei schnelle Doppelklicks fänden
    sie beide nicht und starteten zwei Server; der Mutex gilt dagegen sofort.
    """

    def __init__(self, config_dir: Path) -> None:
        self.first = True
        self._handle: int | None = None
        if sys.platform != "win32":
            return
        digest = hashlib.sha256(str(config_dir).lower().encode("utf-8")).hexdigest()[:16]
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        # Der Handle bleibt bis zum Prozessende offen; Windows gibt den Mutex dann selbst frei.
        self._handle = kernel32.CreateMutexW(None, False, f"Local\\SYNAPSE-CLS-desktop-{digest}")
        self.first = self._handle is not None and ctypes.get_last_error() != _ERROR_ALREADY_EXISTS


def console_is_ours(console_pids: Sequence[int], *, unpacker: bool) -> bool:
    """True, wenn jeder Prozess an der Konsole dieser ist oder, mit `unpacker`, sein Elternprozess (der Entpacker)."""
    ours = {os.getpid(), os.getppid()} if unpacker else {os.getpid()}
    return all(pid in ours for pid in console_pids)


def owns_console(*, frozen: bool) -> bool:
    """True, wenn außer diesem Prozess (und dem Entpacker der Einzeldatei) niemand die Konsole nutzt.

    Das ist beim Doppelklick so; aus einem Terminal gestartet hängt auch dessen Shell an der Konsole.
    """
    if sys.platform != "win32":
        return False
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    pids = (ctypes.c_uint32 * 16)()
    count = int(kernel32.GetConsoleProcessList(pids, len(pids)))
    if count <= 0 or count > len(pids):
        return False
    # Nur die Einzeldatei läuft als Entpacker plus Programm; der Entpacker wartet nur. Im Programmordner wäre der
    # Elternprozess etwa das cmd.exe, aus dem jemand SYNAPSE gestartet hat, und dessen Konsole bleibt stehen.
    return console_is_ours(pids[:count], unpacker=frozen and contents_dir() is None)


def hide_own_console(*, frozen: bool) -> bool:
    """Blendet die Konsole aus, die Windows für einen Doppelklick geöffnet hat; aus einem Terminal bleibt sie.

    Gibt False zurück, wenn sich das Fenster so nicht ausblenden lässt (Windows Terminal als Standard-Terminal).
    """
    if not owns_console(frozen=frozen):
        return True
    kernel32, user32 = ctypes.windll.kernel32, ctypes.windll.user32  # type: ignore[attr-defined]
    hwnd = kernel32.GetConsoleWindow()
    if not hwnd:
        return True
    name = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(hwnd, name, len(name))
    if name.value == "PseudoConsoleWindow":
        # Windows Terminal zeigt eine Konsole als Tab; der lässt sich nur schließen, indem der Prozess endet.
        return False
    user32.ShowWindow(hwnd, _SW_HIDE)
    _hidden.set()
    return True


def console_hidden() -> bool:
    """True, wenn dieser Prozess seine Konsole ausgeblendet hat; dann kann niemand dort etwas eingeben."""
    return _hidden.is_set()


def restart_without_console(argv: Sequence[str], *, frozen: bool, log_path: Path) -> None:
    """Startet denselben Befehl ohne Konsole neu; danach endet dieser Prozess und Windows schließt den Tab."""
    command = [sys.executable, *([] if frozen else ["-m", "synapse_cls"]), *argv]
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "ab") as log:
        subprocess.Popen(
            command,
            env={**os.environ, DETACHED_ENV: "1"},
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            close_fds=True,
            creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,  # type: ignore[attr-defined]
        )


def show_error_box(title: str, text: str) -> None:
    """Meldet einen Fehler auch ohne sichtbare Konsole."""
    if sys.platform == "win32":
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)  # type: ignore[attr-defined]
    else:
        print(f"{title}: {text}", file=sys.stderr, flush=True)


def free_port(host: str, preferred: int, *, patience_s: float = 0.0, any_port: bool = False) -> int:
    """Nimmt den gewünschten Port oder den nächsten freien; mit any_port zur Not einen, den das System vergibt."""
    deadline = time.monotonic() + patience_s
    while not _is_free(host, preferred) and time.monotonic() < deadline:
        time.sleep(0.25)
    for port in range(preferred, min(preferred + _PORT_ATTEMPTS, 65_536)):
        if _is_free(host, port):
            return port
    if any_port:
        with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET) as sock:
            sock.bind((host, 0))
            return int(sock.getsockname()[1])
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
    server: uvicorn.Server,
    config_dir: Path,
    url: str,
    codes: LaunchCodes,
    *,
    open_browser: bool,
    on_ready: Callable[[str, LaunchCodes], None] | None = None,
) -> None:
    """Meldet die Instanz erst, wenn der Server wirklich antwortet, und öffnet dann den Browser oder das Fenster."""

    def run() -> None:
        while not server.started:
            if server.should_exit:
                return
            time.sleep(0.05)
        try:
            write_instance(config_dir, url, codes)
        except OSError as exc:
            logger.warning("Laufende Oberfläche konnte nicht vermerkt werden: %s", exc)
        if on_ready is not None:
            on_ready(url, codes)
        if open_browser:
            show(f"{url}/#code={codes.issue()}")
            print(
                "SYNAPSE läuft. Dieses Fenster offen lassen; Schließen beendet SYNAPSE.", file=sys.stderr, flush=True
            )

    threading.Thread(target=run, name="announce-ui", daemon=True).start()
