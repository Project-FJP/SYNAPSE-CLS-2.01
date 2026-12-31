from __future__ import annotations

import ipaddress
import logging
import os
import re
import secrets
import sqlite3
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from synapse_cls.core.engine import SynapseEngine
    from synapse_cls.core.scope import ScopeContext
    from synapse_cls.core.storage import SQLiteWALManager

logger = logging.getLogger(__name__)

CURRENT_SCHEMA_VERSION = 8
OBSIDIAN_MEMORY_DIRNAME = "00_Synapse_Memory"
DATABASE_ID_KEY = "database_id"
MAX_BACKUP_COLLISION_ATTEMPTS = 1_000  # BOUND: prevents unbounded filename probing under same-second collisions
BACKUP_SQLITE_TIMEOUT_SECONDS = 30.0
SCHEMA_VERSION_TIMEOUT_SECONDS = 15.0
MAX_SAFE_FILENAME_LENGTH = 64
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass(frozen=True, slots=True)
class RuntimePaths:
    app_dir: Path
    config_dir: Path
    data_dir: Path
    db_path: Path
    backup_dir: Path
    vault_dir: Path


def _xdg_dir(env_name: str, fallback: Path) -> Path:
    raw = os.environ.get(env_name, "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    return fallback.expanduser().resolve()


_ENV_PATH_KEYS = frozenset(
    {
        "SYNAPSE_DB_PATH",
        "SYNAPSE_DATA_DIR",
        "SYNAPSE_CONFIG_DIR",
        "SYNAPSE_BACKUP_DIR",
        "SYNAPSE_VAULT_DIR",
    }
)


def load_user_env(config_dir: Path | str | None = None) -> dict[str, str]:
    """Lädt ~/.config/synapse-cls/.env (ohne bestehende Env-Variablen zu überschreiben)."""
    home = Path.home()
    xdg_config = _xdg_dir("XDG_CONFIG_HOME", home / ".config")
    cfg_env = os.environ.get("SYNAPSE_CONFIG_DIR", "").strip()
    resolved_config = (
        Path(config_dir).expanduser().resolve()
        if config_dir is not None
        else (Path(cfg_env).expanduser().resolve() if cfg_env else (xdg_config / "synapse-cls").resolve())
    )
    env_file = resolved_config / ".env"
    loaded: dict[str, str] = {}
    if not env_file.is_file():
        return loaded

    try:
        raw_text = env_file.read_text(encoding="utf-8")
    except OSError:
        return loaded

    for line in raw_text.splitlines():
        trimmed = line.strip()
        if not trimmed or trimmed.startswith("#") or "=" not in trimmed:
            continue
        key, raw_val = trimmed.split("=", 1)
        key = key.strip()
        if not key or not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", key):
            continue
        val = raw_val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in {'"', "'"}:
            val = val[1:-1]
        if not val:
            continue
        if key in _ENV_PATH_KEYS:
            val = str(Path(val).expanduser())
        if key not in os.environ or not os.environ[key].strip():
            os.environ[key] = val
            loaded[key] = val
    return loaded


def resolve_runtime_paths(
    *,
    db_path: Path | str | None = None,
    config_dir: Path | str | None = None,
    backup_dir: Path | str | None = None,
    vault_dir: Path | str | None = None,
    app_dir: Path | str | None = None,
) -> RuntimePaths:
    """Löst XDG-konforme Laufzeitpfade auf und trennt Code, Secrets/Config und Nutzdaten strikt."""
    home = Path.home()
    xdg_config = _xdg_dir("XDG_CONFIG_HOME", home / ".config")
    xdg_data = _xdg_dir("XDG_DATA_HOME", home / ".local" / "share")

    resolved_app = (
        Path(app_dir).expanduser().resolve()
        if app_dir is not None
        else (xdg_data / "synapse-cls-app").resolve()
    )

    cfg_env = os.environ.get("SYNAPSE_CONFIG_DIR", "").strip()
    resolved_config = (
        Path(config_dir).expanduser().resolve()
        if config_dir is not None
        else (Path(cfg_env).expanduser().resolve() if cfg_env else (xdg_config / "synapse-cls").resolve())
    )

    data_env = os.environ.get("SYNAPSE_DATA_DIR", "").strip()
    resolved_data = (
        Path(data_env).expanduser().resolve()
        if data_env
        else (xdg_data / "synapse-cls").resolve()
    )

    db_env = os.environ.get("SYNAPSE_DB_PATH", "").strip()
    resolved_db = (
        Path(db_path).expanduser().resolve()
        if db_path is not None
        else (Path(db_env).expanduser().resolve() if db_env else (resolved_data / "synapse.db").resolve())
    )

    bkp_env = os.environ.get("SYNAPSE_BACKUP_DIR", "").strip()
    resolved_backup = (
        Path(backup_dir).expanduser().resolve()
        if backup_dir is not None
        else (Path(bkp_env).expanduser().resolve() if bkp_env else (resolved_data / "backups").resolve())
    )

    vlt_env = os.environ.get("SYNAPSE_VAULT_DIR", "").strip()
    resolved_vault = (
        Path(vault_dir).expanduser().resolve()
        if vault_dir is not None
        else (Path(vlt_env).expanduser().resolve() if vlt_env else (resolved_data / "vault").resolve())
    )

    return RuntimePaths(
        app_dir=resolved_app,
        config_dir=resolved_config,
        data_dir=resolved_data,
        db_path=resolved_db,
        backup_dir=resolved_backup,
        vault_dir=resolved_vault,
    )


def ensure_runtime_directories(paths: RuntimePaths) -> None:
    """Erstellt Konfigurations- und Persistenzverzeichnisse mit sicheren Berechtigungen."""
    paths.config_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(paths.config_dir, 0o700)
    except OSError as exc:
        # ASSUMPTION: Non-POSIX filesystems (e.g. Windows) may reject POSIX chmod mode bits.
        logger.debug("Could not apply chmod 0o700 to %s: %s", paths.config_dir, exc)
    paths.data_dir.mkdir(parents=True, exist_ok=True)
    paths.db_path.parent.mkdir(parents=True, exist_ok=True)
    paths.backup_dir.mkdir(parents=True, exist_ok=True)
    paths.vault_dir.mkdir(parents=True, exist_ok=True)


def ensure_api_token(config_dir: Path) -> str:
    """Liefert das gespeicherte API-Token oder legt eines in `<config_dir>/.env` (0600) an."""
    env_file = config_dir / ".env"
    existing = env_file.read_text(encoding="utf-8") if env_file.is_file() else ""
    for line in existing.splitlines():
        key, _, value = line.partition("=")
        stored = value.strip().strip("\"'")
        if key.strip() == "SYNAPSE_API_TOKEN" and stored:
            return stored

    token = secrets.token_urlsafe(32)
    config_dir.mkdir(parents=True, exist_ok=True)
    separator = "\n" if existing and not existing.endswith("\n") else ""
    fd = os.open(env_file, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8", newline="\n") as handle:
        try:
            os.chmod(env_file, 0o600)
        except OSError as exc:
            logger.debug("Could not apply chmod 0o600 to %s: %s", env_file, exc)
        handle.write(f"{separator}SYNAPSE_API_TOKEN={token}\n")
    return token


def is_loopback_host(host: str) -> bool:
    """Prüft, ob eine Host-Angabe ausschließlich auf das lokale Loopback-Interface zeigt."""
    normalized = host.strip().lower().strip("[]")
    if normalized in {"localhost", "127.0.0.1", "::1"}:
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def create_online_backup(
    db_path: Path | str,
    backup_dir: Path | str,
    *,
    keep_last: int = 14,
    kind: str = "manual",
    name: str | None = None,
) -> Path:
    """Erstellt ein konsistentes Online-Backup; `keep_last` gilt je Art, damit sich die Arten nicht verdrängen."""
    if keep_last < 1:
        raise ValueError("keep_last muss >= 1 sein.")

    source = Path(db_path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(f"Datenbankdatei nicht gefunden: {source}")

    target_dir = Path(backup_dir).expanduser().resolve()
    target_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    stem = "synapse" if kind == "manual" else f"synapse-{kind}"
    final_path = (target_dir / (name or f"{stem}-{timestamp}.db")).resolve()
    if name is None and final_path.exists():
        for suffix_idx in range(1, MAX_BACKUP_COLLISION_ATTEMPTS + 1):
            candidate = (target_dir / f"{stem}-{timestamp}-{suffix_idx}.db").resolve()
            if not candidate.exists():
                final_path = candidate
                break
        else:
            raise RuntimeError(
                f"Backup-Dateiname konnte nach {MAX_BACKUP_COLLISION_ATTEMPTS} Kollisionen nicht erzeugt werden."
            )

    fd, tmp_name = tempfile.mkstemp(prefix=".synapse_backup_", suffix=".db", dir=str(target_dir))
    os.close(fd)
    tmp_path = Path(tmp_name)

    src_conn: sqlite3.Connection | None = None
    dst_conn: sqlite3.Connection | None = None
    try:
        ro_uri = f"{source.as_uri()}?mode=ro"
        src_conn = sqlite3.connect(ro_uri, uri=True, timeout=BACKUP_SQLITE_TIMEOUT_SECONDS)
        dst_conn = sqlite3.connect(str(tmp_path), timeout=BACKUP_SQLITE_TIMEOUT_SECONDS)
        src_conn.backup(dst_conn)
        dst_conn.commit()
        check_row = dst_conn.execute("PRAGMA integrity_check").fetchone()
        if check_row is None or str(check_row[0]).lower() != "ok":
            raise RuntimeError(f"Backup-Integritätsprüfung fehlgeschlagen: {check_row}")
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    finally:
        if dst_conn is not None:
            dst_conn.close()
        if src_conn is not None:
            src_conn.close()

    try:
        os.chmod(tmp_path, 0o600)
    except OSError as exc:
        logger.debug("Could not apply chmod 0o600 to %s: %s", tmp_path, exc)
    os.replace(tmp_path, final_path)

    existing_backups = sorted(
        (p for p in target_dir.glob(f"{stem}-[0-9]*.db") if p.is_file()),
        key=lambda p: (p.stat().st_mtime, p.name),
        reverse=True,
    )
    for stale in existing_backups[keep_last:]:
        stale.unlink(missing_ok=True)

    return final_path


def _read_schema_version(db_path: Path) -> int:
    if not db_path.is_file() or db_path.stat().st_size == 0:
        return 0
    conn = sqlite3.connect(
        f"{db_path.as_uri()}?mode=ro", uri=True, timeout=SCHEMA_VERSION_TIMEOUT_SECONDS
    )
    try:
        row = conn.execute("PRAGMA user_version").fetchone()
        return int(row[0]) if row else 0
    finally:
        conn.close()


def _write_schema_version(db_path: Path, version: int) -> None:
    conn = sqlite3.connect(str(db_path), timeout=SCHEMA_VERSION_TIMEOUT_SECONDS)
    try:
        conn.execute(f"PRAGMA user_version = {int(version)}")
        conn.commit()
    finally:
        conn.close()


def run_schema_migrations(
    storage: SQLiteWALManager,
    backup_dir: Path | str | None = None,
    *,
    target_version: int = CURRENT_SCHEMA_VERSION,
) -> int:
    """Sichert bestehende DBs automatisch vor Schema-Upgrades und aktualisiert PRAGMA user_version."""
    db_path = Path(storage.db_path).expanduser().resolve()
    pre_existing = db_path.is_file() and db_path.stat().st_size > 0
    current_version = _read_schema_version(db_path) if pre_existing else 0

    if pre_existing and current_version < target_version:
        effective_backup_dir = (
            Path(backup_dir).expanduser().resolve()
            if backup_dir is not None
            else (db_path.parent / "backups").resolve()
        )
        try:
            storage.checkpoint_before_migration("TRUNCATE")
        except (sqlite3.Error, RuntimeError) as exc:
            # RATIONALE: Uninitialized/busy WAL checkpoint should not block taking a consistent SQLite online backup.
            logger.warning("Pre-migration WAL checkpoint skipped: %s", exc)
        create_online_backup(db_path, effective_backup_dir)

    storage.initialize()
    final_version = max(current_version, int(target_version))
    _write_schema_version(db_path, final_version)
    return final_version


def dry_run_schema_migration(
    db_path: Path | str,
    *,
    target_version: int = CURRENT_SCHEMA_VERSION,
) -> dict[str, Any]:
    """Prüft eine Schema-Migration auf einer temporären SQLite-Kopie ohne Veränderung der Produktiv-DB."""
    from synapse_cls.core.storage import SQLiteWALManager

    source = Path(db_path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(f"Datenbankdatei nicht gefunden: {source}")

    pre_version = _read_schema_version(source)
    tables = (
        "episodic_traces",
        "temporal_triples",
        "ca3_weights",
        "semantic_nodes",
        "semantic_edges",
        "procedural_policies",
    )

    with tempfile.TemporaryDirectory(prefix="synapse_dry_run_") as tmp_dir:
        tmp_db = Path(tmp_dir) / "dry_run_copy.db"
        ro_uri = f"{source.as_uri()}?mode=ro"
        src_conn = sqlite3.connect(ro_uri, uri=True, timeout=BACKUP_SQLITE_TIMEOUT_SECONDS)
        dst_conn = sqlite3.connect(str(tmp_db), timeout=BACKUP_SQLITE_TIMEOUT_SECONDS)
        try:
            src_conn.backup(dst_conn)
            dst_conn.commit()
            pre_counts = {
                tbl: int(dst_conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0])
                for tbl in tables
                if dst_conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (tbl,)
                ).fetchone()
                is not None
            }
            pre_policies = (
                int(dst_conn.execute("SELECT COUNT(*) FROM agent_policies").fetchone()[0])
                if dst_conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_policies'"
                ).fetchone()
                is not None
                else 0
            )
        finally:
            dst_conn.close()
            src_conn.close()

        _write_schema_version(tmp_db, pre_version)
        mgr = SQLiteWALManager(tmp_db)
        try:
            mgr.initialize()
            final_version = max(pre_version, int(target_version))
            _write_schema_version(tmp_db, final_version)
            with mgr.read_connection(consistent_snapshot=False) as rconn:
                post_counts = {
                    tbl: int(rconn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0])
                    for tbl in tables
                    if rconn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (tbl,)
                    ).fetchone()
                    is not None
                }
                post_policies = (
                    int(rconn.execute("SELECT COUNT(*) FROM agent_policies").fetchone()[0])
                    if rconn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_policies'"
                    ).fetchone()
                    is not None
                    else 0
                )
                ic_row = rconn.execute("PRAGMA integrity_check").fetchone()
                integrity = str(ic_row[0]) if ic_row else "unknown"
                fk_violations = len(rconn.execute("PRAGMA foreign_key_check").fetchall())
                ca3_pk_cols = [
                    str(r["name"])
                    for r in sorted(
                        rconn.execute("PRAGMA table_info(ca3_weights)").fetchall(),
                        key=lambda x: int(x["pk"]),
                    )
                    if int(r["pk"]) > 0
                ]
                sd_row = (
                    mgr._writer_conn.execute("PRAGMA secure_delete").fetchone()
                    if mgr._writer_conn is not None
                    else None
                )
                secure_delete = int(sd_row[0]) if sd_row else 0
        finally:
            mgr.close()

    return {
        "dry_run": True,
        "source_db": str(source),
        "pre_version": pre_version,
        "target_version": final_version,
        "integrity_check": integrity,
        "foreign_key_violations": fk_violations,
        "secure_delete": secure_delete,
        "ca3_weights_pk": ca3_pk_cols,
        "row_counts_before": pre_counts,
        "row_counts_after": post_counts,
        "agent_policies_before": pre_policies,
        "agent_policies_after": post_policies,
        "ok": (
            integrity.lower() == "ok"
            and fk_violations == 0
            and pre_counts == post_counts
            and post_policies >= pre_policies
        ),
    }


