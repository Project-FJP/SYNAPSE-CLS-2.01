from __future__ import annotations

from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

BridgeDirection = Literal["pull", "push", "both"]


class BridgeSyncResult(BaseModel):
    """Strukturiertes Ergebnis eines lokalen Memory-Bridge-Synchronisationslaufs."""

    model_config = ConfigDict(frozen=True)

    bridge_name: str
    target_path: str
    direction: BridgeDirection = "both"
    tenant_id: str = "default"
    project_id: str = "default"
    imported_count: int = Field(default=0, ge=0)
    exported_count: int = Field(default=0, ge=0)
    skipped_unchanged: int = Field(default=0, ge=0)
    removed_count: int = Field(default=0, ge=0)
    conflicts_detected: int = Field(default=0, ge=0)
    blocked_secrets: int = Field(default=0, ge=0)
    content_sha256: str = ""
    cursor_updated_at: int = 0
    details: dict[str, Any] = Field(default_factory=dict)


class BridgeStateSummary(BaseModel):
    """Persistierter Sync-Manifest-Status einer lokalen Bridge aus system_kv_state."""

    model_config = ConfigDict(frozen=True)

    state_key: str
    bridge_name: str
    target_path: str
    tenant_id: str = "default"
    project_id: str = "default"
    updated_at: int = 0
    last_sync_summary: dict[str, Any] = Field(default_factory=dict)


@runtime_checkable
class MemoryBridge(Protocol):
    """Einheitliches Interface für bidirektionale lokale Memory-Adapter (Welle 1)."""

    name: str

    def sync(self, *args: Any, **kwargs: Any) -> BridgeSyncResult: ...
