import { useCallback, useEffect, useState } from 'react';
import { getBackendJson, postBackendJson } from '../engine/apiClient';
import { describeBackup, describeBackups, type BackupStatus } from '../engine/backups';

const PATH = '/api/backups';
const BUTTON =
  'px-3 py-1.5 rounded-[6px] bg-surface-container border border-outline-variant text-[12px] text-on-surface hover:border-primary disabled:opacity-50 cursor-pointer';

interface BackupPanelProps {
  /** Adresse des verbundenen Backends; null ohne Verbindung. */
  apiBase: string | null;
}

export function BackupPanel({ apiBase }: BackupPanelProps) {
  const [status, setStatus] = useState<BackupStatus | null>(null);
  const [message, setMessage] = useState<{ text: string; isError: boolean } | null>(null);
  const [busy, setBusy] = useState(false);
  const [selected, setSelected] = useState('');
  const [confirming, setConfirming] = useState(false);

  const run = useCallback(async (request: () => Promise<BackupStatus>, done: string | null) => {
    setBusy(true);
    setConfirming(false);
    try {
      setStatus(await request());
      setMessage(done ? { text: done, isError: false } : null);
    } catch (err) {
      setMessage({ text: err instanceof Error ? err.message : 'Anfrage fehlgeschlagen', isError: true });
    } finally {
      setBusy(false);
    }
  }, []);

  useEffect(() => {
    setStatus(null);
    setSelected('');
    if (apiBase) void run(() => getBackendJson<BackupStatus>(apiBase, PATH), null);
  }, [apiBase, run]);

  const usable = status?.backups.filter((b) => b.notes !== null) ?? [];
  const chosen = usable.find((b) => b.name === selected) ?? usable[0];
  const shown = message ?? (status && describeBackups(status));

  const post = (body: Record<string, string>, done: string) =>
    apiBase && run(() => postBackendJson<BackupStatus>(apiBase, PATH, body), done);

  return (
    <section
      aria-labelledby="backup-title"
      className="bg-surface-container-low border border-outline-variant rounded-[8px] p-3 flex flex-col gap-2"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 id="backup-title" className="text-[12px] font-medium text-on-surface">
          Sicherung
        </h3>
        {status && (
          <button
            type="button"
            disabled={busy}
            onClick={() => void post({ action: 'create' }, 'Sicherung angelegt.')}
            className={BUTTON}
          >
            Jetzt sichern
          </button>
        )}
      </div>
      <p className="text-[11px] text-on-surface-variant">
        SYNAPSE sichert deine Notizen täglich und vor jedem Update auf demselben Datenträger. Gegen einen Defekt der
        Festplatte hilft nur eine Kopie des Ordners an einem anderen Ort.
      </p>
      <p
        role="status"
        className={`text-[12px] break-words ${shown?.isError ? 'text-quarantined' : 'text-on-surface'}`}
      >
        {shown?.text ?? (apiBase ? 'Status wird geladen ...' : 'Nur mit verbundenem Backend verfügbar.')}
      </p>
      {chosen && (
        <div className="flex flex-wrap items-end gap-2">
          <label className="flex flex-col gap-1 text-[12px] text-on-surface flex-1 basis-[280px] min-w-0">
            Stand auswählen
            <select
              value={chosen.name}
              disabled={busy}
              onChange={(e) => {
                setSelected(e.target.value);
                setConfirming(false);
              }}
              className="w-full bg-surface border border-outline-variant rounded-[6px] px-3 py-1.5 text-[12px] text-on-surface"
            >
              {usable.map((b) => (
                <option key={b.name} value={b.name}>
                  {describeBackup(b)}
                </option>
              ))}
            </select>
          </label>
          {!confirming && (
            <button type="button" disabled={busy} onClick={() => setConfirming(true)} className={BUTTON}>
              Wiederherstellen
            </button>
          )}
        </div>
      )}
      {confirming && chosen && (
        <div className="flex flex-col gap-2 border-t border-outline-variant pt-2">
          <p className="text-[12px] text-on-surface">
            Alle Notizen werden auf diesen Stand zurückgesetzt. Neuere Notizen verschwinden, auch für Claude und Hermes.
            Der jetzige Stand wird vorher gesichert.
          </p>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => void post({ action: 'restore', name: chosen.name }, 'Stand wiederhergestellt.')}
              className={BUTTON}
            >
              Notizen zurücksetzen
            </button>
            <button type="button" onClick={() => setConfirming(false)} className={BUTTON}>
              Abbrechen
            </button>
          </div>
        </div>
      )}
    </section>
  );
}
