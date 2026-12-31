from __future__ import annotations

import argparse
import json
import os
import secrets
import sqlite3
import stat
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from synapse_cls.api_server import resolve_api_token, run_api_server
from synapse_cls.bridges import sync_coding_agent_markdown
from synapse_cls.config import SynapseConfig
from synapse_cls.core.engine import SynapseEngine
from synapse_cls.core.meaning import (
    MODEL_NAME,
    is_enabled,
    is_installed,
    is_switched_off,
    model_dir,
    remove_model,
    runtime_available,
    runtime_config,
)
from synapse_cls.core.scope import ScopeContext
from synapse_cls.eval.runner import format_eval_report_markdown, run_eval_suite
from synapse_cls.meaning_setup import install_meaning_model
from synapse_cls.ops import (
    CURRENT_SCHEMA_VERSION,
    OBSIDIAN_MEMORY_DIRNAME,
    create_online_backup,
    dry_run_schema_migration,
    ensure_runtime_directories,
    load_user_env,
    resolve_runtime_paths,
    run_schema_migrations,
    sync_obsidian_vault,
)


def _add_path_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--db-path", default=None, help="Pfad zur SQLite-WAL-Datenbank.")
    parser.add_argument("--config-dir", default=None, help="Konfigurations- und Secrets-Verzeichnis.")
    parser.add_argument("--backup-dir", default=None, help="Backup-Zielverzeichnis.")
    parser.add_argument("--vault-dir", default=None, help="Obsidian-Vault-Basisverzeichnis.")


