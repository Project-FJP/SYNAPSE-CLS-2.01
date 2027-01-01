#!/usr/bin/env node
/**
 * Portable OS-agnostic stdio launcher for the SYNAPSE-CLS FastMCP server.
 * - Loads ~/.config/synapse-cls/.env without overriding explicit env vars
 * - Expands leading '~' for SYNAPSE_* path variables (fixes Windows tilde issues)
 * - Resolves Python/.venv in deterministic order and verifies `synapse_cls` + `mcp`
 * - Never writes diagnostic output to stdout (stdio JSON-RPC stays clean!)
 */
import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
// .../plugins/synapse-cls/skills/synapse-ops-and-vault/scripts -> repo root is 5 levels up
const repoRoot = path.resolve(__dirname, '..', '..', '..', '..', '..');

const PATH_ENV_KEYS = new Set([
  'SYNAPSE_DB_PATH',
  'SYNAPSE_DATA_DIR',
  'SYNAPSE_CONFIG_DIR',
  'SYNAPSE_BACKUP_DIR',
  'SYNAPSE_VAULT_DIR',
  'SYNAPSE_REPO_ROOT',
]);

function expandTilde(value) {
  const trimmed = String(value || '').trim();
  if (!trimmed) return trimmed;
  if (trimmed === '~') return os.homedir();
  if (trimmed.startsWith('~/') || trimmed.startsWith('~\\')) {
    return path.join(os.homedir(), trimmed.slice(2));
  }
  return trimmed;
}

function loadUserEnv() {
  const env = { ...process.env };
  const xdgConfig = (env.XDG_CONFIG_HOME || '').trim() || path.join(os.homedir(), '.config');
  const configDir = expandTilde((env.SYNAPSE_CONFIG_DIR || '').trim()) || path.join(xdgConfig, 'synapse-cls');
  const dotEnvPath = path.join(configDir, '.env');

  try {
    if (fs.existsSync(dotEnvPath)) {
      const raw = fs.readFileSync(dotEnvPath, 'utf8');
      for (const line of raw.split(/\r?\n/)) {
        const trimmed = line.trim();
        if (!trimmed || trimmed.startsWith('#')) continue;
        const eqIdx = trimmed.indexOf('=');
        if (eqIdx <= 0) continue;
        const key = trimmed.slice(0, eqIdx).trim();
        if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(key)) continue;
        let val = trimmed.slice(eqIdx + 1).trim();
        if (
          val.length >= 2 &&
          ((val.startsWith('"') && val.endsWith('"')) || (val.startsWith("'") && val.endsWith("'")))
        ) {
          val = val.slice(1, -1);
        }
        if (!val) continue;
        if (PATH_ENV_KEYS.has(key)) {
          val = expandTilde(val);
        }
        if (!env[key] || !String(env[key]).trim()) {
          env[key] = val;
        }
      }
    }
  } catch (err) {
    process.stderr.write(`[synapse-cls-mcp] Warning reading ${dotEnvPath}: ${err.message}\n`);
  }

  for (const key of PATH_ENV_KEYS) {
    if (env[key] && String(env[key]).trim()) {
      env[key] = expandTilde(env[key]);
    }
  }

  const effectiveRepoRoot = env.SYNAPSE_REPO_ROOT
    ? path.resolve(expandTilde(env.SYNAPSE_REPO_ROOT))
    : repoRoot;
  const effectivePkgRoot = path.join(effectiveRepoRoot, 'synapse_cls');

  if (fs.existsSync(effectivePkgRoot)) {
    env.PYTHONPATH = env.PYTHONPATH
      ? `${effectivePkgRoot}${path.delimiter}${env.PYTHONPATH}`
      : effectivePkgRoot;
  }

  return { env, effectiveRepoRoot };
}

