import test from 'node:test';
import assert from 'node:assert/strict';
import express from 'express';
import fs from 'node:fs/promises';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import {
  createOsBridge,
  expandHomePath,
  getProcessPreflightError,
  resolvePythonRuntime,
  resolveUnifiedSynapseEnv,
} from './osBridge.ts';

async function startTestBridgeServer(extra: { authToken?: string; allowNonLoopback?: boolean } = {}) {
  const tmpData = await fs.mkdtemp(path.join(os.tmpdir(), 'synapse-osbridge-test-'));
  const workspaceDir = path.resolve(process.cwd());
  const bridge = createOsBridge({ workspaceDir, dataDir: tmpData, ...extra });
  const app = express();
  app.use('/api/os', bridge.router);

  const server = http.createServer(app);
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', () => resolve()));
  const addr = server.address();
  if (!addr || typeof addr === 'string') throw new Error('Invalid test address');
  const baseUrl = `http://127.0.0.1:${addr.port}/api/os`;

  return {
    baseUrl,
    tmpData,
    cleanup: async () => {
      await bridge.shutdownAll();
      await new Promise<void>((resolve) => server.close(() => resolve()));
      await fs.rm(tmpData, { recursive: true, force: true });
    },
  };
}

test('OS Bridge persists settings and window layouts across calls', async () => {
  const ctx = await startTestBridgeServer();
  try {
    const healthRes = await fetch(`${ctx.baseUrl}/health`);
    assert.equal(healthRes.status, 200);
    const health = (await healthRes.json()) as { status: string; permissions: { canWriteDataDir: boolean } };
    assert.equal(health.status, 'ok');
    assert.equal(health.permissions.canWriteDataDir, true);

    const putSettings = await fetch(`${ctx.baseUrl}/settings`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ adapterMode: 'hermes', refreshIntervalMs: 7500 }),
    });
    assert.equal(putSettings.status, 200);

    const getSettings = await fetch(`${ctx.baseUrl}/settings`);
    const saved = (await getSettings.json()) as { adapterMode: string; refreshIntervalMs: number };
    assert.equal(saved.adapterMode, 'hermes');
    assert.equal(saved.refreshIntervalMs, 7500);

    const putWin = await fetch(`${ctx.baseUrl}/windows`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ layout: [{ id: 'main', x: 42, y: 24 }] }),
    });
    assert.equal(putWin.status, 200);

    const getWin = await fetch(`${ctx.baseUrl}/windows`);
    const winData = (await getWin.json()) as { layout: { id: string; x: number }[] };
    assert.equal(winData.layout[0].x, 42);
  } finally {
    await ctx.cleanup();
  }
});

test('OS Bridge enforces path confinement and performs file write/read roundtrips', async () => {
  const ctx = await startTestBridgeServer();
  try {
    const writeRes = await fetch(`${ctx.baseUrl}/file`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path: 'notes/test-note.txt', content: 'SYNAPSE-CLS OK' }),
    });
    assert.equal(writeRes.status, 200);

    const readRes = await fetch(`${ctx.baseUrl}/file?scope=data&path=${encodeURIComponent('notes/test-note.txt')}`);
    assert.equal(readRes.status, 200);
    const readJson = (await readRes.json()) as { content: string };
    assert.equal(readJson.content, 'SYNAPSE-CLS OK');

    const traversalRes = await fetch(`${ctx.baseUrl}/file?scope=data&path=${encodeURIComponent('../../etc/passwd')}`);
    assert.equal(traversalRes.status, 403);
  } finally {
    await ctx.cleanup();
  }
});

