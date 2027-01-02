export type ProgramState = 'missing' | 'available' | 'connected' | 'other' | 'disabled' | 'unreadable';

/** Eine Datenbankdatei, wie SYNAPSE sie sieht; notes ist null, wenn sie sich nicht lesen lässt. */
export interface DatabaseInfo {
  path: string;
  exists: boolean;
  notes: number | null;
}

/** Was das Umstellen eines Eintrags auf dieses SYNAPSE an der Datenbank änderte. */
export interface DatabaseSwitch {
  current: DatabaseInfo;
  target: DatabaseInfo;
  /** Von einer Datenbank mit Notizen auf eine leere: braucht eine zweite Bestätigung. */
  to_empty: boolean;
}

export interface IntegrationProgram {
  id: string;
  name: string;
  state: ProgramState;
  detail: string | null;
  config_path: string;
  reload_hint: string;
  /** Gesetzt, wenn der Eintrag bisher eine andere Datenbank nutzt. */
  switch: DatabaseSwitch | null;
}

export interface IntegrationTemplate {
  id: string;
  name: string;
  hint: string;
}

export type ContextState = 'missing' | 'off' | 'on' | 'other' | 'unreadable';

/** Ob Claude Code zu Beginn einer Sitzung Wissen aus SYNAPSE liest. */
export interface ClaudeContext {
  state: ContextState;
  detail: string | null;
  config_path: string;
  switch: DatabaseSwitch | null;
}

export type RulesState = 'missing' | 'off' | 'on' | 'outdated' | 'unreadable';

/** Anweisungsdatei eines Programms, in der die Speicherregeln stehen können. */
export interface RulesFile {
  id: string;
  name: string;
  state: RulesState;
  detail: string | null;
  path: string;
}

export type ChangedRules = RulesFile & { backup: string | null };

export interface HermesMemoryStatus {
  folder: string;
  found: number;
  new: number;
  imported: number;
  problems: string[];
}

export interface IntegrationOverview {
  /** Die Datenbank dieses SYNAPSE: auf sie zeigt jeder Eintrag nach dem Verbinden. */
  database: DatabaseInfo;
  programs: IntegrationProgram[];
  /** Letzte Notiz je Programm in Sekunden seit 1970; null, wenn es noch nie gespeichert hat. */
  last_saved: Record<string, number | null>;
  claude_context: ClaudeContext;
  rules: { text: string; files: RulesFile[] };
  templates: IntegrationTemplate[];
}

export interface FilledTemplate extends IntegrationTemplate {
  text: string;
}

export type ChangedProgram = IntegrationProgram & { backup: string | null };
export type IntegrationAction = 'connect' | 'disconnect';

export interface ProgramView {
  text: string;
  tone: 'neutral' | 'ok' | 'error';
  actions: { label: string; name: IntegrationAction }[];
}

const CONNECT = (label: string) => ({ label, name: 'connect' }) as const;
const DISCONNECT = { label: 'Trennen', name: 'disconnect' } as const;

export function describeProgram(program: IntegrationProgram): ProgramView {
  switch (program.state) {
    case 'missing':
      return { text: 'Auf diesem Rechner nicht gefunden.', tone: 'neutral', actions: [] };
    case 'available':
      return { text: 'Gefunden, noch nicht verbunden.', tone: 'neutral', actions: [CONNECT('Verbinden')] };
    case 'connected':
      return { text: 'Verbunden.', tone: 'ok', actions: [DISCONNECT] };
    case 'disabled':
      return {
        text: 'Eingetragen, aber im Programm ausgeschaltet.',
        tone: 'neutral',
        actions: [CONNECT('Einschalten'), DISCONNECT],
      };
    case 'other':
      return {
        text: program.switch
          ? `Nutzt eine andere Datenbank: ${describeDatabase(program.switch.current)}`
          : `Verbunden mit einem anderen SYNAPSE${program.detail ? `: ${program.detail}` : '.'}`,
        tone: 'neutral',
        actions: [CONNECT('Auf dieses SYNAPSE umstellen'), DISCONNECT],
      };
    case 'unreadable':
      return { text: program.detail ?? 'Konfiguration nicht lesbar.', tone: 'error', actions: [] };
  }
}

const DAY = 86_400;
const QUIET_DAYS = 7;

/** Wann ein verbundenes Programm zuletzt gespeichert hat; quiet hebt lange Stille hervor. */
export function describeLastSaved(
  program: IntegrationProgram,
  savedAt: number | null | undefined,
  now = Date.now() / 1000
): { text: string; quiet: boolean } | null {
  if (program.state !== 'connected' || savedAt === undefined) return null;
  // Beide Claude-Programme melden sich bei SYNAPSE mit demselben Namen.
  const shared = program.id === 'claude-desktop' ? ' (zusammen mit Claude Code)' : '';
  if (savedAt === null) return { text: `Hat noch nichts gespeichert${shared}.`, quiet: true };
  const date = new Date(savedAt * 1000).toLocaleString('de-DE', { dateStyle: 'medium', timeStyle: 'short' });
  const days = Math.floor((now - savedAt) / DAY);
  const quiet = days >= QUIET_DAYS;
  return { text: `Zuletzt gespeichert${shared}: ${date}${quiet ? `, vor ${days} Tagen` : ''}`, quiet };
}

