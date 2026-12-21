---
name: synapse-conflict-and-hypothesis-review
description: Use when triaging open SYNAPSE-CLS memory contradictions or reviewing sleep-consolidated REM hypotheses.
---

# Conflict & Hypothesis Review

## Reviewing Open Contradictions

1. Always call `list_open_conflicts(limit=25)` first to get exact `conflict_id`s, `conflict_reason`, and both sides (`new_*` and `existing_*` triples/trust buckets).
2. Summarize each contradiction clearly for the user: existing value (trust level, source) vs. new value (trust level, agent).
3. Ask the user which decision to take:
   - `keep_existing_quarantine_new`: reject the new trace and quarantine it (also trains MarginGuard negatively if enabled).
   - `accept_new_reconsolidate`: update the target record with the new or user-confirmed triples.
   - `keep_both_separate`: preserve both statements as separate context-scoped facts.
4. Only after user confirmation, call `resolve_memory_conflict(agent_id, conflict_id, decision, confirmed_triples?)`.

## Reviewing Sleep/REM Hypotheses

1. Call `list_hypotheses(status="hypothesis", limit=25)` to obtain exact `triple_id`s.
2. Present the subject, predicate, object, provenance, and confidence for each pending hypothesis.
3. Ask the user which hypotheses to promote (`approve=True`) or reject (`approve=False`).
4. Call `review_hypothesis(agent_id, triple_id, approve)` for each confirmed item.
