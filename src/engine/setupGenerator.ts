export type TargetOS = 'macos' | 'linux' | 'windows';

export type SetupTab = 'desktop' | 'claude_code' | 'antigravity' | 'github';

export const RELEASE_VERSION = 'v5.0.0';

export const GITHUB_TOPICS = [
  'ai-memory',
  'continual-learning',
  'mcp-server',
  'computational-neuroscience',
  'fastapi',
  'sparse-distributed-representations',
  'machine-unlearning',
] as const;

export interface RepoChecklistItem {
  id: string;
  fileName: string;
  summaryDe: string;
  ready: boolean;
}

export const REPO_CHECKLIST_ITEMS: RepoChecklistItem[] = [
  {
    id: 'gitignore',
    fileName: '.gitignore',
    summaryDe: 'Schützt .venv/, *.db-wal, *.pkl, node_modules/ & .env',
    ready: true,
  },
  {
    id: 'pyproject',
    fileName: 'synapse_cls/pyproject.toml',
    summaryDe: 'synapse-cls v5.0.0 (numpy, pydantic, [api,mcp,semantic,llm,dev], synapse-cls-mcp)',
    ready: true,
  },
  {
    id: 'plugin',
    fileName: 'plugins/synapse-cls/plugin.json',
    summaryDe: 'Antigravity-Plugin-Bundle (synapse-cls-memory) mit Launcher, Rules & Skills',
    ready: true,
  },
  {
    id: 'license',
    fileName: 'LICENSE',
    summaryDe: 'MIT-Lizenz · Copyright (c) 2026 Project-FJP',
    ready: true,
  },
  {
    id: 'readme',
    fileName: 'README.md',
    summaryDe: 'Englische GitHub-Doku für synapse_cls v5.0, FastAPI, FastMCP & Observatory UI',
    ready: true,
  },
];

export const CORE_MCP_TOOLS = [
  { name: 'remember', descDe: 'Episoden & Fakten-Tripel unter Trust-Governance speichern' },
  { name: 'recall', descDe: 'CA3-Pattern-Completion mit Provenance, Verdict & Formatierung' },
  { name: 'recall_formatted', descDe: 'Alias für recall() mit output_format="auto"' },
  { name: 'reconsolidate', descDe: 'Episode labilisieren & direkt aktualisieren' },
  { name: 'unlearn_tag', descDe: 'Deterministisches Cascade-Unlearning + WAL-Checkpoint' },
  { name: 'query_timeline', descDe: 'Zeitfenster- & Orts-Abfrage (TCM)' },
  { name: 'reason_multi_hop', descDe: 'Multi-Hop-Graph & Quantum-Walk-Interferenz' },
  { name: 'list_open_conflicts', descDe: 'Offene Widersprüche inkl. beider Seiten auflisten' },
  { name: 'resolve_memory_conflict', descDe: 'Konflikte governance-geschützt auflösen' },
  { name: 'list_hypotheses', descDe: 'Ausstehende REM-/Schlaf-Hypothesen auflisten' },
  { name: 'review_hypothesis', descDe: 'REM-Hypothesen freigeben oder ablehnen' },
  { name: 'get_audit_log', descDe: 'Unveränderliches Governance-Audit-Log lesen' },
  { name: 'trigger_sleep_consolidation', descDe: 'Interleaved Sleep-Replay-Zyklus starten' },
  { name: 'sync_obsidian_vault', descDe: 'Wissensnotizen atomar in 00_Synapse_Memory/ schreiben' },
  { name: 'get_agent_briefing', descDe: 'Kompaktes Markdown-System-Briefing abrufen' },
  { name: 'export_knowledge_markdown', descDe: 'Vollständigen Wissensgraph als Markdown exportieren' },
  { name: 'set_memory_preset', descDe: 'Memory-Preset zur Laufzeit wechseln' },
  { name: 'get_quantum_status', descDe: 'Semantik-Backend, Phasor & MarginGuard prüfen' },
  { name: 'set_quantum_config', descDe: 'v5.0 Quantum-/Encoder-Flags geschützt setzen' },
] as const;

