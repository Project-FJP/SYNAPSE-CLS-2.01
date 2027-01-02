"""Korrekturen: Eine neue Notiz ersetzt eine alte, ohne dass die alte verloren geht.

Die alte Notiz bleibt mit Text und Fakten in der Datenbank. ``superseded_at_iso`` nimmt sie aus Suche, Sitzungsbeginn
und Vault, ``superseded_by_id`` zeigt auf die Korrektur. Ihre Fakten tragen dieselbe Kennung, damit sich beim
Zurücknehmen genau die wieder öffnen lassen, die diese Korrektur geschlossen hat.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from synapse_cls.core.errors import EpisodeNotFoundError, GovernanceDeniedError
from synapse_cls.core.scope import ScopeContext, resolve_scope
from synapse_cls.models import AuditOperation, SemanticTriple, TrustBucket

if TYPE_CHECKING:
    from synapse_cls.core.engine import SynapseEngine
    from synapse_cls.core.scope import ScopeACL
    from synapse_cls.core.semantic import SemanticNodeRecord
    from synapse_cls.core.storage import WriteTransactionContext

# Unter dieser Kennung speichern der Obsidian-Abgleich und die Oberfläche, was der Mensch selbst eingetragen hat.
_BY_HAND = "system_admin"

# Bedingung für conflict_links c: Widersprüche mit einer ersetzten Notiz ruhen, solange die Korrektur gilt.
CONFLICT_IS_CURRENT = """
    NOT EXISTS (
        SELECT 1 FROM episodic_traces old
        WHERE old.superseded_at_iso IS NOT NULL AND old.episode_id IN (c.new_episode_id, c.existing_target_id)
    )
