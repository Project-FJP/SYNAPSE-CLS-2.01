from __future__ import annotations

import os
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from synapse_cls.desktop import LaunchCodes, announce_when_ready, remove_instance
from synapse_cls.frozen import contents_dir
from synapse_cls.ops import ensure_api_token, is_loopback_host
from synapse_cls.updates import Updater, remove_leftovers

if TYPE_CHECKING:
    # Die Desktop-App braucht resolve_api_token und ServerHooks, bevor ihr Fenster steht; die Engine (numpy,
    # pydantic) lädt erst run_api_server.
    from synapse_cls.core.engine import SynapseEngine


@dataclass
class ServerHooks:
    """Lässt einen anderen Thread (das Fenster der Desktop-App) den Server verfolgen und beenden."""

    on_ready: Callable[[str, LaunchCodes], None] | None = None
    on_focus: Callable[[], None] | None = None
    _stop: threading.Event = field(default_factory=threading.Event)
    _server: object | None = None

    def stop(self) -> None:
        self._stop.set()
        server = self._server
        if server is not None:
            server.should_exit = True  # type: ignore[attr-defined]

    @property
    def stop_requested(self) -> bool:
        return self._stop.is_set()


def resolve_api_token(
    host: str, *, require_auth: bool, no_auth: bool, config_dir: Path
) -> str | None:
    """Liefert das Token für den API-Server; `None` nur bei ausdrücklichem --no-auth auf Loopback."""
    loopback = is_loopback_host(host)
    if no_auth:
        if require_auth or not loopback:
            raise ValueError("--no-auth ist nur auf Loopback und nicht mit --require-auth erlaubt.")
        return None
    configured = os.environ.get("SYNAPSE_API_TOKEN", "").strip()
    if configured:
        return configured
    if not loopback:
        raise ValueError("Nicht-Loopback-Bindung erfordert ein gesetztes SYNAPSE_API_TOKEN.")
    return ensure_api_token(config_dir)


def launch_hint(
    host: str, port: int, token: str | None, config_dir: Path, *, has_ui: bool, interactive: bool
) -> str:
    """Startmeldung; das Token erscheint nur im Terminal, nicht in mitgeschriebenen Logs."""
    if token is None:
        return "WARNUNG: API ohne Token (--no-auth). Jedes lokale Programm hat vollen Zugriff."
    if has_ui and interactive and is_loopback_host(host):
        shown_host = f"[{host}]" if ":" in host else host
        # Der Teil hinter # bleibt im Browser und landet in keinem Server-Log.
        return f"Oberfläche öffnen: http://{shown_host}:{port}/#token={token}"
    return f"API-Token erforderlich (SYNAPSE_API_TOKEN, siehe {config_dir / '.env'})."


def run_api_server(
    engine: SynapseEngine,
    *,
    host: str,
    port: int,
    api_token: str | None,
    config_dir: Path,
    backup_dir: Path,
    vault_dir: Path | None,
    static_dir: Path | None,
    open_browser: bool = False,
    hooks: ServerHooks | None = None,
) -> bool:
    """Startet Uvicorn, blockiert bis zum Ende und schließt die Engine; True bittet um einen Neustart."""
    import uvicorn

    from synapse_cls.api.app import create_app
    from synapse_cls.backups import Backups, DailyBackup
    from synapse_cls.ui_state import UiState
    from synapse_cls.vault import BackgroundVaultSync, VaultSync

    # Nur mit Oberfläche und Token auf dem eigenen Rechner lässt sich die Instanz per Doppelklick öffnen.
    codes = LaunchCodes() if static_dir and api_token and is_loopback_host(host) else None
    server_holder: dict[str, uvicorn.Server] = {}

    def request_shutdown() -> None:
        if "srv" in server_holder:
            server_holder["srv"].should_exit = True

    restart_requested = threading.Event()

    def request_restart() -> None:
        restart_requested.set()
        # Die Antwort an die Oberfläche soll noch ankommen.
        timer = threading.Timer(0.3, request_shutdown)
        timer.daemon = True
        timer.start()

    executable = Path(sys.executable) if getattr(sys, "frozen", False) else None
    contents = contents_dir() if executable is not None else None
    if executable is not None:
        remove_leftovers(executable, contents)

    backups = Backups(engine, backup_dir)
    vault = VaultSync(engine, config_dir)
    try:
        app = create_app(
            engine,
            api_token=api_token or "",
            require_auth=api_token is not None,
            local_only=api_token is None,
            vault_dir=vault_dir,
            static_dir=static_dir,
            shutdown_callback=request_shutdown,
            launch_codes=codes,
            updater=Updater(
                executable,
                contents=contents,
                on_restart=request_restart,
                before_swap=lambda: backups.create("update"),
            ),
            backups=backups,
            vault=vault,
            focus_callback=hooks.on_focus if hooks is not None else None,
            ui_state=UiState(config_dir),
        )
        hint = launch_hint(
            host,
            port,
            api_token,
            config_dir,
            has_ui=static_dir is not None,
            interactive=sys.stderr is not None and sys.stderr.isatty(),
        )
        print(hint, file=sys.stderr, flush=True)
        # Unter Windows bleibt nach einem RST manchmal ein Transport am Server hängen; ohne Zeitgrenze wartete uvicorn
        # beim Beenden dann für immer. Laufende Anfragen enden trotzdem, bevor server.run() zurückkehrt.
        server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, timeout_graceful_shutdown=3))
        server_holder["srv"] = server
        if hooks is not None:
            hooks._server = server
            # Das Fenster wurde geschlossen, bevor der Server stand: gleich wieder beenden.
            server.should_exit = hooks.stop_requested
        if codes is not None:
            url = f"http://{f'[{host}]' if ':' in host else host}:{port}"
            announce_when_ready(
                server,
                config_dir,
                url,
                codes,
                open_browser=open_browser,
                on_ready=hooks.on_ready if hooks is not None else None,
            )
        with DailyBackup(backups), BackgroundVaultSync(vault):
            server.run()
    finally:
        if codes is not None:
            remove_instance(config_dir, codes)
        engine.close()
    return restart_requested.is_set()
