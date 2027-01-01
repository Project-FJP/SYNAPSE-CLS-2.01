import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { getBackendJson, postBackendJson } from '../engine/apiClient';
import { describeUpdate, type UpdateAction, type UpdateStatus } from '../engine/appUpdate';
import { BusyText } from './Busy';

const PATH = '/api/update';
const POLL_MS = 1_000;
const RESTART_LIMIT_MS = 120_000;

interface UpdatePanelProps {
  /** Adresse des verbundenen Backends; null ohne Verbindung. */
  apiBase: string | null;
}

export function UpdatePanel({ apiBase }: UpdatePanelProps) {
  const [status, setStatus] = useState<UpdateStatus | null>(null);
  const [requestError, setRequestError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  // Während des Neustarts ist das Backend kurz weg; die Abfrage läuft dann mit der alten Adresse weiter.
  const restart = useRef<{ base: string; instance: string; until: number } | null>(null);
  const [restarting, setRestarting] = useState(false);

  const run = useCallback(async (request: () => Promise<UpdateStatus>) => {
    try {
      setStatus(await request());
      setRequestError(null);
      return true;
    } catch (err) {
      setRequestError(err instanceof Error ? err.message : 'Abfrage fehlgeschlagen');
      return false;
    }
  }, []);

  useEffect(() => {
    if (restart.current) return;
    setStatus(null);
    setRequestError(null);
    if (apiBase) void run(() => getBackendJson<UpdateStatus>(apiBase, PATH));
  }, [apiBase, run]);

  const view = status ? describeUpdate(status) : null;
  const busy = view?.busy ?? false;

  useEffect(() => {
    if (!apiBase || !busy || restarting) return;
    const timer = window.setInterval(
      () => void run(() => getBackendJson<UpdateStatus>(apiBase, PATH)),
      POLL_MS
    );
    return () => window.clearInterval(timer);
  }, [apiBase, busy, restarting, run]);

  useEffect(() => {
    if (!restarting) return;
    const timer = window.setInterval(async () => {
      const waiting = restart.current;
      if (!waiting) return;
      try {
        const answer = await getBackendJson<UpdateStatus>(waiting.base, PATH);
        if (answer.instance !== waiting.instance) window.location.reload();
      } catch {
        // Erwartet, solange der neue Prozess noch startet.
      }
      if (Date.now() > waiting.until) {
        restart.current = null;
        setRestarting(false);
        setRequestError('SYNAPSE antwortet nach dem Neustart nicht. Bitte synapse-cls.exe per Doppelklick starten.');
      }
    }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [restarting]);

  async function handleAction(action: UpdateAction) {
    if (!apiBase || !status) return;
    setSending(true);
    const accepted = await run(() => postBackendJson<UpdateStatus>(apiBase, PATH, { action }));
    if (accepted && action === 'restart') {
      restart.current = { base: apiBase, instance: status.instance, until: Date.now() + RESTART_LIMIT_MS };
      setRestarting(true);
    }
    setSending(false);
  }

  const isError = requestError !== null || view?.tone === 'error';
  const text: ReactNode =
    requestError ??
    view?.text ??
    (apiBase ? <BusyText text="Status wird geladen …" /> : 'Nur mit verbundenem Backend verfügbar.');

  return (
    <section
      aria-labelledby="app-update-title"
      className="bg-surface-container-low border border-outline-variant rounded-lg p-3 flex flex-col gap-2"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 id="app-update-title" className="text-label font-medium text-on-surface">
          Programm-Update
        </h3>
        {view?.action && (
          <button
            type="button"
            disabled={sending}
            onClick={() => void handleAction(view.action!.name)}
            className="px-3 py-1 rounded-md bg-surface-container border border-outline-variant text-label text-on-surface hover:border-primary disabled:opacity-50"
          >
            {view.action.label}
          </button>
        )}
      </div>
      <p className="text-label text-on-surface-variant">
        SYNAPSE fragt nur auf deinen Klick bei GitHub nach. Notizen, Einstellungen und Suchmodell bleiben erhalten.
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
