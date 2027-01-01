import test, { type TestContext } from 'node:test';
import assert from 'node:assert/strict';
import { osClient, setOsBridgeToken } from './osClient.ts';

/** Ersetzt fetch für einen Test; die Aufrufe zeigen, was der Client wirklich verschickt hätte. */
function recordFetch(t: TestContext): { url: string; headers: Headers }[] {
  const calls: { url: string; headers: Headers }[] = [];
  const realFetch = globalThis.fetch;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ url: String(input), headers: new Headers(init?.headers) });
    return new Response('{"status":"ok"}', { status: 200 });
  }) as typeof fetch;
  t.after(() => {
    globalThis.fetch = realFetch;
    setOsBridgeToken(undefined);
  });
  return calls;
}

test('osClient fragt ohne OS-Token nicht an (Seite vom Python-Server)', async (t) => {
  const calls = recordFetch(t);
  setOsBridgeToken(undefined);

  await assert.rejects(osClient.getHealth(), /OS-Bridge/);
  await assert.rejects(osClient.saveWindows([]), /OS-Bridge/);
  assert.equal(calls.length, 0);
});

test('osClient schickt mit OS-Token das Token mit (Node-Server)', async (t) => {
  const calls = recordFetch(t);
  setOsBridgeToken('bridge-token');

  await osClient.getHealth();

  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, '/api/os/health');
  assert.equal(calls[0].headers.get('X-Synapse-OS-Token'), 'bridge-token');
});