export function getDefaultRepoPath(os: TargetOS): string {
  switch (os) {
    case 'macos':
      return '/Users/dev/SYNAPSE-CLS-2.01';
    case 'linux':
      return '/home/dev/SYNAPSE-CLS-2.01';
    case 'windows':
      return 'C:\\Users\\dev\\SYNAPSE-CLS-2.01';
  }
}

export function normalizeRepoPath(os: TargetOS, rawPath: string): string {
  const trimmed = rawPath.trim();
  if (!trimmed) {
    return getDefaultRepoPath(os);
  }
  if (os === 'windows') {
    const withBackslashes = trimmed.replace(/\//g, '\\').replace(/\\+$/, '');
    return withBackslashes || getDefaultRepoPath('windows');
  }
  const withForwardSlashes = trimmed.replace(/\\/g, '/').replace(/\/+$/, '');
  return withForwardSlashes || getDefaultRepoPath(os);
}

export function getDefaultDbPath(os: TargetOS = 'linux'): string {
  if (os === 'windows') {
    return '%USERPROFILE%\\.local\\share\\synapse-cls\\synapse.db';
  }
  return '~/.local/share/synapse-cls/synapse.db';
}

export function normalizeDbPath(os: TargetOS, rawDbPath?: string): string {
  const trimmed = (rawDbPath ?? '').trim();
  const fallback = getDefaultDbPath(os);
  if (!trimmed) {
    return fallback;
  }
  if (os === 'windows') {
    const expanded = trimmed.startsWith('~/') || trimmed.startsWith('~\\')
      ? `%USERPROFILE%\\${trimmed.slice(2)}`
      : trimmed;
    return expanded.replace(/\//g, '\\').replace(/\\+$/, '') || fallback;
  }
  return trimmed.replace(/\\/g, '/').replace(/\/+$/, '') || fallback;
}

export function getClaudePaths(os: TargetOS): {
  configPath: string;
  logPath: string;
  pythonBinRel: string;
  venvActivateCmd: string;
} {
  switch (os) {
    case 'macos':
      return {
        configPath: '~/Library/Application Support/Claude/claude_desktop_config.json',
        logPath: '~/Library/Logs/Claude/mcp-server-synapse-cls.log',
        pythonBinRel: '.venv/bin/python',
        venvActivateCmd: 'source .venv/bin/activate',
      };
    case 'linux':
      return {
        configPath: '~/.config/Claude/claude_desktop_config.json',
        logPath: '~/.config/Claude/logs/mcp-server-synapse-cls.log',
        pythonBinRel: '.venv/bin/python',
        venvActivateCmd: 'source .venv/bin/activate',
      };
    case 'windows':
      return {
        configPath: '%APPDATA%\\Claude\\claude_desktop_config.json',
        logPath: '%LOCALAPPDATA%\\Claude\\logs\\mcp-server-synapse-cls.log',
        pythonBinRel: '.venv\\Scripts\\python.exe',
        venvActivateCmd: '.venv\\Scripts\\Activate.ps1',
      };
  }
}

function joinOsPath(os: TargetOS, base: string, rel: string): string {
  const sep = os === 'windows' ? '\\' : '/';
  return `${base}${sep}${rel}`;
}

function quoteIfNeeded(value: string): string {
  return /\s/.test(value) ? `"${value}"` : value;
}

export function buildClaudeDesktopConfig(
  os: TargetOS,
  rawRepoPath: string,
  includeMcpMode: boolean,
  rawDbPath?: string
): string {
  const base = normalizeRepoPath(os, rawRepoPath);
  const { pythonBinRel } = getClaudePaths(os);
  const command = joinOsPath(os, base, pythonBinRel);
  const dbPath = normalizeDbPath(os, rawDbPath);
  const args = includeMcpMode
    ? ['-m', 'synapse_cls', '--mode', 'mcp', '--db-path', dbPath]
    : ['-m', 'synapse_cls', '--db-path', dbPath];

  return JSON.stringify(
    {
      mcpServers: {
        'synapse-cls': {
          command,
          args,
          env: {
            SYNAPSE_DB_PATH: dbPath,
          },
        },
      },
    },
    null,
    2
  );
}

export function buildClaudeCodeCommand(
  os: TargetOS,
  rawRepoPath: string,
  includeMcpMode: boolean,
  rawDbPath?: string
): string {
  const base = normalizeRepoPath(os, rawRepoPath);
  const { pythonBinRel } = getClaudePaths(os);
  const command = quoteIfNeeded(joinOsPath(os, base, pythonBinRel));
  const dbPath = quoteIfNeeded(normalizeDbPath(os, rawDbPath));
  const tail = includeMcpMode ? ' --mode mcp' : '';
  return `claude mcp add synapse-cls -s user -- ${command} -m synapse_cls${tail} --db-path ${dbPath}`;
}

export function buildVenvQuickstartCommands(os: TargetOS): string {
  const { venvActivateCmd } = getClaudePaths(os);
  return [
    'git clone https://github.com/Project-FJP/SYNAPSE-CLS-2.01.git',
    'cd SYNAPSE-CLS-2.01',
    'python3 -m venv .venv',
    venvActivateCmd,
    'pip install -e "./synapse_cls[api,mcp]"',
    'python -m synapse_cls --mode selftest',
  ].join('\n');
}

export function buildAntigravityPluginConfig(
  os: TargetOS,
  rawRepoPath: string,
  rawDbPath?: string
): string {
  const base = normalizeRepoPath(os, rawRepoPath);
  const sep = os === 'windows' ? '\\' : '/';
  const launcherPath = [
    base,
    'plugins',
    'synapse-cls',
    'skills',
    'synapse-ops-and-vault',
    'scripts',
    'launch_mcp.mjs',
  ].join(sep);
  const dbPath = normalizeDbPath(os, rawDbPath);
  return JSON.stringify(
    {
      mcpServers: {
        'synapse-cls-memory': {
          command: 'node',
          args: [launcherPath],
          env: {
            SYNAPSE_DB_PATH: dbPath,
            SYNAPSE_PYTHON_BIN: '',
            SYNAPSE_VAULT_DIR: '',
            // RATIONALE: Matches plugins/synapse-cls/mcp_config.json least-privilege default.
            SYNAPSE_MCP_AGENT_ID: 'claude',
          },
        },
      },
    },
    null,
    2
  );
}

export function buildGitHubPushCommands(): string {
  return [
    'git add .gitignore requirements.txt LICENSE README.md package.json synapse_cls/ plugins/ src/ scripts/ .github/ docker-compose.yml .env.example .stignore.example',
    `git commit -m "release(${RELEASE_VERSION}): modular synapse_cls v5.0 CLI, Antigravity MCP plugin & API/UI alignment"`,
    'git push origin main',
  ].join('\n');
}

export function buildGitHubReleaseNotes(version: string = RELEASE_VERSION): string {
  return [
    `## SYNAPSE-CLS ${version}`,
    '',
    '### Highlights',
    '- **SYNAPSE-CLS v5.0 Package (`synapse_cls/`):** Modular Python 3.12+ engine with SQLite-WAL, cross-process `PRAGMA data_version` RAM sync, 8,192-bit SDR FlyHash/Low-Rank semantic encoding, Unitary Phasor binding, Online MarginGuard, QUBO replay, and Quantum Walk multi-hop reasoning.',
    '- **Unified CLI, FastAPI & FastMCP (`python -m synapse_cls` / `synapse-cls-mcp`):** Supports `--mode api`, `--mode mcp`, and `--mode selftest` with background idle-sleep consolidation, 19 documented MCP tools, 3 resources (incl. `ui://synapse-cls/inspector.html`), and structured error payloads.',
    '- **Antigravity Plugin (`plugins/synapse-cls/`):** Ready-to-use `plugin.json`, portable `launch_mcp.mjs`, `install_plugin.mjs`, governance `rules/AGENTS.md`, and 4 workflow skills.',
    '- **Observatory UI (`src/`):** 6-window desktop & Hermes/Claude shell synchronized directly against `synapse_cls/api/app.py` with v5.0 quantum telemetry and interactive Claude/Antigravity setup generator.',
  ].join('\n');
}
