import test from 'node:test';
import assert from 'node:assert/strict';
import { describeVault, type VaultStatus } from './vault.ts';

const connected: VaultStatus = {
  vaults: ['/v'],
  path: '/v',
  folder: '/v/notes',
  error: null,
  problems: [],
  notes: 113,
  synced_at: 1_798_700_000,
};

test('describeVault names the number of notes, the folder and the time', () => {
  assert.match(describeVault(connected).text, /^113 Notizen in \/v\/notes, zuletzt abgeglichen um \d\d:\d\d Uhr\.$/);
  assert.match(describeVault({ ...connected, notes: 1 }).text, /^1 Notiz in/);
});

test('describeVault shows an error before everything else', () => {
  assert.deepEqual(describeVault({ ...connected, error: 'Laufwerk fehlt' }), { text: 'Laufwerk fehlt', isError: true });
});

test('describeVault tells a missing vault from one that is not connected yet', () => {
  assert.match(describeVault({ ...connected, path: null }).text, /Noch kein Vault verbunden/);
  assert.match(describeVault({ ...connected, path: null, vaults: [] }).text, /Kein Vault gefunden/);
  assert.match(describeVault({ ...connected, synced_at: undefined }).text, /erste Abgleich/);
});
