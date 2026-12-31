from __future__ import annotations

from pathlib import Path

import pytest

from synapse_cls import SemanticTriple, SynapseConfig, SynapseEngine
from synapse_cls.config import QuantumMathConfig
from synapse_cls.core.fast_extractor import DeterministicExtractor
from synapse_cls.core.relevance import Relevance, assess_relevance
from synapse_cls.models import ConfidenceVerdict

FACTS = [
    ("PaymentService", "uses_database", "Postgres", "PaymentService uses Postgres as its database"),
    ("VPN", "based_on", "WireGuard", "The VPN is based on WireGuard"),
    ("Backup", "kept_for", "14 days", "Backups are kept for 14 days"),
    ("Firewall", "blocks", "incoming traffic", "The firewall blocks incoming traffic"),
    ("Tuan", "prefers", "dark mode", "Tuan prefers dark mode"),
    ("Printer", "needs", "toner", "The printer needs toner"),
    ("Deployments", "happen_on", "Tuesday", "Deployments happen on Tuesday"),
    ("Alerts", "sent_to", "on-call phone", "Alerts are sent to the on-call phone"),
]


def _engine(tmp_path: Path) -> SynapseEngine:
    cfg = SynapseConfig(quantum=QuantumMathConfig(semantic_backend="ngram"))
    engine = SynapseEngine(tmp_path / "relevance.db", config=cfg)
    engine.initialize(hydrate=True)
    return engine


@pytest.fixture
def fact_engine(tmp_path: Path):
    engine = _engine(tmp_path)
    for subj, pred, obj, text in FACTS:
        engine.remember(
            agent_id="hermes",
            text=text,
            symbols=[f"entity:{subj.lower()}"],
            triples=[SemanticTriple(subject=subj, predicate=pred, object=obj)],
        )
    yield engine
    engine.close()


@pytest.mark.parametrize(
    "question",
    [
        "What is the capital of Australia?",
        "Who won the football match?",
        "What does the cat eat?",
        "How do I bake bread?",
        "Which song was playing?",
        "Wie heißt die Hauptstadt von Australien?",
    ],
)
def test_unrelated_question_is_never_secured_or_probable(fact_engine, question: str) -> None:
    rec = fact_engine.recall(query_text=question)
    assert rec.verdict is ConfidenceVerdict.REKONSTRUIERT_UNSICHER


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Which database does PaymentService use?", "Postgres"),
        ("What is the VPN based on?", "WireGuard"),
        ("How long are backups kept?", "14 days"),
        ("What does the firewall block?", "incoming traffic"),
        ("What does the printer need?", "toner"),
        ("When do deployments happen?", "Tuesday"),
    ],
)
def test_answered_question_stays_secured(fact_engine, question: str, expected: str) -> None:
    rec = fact_engine.recall(query_text=question)
    assert rec.semantic_triples[0].object == expected
    assert rec.verdict is ConfidenceVerdict.GESICHERT


def test_verdict_survives_consolidation(fact_engine) -> None:
    fact_engine.consolidate_and_replay(batch_size=32, cycles=2)
    assert (
        fact_engine.recall(query_text="What is the capital of Australia?").verdict
        is ConfidenceVerdict.REKONSTRUIERT_UNSICHER
    )


def test_plain_text_ports_of_two_services_do_not_overwrite_each_other(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    try:
        engine.remember(agent_id="hermes", text="The login service uses port 9443.")
        engine.remember(agent_id="hermes", text="The billing service uses port 8000.")
        for name, port in (("login", "9443"), ("billing", "8000")):
            rec = engine.recall(query_text=f"Which port does the {name} service use?")
            assert rec.semantic_triples[0].subject == f"{name} service"
            assert rec.semantic_triples[0].object == port
            assert rec.verdict is ConfidenceVerdict.GESICHERT
    finally:
        engine.close()


def test_question_about_unknown_service_is_not_answered_with_another_one(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    try:
        engine.remember(agent_id="hermes", text="The billing service uses port 8000.")
        rec = engine.recall(query_text="Which port does the login service use?")
        assert rec.verdict is ConfidenceVerdict.REKONSTRUIERT_UNSICHER
    finally:
        engine.close()


def test_port_update_of_same_service_still_supersedes(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    try:
        engine.remember(agent_id="hermes", text="The login service uses port 9443.")
        engine.remember(agent_id="hermes", text="The login service uses port 9555.")
        rec = engine.recall(query_text="Which port does the login service use?")
        assert [t.object for t in rec.semantic_triples] == ["9555"]
    finally:
        engine.close()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("The login service uses port 9443.", {("login service", "9443")}),
        ("our billing api listens on port 8000", {("billing api", "8000")}),
        ("Der Login-Dienst nutzt Port 9443.", {("login-dienst", "9443")}),
        ("der login-dienst läuft auf Port 9443", {("login-dienst", "9443")}),
        ("Auf Port 9443 läuft der Login-Dienst.", {("login-dienst", "9443")}),
        ("Port 9443 is used by the login service.", {("login service", "9443")}),
        (
            "The login service uses port 9443 and the billing service uses port 8000.",
            {("login service", "9443"), ("billing service", "8000")},
        ),
        (
            "Login service runs on port 9443. Billing service runs on port 8000.",
            {("login service", "9443"), ("billing service", "8000")},
        ),
        ("The login service was restarted. It uses port 9443.", {("login service", "9443")}),
        ("Auth-Service: port 9443", {("auth-service", "9443")}),
        ("Grafana port 3000, Prometheus port 9090", {("grafana", "3000"), ("prometheus", "9090")}),
        ("Remember that port 8080 is reserved.", set()),
        (
            "Der neue Mailserver lauscht auf Port 25, der Webserver nutzt Port 443.",
            {("mailserver", "25"), ("webserver", "443")},
        ),
    ],
)
def test_port_subject_extraction(text: str, expected: set[tuple[str, str]]) -> None:
    res = DeterministicExtractor().extract(text)
    got = {(t.subject.casefold(), t.obj) for t in res.triples if t.predicate == "uses_port"}
    assert got == expected


def test_clause_starting_with_verb_inherits_subject() -> None:
    res = DeterministicExtractor().extract("Die Datenbank nutzt Port 5432 und steht in Berlin.")
    got = {(t.subject, t.predicate, t.obj) for t in res.triples}
    assert got == {("Datenbank", "uses_port", "5432"), ("Datenbank", "located_in", "Berlin")}


def test_unknown_subject_yields_no_invented_fact() -> None:
    res = DeterministicExtractor().extract("port 9443 is open")
    assert not [t for t in res.triples if t.predicate == "uses_port"]
    assert "port:9443" in res.symbols


@pytest.mark.parametrize(
    ("query", "evidence", "subjects", "level"),
    [
        ("Which port does the login service use?", "login service uses_port 9443", ["login service"], Relevance.FULL),
        ("Which port does the login service use?", "billing service uses_port 8000", ["billing service"], Relevance.NONE),
        ("What colour is the login service?", "login service uses_port 9443", ["login service"], Relevance.PARTIAL),
        ("Which database does the payment service use?", "PaymentService uses_database Postgres", ["PaymentService"], Relevance.FULL),
        ("Welche Datenbank nutzt der Login?", "Login nutzt die Datenbank Postgres", ["Login"], Relevance.FULL),
        ("Wer ist das?", "Login nutzt Postgres", ["Login"], None),
    ],
)
def test_assess_relevance_levels(query, evidence, subjects, level) -> None:
    assert assess_relevance(query, evidence, subjects) is level
