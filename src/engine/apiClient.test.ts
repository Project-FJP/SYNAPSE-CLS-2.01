import test from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';
import {
  ApiHttpError,
  MAX_REQUEST_TIMEOUT_MS,
  classifyBackendError,
  getBackendApiToken,
  isLoopbackUrl,
  getBackendJson,
  postBackendJson,
  probeBackendHealth,
  setBackendApiToken,
} from './apiClient.ts';

async function startMockFastApi() {
  const server = http.createServer((req, res) => {
    const auth = req.headers.authorization || '';
    const isAuthed = auth === 'Bearer secret-token-123';

    if (req.url === '/health') {
      if (req.headers['x-require-auth'] === '1' && !isAuthed) {
        res.writeHead(401, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ detail: 'Invalid token' }));
        return;
      }
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(
        JSON.stringify({
          status: 'ok',
          semantic_backend: 'ngram',
          auth_enabled: isAuthed,
          sleep_scheduler_running: true,
        })
      );
      return;
    }

    if (req.url === '/api/conflicts/detailed') {
      if (!isAuthed) {
        res.writeHead(401, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ detail: 'Bearer token required' }));
        return;
      }
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify([{ conflict_id: 'cf_1', resolution_state: 'OPEN' }]));
      return;
    }

    if (req.url === '/api/obsidian/sync' && req.method === 'POST') {
      if (!isAuthed) {
        res.writeHead(403, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ detail: 'Forbidden' }));
        return;
      }
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(
        JSON.stringify({
          memory_dir: '/tmp/vault/00_Synapse_Memory',
          notes_written: 4,
          concepts_written: 2,
          stale_concepts_removed: 0,
        })
      );
      return;
    }

    res.writeHead(404, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify({ detail: 'Not found' }));
  });

  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', () => resolve()));
  const addr = server.address();
  if (!addr || typeof addr === 'string') throw new Error('Invalid test server address');
  return {
    baseUrl: `http://127.0.0.1:${addr.port}`,
    close: () => new Promise<void>((resolve) => server.close(() => resolve())),
  };
}

test('apiClient manages in-memory Bearer token and injects Authorization header', async () => {
  const srv = await startMockFastApi();
  try {
    setBackendApiToken('');
    assert.equal(getBackendApiToken(), '');

    // Missing token -> 401 classified as auth
    await assert.rejects(
      () => getBackendJson(srv.baseUrl, '/api/conflicts/detailed'),
      (err: unknown) => {
        assert.ok(err instanceof ApiHttpError);
        assert.equal(err.status, 401);
        const diag = classifyBackendError(err);
        assert.equal(diag.errorKind, 'auth');
        assert.match(diag.errorMessage, /401/);
        return true;
      }
    );

    // 403 classified as auth
    await assert.rejects(
      () => postBackendJson(srv.baseUrl, '/api/obsidian/sync', {}),
      (err: unknown) => {
        assert.ok(err instanceof ApiHttpError);
        assert.equal(err.status, 403);
        const diag = classifyBackendError(err);
        assert.equal(diag.errorKind, 'auth');
        assert.match(diag.errorMessage, /403/);
        return true;
      }
    );

    // Token override on health probe
    const probe = await probeBackendHealth(srv.baseUrl, '  secret-token-123  ');
    assert.equal(probe.ok, true);
    assert.equal(probe.semanticBackend, 'ngram');
    assert.equal(probe.authEnabled, true);
    assert.equal(probe.sleepSchedulerRunning, true);

    // Session token applied to GET and POST
    setBackendApiToken('secret-token-123');
    assert.equal(getBackendApiToken(), 'secret-token-123');

    const conflicts = await getBackendJson<{ conflict_id: string }[]>(
      srv.baseUrl,
      '/api/conflicts/detailed'
    );
    assert.equal(conflicts[0]?.conflict_id, 'cf_1');

    const syncRes = await postBackendJson<{ notes_written: number; concepts_written: number }>(
      srv.baseUrl,
      '/api/obsidian/sync',
      {}
    );
    assert.equal(syncRes.notes_written, 4);
    assert.equal(syncRes.concepts_written, 2);
  } finally {
    setBackendApiToken('');
    await srv.close();
  }
});

test('probeBackendHealth enforces /api/auth/check when auth_required is true', async () => {
  const server = http.createServer((req, res) => {
    const isAuthed = req.headers.authorization === 'Bearer valid-tok';
    if (req.url === '/health') {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(
        JSON.stringify({
          status: 'ok',
          auth_enabled: true,
          auth_required: !isAuthed,
        })
      );
      return;
    }
    if (req.url === '/api/auth/check') {
      res.writeHead(isAuthed ? 200 : 401, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify(isAuthed ? { authenticated: true } : { detail: 'Unauthorized' }));
      return;
    }
    res.writeHead(404);
    res.end();
  });
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', () => resolve()));
  const addr = server.address();
  if (!addr || typeof addr === 'string') throw new Error('Invalid address');
  const baseUrl = `http://127.0.0.1:${addr.port}`;
  try {
    setBackendApiToken('');
    await assert.rejects(
      () => probeBackendHealth(baseUrl),
      (err: unknown) => err instanceof ApiHttpError && err.status === 401
    );
    const okProbe = await probeBackendHealth(baseUrl, 'valid-tok');
    assert.equal(okProbe.ok, true);
  } finally {
    setBackendApiToken('');
    await new Promise<void>((resolve) => server.close(() => resolve()));
  }
});

test('classifyBackendError separates auth, unreachable, and HTTP status errors', () => {
  assert.equal(classifyBackendError(new ApiHttpError(401, 'no')).errorKind, 'auth');
  assert.equal(classifyBackendError(new ApiHttpError(403, 'denied')).errorKind, 'auth');
  assert.equal(classifyBackendError(new ApiHttpError(500, 'boom')).errorKind, 'http');
  assert.equal(classifyBackendError(new TypeError('fetch failed')).errorKind, 'unreachable');
  assert.equal(
    classifyBackendError(new DOMException('timed out', 'TimeoutError')).errorKind,
    'unreachable'
  );
  assert.match(classifyBackendError(new TypeError('ECONNREFUSED')).errorMessage, /nicht erreichbar/);
});

test('apiClient rejects invalid timeoutMs boundaries fail-fast', async () => {
  await assert.rejects(() => getBackendJson('http://127.0.0.1:9', '/x', 0), RangeError);
  await assert.rejects(() => getBackendJson('http://127.0.0.1:9', '/x', -10), RangeError);
  await assert.rejects(
    () => probeBackendHealth('http://127.0.0.1:9', undefined, MAX_REQUEST_TIMEOUT_MS + 1),
    RangeError
  );
  await assert.rejects(() => getBackendJson('http://127.0.0.1:9', '/x', Number.NaN), RangeError);
});

test('isLoopbackUrl accepts only the own machine', () => {
  for (const url of ['http://127.0.0.1:8000', 'http://localhost:8000', 'http://[::1]:8000']) {
    assert.equal(isLoopbackUrl(url), true, url);
  }
  for (const url of ['http://127.0.0.1.example', 'http://192.168.1.5:8000', 'https://localhost@evil.example', 'x']) {
    assert.equal(isLoopbackUrl(url), false, url);
  }
});
