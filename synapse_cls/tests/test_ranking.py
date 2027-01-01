from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from synapse_cls.core.engine import SynapseEngine


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[SynapseEngine]:
    engine = SynapseEngine(tmp_path / "synapse.db")
    engine.initialize()
    yield engine
    engine.close()


def _texts(engine: SynapseEngine, question: str) -> list[str]:
    result = engine.retrieve_and_reconstruct(query_text=question, top_k=5)
    return [p.text or "" for p in result.provenance if p.text]


def test_a_rare_shared_word_beats_many_common_ones(engine: SynapseEngine) -> None:
    for number in range(12):
        engine.encode_episode(
            agent_id="claude", text=f"Can you recommend a good place to visit this weekend, option {number}?"
        )
    engine.encode_episode(agent_id="claude", text="My sourdough starter Bertha lives in the kitchen.")
    assert "Bertha" in _texts(engine, "Recommend a good place this weekend for sourdough Bertha")[0]


def test_a_partial_hit_does_not_hide_the_others(engine: SynapseEngine) -> None:
    engine.encode_episode(agent_id="claude", text="Trip to Lisbon in May with a rented bicycle.")
    engine.encode_episode(agent_id="claude", text="I bought a new helmet last autumn.")
    texts = _texts(engine, "bicycle trip Lisbon plan helmet autumn")
    assert any("Lisbon" in t for t in texts) and any("helmet" in t for t in texts)