test('OS Bridge starts, monitors, restarts, and stops real OS worker processes and runs diagnostics', async () => {
  const ctx = await startTestBridgeServer();
  try {
    const startRes = await fetch(`${ctx.baseUrl}/processes/synapse-memory-worker/start`, { method: 'POST' });
    assert.equal(startRes.status, 200);
    const started = (await startRes.json()) as { status: string; pid: number | null };
    assert.equal(started.status, 'running');
    assert.ok(typeof started.pid === 'number' && started.pid > 0);

    const pingRes = await fetch(`${ctx.baseUrl}/processes/synapse-memory-worker/command`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ command: 'ping' }),
    });
    assert.equal(pingRes.status, 200);

    const stopRes = await fetch(`${ctx.baseUrl}/processes/synapse-memory-worker/stop`, { method: 'POST' });
    assert.equal(stopRes.status, 200);
    const stopped = (await stopRes.json()) as { status: string };
    assert.equal(stopped.status, 'stopped');

    const diagRes = await fetch(`${ctx.baseUrl}/diagnostics/run`, { method: 'POST' });
    assert.equal(diagRes.status, 200);
    const diag = (await diagRes.json()) as { checks: { id: string; status: string }[] };
    assert.equal(diag.checks.find((c) => c.id === 'fs_roundtrip')?.status, 'PASS');
    assert.equal(diag.checks.find((c) => c.id === 'path_guard')?.status, 'PASS');
    assert.equal(diag.checks.find((c) => c.id === 'process_lifecycle')?.status, 'PASS');

    const diagGetRes = await fetch(`${ctx.baseUrl}/diagnostics/run`, { method: 'GET' });
    assert.equal(diagGetRes.status, 405);
    assert.equal(diagGetRes.headers.get('allow'), 'POST');
    const diagGetJson = (await diagGetRes.json()) as { error?: string };
    assert.match(diagGetJson.error ?? '', /POST/);

    const missingRes = await fetch(`${ctx.baseUrl}/does-not-exist`);
    assert.equal(missingRes.status, 404);
    const missingJson = (await missingRes.json()) as { error?: string };
    assert.ok(missingJson.error);

    const exportRes = await fetch(`${ctx.baseUrl}/logs/export`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ format: 'json' }),
    });
    assert.equal(exportRes.status, 200);

    const procListRes = await fetch(`${ctx.baseUrl}/processes`);
    assert.equal(procListRes.status, 200);
    const procList = (await procListRes.json()) as { processes: { id: string }[] };
    assert.ok(procList.processes.some((p) => p.id === 'python-core-selftest'));
    assert.ok(procList.processes.some((p) => p.id === 'synapse-api-server'));

    const termRes = await fetch(`${ctx.baseUrl}/terminal`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ command: 'sysinfo' }),
    });
    assert.equal(termRes.status, 200);
    const termJson = (await termRes.json()) as { ok: boolean; output: string };
    assert.equal(termJson.ok, true);
    assert.ok(termJson.output.includes('Node:'));
  } finally {
    await ctx.cleanup();
  }
});

test('OS Bridge expands tilde paths from user .env and resolves Python runtime', async () => {
  const tmpCfg = await fs.mkdtemp(path.join(os.tmpdir(), 'synapse-env-cfg-'));
  const prevCfg = process.env.SYNAPSE_CONFIG_DIR;
  const prevDb = process.env.SYNAPSE_DB_PATH;
  try {
    await fs.writeFile(
      path.join(tmpCfg, '.env'),
      'SYNAPSE_DB_PATH=~/synapse-test-data/synapse.db\n',
      'utf8'
    );
    process.env.SYNAPSE_CONFIG_DIR = tmpCfg;
    delete process.env.SYNAPSE_DB_PATH;

    assert.equal(expandHomePath('~/abc/def'), path.join(os.homedir(), 'abc/def'));
    const env = resolveUnifiedSynapseEnv();
    assert.equal(env.SYNAPSE_DB_PATH, path.join(os.homedir(), 'synapse-test-data/synapse.db'));

    const py = resolvePythonRuntime(path.resolve(process.cwd()));
    assert.equal(typeof py.available, 'boolean');
    assert.equal(typeof py.modules.fastapi, 'boolean');
  } finally {
    if (prevCfg === undefined) delete process.env.SYNAPSE_CONFIG_DIR;
    else process.env.SYNAPSE_CONFIG_DIR = prevCfg;
    if (prevDb === undefined) delete process.env.SYNAPSE_DB_PATH;
    else process.env.SYNAPSE_DB_PATH = prevDb;
    await fs.rm(tmpCfg, { recursive: true, force: true });
  }
});

