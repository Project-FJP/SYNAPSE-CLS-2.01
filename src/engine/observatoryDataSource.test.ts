import test from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';
import {
  createObservatoryDataSource,
  LivePythonDataSource,
  LocalMockDataSource,
} from './observatoryDataSource.ts';
import { createInitialObservatoryState } from './synapseEngine.ts';

test('LivePythonDataSource aligns /remember, /sleep and /api/briefing contracts with FastAPI backend', async () => {
  const captured: Array<{ method: string; url: string; body: Record<string, unknown> | null }> = [];
  let dropNext = false;

  const server = http.createServer(async (req, res) => {
    const chunks: Buffer[] = [];
    for await (const chunk of req) {
      chunks.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk));
    }
    const rawBody = Buffer.concat(chunks).toString('utf8');
    const parsedBody = rawBody ? (JSON.parse(rawBody) as Record<string, unknown>) : null;
    captured.push({ method: req.method ?? 'GET', url: req.url ?? '', body: parsedBody });

    if (req.url === '/remember' && req.method === 'POST') {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      if (dropNext) {
        res.end(
          JSON.stringify({
            accepted: false,
            episode_id: null,
            dropped_by_predictive_coding: true,
          })
        );
      } else {
        res.end(
          JSON.stringify({
            accepted: true,
            episode_id: 'ep_live_42',
            dropped_by_predictive_coding: false,
          })
        );
      }
      return;
    }

    if (req.url === '/sleep' && req.method === 'POST') {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ episodes_replayed: 3 }));
      return;
    }

    if (req.url === '/api/briefing?max_chars=2400' && req.method === 'GET') {
      res.writeHead(200, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('# Live Agent Briefing\nStatus OK');
      return;
    }

    res.writeHead(404);
    res.end();
  });

  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', () => resolve()));
  const addr = server.address();
  if (!addr || typeof addr === 'string') throw new Error('Invalid address');
  const apiBase = `http://127.0.0.1:${addr.port}`;

  try {
    const live = new LivePythonDataSource(apiBase);
    assert.equal(live.mode, 'live');
    assert.equal(live.isDemoMock, false);

    const enc = await live.rememberText({
      text: 'Gateway uses_port 9443',
      agentId: 'hermes',
      trustTier: 0.75,
      trustedInternal: false,
    });
    assert.equal(enc.traceId, 'ep_live_42');
    assert.equal(enc.tripleCount, 1);
    assert.equal(enc.dropped, false);
    assert.deepEqual(captured[0]?.body, {
      agent_id: 'hermes',
      text: 'Gateway uses_port 9443',
      tags: ['hermes'],
      requested_trust: 'VERIFIED_AGENT',
    });

    dropNext = true;
    const dropped = await live.rememberText({
      text: 'Redundant ping',
      agentId: 'hermes',
      trustTier: 1.0,
      trustedInternal: true,
    });
    assert.equal(dropped.traceId, null);
    assert.equal(dropped.tripleCount, 0);
    assert.equal(dropped.dropped, true);
    assert.equal(captured[1]?.body?.agent_id, 'system_admin');
    assert.equal(captured[1]?.body?.requested_trust, 'TRUSTED_INTERNAL');

    const sleepRes = await live.triggerSleep('system_admin');
    assert.equal(sleepRes.episodesReplayed, 3);
    assert.equal(captured[2]?.url, '/sleep');
    assert.equal(captured[2]?.body?.agent_id, 'system_admin');

    const briefing = await live.getBriefing();
    assert.equal(briefing, '# Live Agent Briefing\nStatus OK');
    assert.equal(captured[3]?.url, '/api/briefing?max_chars=2400');
  } finally {
    await new Promise<void>((resolve) => server.close(() => resolve()));
  }
});

test('LocalMockDataSource runs deterministically offline and rejects server vault sync', async () => {
  let state = createInitialObservatoryState();
  const ds = createObservatoryDataSource({
    connected: false,
    apiBase: 'http://127.0.0.1:8000',
    getState: () => state,
    setState: (updater) => {
      state = updater(state);
    },
  });

  assert.ok(ds instanceof LocalMockDataSource);
  assert.equal(ds.mode, 'mock');
  assert.equal(ds.isDemoMock, true);
  assert.equal(ds.label, 'Demo / Mock-Modus');

  const beforeLen = state.episodes.length;
  const res = await ds.rememberText({
    text: 'CacheWorker uses_port 6379',
    agentId: 'hermes',
    trustTier: 0.75,
    trustedInternal: false,
  });
  assert.ok(res.traceId);
  assert.equal(state.episodes.length, beforeLen + 1);

  const sleep = await ds.triggerSleep('system_admin');
  assert.ok(sleep.episodesReplayed >= 0);

  await assert.rejects(() => ds.syncObsidianVault('system_admin'), /Demo \/ Mock-Modus/);
  await assert.rejects(
    () => ds.syncAgentMarkdown({ agentId: 'system_admin', filePath: 'CLAUDE.md' }),
    /Demo \/ Mock-Modus/
  );
  assert.ok((await ds.listScopeAcls()).length >= 1);
  assert.equal((await ds.getPartitionStats()).active_partition_count, 1);
  assert.ok((await ds.listBridgeStatus()).length >= 2);
  assert.ok((await ds.listProceduralPolicies()).length >= 1);
  assert.equal((await ds.getLatestEvalReport()).report?.passed, true);
  assert.equal((await ds.runEvalSuite({ agentId: 'system_admin', suite: 'bitemporal' })).report?.bitemporal?.exact_matches, 42);
});