"""


def superseded_ids(conn: sqlite3.Connection, scope: ScopeContext) -> set[str]:
    """Kennungen aller Notizen des Projekts, die nicht mehr gelten."""
    rows = conn.execute(
        """
        SELECT episode_id FROM episodic_traces
        WHERE tenant_id = ? AND project_id = ? AND superseded_at_iso IS NOT NULL
        """,
        (scope.tenant_id, scope.project_id),
    ).fetchall()
    return {str(row["episode_id"]) for row in rows}


def current_triples(node: SemanticNodeRecord, outdated: set[str]) -> tuple[SemanticTriple, ...]:
    """Fakten eines im Schlaf gebildeten Konzepts ohne die, die nur aus korrigierten Notizen stammen."""
    return tuple(
        t
        for t in node.canonical_triples
        # Ohne Quelle bleibt der Fakt: Eine leere Menge wäre sonst immer enthalten.
        if not outdated.issuperset(t.source_episode_ids or node.support_episode_ids or ("",))
    )


class CorrectionService:
    def __init__(self, engine: SynapseEngine) -> None:
        self._engine = engine

    def apply(
        self,
        tx: WriteTransactionContext,
        *,
        old_id: str,
        new_id: str,
        agent_id: str,
        trust: TrustBucket,
        scope: ScopeContext,
        acl: ScopeACL | None,
        now_iso: str,
        now_int: int,
    ) -> None:
        """Lässt ``new_id`` an die Stelle von ``old_id`` treten; ein zweiter Aufruf ändert nichts."""
        if old_id == new_id:
            raise ValueError("A note cannot correct itself.")
        old = self._note(tx.conn, old_id, scope, acl)
        if old["superseded_by_id"] == new_id:
            return
        if old["superseded_at_iso"] is not None:
            successor = old["superseded_by_id"]
            hint = f"; correct {successor!r} instead" if successor else ""
            raise ValueError(f"Note {old_id!r} is no longer current{hint}.")
        self._require_trust(agent_id, trust, old)
        self._close(tx.conn, old_id, new_id, now_iso, now_int)
        self._forget_cached(tx, old_id, scope)

    def undo(self, agent_id: str, correction_id: str, *, scope: ScopeContext | None = None) -> dict[str, Any]:
        """Nimmt eine Korrektur zurück: Die alte Notiz gilt wieder, die Korrektur bleibt nur im Verlauf."""
        eng = self._engine
        with eng.storage._write_lock:
            eng.ensure_ready()
            eff_scope = resolve_scope(scope, agent_id=agent_id)
            policy, acl = eng.governance.enforce_scope_write(eff_scope)
            trust = policy.max_trust_bucket
            if acl is not None and acl.max_trust_bucket.rank < trust.rank:
                trust = acl.max_trust_bucket
            now = eng.now_ts()
            now_iso, now_int = eng.now_iso(now), int(now)
            with eng.storage.write_transaction() as tx:
                correction = self._note(tx.conn, correction_id, eff_scope, acl)
                if correction["superseded_at_iso"] is not None:
                    raise ValueError(f"Note {correction_id!r} is no longer current, so there is nothing to undo.")
                rows = tx.conn.execute(
                    """
                    SELECT episode_id FROM episodic_traces
                    WHERE tenant_id = ? AND project_id = ? AND superseded_by_id = ? AND soft_deleted_at_iso IS NULL
                    ORDER BY created_at, episode_id
                    """,
                    (eff_scope.tenant_id, eff_scope.project_id, correction_id),
                ).fetchall()
                restored = [str(row["episode_id"]) for row in rows]
                if not restored:
                    raise ValueError(f"Note {correction_id!r} does not correct another note.")
                self._require_trust(agent_id, trust, correction)
                for old_id in restored:
                    self._require_trust(agent_id, trust, self._note(tx.conn, old_id, eff_scope, acl))
                    self._reopen(tx.conn, old_id, now_int)
                self._reopen_facts_replaced_by(tx.conn, correction_id)
                # Ohne Nachfolger: Die zurückgenommene Korrektur wurde nicht ersetzt, sondern verworfen.
                self._close(tx.conn, correction_id, None, now_iso, now_int)
                self._forget_cached(tx, correction_id, eff_scope)
                eng.storage.append_audit_log(
                    tx.conn,
                    agent_id=agent_id,
                    operation=AuditOperation.RECONSOLIDATE,
                    target_id=correction_id,
                    details={"correction_undone": True, "restored": restored},
                    timestamp=now_int,
                )
        return {"undone_episode_id": correction_id, "restored_episode_ids": restored}

    @staticmethod
    def _note(conn: sqlite3.Connection, episode_id: str, scope: ScopeContext, acl: ScopeACL | None) -> sqlite3.Row:
        row = conn.execute(
            """
            SELECT episode_id, agent_id, user_id, trust_bucket, superseded_at_iso, superseded_by_id,
                   EXISTS (
                       SELECT 1 FROM hippocampal_indices h
                       WHERE h.episode_id = episodic_traces.episode_id AND h.is_protected = 1
                   ) AS is_protected
            FROM episodic_traces
            WHERE episode_id = ? AND tenant_id = ? AND project_id = ?
              AND status = 'ACTIVE' AND soft_deleted_at_iso IS NULL
            """,
            (episode_id, scope.tenant_id, scope.project_id),
        ).fetchone()
        # Eine fremde Notiz sieht aus wie eine fehlende, sonst verriete die Meldung, dass es sie gibt.
        if row is None or (acl is not None and not acl.allows_user(str(row["user_id"] or "default"), scope.user_id)):
            raise EpisodeNotFoundError(f"Note {episode_id!r} was not found. Use the record_id that recall returned.")
        return row

    def _require_trust(self, agent_id: str, trust: TrustBucket, note: Mapping[str, Any]) -> None:
        needed = TrustBucket(note["trust_bucket"])
        if note["is_protected"]:
            needed = TrustBucket.TRUSTED_INTERNAL
        elif needed is TrustBucket.TRUSTED_INTERNAL and note["agent_id"] != _BY_HAND:
            # Hermes schreibt mit der höchsten Stufe. Ohne diese Ausnahme könnte kein anderes Programm seine Fehler
            # berichtigen; die alte Notiz bleibt im Verlauf, und undo_correction holt sie zurück.
            needed = TrustBucket.VERIFIED_AGENT
        if needed.rank > trust.rank:
            raise GovernanceDeniedError(
                f"Note {note['episode_id']!r} was entered by a more trusted source than {agent_id!r}. "
                "Ask the user to change it in SYNAPSE or Obsidian."
            )

    @staticmethod
    def _close(conn: sqlite3.Connection, old_id: str, new_id: str | None, now_iso: str, now_int: int) -> None:
        conn.execute(
            """
            UPDATE episodic_traces
            SET superseded_at_iso = ?, superseded_by_id = ?, valid_until_iso = COALESCE(valid_until_iso, ?),
                version = version + 1, updated_at = ?
            WHERE episode_id = ?
            """,
            (now_iso, new_id, now_iso, now_int, old_id),
        )
        # Fakten, die schon vorher ersetzt waren, behalten ihren eigenen Nachfolger.
        conn.execute(
            """
            UPDATE temporal_triples
            SET status = 'superseded', superseded_at_iso = ?, superseded_by_id = ?,
                valid_to_iso = COALESCE(valid_to_iso, ?)
            WHERE source_episode_id = ? AND status = 'active'
            """,
            (now_iso, new_id, now_iso, old_id),
        )

    @staticmethod
    def _reopen(conn: sqlite3.Connection, old_id: str, now_int: int) -> None:
        conn.execute(
            """
            UPDATE temporal_triples
            SET status = 'active', superseded_at_iso = NULL, superseded_by_id = NULL,
                valid_to_iso = NULLIF(valid_to_iso, superseded_at_iso)
            WHERE source_episode_id = ? AND status = 'superseded'
              AND superseded_by_id = (SELECT superseded_by_id FROM episodic_traces WHERE episode_id = ?)
            """,
            (old_id, old_id),
        )
        conn.execute(
            """
            UPDATE episodic_traces
            SET valid_until_iso = NULLIF(valid_until_iso, superseded_at_iso), superseded_at_iso = NULL,
                superseded_by_id = NULL, version = version + 1, updated_at = ?
            WHERE episode_id = ?
            """,
            (now_int, old_id),
        )

    @staticmethod
    def _reopen_facts_replaced_by(conn: sqlite3.Connection, correction_id: str) -> None:
        """Eindeutige Fakten wie ein Port haben beim Speichern auch ältere Angaben in anderen Notizen ersetzt."""
        conn.execute(
            """
            UPDATE temporal_triples
            SET status = 'active', superseded_at_iso = NULL, superseded_by_id = NULL, valid_to_iso = NULL
            WHERE status = 'superseded' AND soft_deleted_at_iso IS NULL
              AND superseded_by_id IN (SELECT triple_id FROM temporal_triples WHERE source_episode_id = ?)
              AND source_episode_id IN (SELECT episode_id FROM episodic_traces WHERE superseded_at_iso IS NULL)
            """,
            (correction_id,),
        )

    def _forget_cached(self, tx: WriteTransactionContext, episode_id: str, scope: ScopeContext) -> None:
        partition = self._engine.get_partition(scope)
        tx.after_commit(lambda: partition.working_memory.evict(episode_id))


__all__ = ["CONFLICT_IS_CURRENT", "CorrectionService", "current_triples", "superseded_ids"]
