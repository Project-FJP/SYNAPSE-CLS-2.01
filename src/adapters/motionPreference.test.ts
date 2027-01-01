import assert from 'node:assert/strict';
import { test } from 'node:test';
import { MOTION_SETTING_KEY, readMotionSetting, writeMotionSetting } from './motionPreference.ts';
import { isAppHidden } from './windowVisibility.ts';

function memoryStorage(initial: Record<string, string> = {}) {
  const data = new Map(Object.entries(initial));
  return {
    getItem: (k: string) => data.get(k) ?? null,
    setItem: (k: string, v: string) => void data.set(k, v),
    removeItem: (k: string) => void data.delete(k),
    data,
  };
}

test('„Animationen reduzieren“: fehlt der Eintrag oder ist er unbekannt, gilt das System (null)', () => {
  assert.equal(readMotionSetting(memoryStorage()), null);
  assert.equal(readMotionSetting(memoryStorage({ [MOTION_SETTING_KEY]: 'vielleicht' })), null);
  assert.equal(readMotionSetting(null), null);
  const broken = { getItem: () => { throw new Error('gesperrt'); } };
  assert.equal(readMotionSetting(broken), null);
});

test('„Animationen reduzieren“: Wahl speichern und zurück zur Systemeinstellung', () => {
  const storage = memoryStorage();
  writeMotionSetting(storage, true);
  assert.equal(readMotionSetting(storage), true);
  writeMotionSetting(storage, false);
  assert.equal(readMotionSetting(storage), false);
  writeMotionSetting(storage, null);
  assert.equal(storage.data.has(MOTION_SETTING_KEY), false);
  assert.equal(readMotionSetting(storage), null);
});

test('Verborgen, wenn der Browser den Tab verdeckt oder die Desktop-App minimiert ist', () => {
  assert.equal(isAppHidden(false, false), false);
  assert.equal(isAppHidden(true, false), true);
  assert.equal(isAppHidden(false, true), true);
});
