import test from 'node:test';
import assert from 'node:assert/strict';
import { describeUpdate, type UpdateState } from './appUpdate.ts';

const view = (state: UpdateState) =>
  describeUpdate({
    state,
    instance: 'a',
    current_version: '6.5.0',
    latest_version: '6.6.0',
    loaded_bytes: 20_000_000,
    total_bytes: 57_000_000,
    error: state === 'error' ? 'Update fehlgeschlagen: Kein Netz' : null,
  });

test('describeUpdate offers exactly the next possible step', () => {
  for (const state of ['idle', 'current', 'pending', 'error'] as const) {
    assert.equal(view(state).action?.name, 'check');
  }
  assert.equal(view('available').action?.name, 'install');
  assert.equal(view('ready').action?.name, 'restart');
  assert.equal(view('unavailable').action, null);
});

test('describeUpdate offers nothing while work is running', () => {
  for (const state of ['checking', 'downloading', 'verifying', 'restarting'] as const) {
    assert.equal(view(state).action, null);
    assert.equal(view(state).busy, true);
  }
});

test('describeUpdate names versions, size, progress and errors', () => {
  assert.match(view('available').text, /6\.6\.0.*57 MB.*6\.5\.0/);
  assert.match(view('downloading').text, /20 von 57 MB/);
  assert.match(view('error').text, /Kein Netz/);
});
