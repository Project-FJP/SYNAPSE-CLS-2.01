import test from 'node:test';
import assert from 'node:assert/strict';
import { startUiStateSync, type UiValues } from './uiState.ts';

const SETTINGS = 'synapse_observatory_settings_v2';
const WINDOWS = 'synapse_observatory_windows_v2';
const SIDEBAR = 'synapse_observatory_sidebar_collapsed_v1';
const SYNCED = 'synapse_ui_state_synced_v1';

function fakeStorage(entries: Record<string, string> = {}) {
  const store = new Map(Object.entries(entries));
  return {
    store,
    getItem: (key: string) => store.get(key) ?? null,
    setItem: (key: string, value: string) => void store.set(key, value),
    removeItem: (key: string) => void store.delete(key),
  };
}

function fakeServer(values: UiValues | Error) {
  const saved: UiValues[] = [];
  return {
    saved,
    load: async () => {
      if (values instanceof Error) throw values;
      return values;
    },
    save: async (next: UiValues) => {
      saved.push(next);
    },
  };
}

async function until(done: () => boolean): Promise<void> {
  for (let i = 0; i < 200 && !done(); i++) await new Promise((resolve) => setTimeout(resolve, 1));
}

test('a window on a new port takes what the server keeps and reloads once', async () => {
  const storage = fakeStorage();
  const server = fakeServer({ [SETTINGS]: '{"refreshIntervalMs":9000}', [WINDOWS]: '[{"id":"settings"}]' });
  let reloads = 0;
  const stop = await startUiStateSync(server, storage, { reload: () => reloads++, intervalMs: 1 });
  assert.equal(stop, null);
  assert.equal(reloads, 1);
  assert.equal(storage.getItem(SETTINGS), '{"refreshIntervalMs":9000}');
  assert.equal(storage.getItem(WINDOWS), '[{"id":"settings"}]');
  assert.deepEqual(server.saved, []);
});

test('a window in step with the server only sends later changes', async () => {
  const values = { [SETTINGS]: '{}' };
  const storage = fakeStorage({ ...values, [SYNCED]: JSON.stringify(values) });
  const server = fakeServer(values);
  let reloads = 0;
  const stop = await startUiStateSync(server, storage, { reload: () => reloads++, intervalMs: 1 });
  try {
    storage.setItem(SIDEBAR, '1');
    await until(() => server.saved.length > 0);
    assert.equal(reloads, 0);
    assert.deepEqual(server.saved, [{ [SETTINGS]: '{}', [SIDEBAR]: '1' }]);
    assert.equal(storage.getItem(SYNCED), JSON.stringify({ [SETTINGS]: '{}', [SIDEBAR]: '1' }));
  } finally {
    stop?.();
  }
});

test('a change the server missed before the window closed wins over the older copy', async () => {
  const old = { [SETTINGS]: '{}' };
  const storage = fakeStorage({ ...old, [SIDEBAR]: '1', [SYNCED]: JSON.stringify(old) });
  const server = fakeServer(old);
  let reloads = 0;
  const stop = await startUiStateSync(server, storage, { reload: () => reloads++, intervalMs: 1 });
  try {
    await until(() => server.saved.length > 0);
    assert.equal(reloads, 0);
    assert.deepEqual(server.saved, [{ [SETTINGS]: '{}', [SIDEBAR]: '1' }]);
  } finally {
    stop?.();
  }
});

test('the server wins when another port changed it since', async () => {
  const old = { [SETTINGS]: '{}' };
  const storage = fakeStorage({ ...old, [SIDEBAR]: '1', [SYNCED]: JSON.stringify(old) });
  const server = fakeServer({ [SETTINGS]: '{"theme":"neu"}' });
  let reloads = 0;
  const stop = await startUiStateSync(server, storage, { reload: () => reloads++, intervalMs: 1 });
  assert.equal(stop, null);
  assert.equal(reloads, 1);
  assert.equal(storage.getItem(SETTINGS), '{"theme":"neu"}');
  assert.equal(storage.getItem(SIDEBAR), null);
});

test('an empty server learns what the window already knows', async () => {
  const storage = fakeStorage({ [WINDOWS]: '[]', synapse_observatory_engine_v2: '{"episodes":[]}' });
  const server = fakeServer({});
  let reloads = 0;
  const stop = await startUiStateSync(server, storage, { reload: () => reloads++, intervalMs: 1 });
  try {
    await until(() => server.saved.length > 0);
    assert.equal(reloads, 0);
    // Der Zwischenstand der lokalen Engine ist keine Vorliebe und bleibt im Fenster.
    assert.deepEqual(server.saved, [{ [WINDOWS]: '[]' }]);
  } finally {
    stop?.();
  }
});

test('without a store on the server the window keeps using its own storage', async () => {
  const storage = fakeStorage({ [WINDOWS]: '[]' });
  const server = fakeServer(new Error('HTTP 404'));
  let reloads = 0;
  assert.equal(await startUiStateSync(server, storage, { reload: () => reloads++, intervalMs: 1 }), null);
  assert.equal(reloads, 0);
  assert.deepEqual(server.saved, []);
  assert.equal(storage.getItem(WINDOWS), '[]');
});
