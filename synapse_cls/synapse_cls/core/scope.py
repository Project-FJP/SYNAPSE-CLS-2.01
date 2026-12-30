from __future__ import annotations

import re
from typing import Final

from pydantic import BaseModel, ConfigDict, Field, field_validator

from synapse_cls.models import TrustBucket

DEFAULT_TENANT_ID: Final[str] = "default"
DEFAULT_PROJECT_ID: Final[str] = "default"
DEFAULT_USER_ID: Final[str] = "default"

_SCOPE_ID_RE = re.compile(r"^[A-Za-z0-9._:@/-]{1,64}$")


def _validate_scope_part(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not _SCOPE_ID_RE.match(cleaned):
        raise ValueError(
            f"Ungültiger {field_name}: {value!r} (erlaubt: 1-64 Zeichen [A-Za-z0-9._:@/-])."
        )
    return cleaned


class ScopeContext(BaseModel):
    """Write-Time- und Read-Time-Mandantenkontext für strikte Tenant/Project/User/Agent-Isolation."""

    model_config = ConfigDict(frozen=True)

    tenant_id: str = DEFAULT_TENANT_ID
    project_id: str = DEFAULT_PROJECT_ID
    user_id: str = DEFAULT_USER_ID
    agent_id: str | None = None

    @field_validator("tenant_id")
    @classmethod
    def _val_tenant(cls, value: str) -> str:
        return _validate_scope_part(value, "tenant_id")

    @field_validator("project_id")
    @classmethod
    def _val_project(cls, value: str) -> str:
        return _validate_scope_part(value, "project_id")

    @field_validator("user_id")
    @classmethod
    def _val_user(cls, value: str) -> str:
        return _validate_scope_part(value, "user_id")

    @field_validator("agent_id")
    @classmethod
    def _val_agent(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_scope_part(value, "agent_id")

    @property
    def partition_key(self) -> tuple[str, str]:
        return (self.tenant_id, self.project_id)

    @property
    def is_default_partition(self) -> bool:
        return self.tenant_id == DEFAULT_TENANT_ID and self.project_id == DEFAULT_PROJECT_ID

    @property
    def sdr_salt(self) -> str:
        """Leerer Salt für ('default', 'default') zur 100%-Abwärtskompatibilität mit v5-SDRs."""
        if self.is_default_partition:
            return ""
        return f"{self.tenant_id}:{self.project_id}"

    @classmethod
    def default(cls, agent_id: str | None = None) -> ScopeContext:
        return cls(
            tenant_id=DEFAULT_TENANT_ID,
            project_id=DEFAULT_PROJECT_ID,
            user_id=DEFAULT_USER_ID,
            agent_id=agent_id,
        )


class ScopeACL(BaseModel):
    """Granulare Scope-Zugriffskontrolle pro (tenant_id, project_id, agent_id)."""

    model_config = ConfigDict(frozen=True)

    acl_id: str
    tenant_id: str
    project_id: str
    agent_id: str
    can_read: bool = True
    can_write: bool = False
    can_read_users: tuple[str, ...] = Field(default=("self",))
    can_cross_project: bool = False
    max_trust_bucket: TrustBucket = TrustBucket.VERIFIED_AGENT
    updated_at: int

    def allows_user(self, target_user_id: str, actor_user_id: str) -> bool:
        if "*" in self.can_read_users:
            return True
        if "self" in self.can_read_users and target_user_id == actor_user_id:
            return True
        return target_user_id in self.can_read_users


def resolve_scope(
    scope: ScopeContext | None = None,
    *,
    tenant_id: str | None = None,
    project_id: str | None = None,
    user_id: str | None = None,
    agent_id: str | None = None,
) -> ScopeContext:
    """Erstellt oder verfeinert einen ScopeContext ohne stilles Downgrading."""
    base = scope or ScopeContext.default()
    updates: dict[str, str | None] = {}
    if tenant_id is not None:
        updates["tenant_id"] = tenant_id
    if project_id is not None:
        updates["project_id"] = project_id
    if user_id is not None:
        updates["user_id"] = user_id
    if agent_id is not None:
        updates["agent_id"] = agent_id
    if not updates:
        return base
    return ScopeContext.model_validate({**base.model_dump(), **updates})
