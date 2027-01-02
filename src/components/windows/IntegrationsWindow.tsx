import { useCallback, useEffect, useState } from 'react';
import { getBackendJson, postBackendJson } from '../../engine/apiClient';
import {
  describeChange,
  describeContext,
  describeDatabase,
  describeHermesMemory,
  describeLastSaved,
  describeProgram,
  describeRules,
  describeRulesChange,
  describeSwitch,
  nextSwitchStep,
  switchConfirmation,
  type ChangedProgram,
  type ChangedRules,
  type ClaudeContext,
  type DatabaseSwitch,
  type FilledTemplate,
  type HermesMemoryStatus,
  type IntegrationAction,
  type IntegrationOverview,
  type IntegrationProgram,
  type SwitchStep,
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

/** Offene Rückfrage vor dem Umstellen eines Eintrags auf eine andere Datenbank. */
interface PendingSwitch {
  /** Programm-ID oder CONTEXT für das Wissen am Sitzungsbeginn. */
  key: string;
  step: SwitchStep;
}

const CONTEXT = 'claude-context';

interface SwitchQuestionProps {
  name: string;
  change: DatabaseSwitch;
  step: SwitchStep;
  onConfirm: () => void;
  onCancel: () => void;
}

function SwitchQuestion({ name, change, step, onConfirm, onCancel }: SwitchQuestionProps) {
  const question = describeSwitch(name, change, step);
  return (
    <div role="alertdialog" aria-label={`${name}: Datenbank umstellen`} className="basis-full flex flex-col gap-2 border-t border-outline-variant pt-2">
      <p className={`text-label break-words ${step === 2 ? 'text-quarantined' : 'text-on-surface'}`}>{question.text}</p>
      <div className="flex flex-wrap gap-2">
        <button type="button" onClick={onConfirm} className={BUTTON}>
          {question.confirm}
        </button>
        <button type="button" onClick={onCancel} className={BUTTON}>
          Abbrechen
        </button>
      </div>
    </div>
  );
}

export function IntegrationsWindow({ apiBase }: IntegrationsWindowProps) {
  const [overview, setOverview] = useState<IntegrationOverview | null>(null);
  const [hermes, setHermes] = useState<HermesMemoryStatus | null>(null);
  const [template, setTemplate] = useState<FilledTemplate | null>(null);
  const [message, setMessage] = useState<{ text: string; isError: boolean } | null>(null);
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState<PendingSwitch | null>(null);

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
    setPending(null);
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

  /** Stellt um, wenn nichts zu bestätigen ist oder der letzte Schritt bestätigt wurde; sonst fragt es nach. */
  const confirmSwitch = (key: string, change: DatabaseSwitch | null, proceed: (confirmed: object) => void) => {
    if (!change) return proceed({});
    const next = nextSwitchStep(change, pending?.key === key ? pending.step : null);
    if (next !== 'switch') return setPending({ key, step: next });
    setPending(null);
    proceed(switchConfirmation(change));
  };

  const change = (program: IntegrationProgram, action: IntegrationAction, confirmed: object = {}) =>
    run(async () => {
      const changed = await postBackendJson<ChangedProgram>(apiBase, PATH, { id: program.id, action, ...confirmed });
      setOverview((prev) =>
        prev && { ...prev, programs: prev.programs.map((p) => (p.id === changed.id ? changed : p)) }
      );
      return describeChange(changed, action);
    });

  const switchContext = (enabled: boolean, confirmed: object = {}) =>
    run(async () => {
      const claude_context = await postBackendJson<ClaudeContext>(apiBase, '/api/claude-context', {
        enabled,
        ...confirmed,
      });
      setOverview((prev) => prev && { ...prev, claude_context });
      return null;
    });

  const changeRules = (id: string, enabled: boolean) =>
    run(async () => {
      const changed = await postBackendJson<ChangedRules>(apiBase, '/api/memory-rules', { id, enabled });
      setOverview(
        (prev) =>
          prev && {
            ...prev,
            rules: { ...prev.rules, files: prev.rules.files.map((f) => (f.id === changed.id ? changed : f)) },
          }
      );
      return describeRulesChange(changed);
    });

  const importHermes = () =>
    run(async () => {
      setHermes(await postBackendJson<HermesMemoryStatus>(apiBase, HERMES_PATH, {}));
      return null;
    });

  const context = overview && describeContext(overview.claude_context);
  const contextAction = context?.action;
  const contextSwitch = contextAction?.enabled ? (overview?.claude_context.switch ?? null) : null;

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

      {overview && (
        <p className="text-label text-on-surface-variant break-words">
          Datenbank dieses SYNAPSE:{' '}
          <span className="font-mono text-on-surface break-all">{describeDatabase(overview.database)}</span>
        </p>
      )}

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
            const saved = describeLastSaved(program, overview?.last_saved?.[program.id]);
            return (
              <li
                key={program.id}
                className="bg-surface-container-low border border-outline-variant rounded-lg p-3 flex flex-wrap items-center justify-between gap-2"
              >
                <div className="flex flex-col gap-1 min-w-0 flex-1 basis-[240px]">
                  <span className="text-label font-medium text-on-surface">{program.name}</span>
                  <span className={`text-label break-words ${TONE[view.tone]}`}>{view.text}</span>
                  {saved && (
                    <span className={`text-label break-words ${saved.quiet ? 'text-probable' : TONE.neutral}`}>
                      {saved.text}
                    </span>
                  )}
                  {program.state !== 'missing' && (
                    <span className="text-caption font-mono text-on-surface-variant break-all">{program.config_path}</span>
                  )}
                </div>
                {pending?.key !== program.id && (
                  <div className="flex flex-wrap gap-2">
                    {view.actions.map((action) => (
                      <button
                        key={action.name}
                        type="button"
                        disabled={busy}
                        aria-label={`${program.name}: ${action.label}`}
                        onClick={() =>
                          action.name === 'connect'
                            ? confirmSwitch(program.id, program.switch, (c) => void change(program, 'connect', c))
                            : void change(program, action.name)
                        }
                        className={BUTTON}
                      >
                        {action.label}
                      </button>
                    ))}
                  </div>
                )}
                {pending?.key === program.id && program.switch && (
                  <SwitchQuestion
                    name={program.name}
                    change={program.switch}
                    step={pending.step}
                    onConfirm={() =>
                      confirmSwitch(program.id, program.switch, (c) => void change(program, 'connect', c))
                    }
                    onCancel={() => setPending(null)}
                  />
                )}
              </li>
            );
          })}
        </ul>
      </section>

      {overview?.rules && (
        <section aria-labelledby="integration-rules" className="flex flex-col gap-2">
          <h3 id="integration-rules" className="text-label font-semibold text-on-surface">
            Speicherregeln
          </h3>
          <p className="text-label text-on-surface-variant max-w-[60ch]">
            Sagen den KIs, wann sie speichern: Korrekturen sofort, am Ende einer Aufgabe die wichtigste Erfahrung, nie
            Passwörter. Jedes verbundene Programm bekommt sie über MCP. In der Anweisungsdatei des Programms wirken sie
            zuverlässiger. Vor jeder Änderung sichert SYNAPSE die Datei.
          </p>
          <ul className="flex flex-col gap-2">
            {overview.rules.files
              .filter((file) => file.state !== 'missing' || file.detail)
              .map((file) => {
                const view = describeRules(file);
                return (
                  <li
                    key={file.id}
                    className="bg-surface-container-low border border-outline-variant rounded-lg p-3 flex flex-wrap items-center justify-between gap-2"
                  >
                    <div className="flex flex-col gap-1 min-w-0 flex-1 basis-[240px]">
                      <span className="text-label font-medium text-on-surface">{file.name}</span>
                      <span
                        className={`text-label break-words ${file.state === 'on' ? TONE.ok : file.state === 'unreadable' ? TONE.error : TONE.neutral}`}
                      >
                        {view.text}
                      </span>
                      <span className="text-caption font-mono text-on-surface-variant break-all">{file.path}</span>
                    </div>
                    <div className="flex flex-wrap gap-2">
                      {view.actions.map((action) => (
                        <button
                          key={action.label}
                          type="button"
                          disabled={busy}
                          aria-label={`${file.name}: Speicherregeln ${action.label.toLowerCase()}`}
                          onClick={() => void changeRules(file.id, action.enabled)}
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
          <details className="text-label text-on-surface-variant">
            <summary className="cursor-pointer">Wortlaut der Regeln, auch zum Einfügen in andere Programme</summary>
            <pre className="mt-2 text-caption font-mono text-on-surface whitespace-pre-wrap break-words">
              {overview.rules.text}
            </pre>
          </details>
        </section>
      )}

      {context && (
        <section aria-labelledby="integration-context" className="flex flex-col gap-2">
          <h3 id="integration-context" className="text-label font-semibold text-on-surface">
            Wissen am Sitzungsbeginn (Claude Code)
          </h3>
          <div className="bg-surface-container-low border border-outline-variant rounded-lg p-3 flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-col gap-1 min-w-0 flex-1 basis-[240px]">
              <p className="text-label text-on-surface break-words">{context.text}</p>
              <p className="text-label text-on-surface-variant">
                Claude Code bekommt dann in jeder neuen Sitzung einen Auszug: Angaben zu dir, Korrekturen und
                Erfahrungen, dann die neuesten Notizen. Dieser Auszug geht dabei an Anthropic.
              </p>
            </div>
            {contextAction && pending?.key !== CONTEXT && (
              <button
                type="button"
                disabled={busy}
                onClick={() =>
                  confirmSwitch(CONTEXT, contextSwitch, (c) => void switchContext(contextAction.enabled, c))
                }
                className={BUTTON}
              >
                {contextAction.label}
              </button>
            )}
            {pending?.key === CONTEXT && contextAction && contextSwitch && (
              <SwitchQuestion
                name="Claude Code"
                change={contextSwitch}
                step={pending.step}
                onConfirm={() =>
                  confirmSwitch(CONTEXT, contextSwitch, (c) => void switchContext(contextAction.enabled, c))
                }
                onCancel={() => setPending(null)}
              />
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
