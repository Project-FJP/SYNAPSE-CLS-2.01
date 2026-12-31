from __future__ import annotations

import os
import sys
from pathlib import Path

from synapse_cls.core.engine import SynapseEngine
from synapse_cls.desktop import LaunchCodes, announce_when_ready, remove_instance
from synapse_cls.ops import ensure_api_token, is_loopback_host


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
    vault_dir: Path | None,
    static_dir: Path | None,
    open_browser: bool = False,
) -> None:
    """Startet Uvicorn und blockiert bis zum Ende; schließt danach die Engine."""
    import uvicorn

    from synapse_cls.api.app import create_app

    # Nur mit Oberfläche und Token auf dem eigenen Rechner lässt sich die Instanz per Doppelklick öffnen.
    codes = LaunchCodes() if static_dir and api_token and is_loopback_host(host) else None
    server_holder: dict[str, uvicorn.Server] = {}

    def request_shutdown() -> None:
        if "srv" in server_holder:
            server_holder["srv"].should_exit = True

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
        server = uvicorn.Server(uvicorn.Config(app, host=host, port=port))
        server_holder["srv"] = server
        if codes is not None:
            url = f"http://{f'[{host}]' if ':' in host else host}:{port}"
            announce_when_ready(server, config_dir, url, codes, open_browser=open_browser)
        server.run()
    finally:
        if codes is not None:
            remove_instance(config_dir, codes)
        engine.close()
