import { execFile, spawnSync } from 'node:child_process';
import fsSync from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { promisify } from 'node:util';

const execFileAsync = promisify(execFile);

export interface PythonRuntimeInfo {
  available: boolean;
  command: string;
  baseArgs: string[];
  bin: string | null;
  version: string | null;
  modules: {
    synapse_cls: boolean;
    fastapi: boolean;
    mcp: boolean;
  };
}

export function expandHomePath(raw: string): string {
  const trimmed = (raw || '').trim();
  if (!trimmed) return trimmed;
  if (trimmed === '~') return os.homedir();
  if (trimmed.startsWith('~/') || trimmed.startsWith('~\\')) {
    return path.join(os.homedir(), trimmed.slice(2));
  }
  return trimmed;
}

export function readUserDotEnv(configDir: string): Record<string, string> {
  const envFromFile: Record<string, string> = {};
  const dotEnvPath = path.join(configDir, '.env');
  try {
    if (fsSync.existsSync(dotEnvPath)) {
      const raw = fsSync.readFileSync(dotEnvPath, 'utf8');
      for (const line of raw.split(/\r?\n/)) {
        const trimmed = line.trim();
        if (!trimmed || trimmed.startsWith('#')) continue;
        const eqIdx = trimmed.indexOf('=');
        if (eqIdx <= 0) continue;
        const key = trimmed.slice(0, eqIdx).trim();
        const val = trimmed.slice(eqIdx + 1).trim().replace(/^["']|["']$/g, '');
        if (key.startsWith('SYNAPSE_') && val) {
          envFromFile[key] = val;
        }
      }
    }
  } catch {
    // ignore unreadable user .env file
  }
  return envFromFile;
}

export function getSynapseConfigDir(): string {
  const home = os.homedir();
  const xdgConfig = (process.env.XDG_CONFIG_HOME || '').trim() || path.join(home, '.config');
  const rawCfg = (process.env.SYNAPSE_CONFIG_DIR || '').trim();
  return rawCfg ? expandHomePath(rawCfg) : path.join(xdgConfig, 'synapse-cls');
}

export function resolveUnifiedSynapseEnv(): Record<string, string> {
  const home = os.homedir();
  const xdgData = (process.env.XDG_DATA_HOME || '').trim() || path.join(home, '.local', 'share');

  const configDir = getSynapseConfigDir();
  const envFromFile = readUserDotEnv(configDir);

  const rawDataDir = (process.env.SYNAPSE_DATA_DIR || envFromFile.SYNAPSE_DATA_DIR || '').trim();
  const dataDir = rawDataDir ? expandHomePath(rawDataDir) : path.join(xdgData, 'synapse-cls');

  const rawDbPath = (process.env.SYNAPSE_DB_PATH || envFromFile.SYNAPSE_DB_PATH || '').trim();
  const dbPath = rawDbPath ? expandHomePath(rawDbPath) : path.join(dataDir, 'synapse.db');

  const rawBackupDir = (process.env.SYNAPSE_BACKUP_DIR || envFromFile.SYNAPSE_BACKUP_DIR || '').trim();
  const backupDir = rawBackupDir ? expandHomePath(rawBackupDir) : path.join(dataDir, 'backups');

  const rawVaultDir = (process.env.SYNAPSE_VAULT_DIR || envFromFile.SYNAPSE_VAULT_DIR || '').trim();
  const vaultDir = rawVaultDir ? expandHomePath(rawVaultDir) : path.join(dataDir, 'vault');

  return {
    SYNAPSE_CONFIG_DIR: configDir,
    SYNAPSE_DATA_DIR: dataDir,
    SYNAPSE_DB_PATH: dbPath,
    SYNAPSE_BACKUP_DIR: backupDir,
    SYNAPSE_VAULT_DIR: vaultDir,
  };
}

function buildPythonProbePlan(workspaceDir?: string): {
  candidates: Array<{ command: string; baseArgs: string[]; requireExists?: boolean }>;
  probeEnv: NodeJS.ProcessEnv;
} {
  const configDir = getSynapseConfigDir();
  const envFromFile = readUserDotEnv(configDir);
  const candidates: Array<{ command: string; baseArgs: string[]; requireExists?: boolean }> = [];

  const configuredBin = (process.env.SYNAPSE_PYTHON_BIN || envFromFile.SYNAPSE_PYTHON_BIN || '').trim();
  if (configuredBin) {
    candidates.push({ command: expandHomePath(configuredBin), baseArgs: [] });
  }

  const venvSubPath =
    process.platform === 'win32'
      ? path.join('.venv', 'Scripts', 'python.exe')
      : path.join('.venv', 'bin', 'python');

  if (workspaceDir) {
    candidates.push({ command: path.join(path.resolve(workspaceDir), venvSubPath), baseArgs: [], requireExists: true });
  }
  candidates.push({
    command: path.join(os.homedir(), '.local', 'share', 'synapse-cls-app', venvSubPath),
    baseArgs: [],
    requireExists: true,
  });

  if (process.platform === 'win32') {
    candidates.push({ command: 'py', baseArgs: ['-3'] });
    candidates.push({ command: 'python', baseArgs: [] });
    candidates.push({ command: 'python3', baseArgs: [] });
  } else {
    candidates.push({ command: 'python3', baseArgs: [] });
    candidates.push({ command: 'python', baseArgs: [] });
  }

  const synapsePkgRoot = workspaceDir ? path.resolve(workspaceDir, 'synapse_cls') : '';
  const probeEnv = synapsePkgRoot
    ? {
        ...process.env,
        PYTHONPATH: process.env.PYTHONPATH
          ? `${synapsePkgRoot}${path.delimiter}${process.env.PYTHONPATH}`
          : synapsePkgRoot,
      }
    : process.env;

  return { candidates, probeEnv };
}

const MOD_PROBE_SCRIPT =
  'import importlib.util, json; print(json.dumps({m: importlib.util.find_spec(m) is not None for m in ("synapse_cls","fastapi","mcp")}))';

export function resolvePythonRuntime(workspaceDir?: string): PythonRuntimeInfo {
  const { candidates, probeEnv } = buildPythonProbePlan(workspaceDir);

  for (const cand of candidates) {
    if (cand.requireExists && !fsSync.existsSync(cand.command)) continue;
    try {
      const verRes = spawnSync(cand.command, [...cand.baseArgs, '--version'], {
        shell: false,
        timeout: 1500,
        encoding: 'utf8',
        windowsHide: true,
      });
      if (verRes.status !== 0) continue;

      const version = (verRes.stdout || verRes.stderr || '').trim() || null;
      const modules = { synapse_cls: false, fastapi: false, mcp: false };
      try {
        const modRes = spawnSync(cand.command, [...cand.baseArgs, '-c', MOD_PROBE_SCRIPT], {
          shell: false,
          timeout: 2000,
          encoding: 'utf8',
          env: probeEnv,
          windowsHide: true,
        });
        if (modRes.status === 0 && modRes.stdout) {
          const parsed = JSON.parse(modRes.stdout.trim()) as Partial<typeof modules>;
          modules.synapse_cls = Boolean(parsed.synapse_cls);
          modules.fastapi = Boolean(parsed.fastapi);
          modules.mcp = Boolean(parsed.mcp);
        }
      } catch {
        // leave module flags false if probe fails
      }

      return {
        available: true,
        command: cand.command,
        baseArgs: cand.baseArgs,
        bin: cand.baseArgs.length > 0 ? `${cand.command} ${cand.baseArgs.join(' ')}` : cand.command,
        version,
        modules,
      };
    } catch {
      // try next candidate
    }
  }

  const fallbackBin = process.platform === 'win32' ? 'python' : 'python3';
  return {
    available: false,
    command: fallbackBin,
    baseArgs: [],
    bin: null,
    version: null,
    modules: { synapse_cls: false, fastapi: false, mcp: false },
  };
}

const RUNTIME_CACHE_TTL_MS = 30_000;
const runtimeCache = new Map<string, { info: PythonRuntimeInfo; expiresAt: number }>();

export async function resolvePythonRuntimeAsync(workspaceDir?: string, forceRefresh = false): Promise<PythonRuntimeInfo> {
  const configuredBin = (process.env.SYNAPSE_PYTHON_BIN || '').trim();
  const cacheKey = `${workspaceDir ? path.resolve(workspaceDir) : ''}|${configuredBin}`;
  if (!forceRefresh) {
    const cached = runtimeCache.get(cacheKey);
    if (cached && cached.expiresAt > Date.now()) {
      return cached.info;
    }
  }

  const { candidates, probeEnv } = buildPythonProbePlan(workspaceDir);
  for (const cand of candidates) {
    if (cand.requireExists && !fsSync.existsSync(cand.command)) continue;
    try {
      const verRes = await execFileAsync(cand.command, [...cand.baseArgs, '--version'], {
        timeout: 1500,
        encoding: 'utf8',
        windowsHide: true,
      });
      const version = (verRes.stdout || verRes.stderr || '').trim() || null;
      const modules = { synapse_cls: false, fastapi: false, mcp: false };
      try {
        const modRes = await execFileAsync(cand.command, [...cand.baseArgs, '-c', MOD_PROBE_SCRIPT], {
          timeout: 2000,
          encoding: 'utf8',
          env: probeEnv,
          windowsHide: true,
        });
        if (modRes.stdout) {
          const parsed = JSON.parse(modRes.stdout.trim()) as Partial<typeof modules>;
          modules.synapse_cls = Boolean(parsed.synapse_cls);
          modules.fastapi = Boolean(parsed.fastapi);
          modules.mcp = Boolean(parsed.mcp);
        }
      } catch {
        // leave module flags false if probe fails
      }

      const info: PythonRuntimeInfo = {
        available: true,
        command: cand.command,
        baseArgs: cand.baseArgs,
        bin: cand.baseArgs.length > 0 ? `${cand.command} ${cand.baseArgs.join(' ')}` : cand.command,
        version,
        modules,
      };
      runtimeCache.set(cacheKey, { info, expiresAt: Date.now() + RUNTIME_CACHE_TTL_MS });
      return info;
    } catch {
      // try next candidate
    }
  }

  const fallbackBin = process.platform === 'win32' ? 'python' : 'python3';
  const fallback: PythonRuntimeInfo = {
    available: false,
    command: fallbackBin,
    baseArgs: [],
    bin: null,
    version: null,
    modules: { synapse_cls: false, fastapi: false, mcp: false },
  };
  runtimeCache.set(cacheKey, { info: fallback, expiresAt: Date.now() + 5_000 });
  return fallback;
}

export function getProcessPreflightError(profileId: string, py: PythonRuntimeInfo): string | null {
  if (profileId !== 'synapse-api-server' && profileId !== 'python-core-selftest') {
    return null;
  }
  if (!py.available) {
    return (
      'Kein Python-Interpreter gefunden (.venv, SYNAPSE_PYTHON_BIN oder PATH). ' +
      'Einrichten mit: python3 -m venv .venv && pip install -e "./synapse_cls[api,mcp]"'
    );
  }
  const missing: string[] = [];
  if (!py.modules.synapse_cls) missing.push('synapse_cls');
  if (profileId === 'synapse-api-server' && !py.modules.fastapi) missing.push('fastapi');
  if (missing.length > 0) {
    return (
      `Python gefunden (${py.bin ?? py.command}), aber Pakete fehlen: ${missing.join(', ')}. ` +
      'Installieren mit: pip install -e "./synapse_cls[api,mcp]"'
    );
  }
  return null;
}
