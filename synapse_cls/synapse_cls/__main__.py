from __future__ import annotations

import argparse
import json
import logging
import os
import sqlite3
import sys
import tempfile
import threading
import traceback
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from synapse_cls.core.engine import SynapseEngine


def _starts_desktop(argv: Sequence[str]) -> bool:
    """Grobe Vorab-Prüfung vor argparse: Wird dieser Start die Desktop-App (ohne Angabe ist das der Standard)?"""
    if any(arg in ("--browser", "--desktop") for arg in argv):
        return False
    modes = [arg.split("=", 1)[1] for arg in argv if arg.startswith("--mode=")]
    modes += [argv[i + 1] for i, arg in enumerate(argv[:-1]) if arg == "--mode"]
    return (modes[-1] if modes else "desktop") == "desktop"


_window_runtime: threading.Thread | None = None


def _preload_window_runtime() -> None:
    """Lädt .NET und WinForms im Hintergrund, während der Start bis zum Fenster weiterläuft: Das Fenster wartet sonst
    als Erstes darauf.

    Nur Laufzeit und Assembly, nicht pywebviews WinForms-Modul: Ohne WebView2 schaltete das auf MSHTML um.
    """
    global _window_runtime

    def load() -> None:
        try:
            import clr  # type: ignore[import-not-found]

            clr.AddReference("System.Windows.Forms")
            import System.Windows.Forms  # type: ignore[import-not-found]  # noqa: F401
        except Exception:  # der eigentliche Start meldet Fehler selbst
            pass

    _window_runtime = threading.Thread(target=load, name="preload-window-runtime", daemon=True)
    _window_runtime.start()


def _wait_for_window_runtime(timeout_s: float = 30.0) -> None:
    """Wartet, bis das Vorladen von .NET fertig ist, bevor dieser Thread selbst .NET benutzt.

    RATIONALE: pythonnet verträgt keine zwei Threads, die zugleich Assemblies laden und .NET-Typen anlegen. Gemessen:
    Lud pywebview WinForms, während das Vorladen noch lief, brach der Start ohne Fenster mit InternalPythonnetException
    ab (Build ohne setuptools: 13 von 16 Starts). Das Fenster braucht .NET ohnehin als Erstes; Warten kostet nichts.
    """
    if _window_runtime is not None:
        _window_runtime.join(timeout_s)


# Nie im MCP-Modus: Dort bleibt alles wie es ist (stdout gehört dem Protokoll, keine neuen Importe).
if __name__ == "__main__" and sys.platform == "win32" and _starts_desktop(sys.argv[1:]):
    _preload_window_runtime()

# Hier nur Module, die selbst nur die Standardbibliothek laden (das Paket lädt seine öffentlichen Namen verzögert).
# Die Engine (numpy, pydantic), der Server und die übrigen schweren Teile laden die Funktionen unten erst, wenn ein
# Modus sie braucht: So steht das Fenster der Desktop-App, bevor sie geladen sind. MCP lädt sie in _run, bevor der
# Server das erste Protokollbyte schreibt.
from synapse_cls import desktop
from synapse_cls.api_server import ServerHooks, resolve_api_token, run_api_server
from synapse_cls.desktop import free_port, is_double_click, link_to_running_instance, show
from synapse_cls.frozen import hold_contents_dir, keep_modules_loadable
from synapse_cls.ops import (
    ensure_runtime_directories,
    load_user_env,
    resolve_runtime_paths,
    run_schema_migrations,
)
from synapse_cls.updates import AFTER_UPDATE_FLAG, restart
from synapse_cls.version import __version__

logger = logging.getLogger(__name__)
DESKTOP_LOG = "desktop.log"


def _resolve_static_dir(explicit: str | None) -> Path | None:
    if explicit:
        p = Path(explicit).expanduser().resolve()
        return p if p.is_dir() else None
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(str(meipass)) / "dist")
    candidates.append(Path.cwd() / "dist")
    candidates.append(Path(__file__).resolve().parents[2] / "dist")
    for cand in candidates:
        if cand.is_dir() and (cand / "index.html").is_file():
            return cand
    return None


