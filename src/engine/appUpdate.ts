export type UpdateState =
  | 'unavailable'
  | 'idle'
  | 'checking'
  | 'current'
  | 'pending'
  | 'available'
  | 'downloading'
  | 'unpacking'
  | 'verifying'
  | 'ready'
  | 'restarting'
  | 'error';

export type UpdateAction = 'check' | 'install' | 'restart';

export interface UpdateStatus {
  state: UpdateState;
  /** Kennung des antwortenden Prozesses; ändert sich mit dem Neustart. */
  instance: string;
  current_version: string;
  latest_version: string | null;
  loaded_bytes: number;
  total_bytes: number;
  error: string | null;
  /** Das Update stellt zugleich von der Einzeldatei auf den Programmordner um; fehlt bei älteren Servern. */
  migrates?: boolean;
}

export interface UpdateView {
  text: string;
  tone: 'neutral' | 'ok' | 'error';
  action: { label: string; name: UpdateAction } | null;
  progress: { value: number; max: number } | null;
  busy: boolean;
}

const megabytes = (bytes: number) => Math.round(bytes / 1_000_000);

export function describeUpdate(status: UpdateStatus): UpdateView {
  const base = { tone: 'neutral', action: null, progress: null, busy: false } as const;
  const check = (label: string) => ({ label, name: 'check' }) as const;
  const installed = `Installiert ist Version ${status.current_version}.`;
  switch (status.state) {
    case 'unavailable':
      return { ...base, text: `${installed} Updates per Klick gibt es nur in der gepackten EXE.` };
    case 'idle':
      return { ...base, text: installed, action: check('Nach Updates suchen') };
    case 'checking':
      return { ...base, text: 'Suche nach Updates ...', busy: true };
    case 'current':
      return { ...base, text: `${installed} Das ist die neueste.`, tone: 'ok', action: check('Erneut suchen') };
    case 'pending':
      return {
        ...base,
        text: `Version ${status.latest_version} ist veröffentlicht, ihre EXE wird noch gebaut. Versuche es in einigen Minuten erneut.`,
        action: check('Erneut suchen'),
      };
    case 'available': {
      const size = `${megabytes(status.total_bytes)} MB`;
      if (status.migrates && status.latest_version === status.current_version) {
        return {
          ...base,
          text: `Version ${status.latest_version} gibt es jetzt als Programmordner (${size}). SYNAPSE startet damit deutlich schneller, auch für Hermes und Claude.`,
          action: { label: 'Auf schnellen Start umstellen', name: 'install' },
        };
      }
      const switchNote = status.migrates ? ' Das Update stellt zugleich auf den schnelleren Programmordner um.' : '';
      return {
        ...base,
        text: `Version ${status.latest_version} ist verfügbar (${size}). ${installed}${switchNote}`,
        action: { label: 'Update installieren', name: 'install' },
      };
    }
    case 'downloading':
      return {
        ...base,
        text: `Lade Version ${status.latest_version}: ${megabytes(status.loaded_bytes)} von ${megabytes(status.total_bytes)} MB`,
        progress: { value: status.loaded_bytes, max: Math.max(1, status.total_bytes) },
        busy: true,
      };
    case 'unpacking':
      return { ...base, text: 'Packe die neue Version aus ...', busy: true };
    case 'verifying':
      return { ...base, text: 'Prüfe die neue Version mit einem Probestart ...', busy: true };
    case 'ready':
      return {
        ...base,
        text: `Version ${status.latest_version} ist installiert und startet mit dem nächsten Start von SYNAPSE. Claude und Hermes nutzen sie nach ihrem eigenen Neustart.`,
        tone: 'ok',
        action: { label: 'SYNAPSE neu starten', name: 'restart' },
      };
    case 'restarting':
      return { ...base, text: 'SYNAPSE startet neu ...', busy: true };
    case 'error':
      return { ...base, text: status.error ?? 'Ursache unbekannt', tone: 'error', action: check('Erneut suchen') };
  }
}
