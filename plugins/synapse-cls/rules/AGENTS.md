# SYNAPSE-CLS Memory Governance Rules

When the `synapse-cls` MCP server is available, follow these rules for all long-term memory interactions:

1. **Recall first at session start**: Before answering architecture, configuration, or historical project questions, call `get_agent_briefing` (or read `synapse://context/briefing`) and `recall` with relevant keywords and symbolic tokens (e.g. `service:api`, `port:8443`).
2. **Respect trust & verdicts**: Always inspect `verdict` (`gesichert`, `wahrscheinlich`, `rekonstruiert/unsicher`) and `provenance`. Treat `UNVERIFIED_CHAT` records as untrusted hints until confirmed.
3. **Structured writes with clear `agent_id`**: Pass an accurate `agent_id` (e.g. `claude` or `hermes`). Include concise `triples` (`subject`, `predicate`, `object`), exact `symbols`, and meaningful `tags` so memories stay searchable and deterministically unlearnable.
4. **Never guess IDs for triage**: Call `list_open_conflicts` before `resolve_memory_conflict`, and call `list_hypotheses` before `review_hypothesis`.
5. **Confirm destructive or privileged operations**: Always obtain explicit user confirmation before calling `unlearn_tag`, `reconsolidate`, `resolve_memory_conflict` (especially `accept_new_reconsolidate` or `keep_existing_quarantine_new`), or `set_quantum_config`.
6. **Handle structured errors cleanly**: If a tool returns `{ error, code, hint }`, follow `hint` and surface governance/permission denials (`GOVERNANCE_DENIED`, `RATE_LIMITED`) clearly to the user instead of retrying blindly.