export function describeChange(changed: ChangedProgram, action: IntegrationAction): string {
  const done = action === 'connect' ? `${changed.name} ist eingetragen.` : `SYNAPSE ist aus ${changed.name} entfernt.`;
  const saved = changed.backup ? ` Sicherung der alten Datei: ${changed.backup}` : '';
  return `${done} ${changed.reload_hint}${saved}`;
}

export function describeContext(context: ClaudeContext): { text: string; action: { label: string; enabled: boolean } | null } {
  switch (context.state) {
    case 'missing':
      return { text: 'Claude Code wurde auf diesem Rechner nicht gefunden.', action: null };
    case 'off':
      return { text: 'Ausgeschaltet.', action: { label: 'Einschalten', enabled: true } };
    case 'on':
      return { text: 'Eingeschaltet, gilt ab der nächsten Sitzung.', action: { label: 'Ausschalten', enabled: false } };
    case 'other':
      return {
        text: context.switch
          ? `Nutzt eine andere Datenbank: ${describeDatabase(context.switch.current)}`
          : 'Zeigt auf ein anderes SYNAPSE.',
        action: { label: 'Auf dieses SYNAPSE umstellen', enabled: true },
      };
    case 'unreadable':
      return { text: context.detail ?? 'Einstellungen nicht lesbar.', action: null };
  }
}

type RulesActions = { label: string; enabled: boolean }[];

export function describeRules(file: RulesFile): { text: string; actions: RulesActions } {
  const remove = { label: 'Entfernen', enabled: false };
  switch (file.state) {
    case 'missing':
      return { text: file.detail ?? 'Auf diesem Rechner nicht gefunden.', actions: [] };
    case 'off':
      return { text: 'Noch nicht eingetragen.', actions: [{ label: 'Eintragen', enabled: true }] };
    case 'on':
      return { text: 'Eingetragen.', actions: [remove] };
    case 'outdated':
      return { text: 'Eine andere Fassung ist eingetragen.', actions: [{ label: 'Aktualisieren', enabled: true }, remove] };
    case 'unreadable':
      return { text: file.detail ?? 'Anweisungsdatei nicht lesbar.', actions: [] };
  }
}

export function describeRulesChange(changed: ChangedRules): string {
  const done = changed.state === 'on' ? 'eingetragen, sie gelten ab der nächsten Sitzung.' : 'entfernt.';
  return `${changed.name}: Speicherregeln ${done}${changed.backup ? ` Sicherung der alten Datei: ${changed.backup}` : ''}`;
}

const sections = (count: number) => (count === 1 ? '1 Erinnerung' : `${count} Erinnerungen`);

export function describeHermesMemory(status: HermesMemoryStatus): string {
  if (status.found === 0) return `Keine Erinnerungen in ${status.folder} gefunden.`;
  if (status.imported > 0) return `${sections(status.imported)} übernommen.`;
  if (status.new === 0) return `Alle ${sections(status.found)} sind schon in SYNAPSE.`;
  return `${sections(status.found)} gefunden, davon ${status.new} neu.`;
}

const notes = (count: number) => (count === 1 ? '1 Notiz' : `${count} Notizen`);

export function describeNotes(database: DatabaseInfo): string {
  if (!database.exists) return 'nicht vorhanden';
  if (database.notes === null) return 'nicht lesbar';
  return database.notes === 0 ? 'leer' : notes(database.notes);
}

export function describeDatabase(database: DatabaseInfo): string {
  return `${database.path} (${describeNotes(database)})`;
}

export type SwitchStep = 1 | 2;

/** Nach einem Klick: erst fragen, bei einer leeren neuen Datenbank ein zweites Mal, dann umstellen. */
export function nextSwitchStep(change: DatabaseSwitch, asked: SwitchStep | null): SwitchStep | 'switch' {
  if (asked === null) return 1;
  return asked === 1 && change.to_empty ? 2 : 'switch';
}

/** Die Rückfrage vor dem Umstellen: erst beide Datenbanken, bei einer leeren neuen noch eine Warnung. */
export function describeSwitch(name: string, change: DatabaseSwitch, step: SwitchStep): { text: string; confirm: string } {
  if (step === 1) {
    return {
      text: `${name} nutzt bisher ${describeDatabase(change.current)}. Nach dem Umstellen nutzt es ${describeDatabase(change.target)}.`,
      confirm: change.to_empty ? 'Weiter' : 'Umstellen',
    };
  }
  const count = change.current.notes;
  const lost = count ? `keine der ${notes(count)}` : 'keine der Notizen';
  return {
    text:
      `Die neue Datenbank ist ${describeNotes(change.target)}. ${name} sieht danach ${lost} aus ` +
      `${change.current.path} mehr. Gelöscht wird dort nichts.`,
    confirm: 'Trotzdem auf die leere Datenbank umstellen',
  };
}

/** Was der Server als Bestätigung erwartet: die gezeigte bisherige Datenbank und gegebenenfalls das Ja zur leeren. */
export function switchConfirmation(change: DatabaseSwitch): { replace: string; accept_empty: boolean } {
  return { replace: change.current.path, accept_empty: change.to_empty };
}
