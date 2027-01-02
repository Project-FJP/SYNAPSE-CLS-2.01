import { useCallback, useEffect, useState } from 'react';
import { getBackendJson, postBackendJson } from '../engine/apiClient';
import { describeVault, type VaultStatus } from '../engine/vault';
import { BusyText } from './Busy';

const PATH = '/api/vault';
const BUTTON =
  'px-3 py-1 rounded-md bg-surface-container border border-outline-variant text-label text-on-surface hover:border-primary disabled:opacity-50';

interface VaultPanelProps {
  /** Adresse des verbundenen Backends; null ohne Verbindung. */
  apiBase: string | null;
}

export function VaultPanel({ apiBase }: VaultPanelProps) {
  const [status, setStatus] = useState<VaultStatus | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [selected, setSelected] = useState('');

  const run = useCallback(async (request: () => Promise<VaultStatus>) => {
    setBusy(true);
    try {
      setStatus(await request());
      setFailure(null);
    } catch (err) {
      setFailure(err instanceof Error ? err.message : 'Anfrage fehlgeschlagen');
    } finally {
      setBusy(false);
    }
  }, []);

  useEffect(() => {
    setStatus(null);
    setSelected('');
    if (apiBase) void run(() => getBackendJson<VaultStatus>(apiBase, PATH));
  }, [apiBase, run]);

  const post = (body: Record<string, string>) =>
    apiBase && void run(() => postBackendJson<VaultStatus>(apiBase, PATH, body));

  const chosen = status && (status.vaults.find((v) => v === selected) ?? status.vaults[0]);
  const shown = failure ? { text: failure, isError: true } : status && describeVault(status);

  return (
    <section
      aria-labelledby="vault-title"
      className="bg-surface-container-low border border-outline-variant rounded-lg p-3 flex flex-col gap-2"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 id="vault-title" className="text-label font-medium text-on-surface">
          Wissen in Obsidian
        </h3>
        {status?.path && (
          <div className="flex flex-wrap gap-2">
            <button type="button" disabled={busy} onClick={() => post({ action: 'sync' })} className={BUTTON}>
              Jetzt abgleichen
            </button>
            <button type="button" disabled={busy} onClick={() => post({ action: 'disconnect' })} className={BUTTON}>
              Verbindung trennen
            </button>
          </div>
        )}
      </div>
      <p className="text-label text-on-surface-variant">
        Jede Notiz liegt als Datei in deinem Vault. Was du dort im Ordner notes änderst oder neu anlegst, übernimmt
        SYNAPSE nach kurzer Zeit. Eine gelöschte Datei kommt wieder, die Notiz bleibt erhalten. Andere Dateien im Vault
        bleiben unberührt.
      </p>
      <p
        role="status"
        className={`text-label break-words ${shown?.isError ? 'text-quarantined' : 'text-on-surface'}`}
      >
        {shown?.text ?? (apiBase ? <BusyText text="Status wird geladen …" /> : 'Nur mit verbundenem Backend verfügbar.')}
      </p>
      {status && status.problems.length > 0 && (
        <ul className="text-label text-on-surface list-disc pl-4 break-words max-h-40 overflow-y-auto">
          {status.problems.map((problem, index) => (
            <li key={index}>{problem}</li>
          ))}
        </ul>
      )}
      {status && !status.path && chosen && (
        <div className="flex flex-wrap items-end gap-2">
          <label className="flex flex-col gap-1 text-label text-on-surface flex-1 basis-[280px] min-w-0">
            Vault auswählen
            <select
              value={chosen}
              disabled={busy}
              onChange={(e) => setSelected(e.target.value)}
              title={chosen}
              className="w-full truncate bg-surface border border-outline-variant rounded-md px-3 py-1 text-label text-on-surface"
            >
              {status.vaults.map((vault) => (
                <option key={vault} value={vault}>
                  {vault}
                </option>
              ))}
            </select>
          </label>
          <button type="button" disabled={busy} onClick={() => post({ action: 'connect', path: chosen })} className={BUTTON}>
            Vault verbinden
          </button>
        </div>
      )}
    </section>
  );
}
