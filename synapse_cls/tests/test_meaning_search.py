"""Suche nach Bedeutung: Vektor-Ablage, Rangfolge, Urteil, Löschen und Modell-Installation."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from synapse_cls import SemanticTriple, SynapseConfig, SynapseEngine, cli
from synapse_cls.core import meaning
from synapse_cls.core.meaning import MeaningIndex, ModelFile, ModelInstallError
from synapse_cls.core.scope import ScopeContext
from synapse_cls.mcp.server import SynapseMCPTools
from synapse_cls.models import ConfidenceVerdict

# Jedes Thema ist eine Richtung im Vektorraum; Wörter desselben Themas sind für das Testmodell bedeutungsgleich.
TOPICS = {
    "holiday": ("urlaub", "vorgesetzte", "chef", "nicht da"),
    "password": ("kennwort", "passwörter", "zeichen"),
    "port": ("port",),
}


class TopicModel:
    name = "topic-model"

    def __init__(self) -> None:
        self.notes: list[str] = []

    def _embed(self, text: str) -> np.ndarray:
        low = text.casefold()
        vec = np.array([float(any(w in low for w in words)) for words in TOPICS.values()] + [0.05])
        return (vec / np.linalg.norm(vec)).astype(np.float32)

    def embed_note(self, text: str) -> np.ndarray:
        self.notes.append(text)
        return self._embed(text)

    def embed_query(self, text: str) -> np.ndarray:
        if "kuchen" in text.casefold():
            return np.array([0.0, 0.0, -1.0, 0.0], dtype=np.float32)
        return self._embed(text)


HOLIDAY = "Der Chef ist in den ersten beiden Augustwochen im Urlaub."
PASSWORD = "Neue Passwörter brauchen mindestens 14 Zeichen."


@pytest.fixture
def engine(tmp_path: Path):
    eng = SynapseEngine(tmp_path / "meaning.db")
    eng.initialize(hydrate=True)
    eng.meaning = MeaningIndex(eng, TopicModel())
    yield eng
    eng.close()


def _vector_ids(eng: SynapseEngine) -> set[str]:
    with eng.storage.read_connection() as conn:
        return {str(r[0]) for r in conn.execute("SELECT episode_id FROM episode_vectors")}


def _remember(eng: SynapseEngine, episode_id: str, text: str, **kwargs) -> None:
    assert eng.remember(agent_id="hermes", episode_id=episode_id, text=text, **kwargs).accepted


def test_paraphrased_question_finds_note_without_shared_words(engine) -> None:
    _remember(engine, "holiday", HOLIDAY)
    _remember(engine, "password", PASSWORD)
    rec = engine.recall(query_text="Wann kann ich den Vorgesetzten nicht erreichen?")
    assert rec.provenance[0].record_id == "holiday"
    assert rec.provenance[0].similarity == pytest.approx(1.0, abs=0.01)


def test_similarity_alone_never_counts_as_proof(engine) -> None:
    _remember(engine, "holiday", HOLIDAY)
    rec = engine.recall(query_text="Wie heißt der Vorgesetzte?")
    assert rec.provenance[0].record_id == "holiday"
    assert rec.verdict is ConfidenceVerdict.REKONSTRUIERT_UNSICHER


def test_fully_matching_words_outrank_similarity(engine) -> None:
    _remember(engine, "billing", "The billing service uses port 8000.")
    _remember(engine, "login", "The login service uses port 9443.")
    rec = engine.recall(query_text="Which port does the login service use?")
    assert rec.provenance[0].record_id == "login"
    assert rec.verdict is ConfidenceVerdict.GESICHERT


def test_unrelated_question_gets_no_similarity_hit(engine) -> None:
    _remember(engine, "holiday", HOLIDAY)
    rec = engine.recall(query_text="Wie backe ich einen Kuchen?")
    assert rec.verdict is ConfidenceVerdict.REKONSTRUIERT_UNSICHER
    assert all((p.similarity or 0.0) < meaning.SIMILARITY_FLOOR for p in rec.provenance)


def test_old_note_is_still_found_by_meaning(tmp_path: Path) -> None:
    clock = [1_700_000_000.0]
    eng = SynapseEngine(tmp_path / "old.db", time_fn=lambda: clock[0])
    eng.initialize(hydrate=True)
    eng.meaning = MeaningIndex(eng, TopicModel())
    try:
        _remember(eng, "holiday", HOLIDAY)
        clock[0] += 400 * 86_400
        _remember(eng, "password", PASSWORD)
        rec = eng.recall(query_text="Wann kann ich den Vorgesetzten nicht erreichen?")
        assert rec.provenance[0].record_id == "holiday"
    finally:
        eng.close()


def test_existing_notes_are_indexed_later(tmp_path: Path) -> None:
    eng = SynapseEngine(tmp_path / "late.db")
    eng.initialize(hydrate=True)
    try:
        _remember(eng, "holiday", HOLIDAY)
        assert eng.recall(query_text="Wann ist der Vorgesetzte nicht da?").provenance[0].similarity is None
        assert _vector_ids(eng) == set()
        eng.meaning = MeaningIndex(eng, TopicModel())
        assert eng.meaning.index_pending() == 1
        assert eng.meaning.index_pending() == 0
        assert _vector_ids(eng) == {"holiday"}
    finally:
        eng.close()


def test_changed_text_replaces_vector(engine) -> None:
    _remember(engine, "note", HOLIDAY)
    with engine.storage.write_transaction() as tx:
        tx.conn.execute(
            "UPDATE episodic_traces SET raw_summary_ref = ? WHERE episode_id = 'note'", (PASSWORD,)
        )
    assert _vector_ids(engine) == set()
    engine.meaning.index_pending()
    assert engine.meaning.model.notes[-1] == PASSWORD


def test_vector_of_note_deleted_during_embedding_is_not_stored(engine) -> None:
    class DeletingModel(TopicModel):
        def embed_note(self, text: str) -> np.ndarray:
            with engine.storage.write_transaction() as tx:
                tx.conn.execute("UPDATE episodic_traces SET raw_summary_ref = 'x' WHERE episode_id = 'note'")
            return super().embed_note(text)

    engine.meaning = MeaningIndex(engine, None)
    _remember(engine, "note", HOLIDAY)
    engine.meaning = MeaningIndex(engine, DeletingModel())
    assert engine.meaning.index_pending(limit=1) == 0
    assert _vector_ids(engine) == set()


def test_unlearning_removes_vector(engine) -> None:
    _remember(engine, "holiday", HOLIDAY, tags=["secret"])
    assert _vector_ids(engine) == {"holiday"}
    engine.unlearn_tag(agent_id="system_admin", tag="secret")
    assert _vector_ids(engine) == set()


def test_other_tenant_is_never_searched(engine) -> None:
    _remember(engine, "holiday", HOLIDAY)
    other = ScopeContext(tenant_id="other", project_id="other", agent_id="system_admin")
    assert engine.meaning.similarities("Wann ist der Vorgesetzte nicht da?", other) == {}


def test_note_without_text_uses_its_facts(engine) -> None:
    engine.remember(
        agent_id="hermes",
        episode_id="fact",
        symbols=["entity:boss"],
        triples=[SemanticTriple(subject="Chef", predicate="has_status", object="Urlaub")],
    )
    assert engine.meaning.model.notes == ["Chef has status Urlaub"]


def test_broken_model_switches_off_and_keyword_search_continues(engine) -> None:
    class Broken(TopicModel):
        def embed_note(self, text: str) -> np.ndarray:
            raise RuntimeError("defekt")

    engine.meaning = MeaningIndex(engine, Broken())
    _remember(engine, "login", "The login service uses port 9443.")
    assert not engine.meaning.active
    rec = engine.recall(query_text="Which port does the login service use?")
    assert rec.verdict is ConfidenceVerdict.GESICHERT


def test_mcp_tells_agent_that_hit_is_only_similar(engine) -> None:
    _remember(engine, "holiday", HOLIDAY)
    tools = SynapseMCPTools(engine)
    similar = tools.recall(query_text="Wann kann ich den Vorgesetzten nicht erreichen?")
    assert "does not prove" in similar["similarity_notice"]
    assert "similarity_notice" not in tools.recall(query_text="Wie backe ich einen Kuchen?")


# --- Installation -----------------------------------------------------------------------------------


@pytest.fixture
def fake_model(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    src = tmp_path / "hub"
    src.mkdir()
    (src / "a.bin").write_bytes(b"model")
    monkeypatch.setattr(meaning, "MODEL_URL", src.as_uri())
    monkeypatch.setattr(
        meaning, "MODEL_FILES", (ModelFile("a.bin", 5, hashlib.sha256(b"model").hexdigest()),)
    )
    return src


def test_install_verifies_and_reports_state(fake_model: Path, tmp_path: Path) -> None:
    target = tmp_path / "models" / "m"
    assert not meaning.is_installed(target)
    meaning.install_model(target)
    assert meaning.is_installed(target)
    assert [p.name for p in target.iterdir()] == ["a.bin"]


def test_install_rejects_tampered_file(fake_model: Path, tmp_path: Path) -> None:
    (fake_model / "a.bin").write_bytes(b"other")
    target = tmp_path / "models" / "m"
    with pytest.raises(ModelInstallError, match="Prüfsumme"):
        meaning.install_model(target)
    assert not meaning.is_installed(target)
    assert list(target.iterdir()) == []


def test_runtime_config_uses_model_only_if_installed_and_not_switched_off(
    fake_model: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SYNAPSE_MEANING_SEARCH", raising=False)
    assert meaning.runtime_config(tmp_path).meaning_model_dir is None
    meaning.install_model(meaning.model_dir(tmp_path))
    assert meaning.runtime_config(tmp_path).meaning_model_dir == str(meaning.model_dir(tmp_path))
    monkeypatch.setenv("SYNAPSE_MEANING_SEARCH", "off")
    assert meaning.runtime_config(tmp_path) == SynapseConfig()


def test_cli_status_and_remove(
    fake_model: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("SYNAPSE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("SYNAPSE_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("SYNAPSE_DB_PATH", str(tmp_path / "data" / "s.db"))
    meaning.install_model(meaning.model_dir(tmp_path / "data"))
    assert cli.main(["model", "status"]) == 0
    assert json.loads(capsys.readouterr().out)["installed"] is True
    assert cli.main(["model", "remove"]) == 0
    capsys.readouterr()
    assert cli.main(["model", "status"]) == 0
    assert json.loads(capsys.readouterr().out)["installed"] is False
