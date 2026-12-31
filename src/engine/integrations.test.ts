import test from 'node:test';
import assert from 'node:assert/strict';
import { describeChange, describeProgram, type ProgramState } from './integrations.ts';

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
