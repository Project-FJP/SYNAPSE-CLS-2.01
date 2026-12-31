import test from 'node:test';
import assert from 'node:assert/strict';
import {
  describeContext,
  describeHermesMemory, describeChange, describeProgram, type ProgramState } from './integrations.ts';

const program = (state: ProgramState, detail: string | null = null) => ({
  id: 'hermes',
  name: 'Hermes Agent',
  state,
  detail,
  config_path: '/home/a/.hermes/config.yaml',
  reload_hint: 'Hermes neu starten.',
});

const actions = (state: ProgramState) => describeProgram(program(state)).actions.map((a) => a.name);

test('describeProgram offers only the steps that make sense', () => {
  assert.deepEqual(actions('missing'), []);
  assert.deepEqual(actions('unreadable'), []);
  assert.deepEqual(actions('available'), ['connect']);
  assert.deepEqual(actions('connected'), ['disconnect']);
  assert.deepEqual(actions('other'), ['connect', 'disconnect']);
  assert.deepEqual(actions('disabled'), ['connect', 'disconnect']);
});

test('describeProgram names the foreign installation and the read error', () => {
  assert.match(describeProgram(program('other', 'C:\\alt\\synapse-cls.exe')).text, /C:\\alt\\synapse-cls\.exe/);
  assert.equal(describeProgram(program('unreadable', 'Kommentare in JSON')).text, 'Kommentare in JSON');
});

test('describeChange tells the next step and where the backup is', () => {
  const text = describeChange({ ...program('connected'), backup: '/b/config.yaml.vor-synapse-1' }, 'connect');
  assert.match(text, /Hermes neu starten\./);
  assert.match(text, /vor-synapse-1/);
  assert.doesNotMatch(describeChange({ ...program('available'), backup: null }, 'disconnect'), /Sicherung/);
});

test('describeContext offers the opposite of the present state', () => {
  const context = { detail: null, config_path: '/c' };
  assert.equal(describeContext({ ...context, state: 'off' }).action?.enabled, true);
  assert.equal(describeContext({ ...context, state: 'on' }).action?.enabled, false);
  assert.equal(describeContext({ ...context, state: 'missing' }).action, null);
  assert.equal(describeContext({ ...context, state: 'unreadable', detail: 'kaputt' }).text, 'kaputt');
});

test('describeHermesMemory counts what is new and what was taken over', () => {
  const status = { folder: '/h', found: 10, new: 4, imported: 0, problems: [] };
  assert.equal(describeHermesMemory(status), '10 Erinnerungen gefunden, davon 4 neu.');
  assert.equal(describeHermesMemory({ ...status, new: 0 }), 'Alle 10 Erinnerungen sind schon in SYNAPSE.');
  assert.equal(describeHermesMemory({ ...status, new: 0, imported: 1 }), '1 Erinnerung übernommen.');
  assert.match(describeHermesMemory({ ...status, found: 0, new: 0 }), /Keine Erinnerungen in \/h/);
});
