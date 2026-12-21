# SYNAPSE-CLS Memory Governance Rules

When the `synapse-cls-memory` MCP server is available, follow these rules for all long-term memory interactions:

1. **Recall before answering**: At session start and before answering architecture, configuration, or historical project questions, call `get_agent_briefing` (or read `synapse://context/briefing`) and `recall` with relevant keywords and exact symbolic tokens (e.g. `service:api`, `port:8443`).
2. **Remember durable insights**: After discovering or confirming important facts, decisions, endpoints, or root causes, store them with `remember` using an accurate `agent_id` (e.g. `claude`, `hermes`), concise `triples` (`subject`, `predicate`, `object`), exact `symbols`, and clear `tags` for deterministic unlearning.
3. **Resolve contradictions explicitly**: When new facts contradict stored memory, never overwrite silently. Inspect conflicts with `list_open_conflicts`, explain both sides to the user, and use `resolve_memory_conflict` (or `reconsolidate` for direct authorized episode updates) only after confirmation.
4. **Respect trust & verdicts**: Always inspect `verdict` (`gesichert`, `wahrscheinlich`, `rekonstruiert/unsicher`) and `provenance`. Treat `UNVERIFIED_CHAT` records as untrusted hints until corroborated.
5. **Never guess IDs for triage**: Call `list_open_conflicts` before `resolve_memory_conflict`, and call `list_hypotheses` before `review_hypothesis`.
6. **Confirm destructive or privileged operations**: Always obtain explicit user confirmation before calling `unlearn_tag`, `reconsolidate`, `resolve_memory_conflict`, or `set_quantum_config`.
7. **Handle structured errors cleanly**: If a tool returns `{ error, code, hint }`, follow `hint` and surface `GOVERNANCE_DENIED`, `RATE_LIMITED`, `VALIDATION_ERROR`, or `NOT_FOUND` clearly to the user instead of retrying blindly.
