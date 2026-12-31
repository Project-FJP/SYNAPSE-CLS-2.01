import test from 'node:test';
import assert from 'node:assert/strict';
import { takeLaunchToken } from './launchToken.ts';

function fakeTab(hash: string, stored: Record<string, string> = {}) {
  const replaced: string[] = [];
  const store = new Map(Object.entries(stored));
  return {
    replaced,
    store,
    location: { hash, origin: 'http://127.0.0.1:8123', pathname: '/', search: '?window=settings' },
    history: { replaceState: (_s: unknown, _t: string, url: string) => void replaced.push(url) },
    storage: {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
    },
  };
}

test('takeLaunchToken reads the token, removes it from the address bar and targets its own server', () => {
  const tab = fakeTab('#token=abc-123_x');
  const launch = takeLaunchToken(tab.location, tab.history, tab.storage);
  assert.deepEqual(launch, { token: 'abc-123_x', apiBase: 'http://127.0.0.1:8123' });
  assert.deepEqual(tab.replaced, ['/?window=settings']);
});

test('takeLaunchToken still knows the token after a reload of the same tab', () => {
  const tab = fakeTab('#token=abc-123_x');
  takeLaunchToken(tab.location, tab.history, tab.storage);
  tab.location.hash = '';
  assert.equal(takeLaunchToken(tab.location, tab.history, tab.storage)?.token, 'abc-123_x');
});

test('takeLaunchToken returns null and leaves other fragments alone', () => {
  const tab = fakeTab('#section');
  assert.equal(takeLaunchToken(tab.location, tab.history, tab.storage), null);
  assert.deepEqual(tab.replaced, []);
});
