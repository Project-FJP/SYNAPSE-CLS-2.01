import test from 'node:test';
import assert from 'node:assert/strict';
import { takeLaunchCode } from './launchCode.ts';
import { describeMeaning, type MeaningState } from './meaningSearch.ts';

const status = (state: MeaningState) => ({
  state,
  error: state === 'error' ? 'Kein Netz' : null,
  loaded_bytes: 50_000_000,
  total_bytes: 206_690_052,
  notes_indexed: 3,
  notes_total: 113,
});

test('describeMeaning offers the matching action and never one while work is running', () => {
  assert.equal(describeMeaning(status('on')).action?.enable, false);
  for (const state of ['off', 'missing', 'error'] as const) {
    assert.equal(describeMeaning(status(state)).action?.enable, true);
  }
  for (const state of ['installing', 'indexing', 'blocked', 'unavailable'] as const) {
    assert.equal(describeMeaning(status(state)).action, null);
  }
});

test('describeMeaning names download size before installing and shows progress and errors', () => {
  assert.match(describeMeaning(status('missing')).text, /207 MB/);
  assert.match(describeMeaning(status('installing')).text, /50 von 207 MB/);
  assert.match(describeMeaning(status('indexing')).text, /3 von 113/);
  assert.match(describeMeaning(status('error')).text, /Kein Netz/);
});

test('takeLaunchCode reads the one-time code and removes it from the address bar', () => {
  const replaced: string[] = [];
  const history = { replaceState: (_s: unknown, _t: string, url?: string | URL | null) => void replaced.push(String(url)) };
  assert.equal(takeLaunchCode({ hash: '#code=ab-C_1', pathname: '/', search: '' }, history), 'ab-C_1');
  assert.deepEqual(replaced, ['/']);
  assert.equal(takeLaunchCode({ hash: '#section', pathname: '/', search: '' }, history), null);
});
