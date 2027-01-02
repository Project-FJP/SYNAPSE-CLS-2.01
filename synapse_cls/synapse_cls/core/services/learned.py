"""Was eine neue Sitzung zuerst wissen sollte: Korrekturen, Erfahrungen und gescheiterte Lösungswege."""

from __future__ import annotations

import json
import sqlite3
from typing import NamedTuple

from synapse_cls.memory_rules import LESSON_TAG

_CORRECTS = """
    EXISTS (
        SELECT 1 FROM episodic_traces old
        WHERE old.tenant_id = e.tenant_id AND old.project_id = e.project_id AND old.superseded_at_iso IS NOT NULL
          AND old.superseded_by_id = e.episode_id
    )
"""


class Note(NamedTuple):
    text: str
    created: int
    tags: tuple[str, ...] = ()
    # "Korrektur", "Erfahrung" oder "Fehlschlag"; leer bei gewöhnlichen Notizen.
    kind: str = ""


def current_notes(conn: sqlite3.Connection, now_iso: str, *, only_learned: bool = False) -> list[Note]:
    """Gültige Notizen aus vertrauenswürdigen Quellen, neueste zuerst."""
    wanted = f"AND ({_CORRECTS} OR instr(lower(e.tags_json), ?) > 0)" if only_learned else ""
    rows = conn.execute(
        f"""
        SELECT e.raw_summary_ref, e.created_at, e.tags_json, {_CORRECTS}
        FROM episodic_traces e
        WHERE e.tenant_id = 'default' AND e.project_id = 'default' AND e.status = 'ACTIVE'
          AND e.trust_bucket <> 'UNVERIFIED_CHAT'
          AND e.superseded_at_iso IS NULL AND e.soft_deleted_at_iso IS NULL
          AND (e.expires_at_iso IS NULL OR e.expires_at_iso > ?)
          {wanted}
        ORDER BY e.created_at DESC, e.rowid DESC
        """,
        (now_iso, json.dumps(LESSON_TAG)) if only_learned else (now_iso,),
    ).fetchall()
    notes = []
    for text, created, tags_json, corrects in rows:
        tags = tuple(str(tag).lower() for tag in json.loads(tags_json or "[]"))
        kind = "Korrektur" if corrects else "Erfahrung" if LESSON_TAG in tags else ""
        text = " ".join(str(text or "").split())
        if text:
            notes.append(Note(text, int(created), tags, kind))
    return notes


def failed_actions(conn: sqlite3.Connection) -> list[Note]:
    """Lösungswege, die überwiegend scheitern. Ohne Beschreibung sagt ein Name allein zu wenig."""
    rows = conn.execute(
        """
        SELECT p.action_plan_json, p.updated_at FROM procedural_policies p
        WHERE p.tenant_id = 'default' AND p.project_id = 'default' AND p.q_value < 0
          AND EXISTS (SELECT 1 FROM audit_log a WHERE a.operation = 'ACTION_OUTCOME' AND a.target_id = p.policy_id)
          -- Einträge tragen selbst keine Vertrauensstufe; sie ergibt sich aus allen, die daran geschrieben haben.
          AND NOT EXISTS (
              SELECT 1 FROM audit_log a LEFT JOIN agent_policies ap ON ap.agent_id = a.agent_id
              WHERE a.operation = 'ACTION_OUTCOME' AND a.target_id = p.policy_id
                AND COALESCE(ap.max_trust_bucket, 'UNVERIFIED_CHAT') = 'UNVERIFIED_CHAT'
          )
        ORDER BY p.updated_at DESC, p.policy_id
        """
    ).fetchall()
    notes = []
    for plan_json, updated in rows:
        step = (json.loads(plan_json) or [{}])[0]
        summary = " ".join(str(step.get("outcome_summary") or "").split())
        if summary:
            tool = f" ({step['tool']})" if step.get("tool") else ""
            notes.append(Note(f"{step.get('action')}{tool}: {summary}", int(updated), kind="Fehlschlag"))
    return notes


def learned(notes: list[Note], failures: list[Note]) -> list[Note]:
    """Korrekturen, Erfahrungen und Fehlschläge zusammen, neueste zuerst."""
    return sorted([*(n for n in notes if n.kind), *failures], key=lambda n: -n.created)