test('OS Bridge marks one-shot profiles as completed on exit code 0', async () => {
  const tmpData = await fs.mkdtemp(path.join(os.tmpdir(), 'synapse-oneshot-test-'));
  const bridge = createOsBridge({
    workspaceDir: path.resolve(process.cwd()),
    dataDir: tmpData,
    profiles: [
      {
        id: 'oneshot-ok',
        name: 'One-Shot Check',
        description: 'Beendet sich sofort mit Code 0',
        command: process.execPath,
        args: ['-e', 'process.exit(0)'],
        adapter: 'core',
        oneShot: true,
      },
    ],
  });
  const app = express();
  app.use('/api/os', bridge.router);
  const server = http.createServer(app);
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', () => resolve()));
  const addr = server.address();
  if (!addr || typeof addr === 'string') throw new Error('Invalid test address');
  const baseUrl = `http://127.0.0.1:${addr.port}/api/os`;
  try {
    const res = await fetch(`${baseUrl}/processes/oneshot-ok/start`, { method: 'POST' });
    assert.equal(res.status, 200);
    const body = (await res.json()) as { status: string; exitCode: number | null };
    assert.equal(body.status, 'completed');
    assert.equal(body.exitCode, 0);
  } finally {
    await bridge.shutdownAll();
    await new Promise<void>((resolve) => server.close(() => resolve()));
    await fs.rm(tmpData, { recursive: true, force: true });
  }
});

test('OS Bridge preflight check returns actionable hints for missing Python or packages', () => {
  const noPython = getProcessPreflightError('synapse-api-server', {
    available: false,
    command: 'python3',
    baseArgs: [],
    bin: null,
    version: null,
    modules: { synapse_cls: false, fastapi: false, mcp: false },
  });
  assert.ok(noPython && noPython.includes('pip install -e "./synapse_cls[api,mcp]"'));

  const missingFastApi = getProcessPreflightError('synapse-api-server', {
    available: true,
    command: '/venv/bin/python',
    baseArgs: [],
    bin: '/venv/bin/python',
    version: 'Python 3.12.4',
    modules: { synapse_cls: true, fastapi: false, mcp: false },
  });
  assert.ok(missingFastApi && missingFastApi.includes('fastapi'));

  const ready = getProcessPreflightError('synapse-api-server', {
    available: true,
    command: '/venv/bin/python',
    baseArgs: [],
    bin: '/venv/bin/python',
    version: 'Python 3.12.4',
    modules: { synapse_cls: true, fastapi: true, mcp: true },
  });
  assert.equal(ready, null);

  // Simulator profiles do not require Python pre-flight checks
  const simCheck = getProcessPreflightError('synapse-memory-worker', {
    available: false,
    command: 'python3',
    baseArgs: [],
    bin: null,
    version: null,
    modules: { synapse_cls: false, fastapi: false, mcp: false },
  });
  assert.equal(simCheck, null);
});

