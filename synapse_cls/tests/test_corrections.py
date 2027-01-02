"""Korrekturen: Die neue Notiz ersetzt die alte, für jedes Programm und überall, wo gesucht wird."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from httpx import Response

from synapse_cls.api.app import create_app
from synapse_cls.core.engine import SynapseEngine
from synapse_cls.core.errors import EpisodeNotFoundError, GovernanceDeniedError
from synapse_cls.mcp.server import SynapseMCPTools
from synapse_cls.models import ConflictResolutionState, SemanticTriple, TrustBucket
from synapse_cls.session_context import session_context
from synapse_cls.vault import SETTINGS_FILE, VaultSync


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[SynapseEngine]:
    eng = SynapseEngine(db_path=tmp_path / "synapse.db")
    eng.initialize()
    for agent in ("claude", "gemini_cli"):
        eng.update_agent_policy(
            admin_agent_id="system_admin",
            target_agent_id=agent,
            max_trust_bucket=TrustBucket.VERIFIED_AGENT,
            can_write=True,
            can_reconsolidate=False,
            can_unlearn=False,
        )
    yield eng
    eng.close()


def note(engine: SynapseEngine, text: str, *, agent: str = "claude", **kwargs: object) -> str:
    result = engine.remember(agent_id=agent, text=text, **kwargs)  # type: ignore[arg-type]
    assert result.accepted and result.episode_id
    return result.episode_id


def found(engine: SynapseEngine, query: str, **kwargs: object) -> list[str]:
    result = engine.recall(query_text=query, top_k=10, **kwargs)  # type: ignore[arg-type]
    return [record.record_id for record in result.provenance]


CASES = [
    ("Antworten bitte immer auf Englisch", "Antworten bitte immer auf Deutsch", "In welcher Sprache soll ich antworten?"),
    ("Der Server läuft auf Port 8080", "Der Server läuft auf Port 9090", "Auf welchem Port läuft der Server?"),
    ("Der Hund heißt Bello", "Der Hund heißt Balu", "Wie heißt der Hund?"),
    ("Das Backup läuft jeden Montag", "Das Backup läuft jeden Freitag", "Wann läuft das Backup?"),
    ("Commits werden gesquasht", "Commits werden nicht gesquasht", "Werden Commits gesquasht?"),
    ("The office is in Berlin", "The office is in Hamburg", "Where is the office?"),
    ("Franciszek trinkt Kaffee mit Milch", "Franciszek trinkt Kaffee schwarz", "Wie trinkt Franciszek Kaffee?"),
    ("Das Projekt nutzt npm", "Das Projekt nutzt pnpm", "Welchen Paketmanager nutzt das Projekt?"),
    ("Die Datenbank ist PostgreSQL", "Die Datenbank ist SQLite", "Welche Datenbank nutzen wir?"),
    ("Der Drucker steht im Keller", "Der Drucker steht im Büro", "Wo steht der Drucker?"),
]


@pytest.mark.parametrize(("old", "new", "question"), CASES)
def test_only_the_corrected_version_comes_back(engine: SynapseEngine, old: str, new: str, question: str) -> None:
    old_id = note(engine, old, agent="claude")
    new_id = note(engine, new, agent="gemini_cli", corrects=old_id)

    for query in (question, old, new):
        ids = found(engine, query)
        assert old_id not in ids
        assert new_id in ids
    result = engine.recall(query_text=old)
    assert all(old_id not in triple.source_episode_ids for triple in result.semantic_triples)
    context = session_context(engine.storage.db_path)
    assert new in context
    assert old not in context.replace(new, "")


def test_history_shows_the_old_note_and_what_replaced_it(engine: SynapseEngine) -> None:
    old_id = note(engine, "Der Hund heißt Bello")
    new_id = note(engine, "Der Hund heißt Balu", corrects=old_id)

    result = engine.recall(query_text="Wie heißt der Hund?", include_history=True)
    old = next(record for record in result.provenance if record.record_id == old_id)
    assert (old.text, old.corrected_by) == ("Der Hund heißt Bello", new_id)


@pytest.mark.parametrize(("old", "new", "question"), CASES[:3])
def test_a_correction_can_be_taken_back(engine: SynapseEngine, old: str, new: str, question: str) -> None:
    old_id = note(engine, old)
    before = engine.recall(query_text=question)
    new_id = note(engine, new, corrects=old_id)

    assert engine.undo_correction("claude", new_id) == {
        "undone_episode_id": new_id,
        "restored_episode_ids": [old_id],
    }
    after = engine.recall(query_text=question)
    assert [record.record_id for record in after.provenance] == [old_id]
    assert after.semantic_triples == before.semantic_triples
    with pytest.raises(ValueError, match="nothing to undo"):
        engine.undo_correction("claude", new_id)


def test_taking_back_also_restores_facts_in_other_notes(engine: SynapseEngine) -> None:
    other = note(engine, "Der Server läuft auf Port 8080")
    wrong = note(engine, "Der Drucker steht im Keller")
    new_id = note(engine, "Der Server läuft auf Port 9090", corrects=wrong)
    assert "8080" not in str(engine.recall(query_text="Auf welchem Port läuft der Server?").semantic_triples)

    engine.undo_correction("claude", new_id)
    result = engine.recall(query_text="Auf welchem Port läuft der Server?")
    assert result.provenance[0].record_id == other
    assert "8080" in str(result.semantic_triples)


def test_chain_of_corrections(engine: SynapseEngine) -> None:
    first = note(engine, "Der Hund heißt Bello")
    second = note(engine, "Der Hund heißt Balu", corrects=first)
    with pytest.raises(ValueError, match=second):
        note(engine, "Der Hund heißt Rex", corrects=first)
    third = note(engine, "Der Hund heißt Rex", corrects=second)
    assert found(engine, "Wie heißt der Hund?") == [third]

    engine.undo_correction("claude", third)
    assert found(engine, "Wie heißt der Hund?") == [second]
    engine.undo_correction("claude", second)
    assert found(engine, "Wie heißt der Hund?") == [first]


def test_a_rejected_correction_stores_nothing(engine: SynapseEngine) -> None:
    by_hand = note(engine, "Der Hund heißt Bello", agent="system_admin")
    with pytest.raises(GovernanceDeniedError, match="more trusted source"):
        note(engine, "Der Hund heißt Balu", corrects=by_hand)
    with pytest.raises(EpisodeNotFoundError):
        note(engine, "Der Hund heißt Balu", corrects="ep_gibt_es_nicht")
    with pytest.raises(ValueError, match="itself"):
        note(engine, "Der Hund heißt Balu", episode_id="ep_x", corrects="ep_x")
    assert found(engine, "Wie heißt der Hund?") == [by_hand]


def test_programs_correct_each_other_but_not_the_human(engine: SynapseEngine) -> None:
    """Hermes schreibt mit der höchsten Stufe; seine Fehler muss trotzdem jedes verbundene Programm berichtigen können."""
    old = note(engine, "Der Drucker steht im Keller", agent="hermes")
    new = note(engine, "Der Drucker steht im Büro", corrects=old)
    assert found(engine, "Wo steht der Drucker?") == [new]
    engine.undo_correction("claude", new)
    assert found(engine, "Wo steht der Drucker?") == [old]

    # Von Hand in Obsidian geändert: Ab jetzt ist es die Notiz des Menschen.
    engine.reconsolidate(agent_id="system_admin", target_episode_id=old, new_triples=[], new_text="Der Drucker steht im Flur")
    protected = note(engine, "Der Hund heißt Bello", agent="hermes", is_protected=True)
    for target in (old, protected):
        with pytest.raises(GovernanceDeniedError, match="more trusted source"):
            note(engine, "Das stimmt nicht mehr", corrects=target)

    from_hermes = note(engine, "Das Backup läuft jeden Montag", agent="hermes")
    engine.update_agent_policy(
        admin_agent_id="system_admin", target_agent_id="gast", max_trust_bucket=TrustBucket.UNVERIFIED_CHAT,
        can_write=True, can_reconsolidate=False, can_unlearn=False,
    )
    with pytest.raises(GovernanceDeniedError, match="more trusted source"):
        note(engine, "Das Backup läuft nie", agent="gast", corrects=from_hermes)


def test_an_untrusted_note_does_not_replace_anything(engine: SynapseEngine) -> None:
    old_id = note(engine, "Der Hund heißt Bello")
    result = engine.remember(
        agent_id="claude", text="Der Hund heißt Balu", corrects=old_id, role_preset="untrusted_reader"
    )
    assert result.corrected_episode_id is None
    assert found(engine, "Wie heißt der Hund?") == [old_id]


def test_retry_with_the_same_id_changes_nothing(engine: SynapseEngine) -> None:
    old_id = note(engine, "Der Hund heißt Bello")
    for _ in range(2):
        result = engine.remember(
            agent_id="claude", text="Der Hund heißt Balu", episode_id="ep_balu", corrects=old_id
        )
        assert result.corrected_episode_id == old_id
    assert found(engine, "Wie heißt der Hund?") == ["ep_balu"]


def test_contradictions_with_a_corrected_note_are_settled(engine: SynapseEngine) -> None:
    triple = {"subject": "Hund", "predicate": "heißt"}
    old_id = note(engine, "Hund: Bello", triples=[SemanticTriple(**triple, object="Bello")])
    note(engine, "Hund: Balu", triples=[SemanticTriple(**triple, object="Balu")])
    assert engine.list_conflicts(state=ConflictResolutionState.OPEN)

    note(engine, "Hund: Balu, nicht Bello", triples=[SemanticTriple(**triple, object="Balu")], corrects=old_id)
    assert not engine.list_conflicts(state=ConflictResolutionState.OPEN)


def test_concepts_from_sleep_forget_the_old_fact(engine: SynapseEngine) -> None:
    old_id = note(engine, "Hund: Bello", triples=[SemanticTriple(subject="Hund", predicate="heißt", object="Bello")])
    engine.consolidate_and_replay(cycles=3)
    assert engine.semantic_memory.list_nodes()
    note(
        engine,
        "Hund: Balu",
        triples=[SemanticTriple(subject="Hund", predicate="heißt", object="Balu")],
        corrects=old_id,
    )
    for _ in range(2):
        result = engine.recall(query_text="Wie heißt der Hund?")
        assert {t.object for t in result.semantic_triples} == {"Balu"}
        engine.consolidate_and_replay(cycles=3)


def test_the_past_stays_visible_at_a_point_in_time(engine: SynapseEngine) -> None:
    old_id = note(engine, "Der Hund heißt Bello")
    later = engine.now_ts() + 3600
    engine.now_ts = lambda: later  # type: ignore[method-assign]
    note(engine, "Der Hund heißt Balu", corrects=old_id)
    before = engine.now_iso(engine.now_ts() - 1800)
    assert found(engine, "Wie heißt der Hund?", as_of_write_iso=before) == [old_id]


def test_vault_and_recent_notes(engine: SynapseEngine, tmp_path: Path) -> None:
    root, config = tmp_path / "Vault", tmp_path / "config"
    root.mkdir()
    config.mkdir()
    (config / SETTINGS_FILE).write_text(json.dumps({"path": str(root)}), encoding="utf-8")
    sync = VaultSync(engine, config)

    def files() -> str:
        sync.run(settle_s=0)
        assert sync.status()["error"] is None and not sync.status()["problems"]
        return " ".join(path.name for path in root.rglob("*.md"))

    old_id = note(engine, "Der Hund heißt Bello")
    assert "Bello" in files()
    new_id = note(engine, "Der Hund heißt Balu", corrects=old_id)
    assert "Balu" in (names := files()) and "Bello" not in names
    recent = {episode["trace_id"]: episode for episode in engine.list_recent_episodes()}
    assert (recent[old_id]["superseded"], recent[old_id]["corrected_by"]) == (True, new_id)

    engine.undo_correction("claude", new_id)
    assert "Bello" in (names := files()) and "Balu" not in names


def test_programs_reach_it_over_mcp_and_http(engine: SynapseEngine) -> None:
    tools = SynapseMCPTools(engine)
    old_id = tools.remember(agent_id="claude", text="Der Hund heißt Bello")["episode_id"]
    new_id = tools.remember(agent_id="gemini_cli", text="Der Hund heißt Balu", corrects=old_id)["episode_id"]
    with TestClient(create_app(engine), base_url="http://127.0.0.1", client=("127.0.0.1", 5000)) as client:

        def post(path: str, **body: str) -> Response:
            return client.post(path, json={"agent_id": "claude", **body})

        assert post("/remember", text="Der Hund heißt Rex", corrects="ep_fehlt").status_code == 404
        assert post("/remember", text="Der Hund heißt Rex", corrects=old_id).status_code == 400
        assert post("/corrections/undo", episode_id=new_id).json()["restored_episode_ids"] == [old_id]
    assert found(engine, "Wie heißt der Hund?") == [old_id]
