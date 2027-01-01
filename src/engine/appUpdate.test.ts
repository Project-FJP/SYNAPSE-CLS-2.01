import test from 'node:test';
import assert from 'node:assert/strict';
import { describeUpdate, type UpdateState, type UpdateStatus } from './appUpdate.ts';

const view = (state: UpdateState, extra: Partial<UpdateStatus> = {}) =>
  describeUpdate({
    state,
    instance: 'a',
    current_version: '6.5.0',
    latest_version: '6.6.0',
    loaded_bytes: 20_000_000,
    total_bytes: 57_000_000,
    error: state === 'error' ? 'Update fehlgeschlagen: Kein Netz' : null,
    ...extra,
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
  for (const state of ['checking', 'downloading', 'unpacking', 'verifying', 'restarting'] as const) {
    assert.equal(view(state).action, null);
    assert.equal(view(state).busy, true);
  }
});

test('describeUpdate names versions, size, progress and errors', () => {
  assert.match(view('available').text, /6\.6\.0.*57 MB.*6\.5\.0/);
  assert.match(view('downloading').text, /20 von 57 MB/);
  assert.match(view('error').text, /Kein Netz/);
});

test('describeUpdate offers the switch to the program folder', () => {
  const same = view('available', { migrates: true, latest_version: '6.5.0' });
  assert.equal(same.action?.label, 'Auf schnellen Start umstellen');
  assert.equal(same.action?.name, 'install');
  assert.match(same.text, /6\.5\.0 gibt es jetzt als Programmordner \(57 MB\)/);
  assert.match(
    view('available', { migrates: true }).text,
    /6\.6\.0.*57 MB.*6\.5\.0.*zugleich auf den schnelleren Programmordner/
  );
  assert.equal(view('available').action?.label, 'Update installieren');
  assert.doesNotMatch(view('available').text, /Programmordner/);
  assert.match(view('unpacking').text, /Packe die neue Version aus/);
});
