import test from 'node:test';
import assert from 'node:assert/strict';
import {
  describeContext,
  describeDatabase,
  describeHermesMemory,
  describeChange,
  describeLastSaved,
  describeProgram,
  describeRules,
  describeRulesChange,
  describeSwitch,
  nextSwitchStep,
  switchConfirmation,
  type DatabaseSwitch,
  type ProgramState,
} from './integrations.ts';

const program = (state: ProgramState, detail: string | null = null) => ({
  id: 'hermes',
  name: 'Hermes Agent',
  state,
  detail,
  config_path: '/home/a/.hermes/config.yaml',
  reload_hint: 'Hermes neu starten.',
  switch: null,
});

const realToEmpty: DatabaseSwitch = {
  current: { path: 'C:\\Users\\a\\synapse.db', exists: true, notes: 113 },
  target: { path: 'C:\\Temp\\test\\synapse.db', exists: true, notes: 0 },
  to_empty: true,
};

const actions = (state: ProgramState) => describeProgram(program(state)).actions.map((a) => a.name);

test('describeProgram offers only the steps that make sense', () => {
  assert.deepEqual(actions('missing'), []);
  assert.deepEqual(actions('unreadable'), []);
  assert.deepEqual(actions('available'), ['connect']);
  assert.deepEqual(actions('connected'), ['disconnect']);
  assert.deepEqual(actions('other'), ['connect', 'disconnect']);
  assert.deepEqual(actions('disabled'), ['connect', 'disconnect']);
});

test('describeLastSaved makes long silence of a connected program stand out', () => {
  const now = 1_800_000_000;
  const connected = program('connected');
  assert.equal(describeLastSaved(program('available'), null, now), null);
  assert.deepEqual(describeLastSaved(connected, null, now), { text: 'Hat noch nichts gespeichert.', quiet: true });
  assert.equal(describeLastSaved(connected, now - 3600, now)?.quiet, false);
  const old = describeLastSaved(connected, now - 10 * 86_400, now);
  assert.match(old?.text ?? '', /^Zuletzt gespeichert: .*2027.*, vor 10 Tagen$/);
  assert.equal(old?.quiet, true);
  assert.match(describeLastSaved({ ...connected, id: 'claude-desktop' }, null, now)?.text ?? '', /Claude Code/);
});

test('describeProgram names the foreign installation and the read error', () => {
  assert.match(describeProgram(program('other', 'C:\\alt\\synapse-cls.exe')).text, /C:\\alt\\synapse-cls\.exe/);
  assert.equal(describeProgram(program('unreadable', 'Kommentare in JSON')).text, 'Kommentare in JSON');
});

test('describeProgram names the other database with its notes', () => {
  const text = describeProgram({ ...program('other'), switch: realToEmpty }).text;
  assert.equal(text, 'Nutzt eine andere Datenbank: C:\\Users\\a\\synapse.db (113 Notizen)');
});

test('describeDatabase tells empty, missing and unreadable apart', () => {
  const db = { path: '/d/synapse.db', exists: true, notes: 1 };
  assert.equal(describeDatabase(db), '/d/synapse.db (1 Notiz)');
  assert.equal(describeDatabase({ ...db, notes: 0 }), '/d/synapse.db (leer)');
  assert.equal(describeDatabase({ ...db, notes: null }), '/d/synapse.db (nicht lesbar)');
  assert.equal(describeDatabase({ ...db, exists: false, notes: 0 }), '/d/synapse.db (nicht vorhanden)');
});

test('describeSwitch asks twice before a switch from notes to an empty database', () => {
  assert.deepEqual([null, 1, 2].map((asked) => nextSwitchStep(realToEmpty, asked as 1 | 2 | null)), [1, 2, 'switch']);
  const first = describeSwitch('Claude Desktop', realToEmpty, 1);
  assert.match(first.text, /bisher C:\\Users\\a\\synapse\.db \(113 Notizen\)/);
  assert.match(first.text, /C:\\Temp\\test\\synapse\.db \(leer\)/);
  assert.match(describeSwitch('Claude Desktop', realToEmpty, 2).text, /keine der 113 Notizen/);
  assert.deepEqual(switchConfirmation(realToEmpty), { replace: 'C:\\Users\\a\\synapse.db', accept_empty: true });

  const filled = { ...realToEmpty, target: { ...realToEmpty.target, notes: 5 }, to_empty: false };
  assert.deepEqual([null, 1].map((asked) => nextSwitchStep(filled, asked as 1 | null)), [1, 'switch']);
  assert.equal(switchConfirmation(filled).accept_empty, false);
});

test('describeChange tells the next step and where the backup is', () => {
  const text = describeChange({ ...program('connected'), backup: '/b/config.yaml.vor-synapse-1' }, 'connect');
  assert.match(text, /Hermes neu starten\./);
  assert.match(text, /vor-synapse-1/);
  assert.doesNotMatch(describeChange({ ...program('available'), backup: null }, 'disconnect'), /Sicherung/);
});

test('describeContext offers the opposite of the present state', () => {
  const context = { detail: null, config_path: '/c', switch: null };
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

test('describeRules offers only the steps that make sense', () => {
  const file = { id: 'hermes', name: 'Hermes Agent', detail: null, path: '/h/SOUL.md' };
  const steps = (state: 'missing' | 'off' | 'on' | 'outdated' | 'unreadable') =>
    describeRules({ ...file, state }).actions.map((a) => a.label);
  assert.deepEqual(steps('missing'), []);
  assert.deepEqual(steps('unreadable'), []);
  assert.deepEqual(steps('off'), ['Eintragen']);
  assert.deepEqual(steps('on'), ['Entfernen']);
  assert.deepEqual(steps('outdated'), ['Aktualisieren', 'Entfernen']);
  assert.match(describeRulesChange({ ...file, state: 'on', backup: '/h/alt' }), /nächsten Sitzung.*\/h\/alt/);
  assert.equal(describeRulesChange({ ...file, state: 'off', backup: null }), 'Hermes Agent: Speicherregeln entfernt.');
});
