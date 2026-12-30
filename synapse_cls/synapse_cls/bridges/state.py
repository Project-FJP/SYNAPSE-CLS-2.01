from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from synapse_cls.bridges.protocol import BridgeStateSummary
from synapse_cls.models import AuditOperation, canonical_json

if TYPE_CHECKING:
    from synapse_cls.core.engine import SynapseEngine

BRIDGE_STATE_PREFIX = "bridge_state:"


def sha256_text(text: str) -> str:
    """Berechnet den deterministischen SHA-256-Hexdigest eines UTF-8-Strings."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def make_bridge_state_key(
    bridge_name: str,
    target_path: Path | str,
    *,
    tenant_id: str = "default",
    project_id: str = "default",
) -> str:
    """Erzeugt den stabilen KV-Schlüssel für ein Bridge-Ziel innerhalb eines Scopes."""
    resolved = Path(target_path).expanduser().resolve(strict=False)
    normalized_path = os.path.normcase(str(resolved))
    path_hash = sha256_text(normalized_path)[:24]
    return f"{BRIDGE_STATE_PREFIX}{bridge_name}:{tenant_id}:{project_id}:{path_hash}"


def load_bridge_state(engine: SynapseEngine, state_key: str) -> dict[str, Any]:
    """Lädt das gespeicherte Delta-Manifest aus system_kv_state oder liefert `{}`."""
    with engine.storage.read_connection(consistent_snapshot=False) as rconn:
        row = rconn.execute(
            "SELECT value_json FROM system_kv_state WHERE key = ?",
            (state_key,),
        ).fetchone()
    if row is None:
        return {}
    try:
        loaded = json.loads(str(row["value_json"]))
    except (TypeError, ValueError):
        return {}
    return dict(loaded) if isinstance(loaded, dict) else {}


def save_bridge_state(
    engine: SynapseEngine,
    state_key: str,
    state: dict[str, Any],
    *,
    agent_id: str | None = None,
    audit_target_id: str | None = None,
    audit_details: dict[str, Any] | None = None,
) -> int:
    """Speichert das Delta-Manifest atomar in system_kv_state und protokolliert optional BRIDGE_SYNC."""
    now_ts = int(engine.now_ts())
    payload_json = canonical_json(state)
    with engine.storage.write_transaction() as tx:
        tx.conn.execute(
            """
            INSERT INTO system_kv_state (key, value_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value_json = excluded.value_json,
                updated_at = excluded.updated_at
            """,
            (state_key, payload_json, now_ts),
        )
        if agent_id is not None and agent_id.strip():
            engine.storage.append_audit_log(
                tx.conn,
                agent_id,
                AuditOperation.BRIDGE_SYNC,
                audit_target_id or state_key,
                audit_details or {},
                timestamp=now_ts,
            )
    return now_ts


def list_bridge_states(
    engine: SynapseEngine,
    *,
    bridge_name: str | None = None,
    tenant_id: str | None = None,
    project_id: str | None = None,
) -> list[BridgeStateSummary]:
    """Listet alle gespeicherten lokalen Bridge-Sync-Manifeste aus system_kv_state."""
    engine.ensure_ready()
    with engine.storage.read_connection(consistent_snapshot=False) as rconn:
        rows = rconn.execute(
            """
            SELECT key, value_json, updated_at
            FROM system_kv_state
            WHERE key LIKE ?
            ORDER BY updated_at DESC, key ASC
            """,
            (f"{BRIDGE_STATE_PREFIX}%",),
        ).fetchall()

    out: list[BridgeStateSummary] = []
    for row in rows:
        key = str(row["key"])
        try:
            data = json.loads(str(row["value_json"]))
        except (TypeError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}

        parts = key.split(":", 4)
        eff_bridge = str(data.get("bridge_name") or (parts[1] if len(parts) > 1 else "unknown"))
        eff_tenant = str(data.get("tenant_id") or (parts[2] if len(parts) > 2 else "default"))
        eff_project = str(data.get("project_id") or (parts[3] if len(parts) > 3 else "default"))
        eff_target = str(data.get("target_path") or "")
        summary = data.get("last_sync_summary")
        eff_summary = dict(summary) if isinstance(summary, dict) else {}

        if bridge_name is not None and eff_bridge != bridge_name:
            continue
        if tenant_id is not None and eff_tenant != tenant_id:
            continue
        if project_id is not None and eff_project != project_id:
            continue

        out.append(
            BridgeStateSummary(
                state_key=key,
                bridge_name=eff_bridge,
                target_path=eff_target,
                tenant_id=eff_tenant,
                project_id=eff_project,
                updated_at=int(row["updated_at"]),
                last_sync_summary=eff_summary,
            )
        )
    return out
