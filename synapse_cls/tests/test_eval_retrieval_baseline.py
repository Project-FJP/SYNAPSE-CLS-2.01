from __future__ import annotations

import json

import pytest

from synapse_cls.cli import main as cli_main
from synapse_cls.eval import format_eval_report_markdown, run_eval_suite
from synapse_cls.eval.baseline import BM25Baseline
from synapse_cls.eval.retrieval_dataset import NOTES, QUESTIONS


def test_bm25_ranks_the_note_with_the_rarer_shared_word_first() -> None:
    index = BM25Baseline({"a": "the red house", "b": "the red boat", "c": "the green tree"})
    assert index.search("red boat", top_k=3) == ["b", "a"]


def test_bm25_returns_nothing_without_a_shared_word() -> None:
    assert BM25Baseline({"a": "the red house"}).search("Quantenphysik", top_k=3) == []


def test_bm25_stemming_matches_inflected_words_only_when_enabled() -> None:
    notes = {"a": "Backups werden nachts erstellt", "b": "Der Drucker ist leer"}
    assert BM25Baseline(notes).search("Backup", top_k=1) == []
    assert BM25Baseline(notes, stemmed=True).search("Backup", top_k=1) == ["a"]


def test_dataset_is_bilingual_and_every_answer_exists() -> None:
    ids = [note.note_id for note in NOTES]
    assert len(ids) == len(set(ids))
    for language in ("de", "en"):
        kinds = {q.kind for q in QUESTIONS if q.language == language}
        assert kinds == {"direct", "paraphrase", "unrelated"}
    for question in QUESTIONS:
        if question.kind == "unrelated":
            assert question.answer_id is None
        else:
            assert question.answer_id in ids


def test_suite_compares_synapse_with_independent_keyword_search() -> None:
    first = run_eval_suite("retrieval_baseline", seed=42).retrieval_baseline
    second = run_eval_suite("retrieval_baseline", seed=42).retrieval_baseline
    assert first is not None and second is not None

    systems = {s.system: s for s in first.systems}
    assert set(systems) == {"synapse", "bm25_plain", "bm25_stemmed"}
    again = {s.system: s for s in second.systems}
    for name, result in systems.items():
        assert result.direct_hit_at_1 == again[name].direct_hit_at_1
        assert result.paraphrase_hit_at_1 == again[name].paraphrase_hit_at_1
        assert result.unrelated_rejected == again[name].unrelated_rejected
    assert first.direct_questions == sum(q.kind == "direct" for q in QUESTIONS)


def test_suite_fails_the_report_when_synapse_loses_direct_questions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from synapse_cls.eval import suites

    monkeypatch.setattr(suites, "_rank_with_synapse", lambda engine, text: ([], False))
    report = run_eval_suite("retrieval_baseline", seed=42)
    assert report.retrieval_baseline is not None
    assert report.passed is False


def test_cli_prints_the_comparison(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli_main(["eval", "--suite", "retrieval_baseline"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert len(payload["retrieval_baseline"]["systems"]) == 3
    report = run_eval_suite("retrieval_baseline", seed=42)
    markdown = format_eval_report_markdown(report)
    assert "`bm25_stemmed`" in markdown