def _safe_filename(label: str, fallback: str = "concept") -> str:
    cleaned = _SAFE_NAME_RE.sub("_", label.strip()).strip("._-")
    if not cleaned or cleaned in {".", ".."}:
        cleaned = fallback
    return cleaned[:MAX_SAFE_FILENAME_LENGTH]


def find_memory_dir(vault_root: Path) -> Path:
    """SYNAPSE-Ordner im Vault; ein vorhandener eine Ebene tiefer gilt, statt daneben einen zweiten anzulegen."""
    direct = vault_root / OBSIDIAN_MEMORY_DIRNAME
    if direct.is_dir() or not vault_root.is_dir():
        return direct
    nested = sorted(p for p in vault_root.glob(f"[!.]*/{OBSIDIAN_MEMORY_DIRNAME}") if p.is_dir())
    return nested[0] if nested else direct


def _atomic_write_text(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=str(target.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _render_concept_note(engine: SynapseEngine, node: Any) -> str:
    edges = engine.semantic_memory.get_edges_for_node(node.node_id)
    links: list[str] = []
    seen_targets: set[str] = set()
    for edge in edges:
        other_id = (
            edge.target_node_id
            if edge.source_node_id == node.node_id
            else edge.source_node_id
        )
        if other_id in seen_targets:
            continue
        seen_targets.add(other_id)
        other_node = engine.semantic_memory.get_node(other_id)
        if other_node is not None:
            links.append(f"- `{edge.relation_type}` -> [[{other_node.label}]] (w={edge.weight:.2f})")

    triple_lines = [
        f"- `{t.subject}` — *{t.predicate}* → `{t.object}`"
        for t in node.canonical_triples
    ]
    lines = [
        "---",
        f"synapse_node_id: {node.node_id}",
        f"trust_bucket: {node.trust_bucket.value}",
        f"support_count: {node.support_count}",
        "---",
        "",
        f"# {node.label}",
        "",
        "## Fakten",
        *(triple_lines or ["- (keine kanonischen Fakten)"]),
        "",
        "## Verknüpfte Konzepte",
        *(links or ["- (keine Kanten)"]),
        "",
    ]
    return "\n".join(lines)


def resolve_allowed_vault_dirs(
    configured_vault: Path | str | None = None,
) -> tuple[Path, ...]:
    """Löst erlaubte Basisverzeichnisse für Obsidian-Vault-Exporte auf."""
    candidates: list[Path] = []
    seen: set[Path] = set()

    def _add(raw: Path | str | None) -> None:
        if raw is None:
            return
        text = str(raw).strip()
        if not text:
            return
        resolved = Path(text).expanduser().resolve()
        if resolved not in seen:
            seen.add(resolved)
            candidates.append(resolved)

    _add(configured_vault)
    _add(os.environ.get("SYNAPSE_VAULT_DIR"))
    extra_allow = os.environ.get("SYNAPSE_ALLOWED_VAULT_DIRS", "").strip()
    if extra_allow:
        for part in extra_allow.split(os.pathsep):
            _add(part)

    if not candidates:
        _add(resolve_runtime_paths().vault_dir)

    return tuple(candidates)


def validate_vault_path(
    target: Path | str,
    allowed_roots: Sequence[Path | str],
) -> Path:
    """Prüft strikt, dass `target` (inkl. Symlink-Auflösung) innerhalb einer Allowlist liegt."""
    raw = str(target)
    if not raw or not raw.strip() or "\x00" in raw:
        raise ValueError("VAULT_PATH_DENIED: Ungültiger oder leerer Vault-Pfad.")

    roots = [Path(r).expanduser().resolve() for r in allowed_roots]
    if not roots:
        raise ValueError("VAULT_PATH_DENIED: Keine erlaubten Vault-Verzeichnisse konfiguriert.")

    resolved_target = Path(raw).expanduser().resolve(strict=False)
    for root in roots:
        if resolved_target == root or resolved_target.is_relative_to(root):
            return resolved_target

    allowed_str = ", ".join(str(r) for r in roots)
    raise ValueError(
        f"VAULT_PATH_DENIED: Pfad {resolved_target} liegt außerhalb der erlaubten "
        f"Vault-Verzeichnisse ({allowed_str})."
    )


def resolve_allowed_bridge_dirs(
    configured_workspace: Path | str | None = None,
) -> tuple[Path, ...]:
    """Löst explizit erlaubte Basisverzeichnisse für lokale Bridge-Dateien (Fail-Closed wenn leer)."""
    candidates: list[Path] = []
    seen: set[Path] = set()

    def _add(raw: Path | str | None) -> None:
        if raw is None:
            return
        text = str(raw).strip()
        if not text:
            return
        resolved = Path(text).expanduser().resolve()
        if resolved not in seen:
            seen.add(resolved)
            candidates.append(resolved)

    _add(configured_workspace)
    _add(os.environ.get("SYNAPSE_WORKSPACE_DIR"))
    extra_allow = os.environ.get("SYNAPSE_ALLOWED_BRIDGE_DIRS", "").strip()
    if extra_allow:
        for part in extra_allow.split(os.pathsep):
            _add(part)

    return tuple(candidates)


def sync_obsidian_vault(
    engine: SynapseEngine,
    vault_root: Path | str,
    *,
    allowed_roots: Sequence[Path | str] | None = None,
    bidirectional: bool = False,
    agent_id: str = "system_admin",
    scope: ScopeContext | None = None,
    redact_pii: bool | None = None,
) -> dict[str, Any]:
    """Synchronisiert Live-Briefing, Übersicht und Konzept-Notizen (optional 2-Wege-Delta) in 00_Synapse_Memory/."""
    from synapse_cls.bridges.obsidian_delta import sync_obsidian_delta

    return sync_obsidian_delta(
        engine,
        vault_root,
        allowed_roots=allowed_roots,
        bidirectional=bidirectional,
        agent_id=agent_id,
        scope=scope,
        redact_pii=redact_pii,
    )
