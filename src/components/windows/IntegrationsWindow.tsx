import { useCallback, useEffect, useState } from 'react';
import { getBackendJson, postBackendJson } from '../../engine/apiClient';
import {
  describeChange,
  describeContext,
  describeHermesMemory,
  describeProgram,
  type ChangedProgram,
  type ClaudeContext,
  type FilledTemplate,
  type HermesMemoryStatus,
  type IntegrationAction,
  type IntegrationOverview,
  type IntegrationProgram,
} from '../../engine/integrations';
import { BusyText } from '../Busy';

const PATH = '/api/integrations';
const HERMES_PATH = '/api/hermes-memory';
const COPIED = 'Vorlage kopiert.';
const BUTTON =
  'px-3 py-1 rounded-md bg-surface-container border border-outline-variant text-label text-on-surface hover:border-primary disabled:opacity-50';
const TONE = { neutral: 'text-on-surface-variant', ok: 'text-verified', error: 'text-quarantined' } as const;

interface IntegrationsWindowProps {
  /** Adresse des verbundenen Backends; null ohne Verbindung. */
  apiBase: string | null;
}

export function IntegrationsWindow({ apiBase }: IntegrationsWindowProps) {
  const [overview, setOverview] = useState<IntegrationOverview | null>(null);
  const [hermes, setHermes] = useState<HermesMemoryStatus | null>(null);
  const [template, setTemplate] = useState<FilledTemplate | null>(null);
  const [message, setMessage] = useState<{ text: string; isError: boolean } | null>(null);
  const [busy, setBusy] = useState(false);

  const run = useCallback(async (work: () => Promise<string | null>) => {
    setBusy(true);
    try {
      const text = await work();
      setMessage(text ? { text, isError: false } : null);
    } catch (err) {
      setMessage({ text: err instanceof Error ? err.message : 'Anfrage fehlgeschlagen', isError: true });
    } finally {
      setBusy(false);
    }
  }, []);

  const load = useCallback(async () => {
    if (apiBase) {
      setOverview(await getBackendJson<IntegrationOverview>(apiBase, PATH));
      setHermes(await getBackendJson<HermesMemoryStatus>(apiBase, HERMES_PATH));
    }
    return null;
  }, [apiBase]);

  useEffect(() => {
    setOverview(null);
    setHermes(null);
    setTemplate(null);
    void run(load);
  }, [load, run]);

  if (!apiBase) {
    return <p className="p-4 text-label text-on-surface">Nur mit verbundenem Backend verfügbar.</p>;
  }

  const change = (program: IntegrationProgram, action: IntegrationAction) =>
    run(async () => {
      const changed = await postBackendJson<ChangedProgram>(apiBase, PATH, { id: program.id, action });
      setOverview((prev) =>
        prev && { ...prev, programs: prev.programs.map((p) => (p.id === changed.id ? changed : p)) }
      );
      return describeChange(changed, action);
    });

  const switchContext = (enabled: boolean) =>
    run(async () => {
      const claude_context = await postBackendJson<ClaudeContext>(apiBase, '/api/claude-context', { enabled });
      setOverview((prev) => prev && { ...prev, claude_context });
      return null;
    });

  const importHermes = () =>
    run(async () => {
      setHermes(await postBackendJson<HermesMemoryStatus>(apiBase, HERMES_PATH, {}));
      return null;
    });

  const context = overview && describeContext(overview.claude_context);
  const contextAction = context?.action;

  const showTemplate = (id: string) =>
    run(async () => {
      setTemplate(await postBackendJson<FilledTemplate>(apiBase, PATH, { id, action: 'template' }));
      return null;
    });

  const copy = (text: string) =>
    run(async () => {
      await navigator.clipboard.writeText(text);
      return COPIED;
    });

  // Gefundene Programme zuerst; die Reihenfolge der Übersicht bleibt sonst erhalten.
  const programs = [...(overview?.programs ?? [])].sort(
    (a, b) => Number(a.state === 'missing') - Number(b.state === 'missing')
  );

  return (
    <div className="p-4 flex flex-col gap-4 overflow-y-auto h-full">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <p className="text-label text-on-surface-variant max-w-[60ch]">
          Verbundene Programme nutzen SYNAPSE als gemeinsames Gedächtnis (MCP). Vor jeder Änderung sichert SYNAPSE die
          Konfigurationsdatei des Programms. Andere Einträge bleiben erhalten.
        </p>
        <button type="button" disabled={busy} onClick={() => void run(load)} className={BUTTON}>
          Erneut suchen
        </button>
      </div>

      <p
        role="status"
        className={`text-label break-words ${message?.isError ? 'text-quarantined' : 'text-on-surface'}`}
      >
        {message?.text ?? (overview ? '' : busy ? <BusyText text="Suche nach Programmen …" /> : '')}
      </p>

      <section aria-labelledby="integration-programs" className="flex flex-col gap-2">
        <h3 id="integration-programs" className="text-label font-semibold text-on-surface">
          Programme
        </h3>
        <ul className="flex flex-col gap-2">
          {programs.map((program) => {
            const view = describeProgram(program);
            return (
              <li
                key={program.id}
                className="bg-surface-container-low border border-outline-variant rounded-lg p-3 flex flex-wrap items-center justify-between gap-2"
              >
                <div className="flex flex-col gap-1 min-w-0 flex-1 basis-[240px]">
                  <span className="text-label font-medium text-on-surface">{program.name}</span>
                  <span className={`text-label break-words ${TONE[view.tone]}`}>{view.text}</span>
                  {program.state !== 'missing' && (
                    <span className="text-caption font-mono text-on-surface-variant break-all">{program.config_path}</span>
                  )}
                </div>
                <div className="flex flex-wrap gap-2">
                  {view.actions.map((action) => (
                    <button
                      key={action.name}
                      type="button"
                      disabled={busy}
                      aria-label={`${program.name}: ${action.label}`}
                      onClick={() => void change(program, action.name)}
                      className={BUTTON}
                    >
                      {action.label}
                    </button>
                  ))}
                </div>
              </li>
            );
          })}
        </ul>
      </section>

      {context && (
        <section aria-labelledby="integration-context" className="flex flex-col gap-2">
          <h3 id="integration-context" className="text-label font-semibold text-on-surface">
            Wissen am Sitzungsbeginn (Claude Code)
          </h3>
          <div className="bg-surface-container-low border border-outline-variant rounded-lg p-3 flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-col gap-1 min-w-0 flex-1 basis-[240px]">
              <p className="text-label text-on-surface break-words">{context.text}</p>
              <p className="text-label text-on-surface-variant">
                Claude Code bekommt dann in jeder neuen Sitzung einen Auszug mit Angaben zu dir und den neuesten Notizen.
                Dieser Auszug geht dabei an Anthropic.
              </p>
            </div>
            {contextAction && (
              <button
                type="button"
                disabled={busy}
                onClick={() => void switchContext(contextAction.enabled)}
                className={BUTTON}
              >
                {contextAction.label}
              </button>
            )}
          </div>
        </section>
      )}

      {hermes && (hermes.found > 0 || hermes.problems.length > 0) && (
        <section aria-labelledby="integration-hermes" className="flex flex-col gap-2">
          <h3 id="integration-hermes" className="text-label font-semibold text-on-surface">
            Erinnerungen aus Hermes
          </h3>
          <div className="bg-surface-container-low border border-outline-variant rounded-lg p-3 flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-col gap-1 min-w-0 flex-1 basis-[240px]">
              <p className="text-label text-on-surface break-words">{describeHermesMemory(hermes)}</p>
              <p className="text-label text-on-surface-variant">
                Danach kennen auch die anderen verbundenen Programme diese Angaben. Die Dateien von Hermes bleiben
                unverändert, Chatverläufe werden nicht gelesen.
              </p>
              {hermes.problems.length > 0 && (
                <ul className="text-label text-on-surface list-disc pl-4 break-words">
                  {hermes.problems.map((problem) => (
                    <li key={problem}>{problem}</li>
                  ))}
                </ul>
              )}
            </div>
            {hermes.new > 0 && (
              <button type="button" disabled={busy} onClick={() => void importHermes()} className={BUTTON}>
                In SYNAPSE übernehmen
              </button>
            )}
          </div>
        </section>
      )}

      <section aria-labelledby="integration-templates" className="flex flex-col gap-2">
        <h3 id="integration-templates" className="text-label font-semibold text-on-surface">
          Vorlagen zum Kopieren
        </h3>
        <div className="flex flex-wrap gap-2">
          {overview?.templates.map((item) => (
            <button
              key={item.id}
              type="button"
              disabled={busy}
              aria-pressed={template?.id === item.id}
              onClick={() => void showTemplate(item.id)}
              className={BUTTON}
            >
              {item.name}
            </button>
          ))}
        </div>
        {template && (
          <div className="bg-surface-container-low border border-outline-variant rounded-lg p-3 flex flex-col gap-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-label text-on-surface">{template.hint}</p>
              <button type="button" disabled={busy} onClick={() => void copy(template.text)} className={BUTTON}>
                {message?.text === COPIED ? 'Kopiert' : 'Vorlage kopieren'}
              </button>
            </div>
            <pre className="text-caption font-mono text-on-surface whitespace-pre-wrap break-all">{template.text}</pre>
          </div>
        )}
      </section>
    </div>
  );
}
