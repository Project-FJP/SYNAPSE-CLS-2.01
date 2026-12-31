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

export interface IntegrationOverview {
  programs: IntegrationProgram[];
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
