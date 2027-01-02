---
name: synapse-memory-workflow
description: Use when starting a task that needs project memory, recalling facts/architecture/decisions, or storing durable new memories in SYNAPSE-CLS.
---

# SYNAPSE Memory Workflow

## Session Start Briefing

1. Call `get_agent_briefing(max_chars=2400)` or read resource `synapse://context/briefing`.
2. Note the active memory counts, trusted facts, top routines, and whether any open conflicts exist.

## Recall-First Retrieval

- Prefer `recall(query_text=..., symbols=..., output_format="auto")` for most lookups.
- Pass exact `symbols` (e.g. `service:billing`, `port:8443`) whenever known to boost SDR symbol-subspace precision.
- Check `verdict`:
  - `gesichert`: safe to rely on.
  - `wahrscheinlich`: mention slight uncertainty or corroborate.
  - `rekonstruiert/unsicher`: treat as hypothesis and verify against source files before acting.
- Use `query_timeline(start_ts, end_ts, location)` for chronological incident analysis.
- Use `reason_multi_hop(query_text, max_hops=3, use_quantum_walk=True)` for transitive relationships across concepts.

## Storing New Facts

Call `remember(...)` with:
- Accurate `agent_id` (e.g. `claude`, `hermes`)
- Concise `text` summary
- Structured `triples`: `[{"subject": "...", "predicate": "...", "object": "...", "confidence": 0.9}]`
- Exact `symbols` and classification `tags` (for targeted GDPR unlearning)
- `location` (e.g. `repo/backend`) and `session_id` when applicable

## Correcting a Note

When the user corrects something, do not just store the new version next to the old one:

1. `recall` the wrong note and take its `provenance[].record_id`.
2. Call `remember(text=<right version>, corrects=<record_id>)`.

The old note then no longer appears in `recall`, at session start or in the vault, for any program. It stays in the history (`recall(include_history=True)`, field `corrected_by`). `undo_correction(episode_id=<id of the correcting note>)` brings it back. Notes the user entered by hand can only be changed in SYNAPSE or Obsidian.

See `references/predicates-and-trust.md` for canonical predicates, trust buckets, and role presets.
