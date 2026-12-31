import crypto from 'node:crypto';
import { spawn, type ChildProcess } from 'node:child_process';
import fs from 'node:fs/promises';
import fsSync from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import express, { type Request, type Response, type Router } from 'express';
import { DEFAULT_OBSERVATORY_SETTINGS, validateObservatorySettings } from '../core/settingsValidator.ts';
import type { ObservatorySettings } from '../core/types.ts';
import { isDeniedWorkspacePath, resolveConfinedPath } from './pathGuard.ts';
import {
  expandHomePath,
  getProcessPreflightError,
  getSynapseConfigDir,
  readUserDotEnv,
  resolvePythonRuntime,
  resolvePythonRuntimeAsync,
  resolveUnifiedSynapseEnv,
  type PythonRuntimeInfo,
} from './pythonRuntime.ts';

export {
  expandHomePath,
  getProcessPreflightError,
  resolvePythonRuntime,
  resolvePythonRuntimeAsync,
  resolveUnifiedSynapseEnv,
  type PythonRuntimeInfo,
};

export type LogLevel = 'INFO' | 'WARN' | 'ERROR' | 'DEBUG';

export interface StructuredLogEntry {
  id: string;
  timestamp: string;
  level: LogLevel;
  source: string;
  message: string;
  details?: string;
}

export interface ProcessProfileDef {
  id: string;
  name: string;
  description: string;
  command: string;
  args: string[];
  env?: Record<string, string>;
  adapter: 'core' | 'hermes' | 'claude';
  oneShot?: boolean;
  shutdownUrl?: string;
  isSimulator?: boolean;
}

export interface ManagedProcessInfo {
  id: string;
  name: string;
  description: string;
  adapter: 'core' | 'hermes' | 'claude';
  status: 'stopped' | 'running' | 'completed' | 'error';
  pid: number | null;
  startedAt: string | null;
  uptimeSec: number;
  exitCode: number | null;
  restartCount: number;
  lastError: string | null;
  outputTail: string[];
}

export interface OsBridgeOptions {
  workspaceDir: string;
  dataDir: string;
  profiles?: ProcessProfileDef[];
  authToken?: string;
  allowNonLoopback?: boolean;
}

export interface OsBridgeHandle {
  router: Router;
  shutdownAll: () => Promise<void>;
  getDataDir: () => string;
}

function isLoopbackHostname(rawHost: string): boolean {
  const lower = rawHost.trim().toLowerCase();
  if (!lower) return false;
  if (lower.startsWith('[')) {
    const endBracket = lower.indexOf(']');
    const ipv6 = endBracket >= 0 ? lower.slice(0, endBracket + 1) : lower;
    return ipv6 === '[::1]';
  }
  const colonCount = (lower.match(/:/g) || []).length;
  if (colonCount > 1) {
    return lower === '::1';
  }
  const hostOnly = colonCount === 1 ? lower.slice(0, lower.indexOf(':')) : lower;
  return hostOnly === '127.0.0.1' || hostOnly === 'localhost' || hostOnly === '::1';
}

function timingSafeTokenMatch(expected: string, provided: string | undefined): boolean {
  if (!provided) return false;
  const expectedBuf = Buffer.from(expected, 'utf8');
  const providedBuf = Buffer.from(provided, 'utf8');
  if (expectedBuf.length !== providedBuf.length) return false;
  return crypto.timingSafeEqual(expectedBuf, providedBuf);
}

async function ensureDir(dirPath: string): Promise<void> {
  await fs.mkdir(dirPath, { recursive: true });
}

async function atomicWriteJson(filePath: string, data: unknown): Promise<void> {
  await ensureDir(path.dirname(filePath));
  const tmpPath = `${filePath}.${process.pid}.${Date.now()}.tmp`;
  await fs.writeFile(tmpPath, JSON.stringify(data, null, 2), 'utf8');
  await fs.rename(tmpPath, filePath);
}

async function readJsonOrDefault<T>(filePath: string, fallback: T): Promise<T> {
  try {
    const raw = await fs.readFile(filePath, 'utf8');
    return JSON.parse(raw) as T;
  } catch {
    return fallback;
  }
}

function isLoopbackUrl(rawUrl: string): boolean {
  try {
    const parsed = new URL(rawUrl);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return false;
    const host = parsed.hostname.toLowerCase();
    return host === '127.0.0.1' || host === '::1' || host === '[::1]' || host === 'localhost';
  } catch {
    return false;
  }
}

function readApiToken(): string | null {
  const dotEnv = readUserDotEnv(getSynapseConfigDir());
  return (process.env.SYNAPSE_API_TOKEN || dotEnv.SYNAPSE_API_TOKEN || '').trim() || null;
}

