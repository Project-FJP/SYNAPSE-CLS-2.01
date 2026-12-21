# SYNAPSE-CLS Memory Plugin

Continual hybrid memory plugin connecting AI coding agents to `synapse_cls` v5.0 via FastMCP over stdio.

## Prerequisites

- Python 3.12+ with `synapse-cls[api,mcp]` installed (in `<repo>/.venv`, `~/.local/share/synapse-cls-app/.venv`, or global PATH)
- Node.js 20+ (used by the portable stdio launcher `launch_mcp.mjs` to auto-resolve `.env`, `~`, and platform-specific `.venv` paths)

## Configuration

The launcher loads `~/.config/synapse-cls/.env` without overriding explicit environment variables, expands `~` for `SYNAPSE_*` path variables, and verifies `import synapse_cls, mcp` before starting `python -m synapse_cls --mode mcp`.

Override the Python executable explicitly with `SYNAPSE_PYTHON_BIN=/path/to/python`.
Override privileged MCP tool identity with `SYNAPSE_MCP_AGENT_ID=system_admin` (only in trusted local setups).

## Included Skills

- `synapse-memory-workflow` — Session briefing, recall-first retrieval, and structured memory writes.
- `synapse-conflict-and-hypothesis-review` — Human-in-the-loop triage for open contradictions and REM hypotheses.
- `synapse-ops-and-vault` — Sleep consolidation, Obsidian vault sync, audit log inspection, and portable MCP launcher.
