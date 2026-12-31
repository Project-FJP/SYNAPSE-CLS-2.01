import test from 'node:test';
import assert from 'node:assert/strict';
import plugin from '../../plugins/synapse-cls/plugin.json' with { type: 'json' };
import {
  buildAntigravityPluginConfig,
  buildClaudeCodeCommand,
  buildClaudeDesktopConfig,
  buildGitHubReleaseNotes,
  buildVenvQuickstartCommands,
  CORE_MCP_TOOLS,
  getClaudePaths,
  GITHUB_TOPICS,
  normalizeRepoPath,
  RELEASE_VERSION,
  REPOSITORY_URL,
} from './setupGenerator.ts';

test('normalizeRepoPath strips trailing separators and normalizes OS slashes', () => {
  assert.equal(normalizeRepoPath('macos', '/Users/alice/SYNAPSE-CLS///'), '/Users/alice/SYNAPSE-CLS');
  assert.equal(
    normalizeRepoPath('windows', 'C:/Users/alice/SYNAPSE-CLS/'),
    'C:\\Users\\alice\\SYNAPSE-CLS'
  );
  assert.equal(normalizeRepoPath('linux', ''), '/home/dev/synapse-cls');
});

test('buildClaudeDesktopConfig emits valid JSON pointing to python -m synapse_cls with OS-aware SYNAPSE_DB_PATH', () => {
  const winJson = buildClaudeDesktopConfig('windows', 'C:\\dev\\SYNAPSE-CLS\\', true);
  const parsedWin = JSON.parse(winJson) as {
    mcpServers: {
      'synapse-cls': { command: string; args: string[]; env?: Record<string, string> };
    };
  };
  assert.equal(parsedWin.mcpServers['synapse-cls'].command, 'C:\\dev\\SYNAPSE-CLS\\.venv\\Scripts\\python.exe');
  assert.deepEqual(parsedWin.mcpServers['synapse-cls'].args, [
    '-m',
    'synapse_cls',
    '--mode',
    'mcp',
    '--db-path',
    'C:\\Users\\Administrator\\.local\\share\\synapse-cls\\synapse.db',
  ]);
  assert.equal(
    parsedWin.mcpServers['synapse-cls'].env?.SYNAPSE_DB_PATH,
    'C:\\Users\\Administrator\\.local\\share\\synapse-cls\\synapse.db'
  );
  assert.equal(parsedWin.mcpServers['synapse-cls'].env?.SYNAPSE_MCP_AGENT_ID, 'claude');

  const macCustom = buildClaudeDesktopConfig('macos', '/Users/dev/SYNAPSE-CLS', false, '/data/custom/synapse.db');
  const parsedMac = JSON.parse(macCustom) as {
    mcpServers: { 'synapse-cls': { command: string; args: string[]; env?: Record<string, string> } };
  };
  assert.equal(parsedMac.mcpServers['synapse-cls'].command, '/Users/dev/SYNAPSE-CLS/.venv/bin/python');
  assert.deepEqual(parsedMac.mcpServers['synapse-cls'].args, [
    '-m',
    'synapse_cls',
    '--db-path',
    '/data/custom/synapse.db',
  ]);
});

test('buildClaudeCodeCommand formats -m synapse_cls CLI command and quotes paths containing spaces', () => {
  const cmd = buildClaudeCodeCommand(
    'macos',
    '/Users/My Name/SYNAPSE-CLS',
    true,
    '/Users/My Name/.local/share/synapse-cls/synapse.db'
  );
  assert.equal(
    cmd,
    'claude mcp add synapse-cls -s user -- "/Users/My Name/SYNAPSE-CLS/.venv/bin/python" -m synapse_cls --mode mcp --db-path "/Users/My Name/.local/share/synapse-cls/synapse.db"'
  );

  const cmdDefaultDb = buildClaudeCodeCommand('linux', '/opt/synapse', false);
  assert.equal(
    cmdDefaultDb,
    'claude mcp add synapse-cls -s user -- /opt/synapse/.venv/bin/python -m synapse_cls --db-path ~/.local/share/synapse-cls/synapse.db'
  );
});

test('getClaudePaths, quickstart commands, Antigravity plugin config, and MCP tool list reflect the release', () => {
  assert.equal(RELEASE_VERSION, `v${plugin.version}`);
  assert.equal(REPOSITORY_URL, plugin.repository);
  assert.equal(getClaudePaths('windows').configPath, '%APPDATA%\\Claude\\claude_desktop_config.json');
  assert.ok(GITHUB_TOPICS.includes('mcp-server'));
  assert.equal(CORE_MCP_TOOLS.length, 23);
  assert.ok(CORE_MCP_TOOLS.some((t) => t.name === 'list_open_conflicts'));
  assert.ok(CORE_MCP_TOOLS.some((t) => t.name === 'list_hypotheses'));
  assert.ok(CORE_MCP_TOOLS.some((t) => t.name === 'sync_obsidian_vault'));
  assert.ok(CORE_MCP_TOOLS.some((t) => t.name === 'record_action_outcome'));
  assert.ok(CORE_MCP_TOOLS.some((t) => t.name === 'suggest_action_policies'));
  assert.ok(CORE_MCP_TOOLS.some((t) => t.name === 'sync_agent_markdown'));
  assert.ok(CORE_MCP_TOOLS.some((t) => t.name === 'list_bridge_status'));

  const ag = JSON.parse(buildAntigravityPluginConfig('windows', 'C:/dev/SYNAPSE')) as {
    mcpServers: {
      'synapse-cls-memory': {
        command: string;
        args: string[];
        env: {
          SYNAPSE_DB_PATH: string;
          SYNAPSE_PYTHON_BIN: string;
          SYNAPSE_VAULT_DIR: string;
          SYNAPSE_MCP_AGENT_ID: string;
        };
      };
    };
  };
  assert.equal(ag.mcpServers['synapse-cls-memory'].command, 'node');
  assert.match(ag.mcpServers['synapse-cls-memory'].args[0], /launch_mcp\.mjs$/);
  assert.equal(
    ag.mcpServers['synapse-cls-memory'].env.SYNAPSE_DB_PATH,
    'C:\\Users\\Administrator\\.local\\share\\synapse-cls\\synapse.db'
  );
  assert.equal(ag.mcpServers['synapse-cls-memory'].env.SYNAPSE_PYTHON_BIN, '');
  assert.equal(ag.mcpServers['synapse-cls-memory'].env.SYNAPSE_VAULT_DIR, '');
  assert.equal(ag.mcpServers['synapse-cls-memory'].env.SYNAPSE_MCP_AGENT_ID, 'claude');

  const quickstart = buildVenvQuickstartCommands('linux');
  assert.match(quickstart, /pip install -e "\.\/synapse_cls\[api,mcp\]"/);
  assert.match(quickstart, /python -m synapse_cls --mode selftest/);

  const notes = buildGitHubReleaseNotes();
  assert.ok(notes.includes(`SYNAPSE-CLS ${RELEASE_VERSION}`));
  assert.match(notes, /23 documented MCP tools/);
});
