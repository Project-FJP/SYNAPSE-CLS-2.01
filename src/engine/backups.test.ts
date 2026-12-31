import test from 'node:test';
import assert from 'node:assert/strict';
import { describeBackup, describeBackups, type BackupEntry } from './backups.ts';

const entry: BackupEntry = { name: 'a.db', kind: 'daily', created_at: 1_798_700_000, size_bytes: 2_540_000, notes: 113 };

test('describeBackup names time, reason, notes and size', () => {
  assert.match(describeBackup(entry), /2026.*täglich, 113 Notizen, 2,5 MB/);
  assert.match(describeBackup({ ...entry, notes: 1 }), /1 Notiz,/);
  assert.match(describeBackup({ ...entry, notes: null }), /nicht lesbar/);
});

test('describeBackups shows a failed backup before everything else', () => {
  assert.deepEqual(describeBackups({ folder: '/b', error: 'Datenträger voll', backups: [entry] }), {
    text: 'Datenträger voll',
    isError: true,
  });
  assert.match(describeBackups({ folder: '/b', error: null, backups: [] }).text, /Noch keine/);
});
