# SYNAPSE-CLS Memory Plugin (`synapse-cls-memory`)

Continual hybrid memory plugin connecting Antigravity and compatible MCP hosts to `synapse_cls` v5.0 via FastMCP over stdio.

## Prerequisites

- Python 3.12+ with `synapse-cls[api,mcp]` installed (in `<repo>/.venv`, `~/.local/share/synapse-cls-app/.venv`, or global `PATH`)
- Node.js 20+ (optional, for the portable stdio launcher `launch_mcp.mjs` that auto-resolves `.env`, `~`, and OS-specific `.venv` paths)

## Install into Antigravity (`~/.gemini/config/plugins/synapse-cls/`)

### Automated (cross-platform)

```bash
node plugins/synapse-cls/scripts/install_plugin.mjs
# Optional explicit overrides:
node plugins/synapse-cls/scripts/install_plugin.mjs \
  --db-path ~/.local/share/synapse-cls/synapse.db \
  --python-bin /path/to/.venv/bin/python
```

This copies the plugin bundle into `~/.gemini/config/plugins/synapse-cls/` and rewrites `mcp_config.json` with the absolute launcher path, `SYNAPSE_REPO_ROOT`, and your optional `SYNAPSE_DB_PATH` / `SYNAPSE_PYTHON_BIN`.

### Manual direct-Python setup (without Node.js)

Copy `plugins/synapse-cls/mcp_config.template.json` to `mcp_config.json`, replace `python` with your `.venv` interpreter path (e.g. `.venv/bin/python` or `.venv\Scripts\python.exe`), and set `SYNAPSE_DB_PATH`:

```json
{
  "mcpServers": {
    "synapse-cls-memory": {
      "command": "/absolute/path/to/.venv/bin/python",
      "args": ["-m", "synapse_cls", "--mode", "mcp"],
      "env": {
        "SYNAPSE_DB_PATH": "/absolute/path/to/synapse.db"
      }
    }
  }
}
```

## Use in Claude Code

Claude Code reads `.claude-plugin/plugin.json` and `.mcp.json`. The Antigravity files (`plugin.json`, `mcp_config.json`) stay separate. Node.js is required here, because `.mcp.json` starts the server through `launch_mcp.mjs`.

Load the plugin for one session (all platforms, run from the repo root):

```bash
claude --plugin-dir plugins/synapse-cls
```

Or link it once so that every session loads it (macOS/Linux):

```bash
mkdir -p ~/.claude/skills
ln -s "$PWD/plugins/synapse-cls" ~/.claude/skills/synapse-cls
```

Check the result with `/mcp`: `synapse-cls-memory` should be connected.

- `.mcp.json` only pins `SYNAPSE_MCP_AGENT_ID="claude"`. Put your own paths into `~/.config/synapse-cls/.env`.
- If you copy the plugin instead of linking it, set `SYNAPSE_REPO_ROOT` in that `.env` file. Otherwise the launcher cannot find the checkout.
- Use either this plugin or the Claude Code command from *Integrationen* in the Observatory. With both, Claude Code starts the server twice.
- Claude Code does not load `rules/AGENTS.md` from a plugin. Copy the rules into your `CLAUDE.md` if they should always apply.

## Configuration

The launcher loads `~/.config/synapse-cls/.env` without overriding explicit environment variables, expands leading `~` for `SYNAPSE_*` path variables, checks `SYNAPSE_REPO_ROOT`, and verifies `import mcp, synapse_cls.mcp.server` before starting `python -m synapse_cls --mode mcp`.

- `SYNAPSE_DB_PATH`: SQLite WAL database path (empty string keeps `.env` / XDG default `~/.local/share/synapse-cls/synapse.db`).
- `SYNAPSE_PYTHON_BIN`: Optional explicit path to Python interpreter with `synapse_cls` and `mcp` installed.
- `SYNAPSE_MCP_AGENT_ID`: Pinned agent identity for mutating MCP tools. Defaults to `"claude"` (seeded least-privilege worker: `VERIFIED_AGENT`, `can_write=1`, allowed to call `remember`, `trigger_sleep_consolidation`, and `sync_obsidian_vault`; **denied** `unlearn_tag`, `reconsolidate`, `set_memory_preset`, and `set_quantum_config`). For trusted local admin workflows only, override to `"system_admin"` (or a custom privileged policy) in your host `mcp_config.json`.
- `SYNAPSE_VAULT_DIR`: Optional Obsidian vault root for `sync_obsidian_vault` (kept empty by default in `mcp_config.json` to avoid machine-specific paths).

## Included Rules, Skills & Resources

- **Rules**: `rules/AGENTS.md` (plain Markdown, no frontmatter — always active in Antigravity when plugin is enabled).
- **Skills**:
  - `synapse-memory` — Complete practical guide (session start briefing, episode tagging, multi-hop reasoning, trust governance, safe unlearning).
  - `synapse-memory-workflow` — Concise recall-first workflow + `references/predicates-and-trust.md`.
  - `synapse-conflict-and-hypothesis-review` — Human-in-the-loop triage for open contradictions and REM hypotheses.
  - `synapse-ops-and-vault` — Sleep consolidation, Obsidian vault sync, audit log inspection, and portable MCP launcher.
- **MCP Resources**:
  - `synapse://context/briefing` (`text/markdown`)
  - `synapse://context/health` (`application/json`)
  - `ui://synapse-cls/inspector.html` (`text/html;profile=mcp-app`) — read-only side-pane memory inspector.