def run_selftest() -> dict[str, Any]:
    """Führt einen deterministischen Offline-Selbsttest gegen das Paket synapse_cls durch."""
    from synapse_cls.config import SynapseConfig
    from synapse_cls.core.engine import SynapseEngine
    from synapse_cls.core.extensions import multi_hop_reason
    from synapse_cls.core.meaning import runtime_available
    from synapse_cls.models import ContextMetadata, SemanticTriple

    with tempfile.TemporaryDirectory(prefix="synapse-cls-selftest-") as tmpdir:
        db_path = Path(tmpdir) / "selftest.db"
        engine = SynapseEngine(db_path=db_path, config=SynapseConfig())
        engine.initialize(hydrate=True)
        try:
            rem = engine.encode_episode(
                agent_id="system_admin",
                episode_id="ep_selftest_1",
                text="Gateway läuft auf port:8443 in datacenter_eu",
                symbols=["service:gateway", "port:8443"],
                triples=[
                    SemanticTriple(
                        subject="Gateway",
                        predicate="uses_port",
                        object="8443",
                    )
                ],
                context=ContextMetadata(location="datacenter_eu", agent_id="system_admin"),
                tags=["selftest"],
            )
            recall = engine.retrieve_and_reconstruct(query_text="Wo läuft das Gateway?")
            sleep_res = engine.consolidate_and_replay(batch_size=10, cycles=1)
            reason_res = multi_hop_reason(
                engine,
                query_text="Gateway",
                max_hops=2,
                use_quantum_walk=True,
            )
            purged = engine.purge_expired_soft_deletes()
            unlearned = engine.unlearn_tag(agent_id="system_admin", tag="selftest")
            return {
                "status": "ok",
                "version": __version__,
                "semantic_backend": engine.encoder.semantic_encoder.backend_name,
                "meaning_runtime": runtime_available(),
                "accepted": rem.accepted,
                "recall_verdict": recall.verdict.value,
                "replayed": sleep_res.episodes_replayed,
                "quantum_hits": len(reason_res.quantum_walk_discoveries),
                "purged": purged,
                "deleted_episodes": unlearned.deleted_episodes,
            }
        finally:
            engine.close()


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    paths = resolve_runtime_paths()
    parser = argparse.ArgumentParser(
        prog="synapse-cls",
        description="SYNAPSE-CLS: Desktop-App, FastAPI REST, MCP-Server & Offline-Selbsttest",
    )
    parser.add_argument(
        "--mode",
        choices=["desktop", "api", "mcp", "selftest", "install-model", "context"],
        default="desktop",
        help=(
            "Startmodus: 'desktop' (Standard: eigenes Fenster mit der Oberfläche), 'api' (Server ohne Fenster, "
            "FastAPI/Uvicorn), 'mcp' (FastMCP stdio), 'selftest', 'install-model' (lädt einmalig rund 210 MB für "
            "die Suche nach Bedeutung) oder 'context' (gibt Wissen für den Beginn einer Sitzung aus)."
        ),
    )
    parser.add_argument(
        "--browser",
        "--desktop",
        dest="browser",
        action="store_true",
        help="Öffnet die Oberfläche angemeldet im Browser statt im eigenen Fenster (mit --mode api oder desktop).",
    )
    parser.add_argument(
        "--debug-window",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(AFTER_UPDATE_FLAG, action="store_true", help=argparse.SUPPRESS)
    parser.add_argument(
        "--db-path",
        default=str(paths.db_path),
        help="Pfad zur SQLite-WAL-Datenbankdatei (Standard: XDG-Datenpfad / SYNAPSE_DB_PATH).",
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("SYNAPSE_HOST", "127.0.0.1"),
        help="Bind-Host im API-Modus (Standard: 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("SYNAPSE_PORT", "8000")),
        help="Bind-Port im API-Modus (Standard: 8000).",
    )
    parser.add_argument(
        "--vault-dir",
        default=os.environ.get("SYNAPSE_VAULT_DIR", ""),
        help="Optionales Obsidian-Vault-Verzeichnis für /api/obsidian/sync.",
    )
    parser.add_argument(
        "--require-auth",
        action="store_true",
        help="Verbietet --no-auth; Token-Schutz ist ohnehin der Standard.",
    )
    parser.add_argument(
        "--no-auth",
        action="store_true",
        help="Schaltet das Token auf Loopback ab. Jedes lokale Programm hat dann vollen Zugriff.",
    )
    parser.add_argument(
        "--static-dir",
        default=None,
        help="Optionales Vite-dist-Verzeichnis für statische UI-Auslieferung im API-Modus.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    # Zuerst, in jedem Modus: Ab hier räumt kein anderer Prozess den eigenen Versionsordner weg.
    hold_contents_dir()
    raw_argv = sys.argv[1:] if argv is None else list(argv)
    interactive = sys.stdin is not None and sys.stdin.isatty()
    frozen = bool(getattr(sys, "frozen", False))
    if frozen:
        keep_modules_loadable()
    if is_double_click(raw_argv, frozen=frozen, interactive=interactive):
        raw_argv = ["--mode", "desktop"]
    elif not (interactive and AFTER_UPDATE_FLAG in raw_argv):
        return _run(raw_argv)
    # Nach Doppelklick oder Update schließt sich das Fenster sofort; ein Fehler muss vorher lesbar sein.
    try:
        code = _run(raw_argv)
    except Exception as exc:
        traceback.print_exc()
        print(f"\nSYNAPSE konnte nicht starten: {exc}", file=sys.stderr)
        if desktop.console_hidden():
            desktop.show_error_box("SYNAPSE-CLS", f"SYNAPSE konnte nicht starten: {exc}")
        code = 1
    # Eine ausgeblendete Konsole kann nicht auf die Eingabetaste warten; das Fenster hat den Fehler schon gezeigt.
    if code != 0 and not desktop.console_hidden():
        input("Eingabetaste drücken, um das Fenster zu schließen ...")
    return code


def _run(argv: Sequence[str]) -> int:
    load_user_env()
    args = _parse_args(argv)

    if args.mode == "selftest":
        report = run_selftest()
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report.get("status") == "ok" else 1

    if args.mode == "context":
        from synapse_cls.session_context import session_context

        try:
            # Windows schriebe sonst in der Codepage der Konsole.
            sys.stdout.buffer.write(session_context(Path(args.db_path)).encode())
        except (OSError, sqlite3.Error) as exc:
            print(f"Kein Wissen aus SYNAPSE: {exc}", file=sys.stderr)
        return 0

    paths = resolve_runtime_paths(
        db_path=args.db_path,
        vault_dir=args.vault_dir.strip() or None,
    )
    ensure_runtime_directories(paths)

    if args.mode == "install-model":
        from synapse_cls.meaning_setup import install_meaning_model

        return install_meaning_model(paths)

    if args.mode == "desktop" and args.browser:
        args.mode = "api"
    if args.mode == "desktop":
        result = _run_desktop(args, argv, paths)
        if result is not None:
            return result
        # Kein eigenes Fenster möglich: wie bisher im Browser öffnen.
        args.mode, args.browser = "api", True

    open_browser = False
    if args.browser and args.mode == "api":
        link = link_to_running_instance(paths.config_dir)
        if link is not None:
            print("SYNAPSE läuft bereits, die Oberfläche wird geöffnet.", file=sys.stderr)
            show(link)
            return 0
        wanted = args.port
        # Nach einem Update gibt der alte Prozess den Port erst mit Verzögerung frei.
        args.port = free_port(args.host, wanted, patience_s=15.0 if args.after_update else 0.0)
        # Der offene Tab lädt sich selbst neu, solange die Adresse gleich bleibt.
        open_browser = not args.after_update or args.port != wanted

    api_token: str | None = None
    if args.mode == "api":
        try:
            api_token = resolve_api_token(
                args.host,
                require_auth=args.require_auth,
                no_auth=args.no_auth,
                config_dir=paths.config_dir,
            )
        except ValueError as exc:
            print(f"Fehler: {exc}", file=sys.stderr)
            return 2

    from synapse_cls.core.engine import SynapseEngine
    from synapse_cls.core.meaning import runtime_config

    engine = SynapseEngine(db_path=paths.db_path, config=runtime_config(paths.data_dir))
    run_schema_migrations(engine.storage, backup_dir=paths.backup_dir)
    engine.initialize(hydrate=True)

    vault_target = paths.vault_dir if args.vault_dir.strip() or os.environ.get("SYNAPSE_VAULT_DIR", "").strip() else None

    if args.mode == "mcp":
        from synapse_cls.backups import Backups, DailyBackup
        from synapse_cls.mcp.server import create_mcp_server
        from synapse_cls.vault import BackgroundVaultSync, VaultSync

        try:
            mcp_server = create_mcp_server(engine, vault_dir=vault_target)
            vault = VaultSync(engine, paths.config_dir)
            with DailyBackup(Backups(engine, paths.backup_dir)), BackgroundVaultSync(vault):
                mcp_server.run()
        finally:
            engine.close()
        return 0

    wants_restart = run_api_server(
        engine,
        host=args.host,
        port=args.port,
        api_token=api_token,
        config_dir=paths.config_dir,
        backup_dir=paths.backup_dir,
        vault_dir=vault_target,
        static_dir=_resolve_static_dir(args.static_dir),
        open_browser=open_browser,
    )
    if wants_restart:
        kept = [arg for arg in argv if arg != AFTER_UPDATE_FLAG]
        restart(Path(sys.executable), [*kept, "--port", str(args.port), AFTER_UPDATE_FLAG])
    return 0


def _prewarm_boot_modules() -> threading.Thread:
    """Importiert im Hintergrund, was boot() gleich braucht: Engine (numpy, pydantic) und Server (uvicorn, FastAPI).

    RATIONALE: Das Fenster wartet zuerst rund 200 ms auf .NET, ohne Python zu rechnen; die Importe nutzen diese Zeit.
    Nicht mit numpy beginnen: Dessen Import rechnet selbst viel und hielte das Fenster gemessen um 200 ms auf.
    """

    def load() -> None:
        try:
            import uvicorn  # noqa: F401

            import synapse_cls.api.app  # noqa: F401
            import synapse_cls.core.engine  # noqa: F401
        except Exception:  # boot() importiert selbst noch einmal und zeigt den Fehler im Fenster
            logger.debug("Vorladen der Servermodule fehlgeschlagen", exc_info=True)

    thread = threading.Thread(target=load, name="prewarm-boot", daemon=True)
    thread.start()
    return thread


def _run_desktop(args: argparse.Namespace, argv: Sequence[str], paths: Any) -> int | None:
    """Eigenes Fenster: zeigt sofort einen Ladebildschirm, öffnet die Datenbank im Hintergrund, lädt dann die Oberfläche.

    Gibt None zurück, wenn kein Fenster möglich ist; dann öffnet der Aufrufer die Oberfläche im Browser.
    """
    frozen = bool(getattr(sys, "frozen", False))
    detached = os.environ.pop(desktop.DETACHED_ENV, "") == "1"
    # Zweiter Doppelklick: Das offene Fenster kommt nach vorne, es startet kein zweiter Server.
    if desktop.focus_running_instance(paths.config_dir):
        return 0
    link = link_to_running_instance(paths.config_dir)
    if link is not None:
        # Die laufende Instanz hat kein Fenster (gestartet mit --browser): wie bisher ihren Tab öffnen.
        show(link)
        return 0

    # Erst nach den Aufrufen oben: Sie brauchen pywebview nicht und bleiben so schnell.
    from synapse_cls import desktop_window

    reason = desktop_window.unavailable_reason()
    if reason is not None:
        logger.warning("Kein eigenes Fenster: %s", reason)
        desktop.show_error_box(
            "SYNAPSE-CLS",
            f"{reason}\n\nSYNAPSE öffnet sich deshalb im Browser. Das Konsolenfenster offen lassen; "
            "Schließen beendet SYNAPSE.",
        )
        return None

    if not detached and not desktop.hide_own_console(frozen=frozen):
        # Windows Terminal: Der Tab schließt sich nur, wenn dieser Prozess endet.
        desktop.restart_without_console(argv, frozen=frozen, log_path=paths.data_dir / DESKTOP_LOG)
        return 0
    lock = desktop.DesktopLock(paths.config_dir)
    if not lock.first:
        # Ein anderer Doppelklick startet gerade; sein Fenster ist schon zu sehen.
        desktop.wait_for_running_window(paths.config_dir, timeout_s=30.0)
        return 0
    # Ab hier startet dieser Prozess die App: Die schweren Module laden, während das Fenster auf .NET wartet.
    prewarm = _prewarm_boot_modules()

    static_dir = _resolve_static_dir(args.static_dir)
    if static_dir is None:
        desktop.show_error_box("SYNAPSE-CLS", "Die Oberfläche fehlt (Ordner dist/). Bitte zuerst `npm run build`.")
        return 1
    try:
        api_token = resolve_api_token(
            args.host, require_auth=args.require_auth, no_auth=args.no_auth, config_dir=paths.config_dir
        )
    except ValueError as exc:
        desktop.show_error_box("SYNAPSE-CLS", str(exc))
        return 2
    if api_token is None:
        desktop.show_error_box("SYNAPSE-CLS", "Das eigene Fenster braucht das API-Token; --no-auth geht nur mit --browser.")
        return 2
    wanted = args.port
    # Nach einem Update gibt der alte Prozess den Port erst mit Verzögerung frei. Die Oberfläche spricht immer ihren
    # eigenen Ursprung an, darum darf es auch ein ganz anderer Port sein.
    args.port = free_port(args.host, wanted, patience_s=15.0 if args.after_update else 0.0, any_port=True)

    app = desktop_window.DesktopApp(paths.config_dir, paths.data_dir / "webview", debug=args.debug_window)
    hooks = ServerHooks(on_ready=app.show_ui, on_focus=app.focus)
    outcome: dict[str, Any] = {"restart": False, "error": None}
    vault_target = paths.vault_dir if args.vault_dir.strip() or os.environ.get("SYNAPSE_VAULT_DIR", "").strip() else None

    def boot() -> None:
        engine: SynapseEngine | None = None
        try:
            # Nie zwei Threads, die zugleich dieselben Paketmodule importieren (zirkuläre Importe!): erst das Vorladen
            # abwarten. Die Importe unten sind danach schon erledigt.
            prewarm.join()
            from synapse_cls.core.engine import SynapseEngine
            from synapse_cls.core.meaning import runtime_config

            engine = SynapseEngine(db_path=paths.db_path, config=runtime_config(paths.data_dir))
            run_schema_migrations(engine.storage, backup_dir=paths.backup_dir)
            engine.initialize(hydrate=True)
            if hooks.stop_requested:
                engine.close()
                return
            app.status("Oberfläche wird geladen …")
            started, engine = engine, None  # run_api_server schließt die Engine selbst
            outcome["restart"] = run_api_server(
                started,
                host=args.host,
                port=args.port,
                api_token=api_token,
                config_dir=paths.config_dir,
                backup_dir=paths.backup_dir,
                vault_dir=vault_target,
                static_dir=static_dir,
                hooks=hooks,
            )
        except Exception as exc:
            logger.exception("Desktop-Start fehlgeschlagen")
            outcome["error"] = exc
            if engine is not None:
                engine.close()
            # Das Fenster bleibt offen und zeigt den Fehler, bis der Nutzer es schließt.
            app.fail(str(exc))
            return
        # Der Server endete von selbst (Beenden in der Oberfläche oder Update): Fenster schließen.
        app.close_all()

    _wait_for_window_runtime()
    app.run(boot)
    hooks.stop()
    app.join_boot(timeout=30.0)
    if outcome["restart"]:
        kept = [arg for arg in argv if arg != AFTER_UPDATE_FLAG]
        restart(Path(sys.executable), [*kept, "--port", str(args.port), AFTER_UPDATE_FLAG])
    return 1 if outcome["error"] is not None else 0


if __name__ == "__main__":
    raise SystemExit(main())
