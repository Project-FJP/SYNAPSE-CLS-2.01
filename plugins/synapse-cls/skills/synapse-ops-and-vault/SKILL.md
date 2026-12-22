---
name: synapse-ops-and-vault
description: Use for SYNAPSE-CLS health checks, sleep consolidation, Obsidian vault sync, audit log inspection, GDPR tag unlearning, or quantum config tuning.
---

# SYNAPSE Ops & Vault Maintenance

## Health & Telemetry

- Read `synapse://context/health` for a quick JSON snapshot of DB path, preset, backend, counts, and open conflicts.
- Call `get_quantum_status()` to inspect Low-Rank compression, Unitary Phasor status, MarginGuard readiness, and active flags.
- Call `get_audit_log(limit=50, operation=...)` to inspect recent governance denials, writes, reconsolidations, and unlearning certificates.

## Sleep Consolidation & Vault Sync

- Call `trigger_sleep_consolidation(agent_id?, batch_size=16, cycles=1)` to promote recent episodes into semantic nodes/edges and procedural policies (requires an authorized non-quarantined writer agent or host-pinned `SYNAPSE_MCP_AGENT_ID`).
- Call `sync_obsidian_vault(agent_id?, vault_dir=...)` to atomically write `00_Live_Briefing.md`, `01_Knowledge_Overview.md`, and concept notes into `<vault_dir>/00_Synapse_Memory/` within the configured vault allowlist (requires an authorized writer agent or `SYNAPSE_MCP_AGENT_ID`).
- Call `export_knowledge_markdown(max_chars=8000)` if the user wants raw Markdown inline without writing files.

## Destructive & Admin Operations (Require Confirmation)

- `unlearn_tag(agent_id?, tag)`: permanently cascade-deletes all episodes and derived artifacts matching `tag` with a WAL `TRUNCATE` checkpoint. Confirm the exact tag with the user first.
- `set_memory_preset(preset_name, agent_id?, ...)` & `set_quantum_config(agent_id?, ...)`: require a privileged `agent_id` (`SYSTEM_UI` or `TRUSTED_INTERNAL`) or host-pinned `SYNAPSE_MCP_AGENT_ID`. Confirm changes before executing.
