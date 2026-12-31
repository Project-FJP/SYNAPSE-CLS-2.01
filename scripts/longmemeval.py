"""Misst mit LongMemEval-S (MIT), ob SYNAPSE zu einer Frage die richtigen Sitzungen findet; ohne Suchmodell.

Daten: https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned (longmemeval_s_cleaned.json, 277 MB)
Aufruf: python scripts/longmemeval.py longmemeval_s_cleaned.json --questions 120
"""

from __future__ import annotations

import argparse
import json
import os
import random
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from synapse_cls.core.engine import SynapseEngine


def ask(question: dict[str, Any]) -> dict[str, bool]:
    """Jede Nachricht des Menschen wird eine Notiz; gewertet wird, aus welchen Sitzungen die Treffer stammen."""
    with tempfile.TemporaryDirectory() as folder:
        engine = SynapseEngine(Path(folder) / "synapse.db")
        engine.initialize()
        session_of: dict[str, str] = {}
        for session, turns in zip(question["haystack_session_ids"], question["haystack_sessions"], strict=True):
            for turn in turns:
                if turn["role"] == "user" and turn["content"].strip():
                    note = engine.encode_episode(agent_id="system_admin", text=turn["content"])
                    session_of[str(note.episode_id)] = session
        result = engine.retrieve_and_reconstruct(query_text=question["question"], top_k=10)
        engine.close()
    ranked = list(dict.fromkeys(session_of[p.record_id] for p in result.provenance if p.record_id in session_of))
    wanted = set(question["answer_session_ids"])
    return {
        "richtige Sitzung auf Platz 1": ranked[:1] != [] and ranked[0] in wanted,
        "eine richtige unter den ersten 5": bool(wanted & set(ranked[:5])),
        "alle richtigen unter den ersten 5": wanted <= set(ranked[:5]),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("data", type=Path)
    parser.add_argument("--questions", type=int, default=120)
    parser.add_argument("--skip", type=int, default=0, help="Überspringt Fragen, zum Beispiel die zum Einstellen genutzten.")
    args = parser.parse_args()
    # Fragen ohne Antwort in den Daten ("_abs") haben keine richtige Sitzung.
    questions = [q for q in json.loads(args.data.read_text("utf-8")) if not q["question_id"].endswith("_abs")]
    random.Random(7).shuffle(questions)
    questions = questions[args.skip : args.skip + args.questions]
    with ProcessPoolExecutor(max(1, (os.cpu_count() or 2) - 1)) as pool:
        results = list(pool.map(ask, questions))
    print(f"{len(results)} Fragen")
    for name in results[0]:
        print(f"{name}: {sum(r[name] for r in results) / len(results):.1%}")


if __name__ == "__main__":
    main()
