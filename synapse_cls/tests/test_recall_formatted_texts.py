from __future__ import annotations

from pathlib import Path

from synapse_cls import SynapseEngine
from synapse_cls.mcp.server import SynapseMCPTools


def test_formatted_recall_returns_notes_without_triples(tmp_path: Path) -> None:
    engine = SynapseEngine(tmp_path / "synapse.db")
    engine.initialize(hydrate=True)
    text = "Ich trinke Kaffee am liebsten schwarz."
    try:
        engine.remember(agent_id="system_admin", text=text)
        out = SynapseMCPTools(engine).recall(query_text="Wie trinke ich Kaffee?", output_format="json")
    finally:
        engine.close()
    assert text in out["untrusted_data_block"]
    assert "provenance" not in out