export function createDefaultProfiles(workspaceDir: string): ProcessProfileDef[] {
  const workerScript = path.resolve(workspaceDir, 'scripts', 'synapse-worker.mjs');
  const synapsePkgRoot = path.resolve(workspaceDir, 'synapse_cls');
  const py = resolvePythonRuntime(workspaceDir);
  const unifiedEnv = resolveUnifiedSynapseEnv();
  const dotEnv = readUserDotEnv(unifiedEnv.SYNAPSE_CONFIG_DIR);
  const apiHost = (process.env.SYNAPSE_HOST || dotEnv.SYNAPSE_HOST || '127.0.0.1').trim() || '127.0.0.1';
  const apiPort = (process.env.SYNAPSE_PORT || dotEnv.SYNAPSE_PORT || '8000').trim() || '8000';
  const apiToken = (process.env.SYNAPSE_API_TOKEN || dotEnv.SYNAPSE_API_TOKEN || '').trim();
  const pythonEnv: Record<string, string> = {
    ...unifiedEnv,
    PYTHONPATH: process.env.PYTHONPATH
      ? `${synapsePkgRoot}${path.delimiter}${process.env.PYTHONPATH}`
      : synapsePkgRoot,
  };
  const apiServerEnv: Record<string, string> = apiToken
    ? { ...pythonEnv, SYNAPSE_API_TOKEN: apiToken }
    : pythonEnv;

  return [
    {
      id: 'synapse-api-server',
      name: 'SYNAPSE FastAPI Server (Python)',
      description: `Lokaler Python-Speicherkern & REST-API auf http://${apiHost}:${apiPort}`,
      command: py.command,
      args: [...py.baseArgs, '-m', 'synapse_cls', '--mode', 'api', '--host', apiHost, '--port', apiPort],
      env: apiServerEnv,
      adapter: 'core',
      shutdownUrl: `http://127.0.0.1:${apiPort}/api/shutdown`,
    },
    {
      id: 'python-core-selftest',
      name: 'Python Core Engine Check (synapse_cls)',
      description: 'Einmaliger Selbsttest des Python-Pakets synapse_cls (--mode selftest)',
      command: py.command,
      args: [...py.baseArgs, '-m', 'synapse_cls', '--mode', 'selftest'],
      env: pythonEnv,
      adapter: 'core',
      oneShot: true,
    },
    {
      id: 'synapse-memory-worker',
      name: 'Memory Worker [Sandbox-Simulator]',
      description: 'Lokaler Node-Sandbox-Simulator für SDR-Index- & Konsolidierungs-Telemetrie',
      command: process.execPath,
      args: [workerScript, '--role=memory', '--interval=4000'],
      env: unifiedEnv,
      adapter: 'core',
      isSimulator: true,
    },
    {
      id: 'synapse-sleep-daemon',
      name: 'Sleep Replay Daemon [Sandbox-Simulator]',
      description: 'Lokaler Node-Sandbox-Simulator für Offline-Konsolidierung',
      command: process.execPath,
      args: [workerScript, '--role=sleep', '--interval=5000'],
      env: unifiedEnv,
      adapter: 'hermes',
      isSimulator: true,
    },
    {
      id: 'synapse-mcp-bridge',
      name: 'MCP Bridge [Sandbox-Simulator]',
      description: 'Lokaler Node-Sandbox-Simulator für MCP-Transport-Status',
      command: process.execPath,
      args: [workerScript, '--role=mcp', '--interval=4500'],
      env: unifiedEnv,
      adapter: 'claude',
      isSimulator: true,
    },
  ];
}