test('OS Bridge security guards: token auth (401), invalid settings (400), symlink & .env escape (403)', async () => {
  const tmpRoot = await fs.mkdtemp(path.join(os.tmpdir(), 'synapse-sec-test-'));
  const tmpWorkspace = path.join(tmpRoot, 'workspace');
  const tmpData = path.join(tmpRoot, 'data');
  const tmpOutside = path.join(tmpRoot, 'outside');
  await fs.mkdir(tmpWorkspace, { recursive: true });
  await fs.mkdir(tmpData, { recursive: true });
  await fs.mkdir(tmpOutside, { recursive: true });
  await fs.writeFile(path.join(tmpWorkspace, '.env'), 'SECRET_KEY=topsecret\n', 'utf8');
  await fs.writeFile(path.join(tmpOutside, 'leak.txt'), 'OUTSIDE_DATA\n', 'utf8');
  await fs.symlink(tmpOutside, path.join(tmpData, 'escape-link'), process.platform === 'win32' ? 'junction' : 'dir');

  const token = 'test-os-bridge-token-123';
  const bridge = createOsBridge({
    workspaceDir: tmpWorkspace,
    dataDir: tmpData,
    authToken: token,
  });
  const app = express();
  app.use('/api/os', bridge.router);
  const server = http.createServer(app);
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', () => resolve()));
  const addr = server.address();
  if (!addr || typeof addr === 'string') throw new Error('Invalid test address');
  const baseUrl = `http://127.0.0.1:${addr.port}/api/os`;

  try {
    const noTokenRes = await fetch(`${baseUrl}/health`);
    assert.equal(noTokenRes.status, 401);

    const wrongTokenRes = await fetch(`${baseUrl}/health`, {
      headers: { 'X-Synapse-OS-Token': 'wrong-token' },
    });
    assert.equal(wrongTokenRes.status, 401);

    const validRes = await fetch(`${baseUrl}/health`, {
      headers: { 'X-Synapse-OS-Token': token },
    });
    assert.equal(validRes.status, 200);

    const badSettingsRes = await fetch(`${baseUrl}/settings`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json', 'X-Synapse-OS-Token': token },
      body: JSON.stringify({ refreshIntervalMs: 10, backendUrl: 'ftp://invalid.example' }),
    });
    assert.equal(badSettingsRes.status, 400);

    const dotEnvReadRes = await fetch(`${baseUrl}/file?scope=workspace&path=${encodeURIComponent('.env')}`, {
      headers: { 'X-Synapse-OS-Token': token },
    });
    assert.equal(dotEnvReadRes.status, 403);

    const symlinkReadRes = await fetch(
      `${baseUrl}/file?scope=data&path=${encodeURIComponent('escape-link/leak.txt')}`,
      { headers: { 'X-Synapse-OS-Token': token } }
    );
    assert.equal(symlinkReadRes.status, 403);
  } finally {
    await bridge.shutdownAll();
    await new Promise<void>((resolve) => server.close(() => resolve()));
    await fs.rm(tmpRoot, { recursive: true, force: true });
  }
});

test('OS Bridge hands the API token only to the authenticated local UI', async () => {
  const configDir = await fs.mkdtemp(path.join(os.tmpdir(), 'synapse-config-test-'));
  const previous = { dir: process.env.SYNAPSE_CONFIG_DIR, token: process.env.SYNAPSE_API_TOKEN };
  process.env.SYNAPSE_CONFIG_DIR = configDir;
  delete process.env.SYNAPSE_API_TOKEN;
  const ctx = await startTestBridgeServer({ authToken: 'bridge-token' });
  const remote = await startTestBridgeServer({ authToken: 'bridge-token', allowNonLoopback: true });
  const headers = { 'X-Synapse-OS-Token': 'bridge-token' };
  try {
    const before = await fetch(`${ctx.baseUrl}/backend-token`, { headers });
    assert.deepEqual(await before.json(), { token: null });

    // Der Python-Server legt die Datei erst beim Start an.
    await fs.writeFile(path.join(configDir, '.env'), 'SYNAPSE_API_TOKEN=created-later\n');
    const after = await fetch(`${ctx.baseUrl}/backend-token`, { headers });
    assert.deepEqual(await after.json(), { token: 'created-later' });

    assert.equal((await fetch(`${ctx.baseUrl}/backend-token`)).status, 401);
    assert.equal((await fetch(`${remote.baseUrl}/backend-token`, { headers })).status, 403);
  } finally {
    await ctx.cleanup();
    await remote.cleanup();
    await fs.rm(configDir, { recursive: true, force: true });
    if (previous.dir === undefined) delete process.env.SYNAPSE_CONFIG_DIR;
    else process.env.SYNAPSE_CONFIG_DIR = previous.dir;
    if (previous.token !== undefined) process.env.SYNAPSE_API_TOKEN = previous.token;
  }
});