def _cmd_init(args: argparse.Namespace) -> int:
    paths = resolve_runtime_paths(
        db_path=args.db_path,
        config_dir=args.config_dir,
        backup_dir=args.backup_dir,
        vault_dir=args.vault_dir,
    )
    ensure_runtime_directories(paths)

    env_file = paths.config_dir / ".env"
    env_created = False
    if not env_file.exists():
        generated_token = secrets.token_urlsafe(32)
        env_content = "\n".join(
            [
                f"SYNAPSE_DB_PATH={paths.db_path}",
                f"SYNAPSE_CONFIG_DIR={paths.config_dir}",
                f"SYNAPSE_BACKUP_DIR={paths.backup_dir}",
                f"SYNAPSE_VAULT_DIR={paths.vault_dir}",
                "SYNAPSE_HOST=127.0.0.1",
                "SYNAPSE_PORT=8000",
                f"SYNAPSE_API_TOKEN={generated_token}",
                "",
            ]
        )
        fd = os.open(env_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(env_content)
        env_created = True

    engine = SynapseEngine(db_path=paths.db_path, config=SynapseConfig())
    try:
        schema_version = run_schema_migrations(engine.storage, backup_dir=paths.backup_dir)
        engine.initialize(hydrate=True)
    finally:
        engine.close()

    print(
        json.dumps(
            {
                "status": "ok",
                "config_dir": str(paths.config_dir),
                "env_file": str(env_file),
                "env_created": env_created,
                "db_path": str(paths.db_path),
                "backup_dir": str(paths.backup_dir),
                "vault_dir": str(paths.vault_dir),
                "schema_version": schema_version,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    paths = resolve_runtime_paths(
        db_path=args.db_path,
        config_dir=args.config_dir,
        backup_dir=args.backup_dir,
        vault_dir=args.vault_dir,
    )
    ensure_runtime_directories(paths)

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

    from synapse_cls.__main__ import _resolve_static_dir

    engine = SynapseEngine(db_path=paths.db_path, config=runtime_config(paths.data_dir))
    run_schema_migrations(engine.storage, backup_dir=paths.backup_dir)
    engine.initialize(hydrate=True)
    vault_target = paths.vault_dir if (args.vault_dir or os.environ.get("SYNAPSE_VAULT_DIR", "").strip()) else None
    run_api_server(
        engine,
        host=args.host,
        port=args.port,
        api_token=api_token,
        config_dir=paths.config_dir,
        backup_dir=paths.backup_dir,
        vault_dir=vault_target,
        static_dir=_resolve_static_dir(args.static_dir),
    )
    return 0


def _cmd_backup(args: argparse.Namespace) -> int:
    paths = resolve_runtime_paths(
        db_path=args.db_path,
        config_dir=args.config_dir,
        backup_dir=args.backup_dir,
        vault_dir=args.vault_dir,
    )
    backup_file = create_online_backup(
        paths.db_path,
        paths.backup_dir,
        keep_last=args.keep_last,
    )
    print(
        json.dumps(
            {
                "status": "ok",
                "db_path": str(paths.db_path),
                "backup_path": str(backup_file),
                "keep_last": args.keep_last,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _cmd_sync_obsidian(args: argparse.Namespace) -> int:
    paths = resolve_runtime_paths(
        db_path=args.db_path,
        config_dir=args.config_dir,
        backup_dir=args.backup_dir,
        vault_dir=args.vault or args.vault_dir,
    )
    ensure_runtime_directories(paths)
    engine = SynapseEngine(db_path=paths.db_path, config=SynapseConfig())
    try:
        engine.initialize(hydrate=True)
        scope = ScopeContext(
            tenant_id=args.tenant_id,
            project_id=args.project_id,
            user_id=args.user_id,
            agent_id=args.agent_id,
        )
        summary = sync_obsidian_vault(
            engine,
            paths.vault_dir,
            bidirectional=bool(args.bidirectional),
            agent_id=args.agent_id,
            scope=scope,
            redact_pii=True if args.redact_pii else None,
        )
    finally:
        engine.close()
    print(json.dumps({"status": "ok", **summary}, ensure_ascii=False, indent=2))
    return 0


def _cmd_sync_agent_md(args: argparse.Namespace) -> int:
    paths = resolve_runtime_paths(
        db_path=args.db_path,
        config_dir=args.config_dir,
        backup_dir=args.backup_dir,
        vault_dir=args.vault_dir,
    )
    ensure_runtime_directories(paths)
    engine = SynapseEngine(db_path=paths.db_path, config=SynapseConfig())
    try:
        engine.initialize(hydrate=True)
        scope = ScopeContext(
            tenant_id=args.tenant_id,
            project_id=args.project_id,
            user_id=args.user_id,
            agent_id=args.agent_id,
        )
        res = sync_coding_agent_markdown(
            engine,
            args.file,
            agent_id=args.agent_id,
            direction=args.direction,
            max_chars=int(args.max_chars),
            scope=scope,
            redact_pii=True if args.redact_pii else None,
        )
    finally:
        engine.close()
    print(json.dumps({"status": "ok", **res.model_dump(mode="json")}, ensure_ascii=False, indent=2))
    return 0


def _cmd_pre_update_check(args: argparse.Namespace) -> int:
    paths = resolve_runtime_paths(
        db_path=args.db_path,
        config_dir=args.config_dir,
        backup_dir=args.backup_dir,
        vault_dir=args.vault_dir,
    )
    ensure_runtime_directories(paths)

    if not paths.db_path.is_file():
        print(
            json.dumps(
                {
                    "status": "ok",
                    "db_exists": False,
                    "db_path": str(paths.db_path),
                    "message": "Noch keine Datenbank vorhanden; Update ist sicher.",
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    engine = SynapseEngine(db_path=paths.db_path, config=SynapseConfig())
    try:
        try:
            engine.storage.checkpoint_before_migration("TRUNCATE")
        except (sqlite3.Error, RuntimeError) as exc:
            # RATIONALE: Write diagnostics to stderr so stdout remains valid JSON; backup proceeds online.
            print(f"[synapse-ctl] Pre-update WAL checkpoint skipped: {exc}", file=sys.stderr)
        backup_file = create_online_backup(paths.db_path, paths.backup_dir)
        schema_version = run_schema_migrations(engine.storage, backup_dir=paths.backup_dir)
        with engine.storage.read_connection(consistent_snapshot=False) as rconn:
            row = rconn.execute("PRAGMA integrity_check").fetchone()
            integrity = str(row[0]) if row else "unknown"
    finally:
        engine.close()

    ok = integrity.lower() == "ok"
    print(
        json.dumps(
            {
                "status": "ok" if ok else "error",
                "db_exists": True,
                "db_path": str(paths.db_path),
                "backup_path": str(backup_file),
                "schema_version": schema_version,
                "integrity_check": integrity,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if ok else 1


def _cmd_doctor(args: argparse.Namespace) -> int:
    paths = resolve_runtime_paths(
        db_path=args.db_path,
        config_dir=args.config_dir,
        backup_dir=args.backup_dir,
        vault_dir=args.vault_dir,
    )
    env_file = paths.config_dir / ".env"
    env_mode: str | None = None
    if env_file.is_file():
        env_mode = oct(stat.S_IMODE(env_file.stat().st_mode))

    db_exists = paths.db_path.is_file()
    integrity = "missing"
    journal_mode = "unknown"
    user_version = 0
    if db_exists:
        conn = sqlite3.connect(f"{paths.db_path.as_uri()}?mode=ro", uri=True, timeout=15.0)
        try:
            ic_row = conn.execute("PRAGMA integrity_check").fetchone()
            integrity = str(ic_row[0]) if ic_row else "unknown"
            jm_row = conn.execute("PRAGMA journal_mode").fetchone()
            journal_mode = str(jm_row[0]) if jm_row else "unknown"
            uv_row = conn.execute("PRAGMA user_version").fetchone()
            user_version = int(uv_row[0]) if uv_row else 0
        finally:
            conn.close()

    backups = (
        sorted(p.name for p in paths.backup_dir.glob("synapse-*.db") if p.is_file())
        if paths.backup_dir.is_dir()
        else []
    )
    memory_dir = paths.vault_dir / OBSIDIAN_MEMORY_DIRNAME

    mcp_agent_id_pinned = bool(os.environ.get("SYNAPSE_MCP_AGENT_ID", "").strip())
    warnings: list[str] = []
    if not mcp_agent_id_pinned:
        warnings.append(
            "SYNAPSE_MCP_AGENT_ID is not set; MCP mutating tools fall back to caller-supplied agent_id. "
            "Configure SYNAPSE_MCP_AGENT_ID in the MCP host for pinned identity enforcement."
        )

    healthy = (not db_exists) or (integrity.lower() == "ok")
    report: dict[str, Any] = {
        "status": "ok" if healthy else "error",
        "paths": {
            "app_dir": str(paths.app_dir),
            "config_dir": str(paths.config_dir),
            "data_dir": str(paths.data_dir),
            "db_path": str(paths.db_path),
            "backup_dir": str(paths.backup_dir),
            "vault_dir": str(paths.vault_dir),
        },
        "security": {
            "env_file_exists": env_file.is_file(),
            "env_file_mode": env_mode,
            "api_token_configured": bool(os.environ.get("SYNAPSE_API_TOKEN", "").strip()),
            "mcp_agent_id_pinned": mcp_agent_id_pinned,
        },
        "warnings": warnings,
        "database": {
            "exists": db_exists,
            "integrity_check": integrity,
            "journal_mode": journal_mode,
            "schema_version": user_version,
            "expected_schema_version": CURRENT_SCHEMA_VERSION,
        },
        "backups": {
            "count": len(backups),
            "latest": backups[-1] if backups else None,
        },
        "obsidian": {
            "memory_dir_exists": memory_dir.is_dir(),
        },
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if healthy else 1


def _cmd_migrate(args: argparse.Namespace) -> int:
    paths = resolve_runtime_paths(
        db_path=args.db_path,
        config_dir=args.config_dir,
        backup_dir=args.backup_dir,
        vault_dir=args.vault_dir,
    )
    ensure_runtime_directories(paths)
    if args.dry_run:
        report = dry_run_schema_migration(paths.db_path)
        print(json.dumps({"status": "ok" if report["ok"] else "error", **report}, ensure_ascii=False, indent=2))
        return 0 if report["ok"] else 1

    engine = SynapseEngine(db_path=paths.db_path, config=SynapseConfig())
    try:
        version = run_schema_migrations(engine.storage, backup_dir=paths.backup_dir)
    finally:
        engine.close()
    print(
        json.dumps(
            {
                "status": "ok",
                "dry_run": False,
                "db_path": str(paths.db_path),
                "schema_version": version,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _cmd_model(args: argparse.Namespace) -> int:
    paths = resolve_runtime_paths(db_path=args.db_path, config_dir=args.config_dir)
    target = model_dir(paths.data_dir)
    if args.action == "install":
        ensure_runtime_directories(paths)
        return install_meaning_model(paths)
    if args.action == "remove":
        try:
            remove_model(target)
        except PermissionError:
            print("Fehler: Das Modell ist noch in Benutzung. Bitte zuerst SYNAPSE beenden.", file=sys.stderr)
            return 1
    print(
        json.dumps(
            {
                "model": MODEL_NAME,
                "directory": str(target),
                "installed": is_installed(target),
                "runtime_available": runtime_available(),
                "switched_off": is_switched_off() or not is_enabled(target),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _cmd_eval(args: argparse.Namespace) -> int:
    report = run_eval_suite(suite=args.suite, seed=int(args.seed))
    json_text = report.model_dump_json(indent=2)
    md_text = format_eval_report_markdown(report)

    if args.output_json:
        out_json = Path(args.output_json)
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(json_text, encoding="utf-8")
    if args.output_md:
        out_md = Path(args.output_md)
        out_md.parent.mkdir(parents=True, exist_ok=True)
        out_md.write_text(md_text, encoding="utf-8")

    print(md_text if args.format == "markdown" else json_text)
    return 0 if report.passed else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="synapse-ctl",
        description="SYNAPSE-CLS v6.0 Produktions-CLI (Init, Serve, Backup, Migration, Bridges & Eval)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Initialisiert getrennte Config-/Daten-/Backup-/Vault-Pfade & DB.")
    _add_path_args(p_init)

    p_serve = sub.add_parser("serve", help="Startet den API-Server mit Schema-Migration & Auth-Guard.")
    _add_path_args(p_serve)
    p_serve.add_argument("--host", default=os.environ.get("SYNAPSE_HOST", "127.0.0.1"))
    p_serve.add_argument("--port", type=int, default=int(os.environ.get("SYNAPSE_PORT", "8000")))
    p_serve.add_argument("--require-auth", action="store_true")
    p_serve.add_argument(
        "--no-auth",
        action="store_true",
        help="Schaltet das Token auf Loopback ab. Jedes lokale Programm hat dann vollen Zugriff.",
    )
    p_serve.add_argument("--static-dir", default=None)

    p_backup = sub.add_parser("backup", help="Erstellt ein Online-Backup der aktiven SQLite-WAL-DB.")
    _add_path_args(p_backup)
    p_backup.add_argument("--keep-last", type=int, default=14)

    p_sync = sub.add_parser("sync-obsidian", help="Synchronisiert Wissensnotizen atomar (optional 2-Wege-Delta) in 00_Synapse_Memory/.")
    _add_path_args(p_sync)
    p_sync.add_argument("--vault", default=None, help="Ziel-Obsidian-Vault-Pfad.")
    p_sync.add_argument("--bidirectional", action="store_true", help="Importiert zusätzlich neue/geänderte Inbox- und synapse_sync-Notizen.")
    p_sync.add_argument("--agent-id", default="system_admin", help="Autorisierter Agent für Audit & 2-Wege-Import.")
    p_sync.add_argument("--tenant-id", default="default", help="Ziel-Tenant-ID.")
    p_sync.add_argument("--project-id", default="default", help="Ziel-Projekt-ID.")
    p_sync.add_argument("--user-id", default="default", help="Ziel-User-ID.")
    p_sync.add_argument("--redact-pii", action="store_true", help="Maskiert E-Mail/Telefon/IBAN/Karten vor dem Import.")

    p_sync_md = sub.add_parser("sync-agent-md", help="Bidirektionaler Delta-Sync für CLAUDE.md, MEMORY.md oder AGENTS.md.")
    _add_path_args(p_sync_md)
    p_sync_md.add_argument("--file", required=True, help="Pfad zur Ziel-Markdown-Datei (z. B. CLAUDE.md).")
    p_sync_md.add_argument("--agent-id", default="system_admin", help="Autorisierter Agent für Governance & Scope-Isolation.")
    p_sync_md.add_argument("--tenant-id", default="default", help="Ziel-Tenant-ID.")
    p_sync_md.add_argument("--project-id", default="default", help="Ziel-Projekt-ID.")
    p_sync_md.add_argument("--user-id", default="default", help="Ziel-User-ID.")
    p_sync_md.add_argument("--direction", choices=["pull", "push", "both"], default="both", help="Sync-Richtung.")
    p_sync_md.add_argument("--max-chars", type=int, default=3200, help="Zeichenbudget für den SYNAPSE-CLS Managed-Block.")
    p_sync_md.add_argument("--redact-pii", action="store_true", help="Maskiert PII vor dem Import.")

    p_pre = sub.add_parser("pre-update-check", help="Führt WAL-Checkpoint, Backup & Integritätsprüfung vor Updates aus.")
    _add_path_args(p_pre)

    p_doc = sub.add_parser("doctor", help="Prüft Laufzeitpfade, Dateiberechtigungen, DB-WAL & Backups.")
    _add_path_args(p_doc)

    p_mig = sub.add_parser("migrate", help="Führt Schema-Migrationen aus oder simuliert sie per --dry-run.")
    _add_path_args(p_mig)
    p_mig.add_argument("--dry-run", action="store_true", help="Prüft Migration auf temporärer Kopie ohne Schreibzugriff.")

    p_model = sub.add_parser(
        "model", help="Lädt, zeigt oder entfernt das lokale Sprachmodell für die Suche nach Bedeutung."
    )
    p_model.add_argument("action", choices=["install", "status", "remove"])
    p_model.add_argument("--db-path", default=None, help="Pfad zur SQLite-WAL-Datenbank.")
    p_model.add_argument("--config-dir", default=None, help="Konfigurations- und Secrets-Verzeichnis.")

    p_eval = sub.add_parser("eval", help="Führt das deterministische Evaluations- & Evidence-Gating-Harness aus.")
    p_eval.add_argument(
        "--suite",
        choices=["core_ablation", "bitemporal", "isolation", "retrieval_baseline", "all"],
        default="all",
        help="Auszuführende Benchmark-Suite.",
    )
    p_eval.add_argument("--seed", type=int, default=42, help="Deterministischer RNG-Seed.")
    p_eval.add_argument(
        "--format",
        choices=["json", "markdown"],
        default="json",
        help="Ausgabeformat auf stdout.",
    )
    p_eval.add_argument("--output-json", default=None, help="Optionaler Dateipfad für den JSON-Report.")
    p_eval.add_argument("--output-md", default=None, help="Optionaler Dateipfad für den Markdown-Report.")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    load_user_env()
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "init":
        return _cmd_init(args)
    if args.command == "serve":
        return _cmd_serve(args)
    if args.command == "backup":
        return _cmd_backup(args)
    if args.command == "sync-obsidian":
        return _cmd_sync_obsidian(args)
    if args.command == "sync-agent-md":
        return _cmd_sync_agent_md(args)
    if args.command == "pre-update-check":
        return _cmd_pre_update_check(args)
    if args.command == "doctor":
        return _cmd_doctor(args)
    if args.command == "migrate":
        return _cmd_migrate(args)
    if args.command == "model":
        return _cmd_model(args)
    if args.command == "eval":
        return _cmd_eval(args)
    parser.error(f"Unbekannter Befehl: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