test('LivePythonDataSource v6.0 endpoints align with FastAPI bi-temporal, ACL, partition, bridge and eval routes', async () => {
  const requests: Array<{ method: string; url: string; body: Record<string, unknown> | null }> = [];
  const server = http.createServer(async (req, res) => {
    const chunks: Buffer[] = [];
    for await (const chunk of req) {
      chunks.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk));
    }
    const rawBody = Buffer.concat(chunks).toString('utf8');
    const body = rawBody ? (JSON.parse(rawBody) as Record<string, unknown>) : null;
    requests.push({ method: req.method ?? 'GET', url: req.url ?? '', body });

    res.writeHead(200, { 'Content-Type': 'application/json' });
    if ((req.url ?? '').startsWith('/api/timeline')) {
      res.end(JSON.stringify([{ episode_id: 'ep_bt_1', triples: [], sequence_chain: ['ep_bt_1'] }]));
      return;
    }
    if ((req.url ?? '').startsWith('/api/scopes/acls') && req.method === 'GET') {
      res.end(JSON.stringify([{ acl_id: 'acl_1', tenant_id: 'acme', project_id: 'alpha', agent_id: 'hermes' }]));
      return;
    }
    if (req.url === '/api/scopes/acls' && req.method === 'PUT') {
      res.end(JSON.stringify({ acl_id: 'acl_2', tenant_id: 'acme', project_id: 'alpha', agent_id: 'claude' }));
      return;
    }
    if (req.url === '/api/partitions/stats') {
      res.end(JSON.stringify({ max_active_partitions: 8, active_partition_count: 2, cold_reload_count: 1, eviction_count: 0, max_reload_ms: 4.5, partitions: [] }));
      return;
    }
    if ((req.url ?? '').startsWith('/api/bridges/status')) {
      res.end(JSON.stringify([{ state_key: 'bridge_state:coding_agent_md:default:default:abc', bridge_name: 'coding_agent_md', target_path: 'CLAUDE.md', tenant_id: 'default', project_id: 'default', updated_at: 10, last_sync_summary: {} }]));
      return;
    }
    if (req.url === '/api/bridges/agent-md/sync') {
      res.end(JSON.stringify({ bridge_name: 'coding_agent_md', target_path: 'CLAUDE.md', direction: 'both', tenant_id: 'default', project_id: 'default', imported_count: 2, exported_count: 1, skipped_unchanged: 0, removed_count: 0, conflicts_detected: 0, blocked_secrets: 0, content_sha256: 'abc', cursor_updated_at: 10, details: {} }));
      return;
    }
    if (req.url === '/api/obsidian/sync') {
      res.end(JSON.stringify({ notes_written: 1, concepts_written: 0, notes_unchanged: 3, imported_notes: 2, blocked_secrets: 0 }));
      return;
    }
    if (req.url === '/policies/procedural') {
      res.end(JSON.stringify([{ policy_id: 'pol_1', action_plan: [{ action: 'run_ruff' }], q_value: 0.8, success_rate: 1.0, execution_count: 2, stiffness: 0.2, source_episode_ids: [], updated_at: 10 }]));
      return;
    }
    if (req.url === '/api/eval/latest' || req.url === '/api/eval/run') {
      res.end(JSON.stringify({ available: true, updated_at: 123, report: { seed: 42, suite: 'bitemporal', passed: true } }));
      return;
    }
    res.end('{}');
  });

  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', () => resolve()));
  const addr = server.address();
  if (!addr || typeof addr === 'string') throw new Error('Invalid address');
  const apiBase = `http://127.0.0.1:${addr.port}`;

  try {
    const live = new LivePythonDataSource(apiBase);
    const tl = await live.queryTimeline(0, 2000, 'dc1', {
      asOfEventIso: '2026-06-01T00:00:00Z',
      asOfWriteIso: '2026-06-02T00:00:00Z',
      includeHistory: true,
      tenantId: 'acme',
      projectId: 'alpha',
      agentId: 'hermes',
    });
    assert.equal(tl[0]?.episode_id, 'ep_bt_1');
    assert.match(requests[0]?.url ?? '', /as_of_event_iso=2026-06-01T00%3A00%3A00Z/);
    assert.match(requests[0]?.url ?? '', /include_history=true/);
    assert.match(requests[0]?.url ?? '', /tenant_id=acme/);

    assert.equal((await live.listScopeAcls('acme', 'alpha'))[0]?.acl_id, 'acl_1');
    const upserted = await live.upsertScopeAcl({
      adminAgentId: 'system_admin',
      tenantId: 'acme',
      projectId: 'alpha',
      targetAgentId: 'claude',
      canRead: true,
      canWrite: false,
    });
    assert.equal(upserted.acl_id, 'acl_2');
    assert.equal((await live.getPartitionStats()).active_partition_count, 2);
    assert.equal((await live.listBridgeStatus('coding_agent_md'))[0]?.bridge_name, 'coding_agent_md');
    const mdRes = await live.syncAgentMarkdown({ agentId: 'system_admin', filePath: 'CLAUDE.md' });
    assert.equal(mdRes.imported_count, 2);
    const obsRes = await live.syncObsidianVault('system_admin', { bidirectional: true });
    assert.equal(obsRes.importedNotes, 2);
    assert.equal((await live.listProceduralPolicies())[0]?.policy_id, 'pol_1');
    assert.equal((await live.getLatestEvalReport()).available, true);
    assert.equal((await live.runEvalSuite({ agentId: 'system_admin', suite: 'bitemporal' })).report?.passed, true);
  } finally {
    await new Promise<void>((resolve) => server.close(() => resolve()));
  }
});
