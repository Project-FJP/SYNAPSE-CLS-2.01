import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  clampUiScale,
  isBrowserShortcut,
  isEditableTarget,
  isZoomShortcut,
  readUiScale,
  UI_SCALE_KEY,
} from './desktopHabits.ts';

const key = (k: string, mods: Partial<Record<'ctrlKey' | 'metaKey' | 'shiftKey' | 'altKey', boolean>> = {}) => ({
  key: k,
  ctrlKey: false,
  metaKey: false,
  shiftKey: false,
  altKey: false,
  ...mods,
});

test('Browser-Tasten ohne Wirkung: neu laden, drucken, Quelltext, speichern, Verlauf', () => {
  for (const k of ['r', 'R', 'p', 'u', 's']) {
    assert.equal(isBrowserShortcut(key(k, { ctrlKey: true })), true, `Strg+${k}`);
  }
  assert.equal(isBrowserShortcut(key('F5')), true);
  assert.equal(isBrowserShortcut(key('r', { ctrlKey: true, shiftKey: true })), true);
  assert.equal(isBrowserShortcut(key('ArrowLeft', { altKey: true })), true);
  assert.equal(isBrowserShortcut(key('BrowserBack')), true);
});

test('Zoom-Tasten getrennt: nur sie ersetzt die Oberflächengröße', () => {
  for (const k of ['+', '=', '-', '0']) {
    assert.equal(isZoomShortcut(key(k, { ctrlKey: true })), true, `Strg+${k}`);
    assert.equal(isBrowserShortcut(key(k, { ctrlKey: true })), false, `Strg+${k} ist kein Neu-laden`);
  }
  assert.equal(isZoomShortcut(key('-')), false);
  assert.equal(isZoomShortcut(key('0', { ctrlKey: true, altKey: true })), false);
});

test('Tasten der App bleiben frei: Strg+K, Alt+N, Alt+1, Strg+C/V/A, Tippen', () => {
  assert.equal(isBrowserShortcut(key('k', { ctrlKey: true })), false);
  assert.equal(isBrowserShortcut(key('n', { altKey: true })), false);
  assert.equal(isBrowserShortcut(key('1', { altKey: true })), false);
  for (const k of ['c', 'v', 'x', 'a', 'z']) assert.equal(isBrowserShortcut(key(k, { ctrlKey: true })), false);
  assert.equal(isBrowserShortcut(key('r')), false);
});

test('Kontextmenü des Browsers nur in Textfeldern', () => {
  const fake = (match: string | null, type?: string) => ({
    closest: (sel: string) => {
      if (sel === 'input') return match === 'input' ? { type } : null;
      return match === 'textarea' ? {} : null;
    },
  });
  assert.equal(isEditableTarget(fake('textarea') as unknown as EventTarget), true);
  assert.equal(isEditableTarget(fake('input', 'text') as unknown as EventTarget), true);
  assert.equal(isEditableTarget(fake('input', 'search') as unknown as EventTarget), true);
  assert.equal(isEditableTarget(fake('input', 'checkbox') as unknown as EventTarget), false);
  assert.equal(isEditableTarget(fake(null) as unknown as EventTarget), false);
  assert.equal(isEditableTarget(null), false);
});

test('Oberflächengröße bleibt zwischen 90 und 125 %', () => {
  assert.equal(clampUiScale(80), 90);
  assert.equal(clampUiScale(140), 125);
  assert.equal(clampUiScale('110'), 110);
  assert.equal(clampUiScale('abc'), 100);
  assert.equal(clampUiScale(Number.NaN), 100);
  assert.equal(readUiScale({ getItem: (k: string) => (k === UI_SCALE_KEY ? '125' : null) }), 125);
  assert.equal(readUiScale({ getItem: () => null }), 100);
  assert.equal(
    readUiScale({
      getItem: () => {
        throw new Error('gesperrt');
      },
    }),
    100
  );
});
