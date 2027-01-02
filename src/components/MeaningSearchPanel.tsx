import { useCallback, useEffect, useState, type ReactNode } from 'react';
import { getBackendJson, postBackendJson } from '../engine/apiClient';
import { describeMeaning, type MeaningStatus } from '../engine/meaningSearch';
import { BusyText } from './Busy';

const PATH = '/api/meaning';
const POLL_MS = 1_000;

interface MeaningSearchPanelProps {
  /** Adresse des verbundenen Backends; null ohne Verbindung. */
  apiBase: string | null;
}

export function MeaningSearchPanel({ apiBase }: MeaningSearchPanelProps) {
  const [status, setStatus] = useState<MeaningStatus | null>(null);
  const [requestError, setRequestError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);

  const run = useCallback(async (request: () => Promise<MeaningStatus>) => {
    try {
      setStatus(await request());
      setRequestError(null);
    } catch (err) {
      setRequestError(err instanceof Error ? err.message : 'Abfrage fehlgeschlagen');
    }
  }, []);

  useEffect(() => {
    setStatus(null);
    setRequestError(null);
    if (apiBase) void run(() => getBackendJson<MeaningStatus>(apiBase, PATH));
  }, [apiBase, run]);

  const view = status ? describeMeaning(status) : null;
  const busy = view?.busy ?? false;

  useEffect(() => {
    if (!apiBase || !busy) return;
    const timer = window.setInterval(
      () => void run(() => getBackendJson<MeaningStatus>(apiBase, PATH)),
      POLL_MS
    );
    return () => window.clearInterval(timer);
  }, [apiBase, busy, run]);

  async function handleSwitch(enabled: boolean) {
    if (!apiBase) return;
    setSending(true);
    await run(() => postBackendJson<MeaningStatus>(apiBase, PATH, { enabled }));
    setSending(false);
  }

  const isError = requestError !== null || view?.tone === 'error';
  const text: ReactNode =
    requestError ??
    view?.text ??
    (apiBase ? <BusyText text="Status wird geladen …" /> : 'Nur mit verbundenem Backend verfügbar.');

  return (
    <section
      aria-labelledby="meaning-search-title"
      className="bg-surface-container-low border border-outline-variant rounded-lg p-3 flex flex-col gap-2"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 id="meaning-search-title" className="text-label font-medium text-on-surface">
          Suche nach Bedeutung
        </h3>
        {view?.action && (
          <button
            type="button"
            disabled={sending}
            onClick={() => void handleSwitch(view.action!.enable)}
            className="px-3 py-1 rounded-md bg-surface-container border border-outline-variant text-label text-on-surface hover:border-primary disabled:opacity-50"
          >
            {view.action.label}
          </button>
        )}
      </div>
      <p className="text-label text-on-surface-variant">
        Findet Notizen auch dann, wenn die Frage andere Wörter benutzt. Braucht rund 500 MB Arbeitsspeicher je
        laufendem SYNAPSE-Prozess und gilt sofort für alle.
      </p>
      <p role="status" className={`text-label ${isError ? 'text-quarantined' : 'text-on-surface'}`}>
        {text}
      </p>
      {view?.progress && (
        <progress
          value={view.progress.value}
          max={view.progress.max}
          aria-label="Fortschritt"
          className="w-full h-2 accent-primary"
        />
      )}
    </section>
  );
}
