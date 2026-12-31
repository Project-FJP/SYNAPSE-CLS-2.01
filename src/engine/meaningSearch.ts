export type MeaningState =
  | 'on'
  | 'off'
  | 'missing'
  | 'installing'
  | 'indexing'
  | 'error'
  | 'blocked'
  | 'unavailable';

export interface MeaningStatus {
  state: MeaningState;
  error: string | null;
  loaded_bytes: number;
  total_bytes: number;
  notes_indexed: number;
  notes_total: number;
}

export interface MeaningView {
  text: string;
  tone: 'neutral' | 'ok' | 'error';
  action: { label: string; enable: boolean } | null;
  progress: { value: number; max: number } | null;
  busy: boolean;
}

const megabytes = (bytes: number) => Math.round(bytes / 1_000_000);

export function describeMeaning(status: MeaningStatus): MeaningView {
  const base = { tone: 'neutral', action: null, progress: null, busy: false } as const;
  const size = `${megabytes(status.total_bytes)} MB`;
  const notes = `${status.notes_indexed} von ${status.notes_total} Notizen erfasst`;
  switch (status.state) {
    case 'on':
      return { ...base, text: `Eingeschaltet, ${notes}.`, tone: 'ok', action: { label: 'Ausschalten', enable: false } };
    case 'off':
      return {
        ...base,
        text: 'Ausgeschaltet. SYNAPSE sucht nur nach gemeinsamen Wörtern.',
        action: { label: 'Einschalten', enable: true },
      };
    case 'missing':
      return {
        ...base,
        text: `Das Sprachmodell fehlt noch. Es wird einmalig von Hugging Face geladen (${size}) und läuft danach nur auf diesem Rechner.`,
        action: { label: 'Installieren und einschalten', enable: true },
      };
    case 'installing':
      return {
        ...base,
        text: `Lade Sprachmodell: ${megabytes(status.loaded_bytes)} von ${size}`,
        progress: { value: status.loaded_bytes, max: status.total_bytes },
        busy: true,
      };
    case 'indexing':
      return {
        ...base,
        text: `Bereite vorhandene Notizen vor: ${notes}`,
        progress: { value: status.notes_indexed, max: Math.max(1, status.notes_total) },
        busy: true,
      };
    case 'error':
      return {
        ...base,
        text: `Einrichtung fehlgeschlagen: ${status.error ?? 'Ursache unbekannt'}`,
        tone: 'error',
        action: { label: 'Erneut versuchen', enable: true },
      };
    case 'blocked':
      return { ...base, text: 'Durch die Umgebungsvariable SYNAPSE_MEANING_SEARCH abgeschaltet.' };
    case 'unavailable':
      return { ...base, text: 'In dieser Installation nicht verfügbar. Die Windows-EXE bringt alles Nötige mit.' };
  }
}
