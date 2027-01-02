from __future__ import annotations

import json
import threading
from collections import defaultdict, deque
from typing import TYPE_CHECKING, Any

from synapse_cls.core.errors import GovernanceDeniedError, RateLimitExceededError
from synapse_cls.core.scope import (
    DEFAULT_PROJECT_ID,
    DEFAULT_TENANT_ID,
    ScopeACL,
    ScopeContext,
)
from synapse_cls.core.services.corrections import CONFLICT_IS_CURRENT
from synapse_cls.models import (
    AgentPolicy,
    AuditOperation,
    ConflictLink,
    ConflictResolutionState,
    TrustBucket,
    canonical_json,
)

if TYPE_CHECKING:
    from synapse_cls.core.engine import SynapseEngine


class GovernanceService:
    """Verwaltet Agent-Policies, monotone Rechte-Delegation, Rate-Limits und Audit-Abfragen."""

    def __init__(self, engine: SynapseEngine) -> None:
        self._engine = engine
        self._rate_lock = threading.Lock()
        self._rate_windows: dict[str, deque[float]] = defaultdict(deque)

    def get_agent_policy(self, agent_id: str) -> AgentPolicy | None:
        with self._engine.storage.read_connection() as rconn:
            row = rconn.execute(
                """
                SELECT agent_id, max_trust_bucket, can_write, can_reconsolidate,
                       can_unlearn, is_quarantined, rate_limit_per_min, updated_at
                FROM agent_policies WHERE agent_id = ?
                """,
                (agent_id,),
            ).fetchone()
            if row is None:
                return None
            return AgentPolicy(
                agent_id=str(row["agent_id"]),
                max_trust_bucket=TrustBucket(row["max_trust_bucket"]),
                can_write=bool(row["can_write"]),
                can_reconsolidate=bool(row["can_reconsolidate"]),
                can_unlearn=bool(row["can_unlearn"]),
                is_quarantined=bool(row["is_quarantined"]),
                rate_limit_per_min=int(row["rate_limit_per_min"]),
                updated_at=int(row["updated_at"]),
            )

    def list_agent_policies(self) -> list[AgentPolicy]:
        with self._engine.storage.read_connection() as rconn:
            rows = rconn.execute(
                """
                SELECT agent_id, max_trust_bucket, can_write, can_reconsolidate,
                       can_unlearn, is_quarantined, rate_limit_per_min, updated_at
                FROM agent_policies
                ORDER BY agent_id ASC
                """
            ).fetchall()
            return [
                AgentPolicy(
                    agent_id=str(row["agent_id"]),
                    max_trust_bucket=TrustBucket(row["max_trust_bucket"]),
                    can_write=bool(row["can_write"]),
                    can_reconsolidate=bool(row["can_reconsolidate"]),
                    can_unlearn=bool(row["can_unlearn"]),
                    is_quarantined=bool(row["is_quarantined"]),
                    rate_limit_per_min=int(row["rate_limit_per_min"]),
                    updated_at=int(row["updated_at"]),
                )
                for row in rows
            ]

    def update_agent_policy(
        self,
        admin_agent_id: str,
        target_agent_id: str,
        max_trust_bucket: TrustBucket | None = None,
        can_write: bool | None = None,
        can_reconsolidate: bool | None = None,
        can_unlearn: bool | None = None,
        is_quarantined: bool | None = None,
        rate_limit_per_min: int | None = None,
    ) -> AgentPolicy:
        admin_policy = self.get_agent_policy(admin_agent_id)
        if (
            admin_policy is None
            or admin_policy.is_quarantined
            or admin_policy.max_trust_bucket.rank < TrustBucket.SYSTEM_UI.rank
        ):
            self.log_governance_denial(admin_agent_id, "POLICY_UPDATED", f"DENIED_FOR:{target_agent_id}")
            raise GovernanceDeniedError(f"{admin_agent_id!r} darf keine Agent-Policies ändern.")

        existing = self.get_agent_policy(target_agent_id)
        if existing is not None and existing.max_trust_bucket.rank > admin_policy.max_trust_bucket.rank:
            self.log_governance_denial(
                admin_agent_id, "POLICY_UPDATED", f"HIGHER_RANK_TARGET:{target_agent_id}"
            )
            raise GovernanceDeniedError(
                f"{admin_agent_id!r} darf Policy für höher privilegierten Agent {target_agent_id!r} nicht ändern."
            )

        now_int = int(self._engine.now_ts())
        new_policy = AgentPolicy(
            agent_id=target_agent_id,
            max_trust_bucket=max_trust_bucket
            or (existing.max_trust_bucket if existing else TrustBucket.UNVERIFIED_CHAT),
            can_write=can_write if can_write is not None else (existing.can_write if existing else True),
            can_reconsolidate=can_reconsolidate
            if can_reconsolidate is not None
            else (existing.can_reconsolidate if existing else False),
            can_unlearn=can_unlearn
            if can_unlearn is not None
            else (existing.can_unlearn if existing else False),
            is_quarantined=is_quarantined
            if is_quarantined is not None
            else (existing.is_quarantined if existing else False),
            rate_limit_per_min=rate_limit_per_min
            if rate_limit_per_min is not None
            else (existing.rate_limit_per_min if existing else 120),
            updated_at=now_int,
        )

        if new_policy.max_trust_bucket.rank > admin_policy.max_trust_bucket.rank:
            self.log_governance_denial(
                admin_agent_id, "POLICY_UPDATED", f"TRUST_ESCALATION:{target_agent_id}"
            )
            raise GovernanceDeniedError(
                f"{admin_agent_id!r} darf keinen höheren Trust-Bucket als seinen eigenen vergeben."
            )
        if new_policy.can_unlearn and not admin_policy.can_unlearn and not (existing and existing.can_unlearn):
            self.log_governance_denial(
                admin_agent_id, "POLICY_UPDATED", f"UNLEARN_ESCALATION:{target_agent_id}"
            )
            raise GovernanceDeniedError(
                f"{admin_agent_id!r} darf can_unlearn nicht ohne eigenes Recht vergeben."
            )
        if (
            new_policy.can_reconsolidate
            and not admin_policy.can_reconsolidate
            and not (existing and existing.can_reconsolidate)
        ):
            self.log_governance_denial(
                admin_agent_id, "POLICY_UPDATED", f"RECONSOLIDATE_ESCALATION:{target_agent_id}"
            )
            raise GovernanceDeniedError(
                f"{admin_agent_id!r} darf can_reconsolidate nicht ohne eigenes Recht vergeben."
            )
        if target_agent_id == admin_agent_id and new_policy.can_write and not admin_policy.can_write:
            self.log_governance_denial(
                admin_agent_id, "POLICY_UPDATED", f"SELF_WRITE_ESCALATION:{target_agent_id}"
            )
            raise GovernanceDeniedError(
                f"{admin_agent_id!r} darf sich selbst kein Schreibrecht erteilen."
            )

        with self._engine.storage.write_transaction(skip_before_write_hook=True) as tx:
            tx.conn.execute(
                """
                INSERT INTO agent_policies (
                    agent_id, max_trust_bucket, can_write, can_reconsolidate,
                    can_unlearn, is_quarantined, rate_limit_per_min, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(agent_id) DO UPDATE SET
                    max_trust_bucket = excluded.max_trust_bucket,
                    can_write = excluded.can_write,
                    can_reconsolidate = excluded.can_reconsolidate,
                    can_unlearn = excluded.can_unlearn,
                    is_quarantined = excluded.is_quarantined,
                    rate_limit_per_min = excluded.rate_limit_per_min,
                    updated_at = excluded.updated_at
                """,
                (
                    new_policy.agent_id,
                    new_policy.max_trust_bucket.value,
                    1 if new_policy.can_write else 0,
                    1 if new_policy.can_reconsolidate else 0,
                    1 if new_policy.can_unlearn else 0,
                    1 if new_policy.is_quarantined else 0,
                    new_policy.rate_limit_per_min,
                    new_policy.updated_at,
                ),
            )
            self._engine.storage.append_audit_log(
                tx.conn,
                agent_id=admin_agent_id,
                operation=AuditOperation.POLICY_UPDATED,
                target_id=target_agent_id,
                details=new_policy.model_dump(mode="json"),
                timestamp=now_int,
            )
        return new_policy

    def log_governance_denial(
        self, agent_id: str, action: str, reason: str, target_id: str | None = None
    ) -> None:
        now_int = int(self._engine.now_ts())
        with self._engine.storage.write_transaction(skip_before_write_hook=True) as tx:
            self._engine.storage.append_audit_log(
                tx.conn,
                agent_id=agent_id,
                operation=AuditOperation.GOVERNANCE_DENIED,
                target_id=target_id or agent_id,
                details={"action": action, "reason": reason},
                timestamp=now_int,
            )

    def require_writer_agent(self, agent_id: str, action: str) -> AgentPolicy:
        self._engine.ensure_ready()
        policy = self.get_agent_policy(agent_id)
        if policy is None or policy.is_quarantined or not policy.can_write:
            reason = (
                "UNKNOWN_AGENT"
                if policy is None
                else ("AGENT_QUARANTINED" if policy.is_quarantined else "WRITE_DISABLED")
            )
            self.log_governance_denial(agent_id, action, reason)
            raise GovernanceDeniedError(f"Agent {agent_id!r} ist für {action} nicht autorisiert.")
        return policy

    def get_scope_acl(
        self, tenant_id: str, project_id: str, agent_id: str
    ) -> ScopeACL | None:
        with self._engine.storage.read_connection() as rconn:
            row = rconn.execute(
                """
                SELECT acl_id, tenant_id, project_id, agent_id, can_read, can_write,
                       can_read_users, can_cross_project, max_trust_bucket, updated_at
                FROM scope_acls
                WHERE tenant_id = ? AND project_id = ? AND agent_id = ?
                """,
                (tenant_id, project_id, agent_id),
            ).fetchone()
            if row is None:
                return None
            return ScopeACL(
                acl_id=str(row["acl_id"]),
                tenant_id=str(row["tenant_id"]),
                project_id=str(row["project_id"]),
                agent_id=str(row["agent_id"]),
                can_read=bool(row["can_read"]),
                can_write=bool(row["can_write"]),
                can_read_users=tuple(str(u) for u in json.loads(row["can_read_users"])),
                can_cross_project=bool(row["can_cross_project"]),
                max_trust_bucket=TrustBucket(str(row["max_trust_bucket"])),
                updated_at=int(row["updated_at"]),
            )

    def list_scope_acls(
        self,
        tenant_id: str | None = None,
        project_id: str | None = None,
    ) -> list[ScopeACL]:
        clauses: list[str] = []
        params: list[Any] = []
        if tenant_id is not None:
            clauses.append("tenant_id = ?")
            params.append(tenant_id)
        if project_id is not None:
            clauses.append("project_id = ?")
            params.append(project_id)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._engine.storage.read_connection() as rconn:
            rows = rconn.execute(
                f"""
                SELECT acl_id, tenant_id, project_id, agent_id, can_read, can_write,
                       can_read_users, can_cross_project, max_trust_bucket, updated_at
                FROM scope_acls
                {where_sql}
                ORDER BY tenant_id ASC, project_id ASC, agent_id ASC
                """,
                params,
            ).fetchall()
            return [
                ScopeACL(
                    acl_id=str(r["acl_id"]),
                    tenant_id=str(r["tenant_id"]),
                    project_id=str(r["project_id"]),
                    agent_id=str(r["agent_id"]),
                    can_read=bool(r["can_read"]),
                    can_write=bool(r["can_write"]),
                    can_read_users=tuple(str(u) for u in json.loads(r["can_read_users"])),
                    can_cross_project=bool(r["can_cross_project"]),
                    max_trust_bucket=TrustBucket(str(r["max_trust_bucket"])),
                    updated_at=int(r["updated_at"]),
                )
                for r in rows
            ]

    def set_scope_acl(
        self,
        admin_agent_id: str,
        tenant_id: str,
        project_id: str,
        target_agent_id: str,
        *,
        can_read: bool = True,
        can_write: bool = False,
        can_read_users: tuple[str, ...] = ("self",),
        can_cross_project: bool = False,
        max_trust_bucket: TrustBucket | None = None,
    ) -> ScopeACL:
        self._engine.ensure_ready()
        admin_policy = self.get_agent_policy(admin_agent_id)
        if (
            admin_policy is None
            or admin_policy.is_quarantined
            or admin_policy.max_trust_bucket.rank < TrustBucket.SYSTEM_UI.rank
            or (
                not admin_policy.can_unlearn
                and admin_policy.max_trust_bucket is not TrustBucket.SYSTEM_UI
            )
        ):
            self.log_governance_denial(
                admin_agent_id,
                "SCOPE_ACL_UPDATED",
                f"DENIED_FOR:{tenant_id}/{project_id}/{target_agent_id}",
            )
            raise GovernanceDeniedError(
                f"{admin_agent_id!r} darf keine Scope-ACLs konfigurieren."
            )

        target_policy = self.get_agent_policy(target_agent_id)
        eff_bucket = max_trust_bucket or (
            target_policy.max_trust_bucket if target_policy else TrustBucket.VERIFIED_AGENT
        )
        if eff_bucket.rank > admin_policy.max_trust_bucket.rank:
            self.log_governance_denial(
                admin_agent_id, "SCOPE_ACL_UPDATED", f"TRUST_ESCALATION:{target_agent_id}"
            )
            raise GovernanceDeniedError(
                f"{admin_agent_id!r} darf keinen höheren Trust-Bucket als seinen eigenen vergeben."
            )

        # Validate scope identifiers cleanly via ScopeContext
        ScopeContext(tenant_id=tenant_id, project_id=project_id, agent_id=target_agent_id)
        now_int = int(self._engine.now_ts())
        acl = ScopeACL(
            acl_id=f"acl_{tenant_id}_{project_id}_{target_agent_id}",
            tenant_id=tenant_id,
            project_id=project_id,
            agent_id=target_agent_id,
            can_read=bool(can_read),
            can_write=bool(can_write),
            can_read_users=tuple(str(u) for u in (can_read_users or ("self",))),
            can_cross_project=bool(can_cross_project),
            max_trust_bucket=eff_bucket,
            updated_at=now_int,
        )
        with self._engine.storage.write_transaction(skip_before_write_hook=True) as tx:
            tx.conn.execute(
                """
                INSERT INTO scope_acls (
                    acl_id, tenant_id, project_id, agent_id,
                    can_read, can_write, can_read_users, can_cross_project,
                    max_trust_bucket, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(tenant_id, project_id, agent_id) DO UPDATE SET
                    can_read = excluded.can_read,
                    can_write = excluded.can_write,
                    can_read_users = excluded.can_read_users,
                    can_cross_project = excluded.can_cross_project,
                    max_trust_bucket = excluded.max_trust_bucket,
                    updated_at = excluded.updated_at
                """,
                (
                    acl.acl_id,
                    acl.tenant_id,
                    acl.project_id,
                    acl.agent_id,
                    1 if acl.can_read else 0,
                    1 if acl.can_write else 0,
                    canonical_json(list(acl.can_read_users)),
                    1 if acl.can_cross_project else 0,
                    acl.max_trust_bucket.value,
                    acl.updated_at,
                ),
            )
            self._engine.storage.append_audit_log(
                tx.conn,
                agent_id=admin_agent_id,
                operation=AuditOperation.POLICY_UPDATED,
                target_id=f"{tenant_id}/{project_id}/{target_agent_id}",
                details=acl.model_dump(mode="json"),
                timestamp=now_int,
            )
        return acl

    def enforce_scope_write(
        self, scope: ScopeContext
    ) -> tuple[AgentPolicy, ScopeACL | None]:
        if not scope.agent_id:
            raise GovernanceDeniedError("Scope-Schreibzugriff erfordert explizite agent_id.")
        agent_policy = self.enforce_write_policy(scope.agent_id)
        acl = self.get_scope_acl(scope.tenant_id, scope.project_id, scope.agent_id)

        if scope.tenant_id == DEFAULT_TENANT_ID and scope.project_id == DEFAULT_PROJECT_ID:
            if acl is not None and not acl.can_write:
                self.log_governance_denial(
                    scope.agent_id,
                    "SCOPE_WRITE",
                    f"ACL_WRITE_DENIED:{scope.tenant_id}/{scope.project_id}",
                )
                raise GovernanceDeniedError(
                    f"Agent {scope.agent_id!r} hat laut ScopeACL kein Schreibrecht in {scope.tenant_id}/{scope.project_id}."
                )
            return agent_policy, acl

        is_root_admin = (
            agent_policy.max_trust_bucket is TrustBucket.TRUSTED_INTERNAL
            and agent_policy.can_unlearn
        )
        if acl is None:
            if is_root_admin:
                return agent_policy, None
            self.log_governance_denial(
                scope.agent_id,
                "SCOPE_WRITE",
                f"MISSING_SCOPE_ACL:{scope.tenant_id}/{scope.project_id}",
            )
            raise GovernanceDeniedError(
                f"Agent {scope.agent_id!r} besitzt keine ScopeACL für {scope.tenant_id}/{scope.project_id}."
            )
        if not acl.can_write:
            self.log_governance_denial(
                scope.agent_id,
                "SCOPE_WRITE",
                f"ACL_WRITE_DENIED:{scope.tenant_id}/{scope.project_id}",
            )
            raise GovernanceDeniedError(
                f"Agent {scope.agent_id!r} darf nicht in Scope {scope.tenant_id}/{scope.project_id} schreiben."
            )
        return agent_policy, acl

    def enforce_scope_read(self, scope: ScopeContext) -> ScopeACL | None:
        if scope.agent_id is None:
            if scope.tenant_id == DEFAULT_TENANT_ID and scope.project_id == DEFAULT_PROJECT_ID:
                return None
            raise GovernanceDeniedError(
                "Nicht-Default-Scope erfordert agent_id für Lesezugriff."
            )

        agent_policy = self.get_agent_policy(scope.agent_id)
        if agent_policy is None or agent_policy.is_quarantined:
            self.log_governance_denial(
                scope.agent_id,
                "SCOPE_READ",
                f"AGENT_BLOCKED:{scope.tenant_id}/{scope.project_id}",
            )
            raise GovernanceDeniedError(
                f"Agent {scope.agent_id!r} ist für Lesezugriff gesperrt oder unbekannt."
            )

        acl = self.get_scope_acl(scope.tenant_id, scope.project_id, scope.agent_id)
        if scope.tenant_id == DEFAULT_TENANT_ID and scope.project_id == DEFAULT_PROJECT_ID:
            if acl is not None and not acl.can_read:
                self.log_governance_denial(
                    scope.agent_id,
                    "SCOPE_READ",
                    f"ACL_READ_DENIED:{scope.tenant_id}/{scope.project_id}",
                )
                raise GovernanceDeniedError(
                    f"Agent {scope.agent_id!r} hat kein Leserecht in {scope.tenant_id}/{scope.project_id}."
                )
            return acl

        is_root_admin = (
            agent_policy.max_trust_bucket is TrustBucket.TRUSTED_INTERNAL
            and agent_policy.can_unlearn
        )
        if acl is None:
            if is_root_admin:
                return None
            self.log_governance_denial(
                scope.agent_id,
                "SCOPE_READ",
                f"MISSING_SCOPE_ACL:{scope.tenant_id}/{scope.project_id}",
            )
            raise GovernanceDeniedError(
                f"Agent {scope.agent_id!r} besitzt keine Lese-ScopeACL für {scope.tenant_id}/{scope.project_id}."
            )
        if not acl.can_read:
            self.log_governance_denial(
                scope.agent_id,
                "SCOPE_READ",
                f"ACL_READ_DENIED:{scope.tenant_id}/{scope.project_id}",
            )
            raise GovernanceDeniedError(
                f"Agent {scope.agent_id!r} darf Scope {scope.tenant_id}/{scope.project_id} nicht lesen."
            )
        return acl

    def require_privileged_agent(self, agent_id: str, action: str) -> AgentPolicy:
        self._engine.ensure_ready()
        policy = self.get_agent_policy(agent_id)
        if (
            policy is None
            or policy.is_quarantined
            or not policy.can_unlearn
            or policy.max_trust_bucket.rank < TrustBucket.SYSTEM_UI.rank
        ):
            self.log_governance_denial(agent_id, action, "INSUFFICIENT_PRIVILEGES")
            raise GovernanceDeniedError(
                f"Agent {agent_id!r} besitzt keine Admin-Berechtigung für {action}."
            )
        return policy

    def enforce_write_policy(self, agent_id: str) -> AgentPolicy:
        policy = self.get_agent_policy(agent_id)
        if policy is None:
            self.log_governance_denial(agent_id, "REMEMBER", "UNKNOWN_AGENT")
            raise GovernanceDeniedError(f"Unbekannter Agent ohne Policy: {agent_id!r}")
        if policy.is_quarantined:
            self.log_governance_denial(agent_id, "REMEMBER", "AGENT_QUARANTINED")
            raise GovernanceDeniedError(f"Agent {agent_id!r} befindet sich in Quarantäne.")
        if not policy.can_write:
            self.log_governance_denial(agent_id, "REMEMBER", "WRITE_DISABLED")
            raise GovernanceDeniedError(f"Agent {agent_id!r} besitzt keine Schreibberechtigung.")

        now = self._engine.now_ts()
        with self._rate_lock:
            window = self._rate_windows[agent_id]
            cutoff = now - 60.0
            while window and window[0] < cutoff:
                window.popleft()
            if len(window) >= policy.rate_limit_per_min:
                self.log_governance_denial(
                    agent_id, "REMEMBER", f"RATE_LIMIT_EXCEEDED:{policy.rate_limit_per_min}/min"
                )
                raise RateLimitExceededError(
                    f"Rate-Limit für {agent_id!r} überschritten ({policy.rate_limit_per_min}/min)."
                )
            window.append(now)
        return policy

    def list_conflicts(
        self, state: ConflictResolutionState | None = None, limit: int = 100
    ) -> list[ConflictLink]:
        with self._engine.storage.read_connection() as rconn:
            if state is not None:
                rows = rconn.execute(
                    f"""
                    SELECT conflict_id, new_episode_id, existing_target_id,
                           conflict_reason, resolution_state, created_at
                    FROM conflict_links c WHERE resolution_state = ? AND (resolution_state <> 'OPEN' OR {CONFLICT_IS_CURRENT})
                    ORDER BY created_at DESC LIMIT ?
                    """,
                    (state.value, limit),
                ).fetchall()
            else:
                rows = rconn.execute(
                    """
                    SELECT conflict_id, new_episode_id, existing_target_id,
                           conflict_reason, resolution_state, created_at
                    FROM conflict_links ORDER BY created_at DESC LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            return [
                ConflictLink(
                    conflict_id=str(r["conflict_id"]),
                    new_episode_id=str(r["new_episode_id"]),
                    existing_target_id=str(r["existing_target_id"]),
                    conflict_reason=str(r["conflict_reason"]),
                    resolution_state=ConflictResolutionState(r["resolution_state"]),
                    created_at=int(r["created_at"]),
                )
                for r in rows
            ]

    def list_audit_log(
        self, limit: int = 100, operation: AuditOperation | None = None
    ) -> list[dict[str, Any]]:
        with self._engine.storage.read_connection() as rconn:
            if operation is not None:
                rows = rconn.execute(
                    """
                    SELECT log_id, timestamp, agent_id, operation, target_id, details_json
                    FROM audit_log WHERE operation = ? ORDER BY log_id DESC LIMIT ?
                    """,
                    (operation.value, limit),
                ).fetchall()
            else:
                rows = rconn.execute(
                    """
                    SELECT log_id, timestamp, agent_id, operation, target_id, details_json
                    FROM audit_log ORDER BY log_id DESC LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            return [
                {
                    "log_id": int(r["log_id"]),
                    "timestamp": int(r["timestamp"]),
                    "agent_id": str(r["agent_id"]),
                    "operation": str(r["operation"]),
                    "target_id": r["target_id"],
                    "details": json.loads(r["details_json"]),
                }
                for r in rows
            ]
