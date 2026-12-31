export type ProgramState = 'missing' | 'available' | 'connected' | 'other' | 'disabled' | 'unreadable';

export interface IntegrationProgram {
  id: string;
  name: string;
  state: ProgramState;
  detail: string | null;
  config_path: string;
  reload_hint: string;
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
}

export interface HermesMemoryStatus {
  folder: string;
  found: number;
  new: number;
  imported: number;
  problems: string[];
}

export interface IntegrationOverview {
  programs: IntegrationProgram[];
  claude_context: ClaudeContext;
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
        text: `Verbunden mit einem anderen SYNAPSE oder einer anderen Datenbank${program.detail ? `: ${program.detail}` : '.'}`,
        tone: 'neutral',
        actions: [CONNECT('Auf dieses SYNAPSE umstellen'), DISCONNECT],
      };
    case 'unreadable':
      return { text: program.detail ?? 'Konfiguration nicht lesbar.', tone: 'error', actions: [] };
  }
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
        text: 'Zeigt auf ein anderes SYNAPSE oder eine andere Datenbank.',
        action: { label: 'Auf dieses SYNAPSE umstellen', enabled: true },
      };
    case 'unreadable':
      return { text: context.detail ?? 'Einstellungen nicht lesbar.', action: null };
  }
}

const sections = (count: number) => (count === 1 ? '1 Erinnerung' : `${count} Erinnerungen`);

export function describeHermesMemory(status: HermesMemoryStatus): string {
  if (status.found === 0) return `Keine Erinnerungen in ${status.folder} gefunden.`;
  if (status.imported > 0) return `${sections(status.imported)} übernommen.`;
  if (status.new === 0) return `Alle ${sections(status.found)} sind schon in SYNAPSE.`;
  return `${sections(status.found)} gefunden, davon ${status.new} neu.`;
}
