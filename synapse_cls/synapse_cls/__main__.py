from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import tempfile
import traceback
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from synapse_cls.api_server import resolve_api_token, run_api_server
from synapse_cls.backups import Backups, DailyBackup
from synapse_cls.config import SynapseConfig
from synapse_cls.core.engine import SynapseEngine
from synapse_cls.core.extensions import multi_hop_reason
from synapse_cls.core.meaning import runtime_available, runtime_config
from synapse_cls.desktop import free_port, is_double_click, link_to_running_instance, show
from synapse_cls.frozen import keep_modules_loadable
from synapse_cls.meaning_setup import install_meaning_model
from synapse_cls.models import ContextMetadata, SemanticTriple
from synapse_cls.ops import (
    ensure_runtime_directories,
    load_user_env,
    resolve_runtime_paths,
    run_schema_migrations,
)
from synapse_cls.session_context import session_context
from synapse_cls.updates import AFTER_UPDATE_FLAG, restart
from synapse_cls.vault import BackgroundVaultSync, VaultSync
from synapse_cls.version import __version__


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
        description="SYNAPSE-CLS Daemon (FastAPI REST, MCP Server & Offline Selftest)",
    )
    parser.add_argument(
        "--mode",
        choices=["api", "mcp", "selftest", "install-model", "context"],
        default="api",
        help=(
            "Startmodus: 'api' (FastAPI/Uvicorn), 'mcp' (FastMCP stdio), 'selftest', "
            "'install-model' (lädt einmalig rund 210 MB für die Suche nach Bedeutung) oder "
            "'context' (gibt Wissen für den Beginn einer Sitzung aus)."
        ),
    )
    parser.add_argument(
        "--desktop",
        action="store_true",
        help="Öffnet die Oberfläche angemeldet im Browser; Standard beim Doppelklick auf die EXE.",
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
    raw_argv = sys.argv[1:] if argv is None else list(argv)
    interactive = sys.stdin is not None and sys.stdin.isatty()
    frozen = bool(getattr(sys, "frozen", False))
    if frozen:
        keep_modules_loadable()
    if is_double_click(raw_argv, frozen=frozen, interactive=interactive):
        raw_argv = ["--desktop"]
    elif not (interactive and AFTER_UPDATE_FLAG in raw_argv):
        return _run(raw_argv)
    # Nach Doppelklick oder Update schließt sich das Fenster sofort; ein Fehler muss vorher lesbar sein.
    try:
        code = _run(raw_argv)
    except Exception as exc:
        traceback.print_exc()
        print(f"\nSYNAPSE konnte nicht starten: {exc}", file=sys.stderr)
        code = 1
    if code != 0:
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
        return install_meaning_model(paths)

    open_browser = False
    if args.desktop and args.mode == "api":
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

    engine = SynapseEngine(db_path=paths.db_path, config=runtime_config(paths.data_dir))
    run_schema_migrations(engine.storage, backup_dir=paths.backup_dir)
    engine.initialize(hydrate=True)

    vault_target = paths.vault_dir if args.vault_dir.strip() or os.environ.get("SYNAPSE_VAULT_DIR", "").strip() else None

    if args.mode == "mcp":
        from synapse_cls.mcp.server import create_mcp_server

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


if __name__ == "__main__":
    raise SystemExit(main())
