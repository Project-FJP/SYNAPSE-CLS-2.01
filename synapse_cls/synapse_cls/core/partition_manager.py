from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from synapse_cls.config import SynapseConfig
from synapse_cls.core.hippocampus import HippocampalMemorySystem
from synapse_cls.core.index import InvertedSDRIndex
from synapse_cls.core.procedural import BasalGangliaProceduralMemory
from synapse_cls.core.scope import DEFAULT_PROJECT_ID, DEFAULT_TENANT_ID
from synapse_cls.core.semantic import NeocorticalSemanticMemory
from synapse_cls.core.working_memory import WorkingMemoryBuffer


@dataclass(slots=True)
class ScopePartition:
    """Isolierter In-Memory-Rechenkern für genau einen (tenant_id, project_id)-Scope."""

    tenant_id: str
    project_id: str
    index: InvertedSDRIndex
    hippocampus: HippocampalMemorySystem
    working_memory: WorkingMemoryBuffer
    semantic_memory: NeocorticalSemanticMemory
    procedural_memory: BasalGangliaProceduralMemory
    last_hydrated_version: int | None = None
    last_reload_ms: float = 0.0
    last_accessed_ts: float = 0.0


class PartitionManager:
    """LRU-Partition-Cache mit strikter Mandanten-/Projekt-Trennung und Cold-Reload-Metriken."""

    def __init__(
        self,
        config: SynapseConfig | None = None,
        time_fn: Callable[[], float] | None = None,
    ) -> None:
        self.config = config or SynapseConfig()
        self._time_fn = time_fn or time.time
        self._lock = threading.RLock()
        self._partitions: OrderedDict[tuple[str, str], ScopePartition] = OrderedDict()
        self.default_partition = self._new_partition(DEFAULT_TENANT_ID, DEFAULT_PROJECT_ID)
        self._partitions[(DEFAULT_TENANT_ID, DEFAULT_PROJECT_ID)] = self.default_partition
        self.eviction_count: int = 0
        self.cold_reload_count: int = 0
        self.max_reload_ms: float = 0.0

    def _new_partition(self, tenant_id: str, project_id: str) -> ScopePartition:
        now = float(self._time_fn())
        return ScopePartition(
            tenant_id=tenant_id,
            project_id=project_id,
            index=InvertedSDRIndex(config=self.config),
            hippocampus=HippocampalMemorySystem(
                config=self.config, tenant_id=tenant_id, project_id=project_id
            ),
            working_memory=WorkingMemoryBuffer(config=self.config, time_fn=self._time_fn),
            semantic_memory=NeocorticalSemanticMemory(config=self.config),
            procedural_memory=BasalGangliaProceduralMemory(
                config=self.config, tenant_id=tenant_id, project_id=project_id
            ),
            last_hydrated_version=None,
            last_reload_ms=0.0,
            last_accessed_ts=now,
        )

    def apply_config(self, new_config: SynapseConfig) -> None:
        with self._lock:
            self.config = new_config
            for part in self._partitions.values():
                part.index.config = new_config
                part.hippocampus.config = new_config
                part.working_memory.config = new_config
                part.semantic_memory.config = new_config
                part.procedural_memory.config = new_config

    def get_if_loaded(
        self, tenant_id: str = DEFAULT_TENANT_ID, project_id: str = DEFAULT_PROJECT_ID
    ) -> ScopePartition | None:
        key = (tenant_id, project_id)
        with self._lock:
            part = self._partitions.get(key)
            if part is not None:
                part.last_accessed_ts = float(self._time_fn())
                if key != (DEFAULT_TENANT_ID, DEFAULT_PROJECT_ID):
                    self._partitions.move_to_end(key)
            return part

    def get_or_create(
        self,
        tenant_id: str = DEFAULT_TENANT_ID,
        project_id: str = DEFAULT_PROJECT_ID,
    ) -> tuple[ScopePartition, bool]:
        """Liefert die Partition und markiert, ob sie frisch/kalt angelegt wurde."""
        key = (tenant_id, project_id)
        with self._lock:
            existing = self._partitions.get(key)
            if existing is not None:
                existing.last_accessed_ts = float(self._time_fn())
                if key != (DEFAULT_TENANT_ID, DEFAULT_PROJECT_ID):
                    self._partitions.move_to_end(key)
                return existing, False

            while len(self._partitions) >= self.config.max_active_partitions:
                evict_key = next(
                    (k for k in self._partitions if k != (DEFAULT_TENANT_ID, DEFAULT_PROJECT_ID)),
                    None,
                )
                if evict_key is None:
                    break
                del self._partitions[evict_key]
                self.eviction_count += 1

            part = self._new_partition(tenant_id, project_id)
            self._partitions[key] = part
            return part, True

    def record_reload(self, partition: ScopePartition, reload_ms: float, data_version: int | None) -> None:
        with self._lock:
            partition.last_reload_ms = round(float(reload_ms), 4)
            partition.last_hydrated_version = data_version
            partition.last_accessed_ts = float(self._time_fn())
            self.cold_reload_count += 1
            if partition.last_reload_ms > self.max_reload_ms:
                self.max_reload_ms = partition.last_reload_ms

    def invalidate_non_default(self) -> None:
        with self._lock:
            for k, part in list(self._partitions.items()):
                if k != (DEFAULT_TENANT_ID, DEFAULT_PROJECT_ID):
                    part.last_hydrated_version = None

    def loaded_partitions(self) -> list[ScopePartition]:
        with self._lock:
            return list(self._partitions.values())

    def get_stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "max_active_partitions": self.config.max_active_partitions,
                "active_partition_count": len(self._partitions),
                "cold_reload_count": self.cold_reload_count,
                "eviction_count": self.eviction_count,
                "max_reload_ms": round(self.max_reload_ms, 4),
                "partitions": [
                    {
                        "tenant_id": p.tenant_id,
                        "project_id": p.project_id,
                        "indexed_entries": len(p.index),
                        "ca3_pairs": p.hippocampus.ca3_pair_count(),
                        "last_reload_ms": p.last_reload_ms,
                    }
                    for p in self._partitions.values()
                ],
            }
