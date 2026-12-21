#!/usr/bin/env node
/**
 * Installs the SYNAPSE-CLS MCP plugin bundle into ~/.gemini/config/plugins/synapse-cls/.
 * Usage:
 *   node plugins/synapse-cls/scripts/install_plugin.mjs [--target <dir>] [--db-path <path>] [--python-bin <path>]
 */
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const pluginRoot = path.resolve(__dirname, '..');
const repoRoot = path.resolve(pluginRoot, '..', '..');

const args = process.argv.slice(2);
function getFlag(flag) {
  const idx = args.indexOf(flag);
  if (idx >= 0 && idx + 1 < args.length) return args[idx + 1];
  const inline = args.find((a) => a.startsWith(`${flag}=`));
  return inline ? inline.slice(flag.length + 1) : null;
}

const targetDir = path.resolve(
  getFlag('--target') || path.join(os.homedir(), '.gemini', 'config', 'plugins', 'synapse-cls')
);
const dbPath = getFlag('--db-path');
const pythonBin = getFlag('--python-bin');

fs.mkdirSync(path.dirname(targetDir), { recursive: true });
fs.cpSync(pluginRoot, targetDir, { recursive: true, force: true });

const mcpConfigPath = path.join(targetDir, 'mcp_config.json');
const mcpConfig = JSON.parse(fs.readFileSync(mcpConfigPath, 'utf8'));
const serverCfg = mcpConfig.mcpServers?.['synapse-cls-memory'];
if (serverCfg) {
  const launcherPath = path.join(targetDir, 'skills', 'synapse-ops-and-vault', 'scripts', 'launch_mcp.mjs');
  serverCfg.command = 'node';
  serverCfg.args = [launcherPath];
  serverCfg.env = {
    ...(serverCfg.env || {}),
    SYNAPSE_REPO_ROOT: repoRoot,
    SYNAPSE_DB_PATH: dbPath ?? serverCfg.env?.SYNAPSE_DB_PATH ?? '',
    SYNAPSE_PYTHON_BIN: pythonBin ?? serverCfg.env?.SYNAPSE_PYTHON_BIN ?? '',
  };
  fs.writeFileSync(mcpConfigPath, `${JSON.stringify(mcpConfig, null, 2)}\n`, 'utf8');
}

process.stdout.write(`Installed SYNAPSE-CLS plugin to ${targetDir}\n`);
process.stdout.write(`Updated ${mcpConfigPath} (server key: synapse-cls-memory)\n`);
