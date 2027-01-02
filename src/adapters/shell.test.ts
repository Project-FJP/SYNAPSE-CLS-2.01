import assert from 'node:assert/strict';
import { test } from 'node:test';
import { detectDesktopShell } from './shell.ts';

test('Desktop-Layout per ?shell=desktop oder im pywebview-Fenster', () => {
  assert.equal(detectDesktopShell({ search: '?shell=desktop' }, {}), true);
  assert.equal(detectDesktopShell({ search: '?window=main&shell=desktop' }, undefined), true);
  assert.equal(detectDesktopShell({ search: '' }, { pywebview: {} }), true);
  assert.equal(detectDesktopShell({ search: '?shell=browser' }, {}), false);
  assert.equal(detectDesktopShell({ search: '' }, undefined), false);
});
