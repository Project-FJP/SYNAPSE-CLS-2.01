from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from synapse_cls import SemanticTriple, SynapseConfig, SynapseEngine
from synapse_cls.config import QuantumMathConfig
from synapse_cls.core.scope import ScopeContext
from synapse_cls.mcp.server import SynapseMCPTools
from synapse_cls.models import ConfidenceVerdict

NOTES = {
    "db": "The production database runs on Postgres 16 in Frankfurt.",
    "backup": "Backups are created every night at 2 am and kept for 14 days.",
    "login": "The login service uses port 9443.",
    "meyer": "The customer Meyer cancelled the contract in March.",
    "vpn": "Our VPN is based on WireGuard and allows split tunneling.",
    "printer": "The office printer needs a new toner cartridge.",
    "deploy": "Deployments happen on Tuesdays after the team meeting.",
    "alerts": "The monitoring alerts are sent to the on-call phone.",
    "firewall": "The firewall blocks all incoming traffic except HTTPS.",
    "boxen": "Tuan trainiert montags und donnerstags Boxen.",
    "nas": "Die Fotos liegen auf dem NAS im Arbeitszimmer.",
}


def _engine(path: Path) -> SynapseEngine:
    cfg = SynapseConfig(quantum=QuantumMathConfig(semantic_backend="ngram"))
    engine = SynapseEngine(path, config=cfg)
    engine.initialize(hydrate=True)
    return engine


@pytest.fixture
def notes(tmp_path: Path):
    engine = _engine(tmp_path / "notes.db")
    for ep_id, text in NOTES.items():
        engine.remember(agent_id="hermes", episode_id=ep_id, text=text)
    yield engine
    engine.close()


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Which port does the login service use?", "login"),
        ("What is the VPN based on?", "vpn"),
        ("When are backups created?", "backup"),
        ("When do deployments happen?", "deploy"),
        ("What does the firewall block?", "firewall"),
        ("Where are monitoring alerts sent?", "alerts"),
        ("What does the office printer need?", "printer"),
        ("When did the customer Meyer cancel the contract?", "meyer"),
        ("Wann trainiert Tuan Boxen?", "boxen"),
        ("Wo liegen die Fotos?", "nas"),
    ],
)
def test_plain_text_note_is_found_first_with_its_text(notes, question: str, expected: str) -> None:
    rec = notes.recall(query_text=question)
    assert rec.provenance[0].record_id == expected
    assert rec.provenance[0].text == NOTES[expected]
    assert rec.verdict is not ConfidenceVerdict.REKONSTRUIERT_UNSICHER


@pytest.mark.parametrize("question", ['"', "port* OR (", "NEAR(login port)", "text:login AND", "-", "'; DROP TABLE"])
def test_fts_syntax_in_question_is_harmless(notes, question: str) -> None:
    notes.recall(query_text=question)


def test_unlearned_text_leaves_no_trace_in_index_or_file(tmp_path: Path) -> None:
    path = tmp_path / "unlearn.db"
    engine = _engine(path)
    try:
        engine.remember(agent_id="hermes", text="Harmless note about gardening.")
        engine.remember(agent_id="hermes", text="Codename zanzibarquokka is ready.", tags=["secret"])
        assert engine.recall(query_text="zanzibarquokka").provenance
        engine.unlearn_tag(agent_id="system_admin", tag="secret")
        assert all("zanzibarquokka" not in (p.text or "") for p in engine.recall(query_text="zanzibarquokka").provenance)
        with engine.storage.read_connection() as conn:
            hits = conn.execute("SELECT count(*) FROM episode_fts WHERE episode_fts MATCH 'zanzibarquokka'")
            assert hits.fetchone()[0] == 0
    finally:
        engine.close()
    for file in tmp_path.glob("unlearn.db*"):
        assert b"zanzibarquokka" not in file.read_bytes()


def test_existing_database_is_indexed_on_open(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    engine = _engine(path)
    engine.remember(agent_id="hermes", episode_id="vpn", text=NOTES["vpn"])
    engine.close()
    raw = sqlite3.connect(path)
    for name in ("episode_fts_ai", "episode_fts_au", "episode_fts_ad"):
        raw.execute(f"DROP TRIGGER {name}")
    raw.execute("DROP TABLE episode_fts")
    raw.execute("DROP TABLE episode_fts_ids")
    raw.commit()
    raw.close()

    engine = _engine(path)
    try:
        assert engine.recall(query_text="What is the VPN based on?").provenance[0].record_id == "vpn"
    finally:
        engine.close()


def test_other_tenant_is_not_found(tmp_path: Path) -> None:
    engine = _engine(tmp_path / "tenants.db")
    try:
        engine.set_scope_acl(
            admin_agent_id="system_admin", tenant_id="acme", project_id="p1", target_agent_id="hermes",
            can_read=True, can_write=True,
        )
        acme = ScopeContext(tenant_id="acme", project_id="p1", agent_id="hermes")
        engine.remember(agent_id="hermes", text=NOTES["vpn"], scope=acme)
        assert engine.recall(query_text="What is the VPN based on?", scope=acme).provenance
        assert not engine.recall(query_text="What is the VPN based on?").provenance
    finally:
        engine.close()


def test_replaced_note_text_is_not_returned(tmp_path: Path) -> None:
    engine = _engine(tmp_path / "stale.db")
    try:
        engine.remember(agent_id="hermes", text="The login service uses port 9443.")
        engine.remember(agent_id="hermes", text="The login service uses port 9555.")
        rec = engine.recall(query_text="Which port does the login service use?")
        assert [p.text for p in rec.provenance if p.text] == ["The login service uses port 9555."]
        assert [t.object for t in rec.semantic_triples] == ["9555"]
        assert rec.verdict is not ConfidenceVerdict.REKONSTRUIERT_UNSICHER
    finally:
        engine.close()


def test_question_about_missing_detail_stays_below_secured(tmp_path: Path) -> None:
    engine = _engine(tmp_path / "missing.db")
    try:
        engine.remember(
            agent_id="hermes", text="The login service uses port 9443.",
            triples=[SemanticTriple(subject="login service", predicate="uses_port", object="9443")],
        )
        rec = engine.recall(query_text="What colour is the login service?")
        assert rec.verdict is not ConfidenceVerdict.GESICHERT
    finally:
        engine.close()


def test_mcp_recall_returns_note_text_only_inside_untrusted_block(notes) -> None:
    tools = SynapseMCPTools(notes)
    payload = tools.recall(query_text="Wann trainiert Tuan Boxen?")
    assert NOTES["boxen"] in payload["untrusted_data_block"]
    assert all("text" not in p for p in payload["provenance"])
