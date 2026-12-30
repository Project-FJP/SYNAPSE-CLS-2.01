from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from synapse_cls.models import AuditOperation


@runtime_checkable
class WriteTransactionProtocol(Protocol):
    """Minimal-Schnittstelle einer atomaren Schreibtransaktion für Services."""

    conn: sqlite3.Connection
    ca3_staged_pairs: dict[tuple[str, str, int, int], tuple[float, int]]
    ca3_staged_evictions: set[str]

    def after_commit(self, callback: Callable[[], None]) -> None: ...

    def savepoint(self, name: str) -> AbstractContextManager[None]: ...


@runtime_checkable
class StorageRepository(Protocol):
    """Entkoppeltes Persistenz-Protokoll (Local-First SQLite WAL als Default)."""

    db_path: Path

    def initialize(self) -> None: ...

    def read_connection(
        self, consistent_snapshot: bool = True
    ) -> AbstractContextManager[sqlite3.Connection]: ...

    def write_transaction(
        self, *, skip_before_write_hook: bool = False
    ) -> AbstractContextManager[WriteTransactionProtocol]: ...

    def get_data_version(self) -> int: ...

    def wal_checkpoint(self, mode: str = "TRUNCATE") -> tuple[int, int, int]: ...

    def checkpoint_before_migration(
        self, mode: str = "TRUNCATE"
    ) -> tuple[int, int, int]: ...

    def append_audit_log(
        self,
        conn: sqlite3.Connection,
        agent_id: str,
        operation: AuditOperation | str,
        target_id: str | None,
        details: dict[str, Any],
        timestamp: int | None = None,
    ) -> int: ...

    def close(self) -> None: ...