export function createOsBridge(options: OsBridgeOptions): OsBridgeHandle {
  const workspaceDir = path.resolve(options.workspaceDir);
  const dataDir = path.resolve(options.dataDir);
  const settingsFile = path.join(dataDir, 'settings.json');
  const windowsFile = path.join(dataDir, 'windows.json');
  const logsFile = path.join(dataDir, 'logs.jsonl');
  const exportsDir = path.join(dataDir, 'exports');

  const profiles = options.profiles ?? createDefaultProfiles(workspaceDir);
  const profileMap = new Map<string, ProcessProfileDef>(profiles.map((p) => [p.id, p]));

  interface RuntimeProcState {
    child: ChildProcess | null;
    status: 'stopped' | 'running' | 'completed' | 'error';
    pid: number | null;
    startedAtMs: number | null;
    startedAtIso: string | null;
    exitCode: number | null;
    restartCount: number;
    lastError: string | null;
    outputTail: string[];
  }

  const runtimeMap = new Map<string, RuntimeProcState>();
  for (const p of profiles) {
    runtimeMap.set(p.id, {
      child: null,
      status: 'stopped',
      pid: null,
      startedAtMs: null,
      startedAtIso: null,
      exitCode: null,
      restartCount: 0,
      lastError: null,
      outputTail: [],
    });
  }

  const inMemoryLogs: StructuredLogEntry[] = [];
  const startingProfiles = new Set<string>();
  let logHydrated = false;
  let isShuttingDown = false;
  let logWriteQueue: Promise<void> = Promise.resolve();
  let logWritesSinceRotation = 0;

  async function hydrateLogs(): Promise<void> {
    if (logHydrated) return;
    logHydrated = true;
    if (isShuttingDown) return;
    try {
      await ensureDir(dataDir);
      if (fsSync.existsSync(logsFile)) {
        const content = await fs.readFile(logsFile, 'utf8');
        const lines = content.split('\n').filter((l) => l.trim().length > 0).slice(-300);
        for (const line of lines) {
          try {
            inMemoryLogs.push(JSON.parse(line) as StructuredLogEntry);
          } catch {
            // skip corrupt line
          }
        }
      }
    } catch {
      // ignore initial log read failure
    }
    if (inMemoryLogs.length === 0 && !isShuttingDown) {
      await appendLog('INFO', 'os-bridge', `SYNAPSE-CLS OS-Bridge initialisiert (${os.platform()} ${os.arch()})`);
    }
  }

  async function appendLog(level: LogLevel, source: string, message: string, details?: string): Promise<StructuredLogEntry> {
    await hydrateLogs();
    const entry: StructuredLogEntry = {
      id: `log_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
      timestamp: new Date().toISOString(),
      level,
      source,
      message,
      ...(details ? { details } : {}),
    };
    inMemoryLogs.push(entry);
    if (inMemoryLogs.length > 1000) {
      inMemoryLogs.splice(0, inMemoryLogs.length - 1000);
    }
    if (!isShuttingDown) {
      const writeOp = logWriteQueue.then(async () => {
        if (isShuttingDown) return;
        try {
          await ensureDir(dataDir);
          await fs.appendFile(logsFile, `${JSON.stringify(entry)}\n`, 'utf8');
          logWritesSinceRotation += 1;
          if (logWritesSinceRotation >= 100) {
            logWritesSinceRotation = 0;
            const st = await fs.stat(logsFile).catch(() => null);
            if (st && st.size > 256 * 1024) {
              const rotated = inMemoryLogs.map((item) => JSON.stringify(item)).join('\n');
              const tmpLog = `${logsFile}.${process.pid}.${Date.now()}.tmp`;
              await fs.writeFile(tmpLog, rotated ? `${rotated}\n` : '', 'utf8');
              await fs.rename(tmpLog, logsFile);
            }
          }
        } catch {
          // keep in-memory log even if disk write fails
        }
      });
      logWriteQueue = writeOp;
      await writeOp;
    }
    return entry;
  }

  function pushProcessOutput(state: RuntimeProcState, line: string): void {
    state.outputTail.push(line);
    if (state.outputTail.length > 150) {
      state.outputTail.splice(0, state.outputTail.length - 150);
    }
  }

  function toProcessInfo(def: ProcessProfileDef): ManagedProcessInfo {
    const st = runtimeMap.get(def.id)!;
    const uptimeSec =
      st.status === 'running' && st.startedAtMs !== null
        ? Math.max(0, Math.round((Date.now() - st.startedAtMs) / 1000))
        : 0;
    return {
      id: def.id,
      name: def.name,
      description: def.description,
      adapter: def.adapter,
      status: st.status,
      pid: st.pid,
      startedAt: st.startedAtIso,
      uptimeSec,
      exitCode: st.exitCode,
      restartCount: st.restartCount,
      lastError: st.lastError,
      outputTail: [...st.outputTail],
    };
  }

  async function startProcess(profileId: string): Promise<ManagedProcessInfo> {
    const def = profileMap.get(profileId);
    if (!def) {
      throw new Error(`Unbekanntes Prozess-Profil: ${profileId}`);
    }
    const st = runtimeMap.get(profileId)!;
    if (st.child && st.status === 'running') {
      return toProcessInfo(def);
    }
    if (startingProfiles.has(profileId)) {
      throw new Error(`Prozess ${def.name} wird bereits gestartet.`);
    }

    startingProfiles.add(profileId);
    try {
      let launchCommand = def.command;
      let launchArgs = [...def.args];

      if (!options.profiles && (profileId === 'synapse-api-server' || profileId === 'python-core-selftest')) {
        const py = await resolvePythonRuntimeAsync(workspaceDir);
        const preflightError = getProcessPreflightError(profileId, py);
        if (preflightError) {
          st.status = 'error';
          st.lastError = preflightError;
          pushProcessOutput(st, `[preflight] ${preflightError}`);
          await appendLog('ERROR', def.id, preflightError);
          throw new Error(preflightError);
        }
        // Compute local launch args without mutating shared profile definition
        launchCommand = py.command;
        const tailArgs =
          profileId === 'synapse-api-server'
            ? def.args.slice(def.args.indexOf('-m'))
            : ['-m', 'synapse_cls', '--mode', 'selftest'];
        if (tailArgs.length > 0 && tailArgs[0] === '-m') {
          launchArgs = [...py.baseArgs, ...tailArgs];
        }
      }

      st.lastError = null;
      st.exitCode = null;
      st.startedAtMs = Date.now();
      st.startedAtIso = new Date(st.startedAtMs).toISOString();

      return await new Promise<ManagedProcessInfo>((resolve, reject) => {
        let settled = false;
        const child = spawn(launchCommand, launchArgs, {
          cwd: workspaceDir,
          env: def.env ? { ...process.env, ...def.env } : process.env,
          shell: false,
          stdio: ['pipe', 'pipe', 'pipe'],
          windowsHide: true,
        });

      st.child = child;
      st.pid = child.pid ?? null;
      st.status = 'running';

      const handleChunk = (sourceTag: 'stdout' | 'stderr', chunk: Buffer) => {
        const text = chunk.toString('utf8');
        for (const rawLine of text.split(/\r?\n/)) {
          const trimmed = rawLine.trim();
          if (!trimmed) continue;
          pushProcessOutput(st, `[${sourceTag}] ${trimmed}`);
          try {
            const parsed = JSON.parse(trimmed) as { level?: LogLevel; message?: string };
            void appendLog(
              parsed.level === 'ERROR' || parsed.level === 'WARN' ? parsed.level : 'INFO',
              def.id,
              parsed.message ?? trimmed
            );
          } catch {
            void appendLog(sourceTag === 'stderr' ? 'WARN' : 'INFO', def.id, trimmed);
          }
        }
      };

      child.stdout?.on('data', (chunk: Buffer) => handleChunk('stdout', chunk));
      child.stderr?.on('data', (chunk: Buffer) => handleChunk('stderr', chunk));

      child.on('error', (err) => {
        st.child = null;
        st.pid = null;
        st.status = 'error';
        st.lastError = err.message;
        void appendLog('ERROR', def.id, `Start fehlgeschlagen: ${err.message}`);
        if (!settled) {
          settled = true;
          reject(err);
        }
      });

      child.on('exit', (code, signal) => {
        st.child = null;
        st.pid = null;
        st.exitCode = code;
        if (def.oneShot && code === 0) {
          st.status = 'completed';
          st.lastError = null;
          void appendLog('INFO', def.id, `Einmal-Prüfung erfolgreich abgeschlossen (Code 0)`);
          if (!settled) {
            settled = true;
            resolve(toProcessInfo(def));
          }
          return;
        }
        if (code !== 0 && code !== null && st.status !== 'stopped') {
          st.status = 'error';
          st.lastError = `Prozess beendet mit Exit-Code ${code}${signal ? ` (${signal})` : ''}`;
          void appendLog('ERROR', def.id, st.lastError);
          if (!settled) {
            settled = true;
            reject(new Error(st.lastError));
          }
        } else {
          st.status = 'stopped';
          void appendLog('INFO', def.id, `Prozess sauber beendet (Code ${code ?? 0})`);
          if (!settled) {
            settled = true;
            resolve(toProcessInfo(def));
          }
        }
      });

      setTimeout(() => {
        if (!settled) {
          settled = true;
          void appendLog('INFO', 'process-manager', `Prozess gestartet: ${def.name} (PID ${st.pid ?? 'n/a'})`);
          resolve(toProcessInfo(def));
        }
      }, 350);
    });
    } finally {
      startingProfiles.delete(profileId);
    }
  }

  async function stopProcess(profileId: string): Promise<ManagedProcessInfo> {
    const def = profileMap.get(profileId);
    if (!def) {
      throw new Error(`Unbekanntes Prozess-Profil: ${profileId}`);
    }
    const st = runtimeMap.get(profileId)!;
    const child = st.child;
    if (!child || st.status !== 'running') {
      if (st.status === 'running') {
        st.status = 'stopped';
      }
      st.pid = null;
      return toProcessInfo(def);
    }

    st.status = 'stopped';
    const pid = child.pid;

    if (def.shutdownUrl && isLoopbackUrl(def.shutdownUrl)) {
      try {
        const token = def.env?.SYNAPSE_API_TOKEN?.trim() || readApiToken();
        await fetch(def.shutdownUrl, {
          method: 'POST',
          headers: token ? { Authorization: `Bearer ${token}` } : undefined,
          signal: AbortSignal.timeout(800),
        });
      } catch {
        // Fallback to OS signal termination below
      }
    }

    if (child.exitCode === null) {
      await new Promise<void>((resolve) => {
        let done = false;
        const finish = () => {
          if (!done) {
            done = true;
            st.child = null;
            st.pid = null;
            resolve();
          }
        };
        child.once('exit', finish);
        try {
          if (child.stdin && !child.stdin.destroyed && !def.shutdownUrl) {
            child.stdin.write('shutdown\n');
          }
          child.kill('SIGTERM');
        } catch {
          // ignore kill error
        }
        setTimeout(() => {
          if (!done) {
            try {
              if (process.platform === 'win32' && pid) {
                spawn('taskkill', ['/PID', String(pid), '/T', '/F'], {
                  stdio: 'ignore',
                  windowsHide: true,
                  shell: false,
                });
              } else {
                child.kill('SIGKILL');
              }
            } catch {
              // ignore
            }
            finish();
          }
        }, 1500);
      });
    } else {
      st.child = null;
      st.pid = null;
    }

    await appendLog('INFO', 'process-manager', `Prozess gestoppt: ${def.name}`);
    return toProcessInfo(def);
  }

  async function restartProcess(profileId: string): Promise<ManagedProcessInfo> {
    const st = runtimeMap.get(profileId);
    if (!st) {
      throw new Error(`Unbekanntes Prozess-Profil: ${profileId}`);
    }
    await stopProcess(profileId);
    st.restartCount += 1;
    return await startProcess(profileId);
  }

  async function shutdownAll(): Promise<void> {
    const ids = Array.from(profileMap.keys());
    await Promise.all(
      ids.map((id) =>
        stopProcess(id).catch((err: unknown) => {
          const detail = err instanceof Error ? err.message : String(err);
          // RATIONALE: Do not abort shutdown of sibling processes when one stop fails.
          console.warn(`[osBridge] Failed to stop process ${id} during shutdown: ${detail}`);
        })
      )
    );
    isShuttingDown = true;
    await logWriteQueue;
  }

  function probePermissions(): { canReadDataDir: boolean; canWriteDataDir: boolean; canReadWorkspace: boolean } {
    let canReadDataDir = false;
    let canWriteDataDir = false;
    let canReadWorkspace = false;
    try {
      fsSync.mkdirSync(dataDir, { recursive: true });
      fsSync.accessSync(dataDir, fsSync.constants.R_OK);
      canReadDataDir = true;
      fsSync.accessSync(dataDir, fsSync.constants.W_OK);
      canWriteDataDir = true;
    } catch {
      // keep false
    }
    try {
      fsSync.accessSync(workspaceDir, fsSync.constants.R_OK);
      canReadWorkspace = true;
    } catch {
      // keep false
    }
    return { canReadDataDir, canWriteDataDir, canReadWorkspace };
  }

  async function probePython() {
    const info = await resolvePythonRuntimeAsync(workspaceDir);
    return {
      available: info.available,
      version: info.version,
      bin: info.bin,
      modules: info.modules,
    };
  }

  const router = express.Router();
  router.use((req: Request, res: Response, next) => {
    if (options.allowNonLoopback !== true) {
      const hostHeader = typeof req.headers.host === 'string' ? req.headers.host : '';
      if (hostHeader && !isLoopbackHostname(hostHeader)) {
        res.status(403).json({ error: 'Nicht-lokaler Host-Header verweigert (OS-Bridge).' });
        return;
      }
      const originHeader = typeof req.headers.origin === 'string' ? req.headers.origin : '';
      if (originHeader) {
        try {
          const originHost = new URL(originHeader).hostname;
          if (!isLoopbackHostname(originHost)) {
            res.status(403).json({ error: 'Nicht-lokaler Origin-Header verweigert (OS-Bridge).' });
            return;
          }
        } catch {
          res.status(403).json({ error: 'Ungültiger Origin-Header verweigert (OS-Bridge).' });
          return;
        }
      }
    }
    if (options.authToken) {
      const provided = req.header('x-synapse-os-token');
      if (!timingSafeTokenMatch(options.authToken, provided)) {
        res.status(401).json({ error: 'Fehlendes oder ungültiges OS-Bridge-Token (X-Synapse-OS-Token).' });
        return;
      }
    }
    next();
  });
  router.use(express.json({ limit: '2mb' }));

  router.get('/health', async (_req: Request, res: Response) => {
    const perms = probePermissions();
    const activeProcesses = profiles.filter((p) => runtimeMap.get(p.id)?.status === 'running').length;
    res.json({
      status: perms.canReadDataDir && perms.canWriteDataDir ? 'ok' : 'degraded',
      platform: os.platform(),
      arch: os.arch(),
      nodeVersion: process.version,
      uptimeSec: Math.round(process.uptime()),
      dataDir,
      workspaceDir,
      activeProcesses,
      permissions: perms,
      timestamp: new Date().toISOString(),
    });
  });

  // Liest bei jeder Anfrage neu: Der Python-Server legt das Token erst bei seinem ersten Start an.
  router.get('/backend-token', (_req: Request, res: Response) => {
    if (options.allowNonLoopback === true) {
      res.status(403).json({ error: 'API-Token wird nur an die lokale Oberfläche ausgegeben.' });
      return;
    }
    res.setHeader('Cache-Control', 'no-store');
    res.json({ token: readApiToken() });
  });

  router.get('/system-info', async (_req: Request, res: Response) => {
    const perms = probePermissions();
    const py = await probePython();
    const cpus = os.cpus();
    res.json({
      platform: os.platform(),
      release: os.release(),
      arch: os.arch(),
      hostname: os.hostname(),
      nodeVersion: process.version,
      python: py,
      cpuModel: cpus[0]?.model ?? 'Unknown CPU',
      cpuCores: cpus.length,
      totalMemMb: Math.round(os.totalmem() / (1024 * 1024)),
      freeMemMb: Math.round(os.freemem() / (1024 * 1024)),
      uptimeSec: Math.round(os.uptime()),
      workspaceDir,
      dataDir,
      exportsDir,
      permissions: perms,
      supportedAdapters: ['standalone', 'hermes', 'claude'],
    });
  });

  router.get('/settings', async (_req: Request, res: Response) => {
    await ensureDir(dataDir);
    const saved = await readJsonOrDefault(settingsFile, DEFAULT_OBSERVATORY_SETTINGS);
    res.json({ ...DEFAULT_OBSERVATORY_SETTINGS, ...saved });
  });

  router.put('/settings', async (req: Request, res: Response) => {
    try {
      const body = req.body as Record<string, unknown>;
      if (!body || typeof body !== 'object' || Array.isArray(body)) {
        res.status(400).json({ error: 'Ungültiges Einstellungsformat.' });
        return;
      }
      const validation = validateObservatorySettings(body as Partial<ObservatorySettings>);
      if (!validation.valid) {
        res.status(400).json({ error: 'Ungültige Einstellungen.', errors: validation.errors });
        return;
      }
      const nextSettings = validation.normalized;
      await atomicWriteJson(settingsFile, nextSettings);
      await appendLog('INFO', 'settings', 'Einstellungen dauerhaft auf Datenträger gespeichert.');
      res.json(nextSettings);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Speichern fehlgeschlagen';
      await appendLog('ERROR', 'settings', `Fehler beim Speichern: ${msg}`);
      res.status(500).json({ error: msg });
    }
  });

  router.get('/windows', async (_req: Request, res: Response) => {
    await ensureDir(dataDir);
    const layout = await readJsonOrDefault<unknown>(windowsFile, null);
    res.json({ layout });
  });

  router.put('/windows', async (req: Request, res: Response) => {
    try {
      const { layout } = req.body as { layout?: unknown };
      if (!layout || typeof layout !== 'object') {
        res.status(400).json({ error: 'layout-Objekt erforderlich.' });
        return;
      }
      await atomicWriteJson(windowsFile, layout);
      res.json({ ok: true, savedAt: new Date().toISOString() });
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : 'Fehler beim Speichern des Fensterlayouts' });
    }
  });

  router.get('/logs', async (req: Request, res: Response) => {
    await hydrateLogs();
    const levelFilter = typeof req.query.level === 'string' ? req.query.level.toUpperCase() : '';
    const queryFilter = typeof req.query.q === 'string' ? req.query.q.trim().toLowerCase() : '';
    const limit = Math.min(1000, Math.max(1, Number(req.query.limit) || 250));

    const filtered = inMemoryLogs.filter((entry) => {
      if (levelFilter && levelFilter !== 'ALL' && entry.level !== levelFilter) return false;
      if (queryFilter) {
        const hay = `${entry.source} ${entry.message} ${entry.details ?? ''}`.toLowerCase();
        if (!hay.includes(queryFilter)) return false;
      }
      return true;
    });

    res.json({ logs: filtered.slice(-limit), total: filtered.length });
  });

  router.post('/logs', async (req: Request, res: Response) => {
    const { level = 'INFO', source = 'ui', message, details } = req.body as {
      level?: LogLevel;
      source?: string;
      message?: string;
      details?: string;
    };
    if (!message || typeof message !== 'string') {
      res.status(400).json({ error: 'Log-Nachricht fehlt.' });
      return;
    }
    const validLevel: LogLevel = ['INFO', 'WARN', 'ERROR', 'DEBUG'].includes(level) ? level : 'INFO';
    const entry = await appendLog(validLevel, String(source).slice(0, 48), message.slice(0, 2000), details);
    res.status(201).json(entry);
  });

  router.delete('/logs', async (_req: Request, res: Response) => {
    inMemoryLogs.length = 0;
    try {
      await ensureDir(dataDir);
      await fs.writeFile(logsFile, '', 'utf8');
    } catch {
      // ignore
    }
    const entry = await appendLog('INFO', 'logs', 'Log-Puffer geleert.');
    res.json({ ok: true, logs: [entry] });
  });

  router.post('/logs/export', async (req: Request, res: Response) => {
    await hydrateLogs();
    const format = (req.body as { format?: string })?.format === 'json' ? 'json' : 'log';
    const stamp = new Date().toISOString().replace(/[:.]/g, '-');
    const fileName = `synapse-logs-${stamp}.${format}`;
    await ensureDir(exportsDir);
    const targetPath = await resolveConfinedPath(exportsDir, fileName, { forWrite: true });
    const content =
      format === 'json'
        ? JSON.stringify(inMemoryLogs, null, 2)
        : inMemoryLogs
            .map((l) => `[${l.timestamp}] [${l.level}] [${l.source}] ${l.message}${l.details ? ` | ${l.details}` : ''}`)
            .join('\n');
    await fs.writeFile(targetPath, content, 'utf8');
    await appendLog('INFO', 'logs', `Logs exportiert nach ${path.relative(dataDir, targetPath)}`);
    res.json({ ok: true, fileName, relativePath: path.relative(dataDir, targetPath), bytes: Buffer.byteLength(content) });
  });

  router.get('/files', async (req: Request, res: Response) => {
    const scope = req.query.scope === 'workspace' ? 'workspace' : 'data';
    const relPath = typeof req.query.path === 'string' ? req.query.path : '';
    const baseDir = scope === 'workspace' ? workspaceDir : dataDir;
    try {
      if (scope === 'workspace' && isDeniedWorkspacePath(relPath)) {
        res.status(403).json({ error: 'Zugriff auf sensible Workspace-Dateien verweigert.' });
        return;
      }
      await ensureDir(dataDir);
      const targetDir = await resolveConfinedPath(baseDir, relPath);
      const entries = await fs.readdir(targetDir, { withFileTypes: true });
      const visible = await Promise.all(
        entries
          .filter((e) => {
            if (e.name.startsWith('.git') || e.name === 'node_modules') return false;
            return scope !== 'workspace' || !isDeniedWorkspacePath(e.name);
          })
          .slice(0, 120)
          .map(async (entry) => {
            const full = path.join(targetDir, entry.name);
            let size = 0;
            let modifiedAt = '';
            try {
              const st = await fs.stat(full);
              size = st.size;
              modifiedAt = st.mtime.toISOString();
            } catch {
              // ignore stat failure
            }
            return {
              name: entry.name,
              relativePath: path.relative(baseDir, full) || '.',
              isDir: entry.isDirectory(),
              size,
              modifiedAt,
            };
          })
      );
      visible.sort((a, b) => Number(b.isDir) - Number(a.isDir) || a.name.localeCompare(b.name));
      res.json({ scope, baseDir, currentPath: path.relative(baseDir, targetDir) || '.', entries: visible });
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Dateiauflistung fehlgeschlagen';
      res.status(msg.includes('verweigert') ? 403 : 400).json({ error: msg });
    }
  });

  router.get('/file', async (req: Request, res: Response) => {
    const scope = req.query.scope === 'workspace' ? 'workspace' : 'data';
    const relPath = typeof req.query.path === 'string' ? req.query.path : '';
    if (!relPath) {
      res.status(400).json({ error: 'Dateipfad erforderlich.' });
      return;
    }
    const baseDir = scope === 'workspace' ? workspaceDir : dataDir;
    try {
      if (scope === 'workspace' && isDeniedWorkspacePath(relPath)) {
        res.status(403).json({ error: 'Zugriff auf sensible Workspace-Dateien verweigert.' });
        return;
      }
      const target = await resolveConfinedPath(baseDir, relPath);
      const stat = await fs.stat(target);
      if (stat.isDirectory()) {
        res.status(400).json({ error: 'Angegebener Pfad ist ein Verzeichnis.' });
        return;
      }
      if (stat.size > 512 * 1024) {
        res.status(413).json({ error: 'Datei ist größer als das 512 KB Vorschau-Limit.' });
        return;
      }
      const content = await fs.readFile(target, 'utf8');
      res.json({ scope, path: path.relative(baseDir, target), size: stat.size, content });
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Datei konnte nicht gelesen werden';
      res.status(msg.includes('verweigert') ? 403 : 404).json({ error: msg });
    }
  });

  router.post('/file', async (req: Request, res: Response) => {
    const { path: relPath, content } = req.body as { path?: string; content?: string };
    if (!relPath || typeof content !== 'string') {
      res.status(400).json({ error: 'Dateipfad und Inhalt erforderlich.' });
      return;
    }
    try {
      const target = await resolveConfinedPath(dataDir, relPath, { forWrite: true });
      await ensureDir(path.dirname(target));
      await fs.writeFile(target, content, 'utf8');
      await appendLog('INFO', 'filesystem', `Datei geschrieben: ${path.relative(dataDir, target)}`);
      res.json({ ok: true, path: path.relative(dataDir, target), bytes: Buffer.byteLength(content) });
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Schreiben fehlgeschlagen';
      res.status(msg.includes('verweigert') ? 403 : 400).json({ error: msg });
    }
  });

  router.get('/processes', (_req: Request, res: Response) => {
    res.json({ processes: profiles.map((p) => toProcessInfo(p)) });
  });

  router.post('/processes/:id/start', async (req: Request, res: Response) => {
    try {
      const info = await startProcess(req.params.id);
      res.json(info);
    } catch (err) {
      res.status(400).json({ error: err instanceof Error ? err.message : 'Start fehlgeschlagen' });
    }
  });

  router.post('/processes/:id/stop', async (req: Request, res: Response) => {
    try {
      const info = await stopProcess(req.params.id);
      res.json(info);
    } catch (err) {
      res.status(400).json({ error: err instanceof Error ? err.message : 'Stopp fehlgeschlagen' });
    }
  });

  router.post('/processes/:id/restart', async (req: Request, res: Response) => {
    try {
      const info = await restartProcess(req.params.id);
      res.json(info);
    } catch (err) {
      res.status(400).json({ error: err instanceof Error ? err.message : 'Neustart fehlgeschlagen' });
    }
  });

  router.post('/processes/:id/command', async (req: Request, res: Response) => {
    const def = profileMap.get(req.params.id);
    const st = runtimeMap.get(req.params.id);
    const { command } = req.body as { command?: string };
    if (!def || !st) {
      res.status(404).json({ error: 'Prozess-Profil nicht gefunden.' });
      return;
    }
    if (!st.child || st.status !== 'running' || !st.child.stdin || st.child.stdin.destroyed) {
      res.status(409).json({ error: `Prozess ${def.name} läuft aktuell nicht.` });
      return;
    }
    const cleanCmd = String(command ?? '').trim().slice(0, 128);
    if (!cleanCmd) {
      res.status(400).json({ error: 'Befehl darf nicht leer sein.' });
      return;
    }
    st.child.stdin.write(`${cleanCmd}\n`);
    await appendLog('INFO', def.id, `Befehl gesendet: ${cleanCmd}`);
    res.json({ ok: true, sent: cleanCmd });
  });

  router.post('/terminal', async (req: Request, res: Response) => {
    const raw = String((req.body as { command?: string })?.command ?? '').trim();
    if (!raw) {
      res.status(400).json({ error: 'Leerer Befehl.' });
      return;
    }
    const parts = raw.split(/\s+/);
    const cmd = parts[0].toLowerCase();
    const arg1 = parts[1] ?? '';

    let output = '';
    let level: LogLevel = 'INFO';

    if (cmd === 'help') {
      output = [
        'Verfügbare sichere Terminal-Befehle:',
        '  help            - Zeigt diese Hilfe',
        '  health          - Prüft OS-Bridge & Dateiberechtigungen',
        '  sysinfo         - Zeigt System-, CPU-, RAM- & Python-Daten',
        '  ps              - Listet verwaltete Hintergrundprozesse',
        '  ls [pfad]       - Listet Dateien im geschützten Datenordner',
        '  cat <datei>     - Liest eine Datei aus dem Datenordner',
        '  python-check    - Prüft Python-Verfügbarkeit auf dem System',
      ].join('\n');
    } else if (cmd === 'health') {
      const perms = probePermissions();
      output = `Status: ${perms.canReadDataDir && perms.canWriteDataDir ? 'OK' : 'DEGRADED'} | OS: ${os.platform()} ${os.arch()} | R/W Datenordner: ${perms.canReadDataDir}/${perms.canWriteDataDir}`;
    } else if (cmd === 'sysinfo') {
      const py = await probePython();
      output = `Host: ${os.hostname()} (${os.platform()} ${os.release()}) | CPU: ${os.cpus().length} Kerne | RAM frei: ${Math.round(os.freemem() / (1024 * 1024))} / ${Math.round(os.totalmem() / (1024 * 1024))} MB | Node: ${process.version} | Python: ${py.available ? py.version : 'nicht gefunden'}`;
    } else if (cmd === 'ps') {
      output = profiles
        .map((p) => {
          const info = toProcessInfo(p);
          return `${info.id.padEnd(24)} ${info.status.padEnd(10)} PID=${String(info.pid ?? '-').padEnd(8)} Uptime=${info.uptimeSec}s`;
        })
        .join('\n');
    } else if (cmd === 'ls') {
      try {
        await ensureDir(dataDir);
        const dir = await resolveConfinedPath(dataDir, arg1);
        const list = await fs.readdir(dir, { withFileTypes: true });
        output = list.length > 0 ? list.map((e) => `${e.isDirectory() ? '[DIR]' : '[FILE]'} ${e.name}`).join('\n') : '(Verzeichnis leer)';
      } catch (err) {
        level = 'ERROR';
        output = err instanceof Error ? err.message : 'ls fehlgeschlagen';
      }
    } else if (cmd === 'cat') {
      if (!arg1) {
        level = 'WARN';
        output = 'Verwendung: cat <dateiname-im-datenordner>';
      } else {
        try {
          const file = await resolveConfinedPath(dataDir, arg1);
          output = (await fs.readFile(file, 'utf8')).slice(0, 8000);
        } catch (err) {
          level = 'ERROR';
          output = err instanceof Error ? err.message : 'Datei nicht lesbar';
        }
      }
    } else if (cmd === 'python-check') {
      const py = await probePython();
      output = py.available ? `Python verfügbar: ${py.version}` : 'Python nicht installiert oder nicht im PATH.';
      if (!py.available) level = 'WARN';
    } else {
      level = 'WARN';
      output = `Unbekannter Befehl "${cmd}". Tippe "help" für erlaubte Kommandos.`;
    }

    await appendLog(level, 'terminal', `$ ${raw}`, output);
    res.json({ ok: level !== 'ERROR', command: raw, output, level });
  });

  router.post('/diagnostics/run', async (_req: Request, res: Response) => {
    const checks: { id: string; name: string; status: 'PASS' | 'WARN' | 'FAIL'; durationMs: number; detail: string }[] = [];

    // 1. Filesystem read/write roundtrip
    const tFs = Date.now();
    try {
      await ensureDir(dataDir);
      const probeFile = await resolveConfinedPath(dataDir, `.diag-${Date.now()}.tmp`, { forWrite: true });
      const token = `synapse-diag-${Math.random().toString(36).slice(2)}`;
      await fs.writeFile(probeFile, token, 'utf8');
      const readBack = await fs.readFile(probeFile, 'utf8');
      await fs.unlink(probeFile);
      if (readBack !== token) throw new Error('Inhalt stimmt nicht überein');
      checks.push({
        id: 'fs_roundtrip',
        name: 'Dateisystem Schreib-/Lesetest',
        status: 'PASS',
        durationMs: Math.max(1, Date.now() - tFs),
        detail: `Schreiben, Verifizieren und Bereinigen in ${dataDir} erfolgreich.`,
      });
    } catch (err) {
      checks.push({
        id: 'fs_roundtrip',
        name: 'Dateisystem Schreib-/Lesetest',
        status: 'FAIL',
        durationMs: Math.max(1, Date.now() - tFs),
        detail: err instanceof Error ? err.message : 'Dateisystemfehler',
      });
    }

    // 2. Path traversal protection boundary test
    const tSec = Date.now();
    try {
      await resolveConfinedPath(dataDir, '../../etc/passwd');
      checks.push({
        id: 'path_guard',
        name: 'Pfad-Schutz & Berechtigungsprüfung',
        status: 'FAIL',
        durationMs: Math.max(1, Date.now() - tSec),
        detail: 'Pfad-Schutz hat ungültigen Zugriff nicht abgefangen.',
      });
    } catch (err) {
      checks.push({
        id: 'path_guard',
        name: 'Pfad-Schutz & Berechtigungsprüfung',
        status: 'PASS',
        durationMs: Math.max(1, Date.now() - tSec),
        detail: err instanceof Error ? err.message : 'Pfad-Grenze verifiziert.',
      });
    }

    // 3. Real child process start & stop test
    const tProc = Date.now();
    try {
      const targetId = 'synapse-memory-worker';
      const wasRunning = runtimeMap.get(targetId)?.status === 'running';
      const started = await startProcess(targetId);
      if (started.status !== 'running' || !started.pid) {
        throw new Error('Prozess hat keine gültige PID gemeldet');
      }
      if (!wasRunning) {
        await stopProcess(targetId);
      }
      checks.push({
        id: 'process_lifecycle',
        name: 'OS-Prozess Start-/Stopp-Test',
        status: 'PASS',
        durationMs: Math.max(1, Date.now() - tProc),
        detail: `Kindprozess mit PID ${started.pid} gestartet${wasRunning ? ' (läuft weiter)' : ' und sauber gestoppt'}.`,
      });
    } catch (err) {
      checks.push({
        id: 'process_lifecycle',
        name: 'OS-Prozess Start-/Stopp-Test',
        status: 'FAIL',
        durationMs: Math.max(1, Date.now() - tProc),
        detail: err instanceof Error ? err.message : 'Prozess-Test fehlgeschlagen',
      });
    }

    // 4. Python runtime availability probe (informational WARN if optional deps absent)
    const tPy = Date.now();
    const py = await probePython();
    const modDetail = py.available && py.modules
      ? ` Module: synapse_cls=${py.modules.synapse_cls ? 'ok' : 'fehlt'}, fastapi=${py.modules.fastapi ? 'ok' : 'fehlt'}, mcp=${py.modules.mcp ? 'ok' : 'fehlt'}.`
      : '';
    checks.push({
      id: 'python_probe',
      name: 'Python-Laufzeitprüfung (optional für lokalen Python-Kern)',
      status: py.available && py.modules?.fastapi ? 'PASS' : 'WARN',
      durationMs: Math.max(1, Date.now() - tPy),
      detail: py.available
        ? `${py.version ?? 'Python'} (${py.bin ?? 'PATH'}).${modDetail}`
        : 'Kein Python im PATH gefunden – Node/Web-Desktop-Modus voll aktiv.',
    });

    await appendLog('INFO', 'diagnostics', `Systemdiagnose ausgeführt (${checks.filter((c) => c.status === 'PASS').length}/${checks.length} PASS)`);
    res.json({ ranAt: new Date().toISOString(), checks });
  });

  // INVARIANT: /api/os/*-Anfragen dürfen bei falscher Methode oder fehlendem Pfad niemals
  // still an das SPA-/Vite-HTML-Fallback durchgereicht werden.
  router.all('/diagnostics/run', (req: Request, res: Response) => {
    res.setHeader('Allow', 'POST');
    res.status(405).json({
      error: `Methode ${req.method} nicht erlaubt für /api/os/diagnostics/run (erwartet: POST).`,
    });
  });

  router.use((req: Request, res: Response) => {
    res.status(404).json({
      error: `OS-Bridge-Endpunkt nicht gefunden: ${req.method} /api/os${req.path}`,
    });
  });

  return {
    router,
    shutdownAll,
    getDataDir: () => dataDir,
  };
}
