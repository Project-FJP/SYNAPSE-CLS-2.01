from __future__ import annotations

import logging
import queue
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from synapse_cls.config import SynapseConfig
from synapse_cls.models import AuditOperation, TrustBucket, canonical_json

logger = logging.getLogger(__name__)
_SAVEPOINT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

def _fts_body(row: str) -> str:
    """Suchtext eines Eintrags: Originaltext plus Subjekt, Prädikat und Objekt der Fakten."""
    return f"""
        COALESCE({row}.raw_summary_ref, '') || ' ' || COALESCE((
            SELECT group_concat(
                json_extract(value, '$.subject') || ' ' || json_extract(value, '$.predicate')
                || ' ' || json_extract(value, '$.object'), ' '
            ) FROM json_each({row}.canonical_triples)
        ), '')
    """


# RATIONALE: episodic_traces hat einen TEXT-Schlüssel, dessen rowid sich bei VACUUM ändern darf.
# Die eigene ID-Tabelle liefert dem FTS-Index stabile Zeilennummern.
_FTS_STATEMENTS: tuple[str, ...] = (
    "CREATE TABLE IF NOT EXISTS episode_fts_ids (id INTEGER PRIMARY KEY, episode_id TEXT NOT NULL UNIQUE);",
    "CREATE VIRTUAL TABLE IF NOT EXISTS episode_fts USING fts5(body, tokenize='unicode61 remove_diacritics 2');",
    f"""
    CREATE TRIGGER IF NOT EXISTS episode_fts_ai AFTER INSERT ON episodic_traces BEGIN
        INSERT INTO episode_fts_ids(episode_id) VALUES (NEW.episode_id);
        INSERT INTO episode_fts(rowid, body)
            SELECT id, {_fts_body("NEW")} FROM episode_fts_ids WHERE episode_id = NEW.episode_id;
    END;
    """,
    f"""
    CREATE TRIGGER IF NOT EXISTS episode_fts_au
    AFTER UPDATE OF raw_summary_ref, canonical_triples ON episodic_traces BEGIN
        UPDATE episode_fts SET body = {_fts_body("NEW")}
            WHERE rowid = (SELECT id FROM episode_fts_ids WHERE episode_id = NEW.episode_id);
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS episode_fts_ad AFTER DELETE ON episodic_traces BEGIN
        DELETE FROM episode_fts
            WHERE rowid = (SELECT id FROM episode_fts_ids WHERE episode_id = OLD.episode_id);
        DELETE FROM episode_fts_ids WHERE episode_id = OLD.episode_id;
    END;
    """,
)

# RATIONALE: Die Trigger gelten auch ohne installiertes Sprachmodell, damit kein Vektor seine Notiz überlebt.
_VECTOR_STATEMENTS: tuple[str, ...] = (
    "CREATE TABLE IF NOT EXISTS episode_vectors (episode_id TEXT PRIMARY KEY, model TEXT NOT NULL, vec BLOB NOT NULL);",
    """
    CREATE TRIGGER IF NOT EXISTS episode_vectors_au
    AFTER UPDATE OF raw_summary_ref, canonical_triples ON episodic_traces
    WHEN NEW.raw_summary_ref IS NOT OLD.raw_summary_ref OR NEW.canonical_triples IS NOT OLD.canonical_triples
    BEGIN
        DELETE FROM episode_vectors WHERE episode_id = NEW.episode_id;
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS episode_vectors_ad AFTER DELETE ON episodic_traces BEGIN
        DELETE FROM episode_vectors WHERE episode_id = OLD.episode_id;
    END;
    """,
)