function getCandidatePythons(env, effectiveRepoRoot) {
  const candidates = [];
  if (env.SYNAPSE_PYTHON_BIN && env.SYNAPSE_PYTHON_BIN.trim()) {
    candidates.push({ bin: expandTilde(env.SYNAPSE_PYTHON_BIN), prefixArgs: [] });
  }
  const isWin = process.platform === 'win32';
  const venvSub = isWin ? path.join('.venv', 'Scripts', 'python.exe') : path.join('.venv', 'bin', 'python');
  const xdgData = (env.XDG_DATA_HOME || '').trim() || path.join(os.homedir(), '.local', 'share');

  candidates.push({ bin: path.join(effectiveRepoRoot, venvSub), prefixArgs: [] });
  candidates.push({ bin: path.join(xdgData, 'synapse-cls-app', venvSub), prefixArgs: [] });

  if (isWin) {
    candidates.push({ bin: 'py', prefixArgs: ['-3'] });
    candidates.push({ bin: 'python', prefixArgs: [] });
  } else {
    candidates.push({ bin: 'python3', prefixArgs: [] });
    candidates.push({ bin: 'python', prefixArgs: [] });
  }
  return candidates;
}

/**
 * Checks the modules the server really starts with, in the folder it starts in.
 * A bare `import synapse_cls` also succeeds without the package installed, because Python
 * treats a `synapse_cls/` folder in the working directory as an empty namespace package.
 */
function probeCandidate(candidate, env, cwd) {
  const isAbsolute = path.isAbsolute(candidate.bin);
  if (isAbsolute && !fs.existsSync(candidate.bin)) {
    return false;
  }
  const res = spawnSync(
    candidate.bin,
    [...candidate.prefixArgs, '-c', 'import mcp, synapse_cls.mcp.server'],
    {
      cwd,
      env,
      shell: false,
      stdio: 'ignore',
      timeout: 20000,
      windowsHide: true,
    }
  );
  return res.status === 0;
}

const { env, effectiveRepoRoot } = loadUserEnv();
const candidates = getCandidatePythons(env, effectiveRepoRoot);
const launchCwd = fs.existsSync(effectiveRepoRoot) ? effectiveRepoRoot : process.cwd();
const chosen = candidates.find((c) => probeCandidate(c, env, launchCwd));

if (!chosen) {
  const checked = candidates.map((c) => `  - ${[c.bin, ...c.prefixArgs].join(' ')}`).join('\n');
  const pkgRoot = path.join(effectiveRepoRoot, 'synapse_cls');
  const repoHint = fs.existsSync(pkgRoot)
    ? `Detected repo package at ${pkgRoot}`
    : `Package directory ${pkgRoot} not found — set SYNAPSE_REPO_ROOT to your SYNAPSE-CLS checkout (or install synapse-cls into your venv).`;
  process.stderr.write(
    '[synapse-cls-mcp] Error: Could not find a Python interpreter with `synapse_cls` and `mcp` installed (probe timeout: 20s).\n' +
      `${repoHint}\n` +
      `Checked Python candidates:\n${checked}\n` +
      'Fix: Set SYNAPSE_PYTHON_BIN (and SYNAPSE_REPO_ROOT if installed standalone), or install with:\n' +
      '  pip install -e "./synapse_cls[api,mcp]"\n'
  );
  process.exit(1);
}

const child = spawn(chosen.bin, [...chosen.prefixArgs, '-m', 'synapse_cls', '--mode', 'mcp', ...process.argv.slice(2)], {
  cwd: launchCwd,
  env,
  shell: false,
  stdio: 'inherit',
  windowsHide: true,
});

child.on('error', (err) => {
  process.stderr.write(`[synapse-cls-mcp] Failed to launch MCP server: ${err.message}\n`);
  process.exit(1);
});

child.on('exit', (code, signal) => {
  if (signal) {
    process.kill(process.pid, signal);
    return;
  }
  process.exit(code ?? 0);
});

for (const sig of ['SIGINT', 'SIGTERM']) {
  process.on(sig, () => {
    try {
      child.kill(sig);
    } catch {
      // ignore
    }
  });
}