DDL_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS episodic_traces (
        episode_id           TEXT PRIMARY KEY,
        agent_id             TEXT NOT NULL,
        sdr_blob             BLOB NOT NULL CHECK(length(sdr_blob) = 1024),
        active_bits_json     TEXT NOT NULL,
        context_meta_json    TEXT NOT NULL,
        canonical_triples    TEXT NOT NULL,
        raw_summary_ref      TEXT,
        trust_bucket         TEXT NOT NULL CHECK(trust_bucket IN ('UNVERIFIED_CHAT','VERIFIED_AGENT','SYSTEM_UI','TRUSTED_INTERNAL')),
        consolidation_stage  REAL NOT NULL DEFAULT 0.0 CHECK(consolidation_stage >= 0.0 AND consolidation_stage <= 1.0),
        is_labilized         INTEGER NOT NULL DEFAULT 0 CHECK(is_labilized IN (0, 1)),
        status               TEXT NOT NULL DEFAULT 'ACTIVE' CHECK(status IN ('ACTIVE','QUARANTINED','CORRUPTED')),
        tags_json            TEXT NOT NULL DEFAULT '[]',
        content_hash         TEXT NOT NULL CHECK(length(content_hash) = 64),
        created_at           INTEGER NOT NULL,
        updated_at           INTEGER NOT NULL,
        tenant_id            TEXT NOT NULL DEFAULT 'default',
        project_id           TEXT NOT NULL DEFAULT 'default',
        user_id              TEXT NOT NULL DEFAULT 'default',
        valid_from_iso       TEXT,
        valid_until_iso      TEXT,
        superseded_at_iso    TEXT,
        version              INTEGER NOT NULL DEFAULT 1,
        expires_at_iso       TEXT,
        soft_deleted_at_iso  TEXT,
        role_preset          TEXT DEFAULT 'worker',
        phasor_angles_blob   BLOB,
        event_ts             INTEGER,
        superseded_by_id     TEXT
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_ep_status ON episodic_traces(status, consolidation_stage);",
    "CREATE INDEX IF NOT EXISTS idx_ep_created ON episodic_traces(created_at DESC);",
    "CREATE INDEX IF NOT EXISTS idx_ep_agent ON episodic_traces(agent_id, status);",
    """
    CREATE TABLE IF NOT EXISTS temporal_triples (
        triple_id            TEXT PRIMARY KEY,
        subject              TEXT NOT NULL,
        predicate            TEXT NOT NULL,
        object               TEXT NOT NULL,
        tags_json            TEXT NOT NULL DEFAULT '[]',
        functional           INTEGER NOT NULL DEFAULT 0 CHECK(functional IN (0, 1)),
        negated              INTEGER NOT NULL DEFAULT 0 CHECK(negated IN (0, 1)),
        tenant_id            TEXT NOT NULL DEFAULT 'default',
        project_id           TEXT NOT NULL DEFAULT 'default',
        user_id              TEXT NOT NULL DEFAULT 'default',
        created_at_iso       TEXT NOT NULL,
        recorded_at_iso      TEXT,
        last_verified_iso    TEXT NOT NULL,
        valid_from_iso       TEXT NOT NULL,
        valid_to_iso         TEXT,
        superseded_at_iso    TEXT,
        expires_at_iso       TEXT,
        soft_deleted_at_iso  TEXT,
        trust_tier           REAL NOT NULL DEFAULT 0.75 CHECK(trust_tier >= 0.0 AND trust_tier <= 1.0),
        provenance           TEXT NOT NULL DEFAULT 'system1:deterministic',
        source_episode_id    TEXT NOT NULL,
        superseded_by_id     TEXT,
        status               TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','superseded','hypothesis','quarantined','rejected')),
        FOREIGN KEY (source_episode_id) REFERENCES episodic_traces(episode_id) ON DELETE CASCADE
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_tt_subject_pred_status ON temporal_triples(subject, predicate, status);",
    "CREATE INDEX IF NOT EXISTS idx_tt_valid_window ON temporal_triples(valid_from_iso, valid_to_iso);",
    "CREATE INDEX IF NOT EXISTS idx_tt_source_ep ON temporal_triples(source_episode_id);",
    """
    CREATE TABLE IF NOT EXISTS hippocampal_indices (
        episode_id           TEXT PRIMARY KEY,
        dg_separated_bits    TEXT NOT NULL,
        ca3_attractor_seed   TEXT NOT NULL,
        prev_episode_id      TEXT,
        next_episode_id      TEXT,
        replay_priority      REAL NOT NULL DEFAULT 0.5 CHECK(replay_priority >= 0.0),
        retention_score      REAL NOT NULL DEFAULT 1.0 CHECK(retention_score >= 0.0),
        is_protected         INTEGER NOT NULL DEFAULT 0 CHECK(is_protected IN (0, 1)),
        last_replayed_at     INTEGER,
        FOREIGN KEY (episode_id) REFERENCES episodic_traces(episode_id) ON DELETE CASCADE
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_hip_replay ON hippocampal_indices(replay_priority DESC);",
    "CREATE INDEX IF NOT EXISTS idx_hip_retention ON hippocampal_indices(is_protected, retention_score);",
    """
    CREATE TABLE IF NOT EXISTS ca3_weights (
        tenant_id            TEXT NOT NULL DEFAULT 'default',
        project_id           TEXT NOT NULL DEFAULT 'default',
        bit_low              INTEGER NOT NULL CHECK(bit_low >= 0 AND bit_low <= 8191),
        bit_high             INTEGER NOT NULL CHECK(bit_high >= 0 AND bit_high <= 8191 AND bit_low < bit_high),
        weight_sum           REAL NOT NULL DEFAULT 0.0,
        ref_count            INTEGER NOT NULL DEFAULT 0 CHECK(ref_count >= 0),
        effective_weight     REAL NOT NULL DEFAULT 0.0,
        PRIMARY KEY (tenant_id, project_id, bit_low, bit_high)
    ) WITHOUT ROWID;
    """,
    """
    CREATE TABLE IF NOT EXISTS semantic_nodes (
        node_id              TEXT PRIMARY KEY,
        tenant_id            TEXT NOT NULL DEFAULT 'default',
        project_id           TEXT NOT NULL DEFAULT 'default',
        label                TEXT NOT NULL,
        prototype_sdr_blob   BLOB NOT NULL CHECK(length(prototype_sdr_blob) = 1024),
        canonical_triples    TEXT NOT NULL,
        trust_bucket         TEXT NOT NULL CHECK(trust_bucket IN ('UNVERIFIED_CHAT','VERIFIED_AGENT','SYSTEM_UI','TRUSTED_INTERNAL')),
        support_count        INTEGER NOT NULL DEFAULT 1 CHECK(support_count >= 0),
        support_episode_ids  TEXT NOT NULL DEFAULT '[]',
        is_protected         INTEGER NOT NULL DEFAULT 0 CHECK(is_protected IN (0, 1)),
        retention_score      REAL NOT NULL DEFAULT 1.0 CHECK(retention_score >= 0.0),
        valid_from_iso       TEXT,
        valid_until_iso      TEXT,
        recorded_at_iso      TEXT,
        superseded_at_iso    TEXT,
        updated_at           INTEGER NOT NULL
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_sem_node_label ON semantic_nodes(label);",
    """
    CREATE TABLE IF NOT EXISTS semantic_node_provenance (
        node_id              TEXT NOT NULL,
        episode_id           TEXT NOT NULL,
        PRIMARY KEY (node_id, episode_id),
        FOREIGN KEY (node_id) REFERENCES semantic_nodes(node_id) ON DELETE CASCADE,
        FOREIGN KEY (episode_id) REFERENCES episodic_traces(episode_id) ON DELETE CASCADE
    ) WITHOUT ROWID;
    """,
    "CREATE INDEX IF NOT EXISTS idx_snp_episode ON semantic_node_provenance(episode_id);",
    """
    CREATE TABLE IF NOT EXISTS semantic_edges (
        edge_id              TEXT PRIMARY KEY,
        tenant_id            TEXT NOT NULL DEFAULT 'default',
        project_id           TEXT NOT NULL DEFAULT 'default',
        source_node_id       TEXT NOT NULL,
        target_node_id       TEXT NOT NULL,
        relation_type        TEXT NOT NULL,
        weight               REAL NOT NULL DEFAULT 0.5,
        trust_bucket         TEXT NOT NULL CHECK(trust_bucket IN ('UNVERIFIED_CHAT','VERIFIED_AGENT','SYSTEM_UI','TRUSTED_INTERNAL')),
        support_episode_ids  TEXT NOT NULL DEFAULT '[]',
        retention_score      REAL NOT NULL DEFAULT 1.0 CHECK(retention_score >= 0.0),
        is_protected         INTEGER NOT NULL DEFAULT 0 CHECK(is_protected IN (0, 1)),
        valid_from_iso       TEXT,
        valid_until_iso      TEXT,
        recorded_at_iso      TEXT,
        superseded_at_iso    TEXT,
        FOREIGN KEY (source_node_id) REFERENCES semantic_nodes(node_id) ON DELETE CASCADE,
        FOREIGN KEY (target_node_id) REFERENCES semantic_nodes(node_id) ON DELETE CASCADE
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_sem_edge_src ON semantic_edges(source_node_id, relation_type);",
    "CREATE INDEX IF NOT EXISTS idx_sem_edge_tgt ON semantic_edges(target_node_id);",
    "CREATE INDEX IF NOT EXISTS idx_sem_edge_ret ON semantic_edges(is_protected, retention_score);",
    """
    CREATE TABLE IF NOT EXISTS semantic_edge_provenance (
        edge_id              TEXT NOT NULL,
        episode_id           TEXT NOT NULL,
        PRIMARY KEY (edge_id, episode_id),
        FOREIGN KEY (edge_id) REFERENCES semantic_edges(edge_id) ON DELETE CASCADE,
        FOREIGN KEY (episode_id) REFERENCES episodic_traces(episode_id) ON DELETE CASCADE
    ) WITHOUT ROWID;
    """,
    "CREATE INDEX IF NOT EXISTS idx_sep_episode ON semantic_edge_provenance(episode_id);",
    """
    CREATE TABLE IF NOT EXISTS conflict_links (
        conflict_id          TEXT PRIMARY KEY,
        new_episode_id       TEXT NOT NULL,
        existing_target_id   TEXT NOT NULL,
        conflict_reason      TEXT NOT NULL,
        resolution_state     TEXT NOT NULL DEFAULT 'OPEN' CHECK(resolution_state IN ('OPEN','RECONSOLIDATED','REJECTED')),
        created_at           INTEGER NOT NULL,
        FOREIGN KEY (new_episode_id) REFERENCES episodic_traces(episode_id) ON DELETE CASCADE
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_conflict_state ON conflict_links(resolution_state, created_at DESC);",
    "CREATE INDEX IF NOT EXISTS idx_conflict_target ON conflict_links(existing_target_id);",
    """
    CREATE TABLE IF NOT EXISTS procedural_policies (
        policy_id            TEXT PRIMARY KEY,
        tenant_id            TEXT NOT NULL DEFAULT 'default',
        project_id           TEXT NOT NULL DEFAULT 'default',
        trigger_sdr_blob     BLOB NOT NULL CHECK(length(trigger_sdr_blob) = 1024),
        action_plan_json     TEXT NOT NULL,
        q_value              REAL NOT NULL DEFAULT 0.0,
        success_rate         REAL NOT NULL DEFAULT 0.0 CHECK(success_rate >= 0.0 AND success_rate <= 1.0),
        execution_count      INTEGER NOT NULL DEFAULT 0 CHECK(execution_count >= 0),
        stiffness            REAL NOT NULL DEFAULT 0.1 CHECK(stiffness >= 0.0 AND stiffness <= 1.0),
        source_episode_ids   TEXT NOT NULL DEFAULT '[]',
        updated_at           INTEGER NOT NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS scope_acls (
        acl_id               TEXT PRIMARY KEY,
        tenant_id            TEXT NOT NULL,
        project_id           TEXT NOT NULL,
        agent_id             TEXT NOT NULL,
        can_read             INTEGER NOT NULL DEFAULT 1 CHECK(can_read IN (0, 1)),
        can_write            INTEGER NOT NULL DEFAULT 0 CHECK(can_write IN (0, 1)),
        can_read_users       TEXT NOT NULL DEFAULT '["self"]',
        can_cross_project    INTEGER NOT NULL DEFAULT 0 CHECK(can_cross_project IN (0, 1)),
        max_trust_bucket     TEXT NOT NULL CHECK(max_trust_bucket IN ('UNVERIFIED_CHAT','VERIFIED_AGENT','SYSTEM_UI','TRUSTED_INTERNAL')),
        updated_at           INTEGER NOT NULL,
        UNIQUE (tenant_id, project_id, agent_id)
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_scope_acls_lookup ON scope_acls(tenant_id, project_id, agent_id);",
    """
    CREATE TABLE IF NOT EXISTS procedural_policy_provenance (
        policy_id            TEXT NOT NULL,
        episode_id           TEXT NOT NULL,
        PRIMARY KEY (policy_id, episode_id),
        FOREIGN KEY (policy_id) REFERENCES procedural_policies(policy_id) ON DELETE CASCADE,
        FOREIGN KEY (episode_id) REFERENCES episodic_traces(episode_id) ON DELETE CASCADE
    ) WITHOUT ROWID;
    """,
    "CREATE INDEX IF NOT EXISTS idx_ppp_episode ON procedural_policy_provenance(episode_id);",
    """
    CREATE TABLE IF NOT EXISTS agent_policies (
        agent_id             TEXT PRIMARY KEY,
        max_trust_bucket     TEXT NOT NULL CHECK(max_trust_bucket IN ('UNVERIFIED_CHAT','VERIFIED_AGENT','SYSTEM_UI','TRUSTED_INTERNAL')),
        can_write            INTEGER NOT NULL DEFAULT 1 CHECK(can_write IN (0, 1)),
        can_reconsolidate    INTEGER NOT NULL DEFAULT 0 CHECK(can_reconsolidate IN (0, 1)),
        can_unlearn          INTEGER NOT NULL DEFAULT 0 CHECK(can_unlearn IN (0, 1)),
        is_quarantined       INTEGER NOT NULL DEFAULT 0 CHECK(is_quarantined IN (0, 1)),
        rate_limit_per_min   INTEGER NOT NULL DEFAULT 120 CHECK(rate_limit_per_min >= 0),
        updated_at           INTEGER NOT NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS audit_log (
        log_id               INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp            INTEGER NOT NULL,
        agent_id             TEXT NOT NULL,
        operation            TEXT NOT NULL,
        target_id            TEXT,
        details_json         TEXT NOT NULL
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_log(timestamp DESC);",
    "CREATE INDEX IF NOT EXISTS idx_audit_op_target ON audit_log(operation, target_id);",
    """
    CREATE TABLE IF NOT EXISTS validation_anchors (
        anchor_id            TEXT PRIMARY KEY,
        query_text           TEXT NOT NULL,
        query_symbols_json   TEXT NOT NULL DEFAULT '[]',
        expected_target_id   TEXT NOT NULL,
        min_confidence       REAL NOT NULL DEFAULT 0.75 CHECK(min_confidence >= 0.0 AND min_confidence <= 1.0),
        is_protected_fact    INTEGER NOT NULL DEFAULT 1 CHECK(is_protected_fact IN (0, 1)),
        created_at           INTEGER NOT NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS system_kv_state (
        key                  TEXT PRIMARY KEY,
        value_json           TEXT NOT NULL,
        updated_at           INTEGER NOT NULL
    );
    """,
)

DEFAULT_AGENT_POLICIES: tuple[tuple[str, str, int, int, int, int, int], ...] = (
    ("system_admin", TrustBucket.TRUSTED_INTERNAL.value, 1, 1, 1, 0, 10000),
    ("hermes", TrustBucket.TRUSTED_INTERNAL.value, 1, 1, 0, 0, 600),
    ("claude", TrustBucket.VERIFIED_AGENT.value, 1, 0, 0, 0, 300),
    ("chatgpt", TrustBucket.UNVERIFIED_CHAT.value, 1, 0, 0, 0, 60),
    ("dashboard_ui", TrustBucket.SYSTEM_UI.value, 0, 0, 0, 0, 600),
)

_EPISODIC_MIGRATION_COLUMNS: tuple[tuple[str, str], ...] = (
    ("tenant_id", "TEXT NOT NULL DEFAULT 'default'"),
    ("project_id", "TEXT NOT NULL DEFAULT 'default'"),
    ("user_id", "TEXT NOT NULL DEFAULT 'default'"),
    ("valid_from_iso", "TEXT"),
    ("valid_until_iso", "TEXT"),
    ("superseded_at_iso", "TEXT"),
    ("version", "INTEGER NOT NULL DEFAULT 1"),
    ("expires_at_iso", "TEXT"),
    ("soft_deleted_at_iso", "TEXT"),
    ("role_preset", "TEXT DEFAULT 'worker'"),
    ("phasor_angles_blob", "BLOB"),
    ("event_ts", "INTEGER"),
    ("superseded_by_id", "TEXT"),
)

_TEMPORAL_TRIPLE_MIGRATION_COLUMNS: tuple[tuple[str, str], ...] = (
    ("tenant_id", "TEXT NOT NULL DEFAULT 'default'"),
    ("project_id", "TEXT NOT NULL DEFAULT 'default'"),
    ("user_id", "TEXT NOT NULL DEFAULT 'default'"),
    ("recorded_at_iso", "TEXT"),
    ("superseded_at_iso", "TEXT"),
)

_SEMANTIC_NODE_MIGRATION_COLUMNS: tuple[tuple[str, str], ...] = (
    ("tenant_id", "TEXT NOT NULL DEFAULT 'default'"),
    ("project_id", "TEXT NOT NULL DEFAULT 'default'"),
    ("valid_from_iso", "TEXT"),
    ("valid_until_iso", "TEXT"),
    ("recorded_at_iso", "TEXT"),
    ("superseded_at_iso", "TEXT"),
)

_SEMANTIC_EDGE_MIGRATION_COLUMNS: tuple[tuple[str, str], ...] = (
    ("tenant_id", "TEXT NOT NULL DEFAULT 'default'"),
    ("project_id", "TEXT NOT NULL DEFAULT 'default'"),
    ("valid_from_iso", "TEXT"),
    ("valid_until_iso", "TEXT"),
    ("recorded_at_iso", "TEXT"),
    ("superseded_at_iso", "TEXT"),
)

_PROCEDURAL_MIGRATION_COLUMNS: tuple[tuple[str, str], ...] = (
    ("tenant_id", "TEXT NOT NULL DEFAULT 'default'"),
    ("project_id", "TEXT NOT NULL DEFAULT 'default'"),
)


class WriteTransactionContext:
    """Kapselt eine laufende SQLite-Schreibtransaktion samt Write-Through-RAM-Callbacks und CA3-Overlay."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        self._post_commit_callbacks: list[Callable[[], None]] = []
        self.ca3_staged_pairs: dict[tuple[str, str, int, int], tuple[float, int]] = {}
        self.ca3_staged_evictions: set[str] = set()

    def after_commit(self, callback: Callable[[], None]) -> None:
        self._post_commit_callbacks.append(callback)

    @contextmanager
    def savepoint(self, name: str) -> Iterator[None]:
        if not _SAVEPOINT_RE.match(name):
            raise ValueError(f"Ungültiger Savepoint-Name: {name!r}")
        checkpoint_idx = len(self._post_commit_callbacks)
        pairs_snapshot = dict(self.ca3_staged_pairs)
        evictions_snapshot = set(self.ca3_staged_evictions)
        self.conn.execute(f"SAVEPOINT {name}")
        try:
            yield
        except BaseException:
            self.conn.execute(f"ROLLBACK TO SAVEPOINT {name}")
            self.conn.execute(f"RELEASE SAVEPOINT {name}")
            del self._post_commit_callbacks[checkpoint_idx:]
            self.ca3_staged_pairs = pairs_snapshot
            self.ca3_staged_evictions = evictions_snapshot
            raise
        else:
            self.conn.execute(f"RELEASE SAVEPOINT {name}")

    def _run_post_commit(self) -> None:
        callbacks = self._post_commit_callbacks
        self._post_commit_callbacks = []
        self.ca3_staged_pairs.clear()
        self.ca3_staged_evictions.clear()
        for cb in callbacks:
            cb()

    def _discard_callbacks(self) -> None:
        self._post_commit_callbacks.clear()
        self.ca3_staged_pairs.clear()
        self.ca3_staged_evictions.clear()


_REPLACE_TIMEOUT_S = 30.0  # BOUND: sqlite3 wiederholt ein belegtes Ziel sonst endlos


class SQLiteWALManager:
    """Single-Writer / Multi-Reader WAL-Manager für synapse.db."""

    def __init__(self, db_path: str | Path, config: SynapseConfig | None = None) -> None:
        raw_path = str(db_path)
        if raw_path == ":memory:" or raw_path.startswith("file::memory:"):
            raise ValueError("SQLiteWALManager benötigt einen dateibasierten Pfad.")
        self.db_path = Path(db_path).resolve()
        self.config = config or SynapseConfig()
        self._write_lock = threading.RLock()
        self._closed = False
        self._writer_conn: sqlite3.Connection | None = None
        self._before_write_hook: Callable[[sqlite3.Connection], None] | None = None
        self._reader_pool: queue.LifoQueue[sqlite3.Connection] = queue.LifoQueue(
            maxsize=self.config.reader_pool_size
        )

    @staticmethod
    def _rebuild_temporal_triples_for_rejected_status(conn: sqlite3.Connection) -> bool:
        """Rebuilds legacy temporal_triples table whose CHECK constraint lacks 'rejected'."""
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'temporal_triples'"
        ).fetchone()
        if row is None or row[0] is None:
            return False
        table_sql = str(row[0]).lower()
        if "'rejected'" in table_sql:
            return False

        conn.execute("DROP TABLE IF EXISTS temporal_triples_new")
        conn.execute(
            """
            CREATE TABLE temporal_triples_new (
                triple_id            TEXT PRIMARY KEY,
                subject              TEXT NOT NULL,
                predicate            TEXT NOT NULL,
                object               TEXT NOT NULL,
                tags_json            TEXT NOT NULL DEFAULT '[]',
                functional           INTEGER NOT NULL DEFAULT 0 CHECK(functional IN (0, 1)),
                negated              INTEGER NOT NULL DEFAULT 0 CHECK(negated IN (0, 1)),
                created_at_iso       TEXT NOT NULL,
                last_verified_iso    TEXT NOT NULL,
                valid_from_iso       TEXT NOT NULL,
                valid_to_iso         TEXT,
                expires_at_iso       TEXT,
                soft_deleted_at_iso  TEXT,
                trust_tier           REAL NOT NULL DEFAULT 0.75 CHECK(trust_tier >= 0.0 AND trust_tier <= 1.0),
                provenance           TEXT NOT NULL DEFAULT 'system1:deterministic',
                source_episode_id    TEXT NOT NULL,
                superseded_by_id     TEXT,
                status               TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','superseded','hypothesis','quarantined','rejected')),
                FOREIGN KEY (source_episode_id) REFERENCES episodic_traces(episode_id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            INSERT INTO temporal_triples_new (
                triple_id, subject, predicate, object, tags_json, functional, negated,
                created_at_iso, last_verified_iso, valid_from_iso, valid_to_iso,
                expires_at_iso, soft_deleted_at_iso, trust_tier, provenance,
                source_episode_id, superseded_by_id, status
            )
            SELECT
                triple_id, subject, predicate, object, tags_json, functional, negated,
                created_at_iso, last_verified_iso, valid_from_iso, valid_to_iso,
                expires_at_iso, soft_deleted_at_iso, trust_tier, provenance,
                source_episode_id, superseded_by_id, status
            FROM temporal_triples
            """
        )
        conn.execute("DROP TABLE temporal_triples")
        conn.execute("ALTER TABLE temporal_triples_new RENAME TO temporal_triples")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_tt_subject_pred_status ON temporal_triples(subject, predicate, status);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_tt_valid_window ON temporal_triples(valid_from_iso, valid_to_iso);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_tt_source_ep ON temporal_triples(source_episode_id);"
        )
        return True

    @staticmethod
    def _ensure_columns(
        conn: sqlite3.Connection,
        table_name: str,
        columns: tuple[tuple[str, str], ...],
    ) -> None:
        existing_cols = {
            str(row["name"])
            for row in conn.execute(f"PRAGMA table_info({table_name})").fetchall()
        }
        for col_name, col_def in columns:
            if col_name not in existing_cols:
                conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def}")

    @staticmethod
    def _rebuild_ca3_weights_for_scope(conn: sqlite3.Connection) -> bool:
        """Rebuilds legacy 2-col PK ca3_weights into (tenant_id, project_id, bit_low, bit_high) WITHOUT ROWID."""
        cols = {
            str(row["name"])
            for row in conn.execute("PRAGMA table_info(ca3_weights)").fetchall()
        }
        if not cols or ("tenant_id" in cols and "project_id" in cols):
            return False

        conn.execute("DROP TABLE IF EXISTS ca3_weights_v8")
        conn.execute(
            """
            CREATE TABLE ca3_weights_v8 (
                tenant_id            TEXT NOT NULL DEFAULT 'default',
                project_id           TEXT NOT NULL DEFAULT 'default',
                bit_low              INTEGER NOT NULL CHECK(bit_low >= 0 AND bit_low <= 8191),
                bit_high             INTEGER NOT NULL CHECK(bit_high >= 0 AND bit_high <= 8191 AND bit_low < bit_high),
                weight_sum           REAL NOT NULL DEFAULT 0.0,
                ref_count            INTEGER NOT NULL DEFAULT 0 CHECK(ref_count >= 0),
                effective_weight     REAL NOT NULL DEFAULT 0.0,
                PRIMARY KEY (tenant_id, project_id, bit_low, bit_high)
            ) WITHOUT ROWID
            """
        )
        conn.execute(
            """
            INSERT INTO ca3_weights_v8 (
                tenant_id, project_id, bit_low, bit_high, weight_sum, ref_count, effective_weight
            )
            SELECT
                'default', 'default', bit_low, bit_high, weight_sum, ref_count, effective_weight
            FROM ca3_weights
            """
        )
        conn.execute("DROP TABLE ca3_weights")
        conn.execute("ALTER TABLE ca3_weights_v8 RENAME TO ca3_weights")
        return True

    @staticmethod
    def _ensure_fulltext_index(conn: sqlite3.Connection) -> None:
        for stmt in _FTS_STATEMENTS:
            conn.execute(stmt)
        # Bestehende Datenbanken: noch nicht indexierte Einträge einmalig nachtragen.
        last_id = conn.execute("SELECT COALESCE(MAX(id), 0) FROM episode_fts_ids").fetchone()[0]
        conn.execute(
            """
            INSERT INTO episode_fts_ids(episode_id)
            SELECT episode_id FROM episodic_traces
            WHERE episode_id NOT IN (SELECT episode_id FROM episode_fts_ids)
            """
        )
        conn.execute(
            f"""
            INSERT INTO episode_fts(rowid, body)
            SELECT i.id, {_fts_body("e")}
            FROM episode_fts_ids i JOIN episodic_traces e ON e.episode_id = i.episode_id
            WHERE i.id > ?
            """,
            (last_id,),
        )

    @staticmethod
    def purge_fulltext_remnants(conn: sqlite3.Connection) -> None:
        """Gelöschte Wörter bleiben in FTS5-Segmenten stehen, bis diese zusammengeführt werden."""
        conn.execute("INSERT INTO episode_fts(episode_fts) VALUES ('optimize')")

    @staticmethod
    def _migrate_schema(conn: sqlite3.Connection) -> None:
        SQLiteWALManager._rebuild_temporal_triples_for_rejected_status(conn)
        SQLiteWALManager._ensure_columns(conn, "episodic_traces", _EPISODIC_MIGRATION_COLUMNS)
        SQLiteWALManager._ensure_columns(conn, "temporal_triples", _TEMPORAL_TRIPLE_MIGRATION_COLUMNS)
        SQLiteWALManager._ensure_columns(conn, "semantic_nodes", _SEMANTIC_NODE_MIGRATION_COLUMNS)
        SQLiteWALManager._ensure_columns(conn, "semantic_edges", _SEMANTIC_EDGE_MIGRATION_COLUMNS)
        SQLiteWALManager._ensure_columns(conn, "procedural_policies", _PROCEDURAL_MIGRATION_COLUMNS)

        conn.execute(
            """
            UPDATE episodic_traces
            SET event_ts = COALESCE(
                CAST(json_extract(context_meta_json, '$.timestamp') AS INTEGER),
                created_at
            )
            WHERE event_ts IS NULL
            """
        )
        conn.execute(
            """
            UPDATE episodic_traces
            SET valid_from_iso = strftime('%Y-%m-%dT%H:%M:%SZ', COALESCE(event_ts, created_at), 'unixepoch')
            WHERE valid_from_iso IS NULL
            """
        )
        conn.execute(
            """
            UPDATE temporal_triples
            SET recorded_at_iso = created_at_iso
            WHERE recorded_at_iso IS NULL
            """
        )
        conn.execute(
            """
            UPDATE temporal_triples
            SET superseded_at_iso = COALESCE(valid_to_iso, last_verified_iso)
            WHERE status = 'superseded' AND superseded_at_iso IS NULL
            """
        )
        conn.execute(
            """
            UPDATE semantic_nodes
            SET recorded_at_iso = strftime('%Y-%m-%dT%H:%M:%SZ', updated_at, 'unixepoch')
            WHERE recorded_at_iso IS NULL
            """
        )
        conn.execute(
            """
            UPDATE semantic_nodes
            SET valid_from_iso = recorded_at_iso
            WHERE valid_from_iso IS NULL AND recorded_at_iso IS NOT NULL
            """
        )

        SQLiteWALManager._rebuild_ca3_weights_for_scope(conn)

        conn.execute("CREATE INDEX IF NOT EXISTS idx_ep_event_ts ON episodic_traces(event_ts);")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_ep_superseded ON episodic_traces(tenant_id, project_id, superseded_by_id) WHERE superseded_at_iso IS NOT NULL;"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_ep_scope_status ON episodic_traces(tenant_id, project_id, status, created_at DESC);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_tt_scope_status ON temporal_triples(tenant_id, project_id, status, valid_from_iso);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_sem_node_scope ON semantic_nodes(tenant_id, project_id, label);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_sem_edge_scope ON semantic_edges(tenant_id, project_id, source_node_id);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_proc_scope ON procedural_policies(tenant_id, project_id, q_value DESC);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_scope_acls_lookup ON scope_acls(tenant_id, project_id, agent_id);"
        )

    def initialize(self) -> None:
        with self._write_lock:
            if self._closed:
                raise RuntimeError("SQLiteWALManager wurde bereits geschlossen.")
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            if self._writer_conn is None:
                self._writer_conn = self._open_writer_connection()

            conn = self._writer_conn
            conn.execute("BEGIN IMMEDIATE")
            try:
                for stmt in DDL_STATEMENTS:
                    conn.execute(stmt)
                self._migrate_schema(conn)
                self._ensure_fulltext_index(conn)
                for stmt in _VECTOR_STATEMENTS:
                    conn.execute(stmt)
                now = int(time.time())
                conn.executemany(
                    """
                    INSERT OR IGNORE INTO agent_policies (
                        agent_id, max_trust_bucket, can_write, can_reconsolidate,
                        can_unlearn, is_quarantined, rate_limit_per_min, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [(*row, now) for row in DEFAULT_AGENT_POLICIES],
                )
                conn.execute(
                    """
                    INSERT OR IGNORE INTO scope_acls (
                        acl_id, tenant_id, project_id, agent_id,
                        can_read, can_write, can_read_users, can_cross_project,
                        max_trust_bucket, updated_at
                    )
                    SELECT
                        'acl_default_' || agent_id,
                        'default',
                        'default',
                        agent_id,
                        1,
                        can_write,
                        '["*"]',
                        0,
                        max_trust_bucket,
                        updated_at
                    FROM agent_policies
                    """
                )
                conn.execute("COMMIT")
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise

            fk_violations = conn.execute("PRAGMA foreign_key_check(temporal_triples)").fetchall()
            if fk_violations:
                raise RuntimeError(
                    f"Foreign-Key-Prüfung nach Migration fehlgeschlagen: {len(fk_violations)} Verletzungen"
                )

            self._warm_reader_pool()

    def _apply_common_pragmas(self, conn: sqlite3.Connection, is_writer: bool) -> None:
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout = {self.config.busy_timeout_ms}")
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA temp_store = MEMORY")
        if is_writer:
            conn.execute("PRAGMA secure_delete = ON")
            mode_row = conn.execute("PRAGMA journal_mode = WAL").fetchone()
            if mode_row is None or str(mode_row[0]).lower() != "wal":
                raise RuntimeError(f"Konnte WAL-Modus nicht aktivieren, erhalten: {mode_row}")
            conn.execute(f"PRAGMA wal_autocheckpoint = {self.config.wal_autocheckpoint}")
        else:
            conn.execute("PRAGMA query_only = ON")

    def _open_writer_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=self.config.busy_timeout_ms / 1000.0,
            isolation_level=None,
            check_same_thread=False,
        )
        self._apply_common_pragmas(conn, is_writer=True)
        return conn

    def _open_reader_connection(self) -> sqlite3.Connection:
        ro_uri = f"{self.db_path.as_uri()}?mode=ro"
        conn = sqlite3.connect(
            ro_uri,
            uri=True,
            timeout=self.config.busy_timeout_ms / 1000.0,
            isolation_level=None,
            check_same_thread=False,
        )
        self._apply_common_pragmas(conn, is_writer=False)
        return conn

    def _warm_reader_pool(self) -> None:
        while not self._reader_pool.full():
            self._reader_pool.put(self._open_reader_connection())

    @contextmanager
    def read_connection(self, consistent_snapshot: bool = True) -> Iterator[sqlite3.Connection]:
        if self._closed or self._writer_conn is None:
            raise RuntimeError("SQLiteWALManager ist nicht initialisiert oder bereits geschlossen.")
        try:
            conn = self._reader_pool.get_nowait()
        except queue.Empty:
            conn = self._open_reader_connection()

        started_tx = False
        try:
            if consistent_snapshot:
                conn.execute("BEGIN DEFERRED")
                started_tx = True
            yield conn
        finally:
            if started_tx and conn.in_transaction:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error as exc:
                    # RATIONALE: Do not mask an active exception during finally cleanup.
                    logger.warning("Rollback cleanup on reader connection failed: %s", exc)
            if self._closed:
                conn.close()
            else:
                try:
                    self._reader_pool.put_nowait(conn)
                except queue.Full:
                    conn.close()

    def set_before_write_hook(self, hook: Callable[[sqlite3.Connection], None] | None) -> None:
        """Register an optional hook invoked immediately after BEGIN IMMEDIATE inside write_transaction()."""
        with self._write_lock:
            self._before_write_hook = hook

    @contextmanager
    def write_transaction(
        self, *, skip_before_write_hook: bool = False
    ) -> Iterator[WriteTransactionContext]:
        with self._write_lock:
            if self._closed or self._writer_conn is None:
                raise RuntimeError("SQLiteWALManager ist nicht initialisiert oder bereits geschlossen.")
            conn = self._writer_conn
            # INVARIANT: _write_lock is an RLock; fail fast on re-entrant write_transaction()
            # instead of letting SQLite fail with an opaque nested-BEGIN error.
            if conn.in_transaction:
                raise RuntimeError(
                    "Nested write_transaction() is not allowed; use tx.savepoint(...) instead."
                )
            conn.execute("BEGIN IMMEDIATE")
            tx = WriteTransactionContext(conn)
            try:
                if not skip_before_write_hook and self._before_write_hook is not None:
                    self._before_write_hook(conn)
                yield tx
                conn.execute("COMMIT")
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                tx._discard_callbacks()
                raise
            tx._run_post_commit()

    def replace_content(self, source: Path) -> None:
        """Ersetzt den gesamten Inhalt in einer Transaktion; andere Verbindungen und Prozesse sehen danach den neuen."""
        deadline = time.monotonic() + _REPLACE_TIMEOUT_S

        def give_up(_status: int, _remaining: int, _total: int) -> None:
            if time.monotonic() > deadline:
                raise RuntimeError("Die Datenbank ist gerade durch ein anderes Programm belegt.")

        with self._write_lock:
            # Eigene Verbindung: Nur fremde Schreibvorgänge ändern data_version, woran die Engine den Wechsel erkennt.
            src = sqlite3.connect(source)
            dst = sqlite3.connect(self.db_path, timeout=self.config.busy_timeout_ms / 1000.0)
            try:
                src.backup(dst, progress=give_up)
            finally:
                dst.close()
                src.close()

    def get_data_version(self) -> int:
        with self._write_lock:
            if self._closed or self._writer_conn is None:
                return 0
            row = self._writer_conn.execute("PRAGMA data_version").fetchone()
            return int(row[0]) if row else 0

    def wal_checkpoint(self, mode: str = "TRUNCATE") -> tuple[int, int, int]:
        allowed = {"PASSIVE", "FULL", "RESTART", "TRUNCATE"}
        mode_upper = mode.upper()
        if mode_upper not in allowed:
            raise ValueError(f"Ungültiger Checkpoint-Modus: {mode!r}")
        with self._write_lock:
            if self._closed or self._writer_conn is None:
                raise RuntimeError("SQLiteWALManager ist nicht initialisiert oder bereits geschlossen.")
            row = self._writer_conn.execute(f"PRAGMA wal_checkpoint({mode_upper})").fetchone()
            assert row is not None
            return int(row[0]), int(row[1]), int(row[2])

    def checkpoint_before_migration(self, mode: str = "TRUNCATE") -> tuple[int, int, int]:
        """Führt vor einer Schema-Migration/Sicherung einen WAL-Checkpoint durch (auch vor initialize())."""
        allowed = {"PASSIVE", "FULL", "RESTART", "TRUNCATE"}
        mode_upper = mode.upper()
        if mode_upper not in allowed:
            raise ValueError(f"Ungültiger Checkpoint-Modus: {mode!r}")
        with self._write_lock:
            if self._writer_conn is not None and not self._closed:
                row = self._writer_conn.execute(f"PRAGMA wal_checkpoint({mode_upper})").fetchone()
                assert row is not None
                return int(row[0]), int(row[1]), int(row[2])
            if not self.db_path.is_file() or self.db_path.stat().st_size == 0:
                return (0, 0, 0)
            conn = sqlite3.connect(
                str(self.db_path),
                timeout=self.config.busy_timeout_ms / 1000.0,
                isolation_level=None,
            )
            try:
                conn.execute(f"PRAGMA busy_timeout = {self.config.busy_timeout_ms}")
                row = conn.execute(f"PRAGMA wal_checkpoint({mode_upper})").fetchone()
                assert row is not None
                return int(row[0]), int(row[1]), int(row[2])
            finally:
                conn.close()

    @staticmethod
    def append_audit_log(
        conn: sqlite3.Connection,
        agent_id: str,
        operation: AuditOperation | str,
        target_id: str | None,
        details: dict[str, Any],
        timestamp: int | None = None,
    ) -> int:
        op_str = operation.value if isinstance(operation, AuditOperation) else str(operation)
        ts = int(time.time()) if timestamp is None else timestamp
        cur = conn.execute(
            """
            INSERT INTO audit_log (timestamp, agent_id, operation, target_id, details_json)
            VALUES (?, ?, ?, ?, ?)
            """,
            (ts, agent_id, op_str, target_id, canonical_json(details)),
        )
        return int(cur.lastrowid)

    def close(self) -> None:
        with self._write_lock:
            if self._closed:
                return
            self._closed = True
            # BOUND: Reader pool holds at most maxsize connections.
            for _ in range(max(0, self._reader_pool.maxsize)):
                try:
                    reader = self._reader_pool.get_nowait()
                except queue.Empty:
                    break
                reader.close()
            if self._writer_conn is not None:
                self._writer_conn.close()
                self._writer_conn = None
