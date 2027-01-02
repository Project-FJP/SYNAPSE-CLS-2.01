import { useEffect, useId, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { AnimatePresence, motion } from 'motion/react';
import { AlertTriangle, Clock, Trash2, X } from 'lucide-react';
import { DURATION_MS, pose, TIMING_MS, tween } from '../core/motion';
import { useMotionPrefs } from './MotionPrefs';
import type { HardGuards, SynapseObservatoryState } from '../engine/synapseEngine';
import { TermHint } from './TermHint';

interface ConsolidationPruningProps {
  state: SynapseObservatoryState;
  isLive?: boolean;
  pruneRetentionThreshold?: number;
  onToggleGuard: (guardKey: keyof HardGuards) => void;
  onCascadePurge: (rawTag: string) => void;
}

export function ConsolidationPruning({
  state,
  isLive = false,
  pruneRetentionThreshold = 0.28,
  onToggleGuard,
  onCascadePurge,
}: ConsolidationPruningProps) {
  const { reduced } = useMotionPrefs();
  const revealId = `chart-reveal-${useId().replace(/[^a-zA-Z0-9_-]/g, '')}`;
  const [tagInput, setTagInput] = useState(isLive ? '' : 'retention_tag: pii_user42');
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [confirmText, setConfirmText] = useState('');
  const triggerBtnRef = useRef<HTMLButtonElement | null>(null);
  const confirmInputRef = useRef<HTMLInputElement | null>(null);

  const cleanTag = tagInput.replace(/^retention_tag:\s*/i, '').trim();
  // Verbunden löscht der Server nur nach Tag, deshalb zählt hier auch nur der Tag.
  const affectedEpisodes = state.episodes.filter((ep) =>
    isLive ? ep.tags.includes(cleanTag) :
      ep.tags.includes(cleanTag) ||
      ep.summary.toLowerCase().includes(cleanTag.toLowerCase()) ||
      ep.triples.some((t) => t.subject.includes(cleanTag) || t.object.includes(cleanTag))
  ).length;
  const blastEpisodes = affectedEpisodes > 0 ? affectedEpisodes : 0;
  const blastNodes = affectedEpisodes > 0 ? affectedEpisodes * 3 : 0;
  const blastEdges = affectedEpisodes > 0 ? affectedEpisodes * 8 : 0;

  useEffect(() => {
    if (!confirmOpen) return;
    confirmInputRef.current?.focus();
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setConfirmOpen(false);
        setConfirmText('');
        triggerBtnRef.current?.focus();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [confirmOpen]);

  function closeModal() {
    setConfirmOpen(false);
    setConfirmText('');
    triggerBtnRef.current?.focus();
  }

  function handleConfirmPurge() {
    if (confirmText.trim() !== cleanTag) return;
    setConfirmOpen(false);
    setConfirmText('');
    onCascadePurge(tagInput);
    triggerBtnRef.current?.focus();
  }

  // Verbunden zählen nur echte Löschungen, nicht die Beispiele der Demo.
  const certificates = isLive ? state.unlearnCertificates.filter((c) => c.live) : state.unlearnCertificates;
  const canConfirm = confirmText.trim() === cleanTag;

  return (
    <div className="flex flex-col gap-5 flex-1">
      {/* Top Control Banner: Offline "Sleep" Replay Scheduler */}
      <section
        aria-label="Offline-Schlaf-Replay-Planer"
        className="bg-surface-container-low border border-outline-variant rounded-lg px-5 py-4 flex flex-wrap items-center justify-between gap-4"
      >
        <div className="flex items-center gap-3 min-w-0">
          <div className="w-8 h-8 rounded-md bg-primary-container border border-primary flex items-center justify-center shrink-0">
            <Clock className="w-4 h-4 text-primary" aria-hidden="true" />
          </div>
          <div className="flex flex-col gap-1 min-w-0">
            <span className="text-caption font-medium uppercase tracking-[0.02em] text-on-surface-variant flex items-center">
              Offline-„Schlaf“-Replay-Planer
              <TermHint term="QUBO" />
            </span>
            <p className="font-mono text-label text-on-surface tabular-nums">
              {isLive
                ? 'Läuft von selbst, wenn SYNAPSE gerade nichts zu tun hat.'
                : `Letzte Fehleränderung (Validation Delta): +${state.lastValidationErrorDelta.toFixed(3)} · Demo-Vorschau`}
            </p>
          </div>
        </div>

        <span
          role="status"
          className="shrink-0 inline-flex items-center gap-2 px-3 py-1 rounded-full bg-verified-container border border-verified text-on-verified-container"
        >
          <span className="w-1.5 h-1.5 rounded-full bg-verified shrink-0" aria-hidden="true" />
          <span className="font-mono text-caption">OK</span>
        </span>
      </section>

      {/* Split View */}
      <section aria-label="Bereinigungsrichtlinie und Verlern-Konsole" className="grid grid-cols-1 @5xl:grid-cols-12 gap-5 flex-1 items-stretch">
        {/* Left Card: Retention Score & Pruning Policy */}
        <article className="@5xl:col-span-6 bg-surface-container-low border border-outline-variant rounded-lg p-5 flex flex-col justify-between gap-5">
          <div className="flex flex-col gap-4">
            <header className="flex items-center justify-between gap-2">
              <div className="flex flex-col gap-1">
                <h2 className="text-body font-semibold text-on-surface flex items-center">
                  Aufbewahrungs-Score &amp; Bereinigung (Safe Pruning)
                  <TermHint term="4-%-Circuit-Breaker" />
                </h2>
                <p className="text-label text-on-surface-variant">
                  {isLive
                    ? `„Sicher bereinigen“ entfernt Suchspuren und Verknüpfungen unter dem Schwellenwert ${pruneRetentionThreshold.toFixed(2)}. Die Texte deiner Notizen bleiben erhalten.`
                    : `Speichereinträge sortiert nach Relevanz relativ zum Schwellenwert (${pruneRetentionThreshold.toFixed(2)}).`}
                </p>
              </div>
              <span className="font-mono text-caption text-probable tabular-nums shrink-0">
                θ = {pruneRetentionThreshold.toFixed(2)}
              </span>
            </header>

            {/* Gezeichnete Beispielverteilung, keine Messung. */}
            {!isLive && (
            <div className="bg-surface border border-outline-variant rounded-lg p-4 flex flex-col gap-2">
              <div className="flex items-center justify-between">
                <span className="font-mono text-caption text-on-surface-variant">Einträge / Score-Bereich (Beispiel)</span>
                <div className="flex items-center gap-4">
                  <span className="inline-flex items-center gap-2 font-mono text-caption text-probable">
                    <span className="w-2 h-2 rounded-sm bg-probable" aria-hidden="true" /> Bereinigen (&lt;{pruneRetentionThreshold.toFixed(2)})
                  </span>
                  <span className="inline-flex items-center gap-2 font-mono text-caption text-primary">
                    <span className="w-2 h-2 rounded-sm bg-primary" aria-hidden="true" /> Behalten (≥{pruneRetentionThreshold.toFixed(2)})
                  </span>
                </div>
              </div>

              <svg
                viewBox="0 0 480 150"
                className="w-full h-40 overflow-visible"
                role="img"
                aria-label={`Aufbewahrungs-Histogramm mit Schwellenwert ${pruneRetentionThreshold.toFixed(2)}`}
              >
                <line x1="0" y1="30" x2="480" y2="30" className="stroke-outline-variant" strokeWidth="1" />
                <line x1="0" y1="75" x2="480" y2="75" className="stroke-outline-variant" strokeWidth="1" />
                <line x1="0" y1="120" x2="480" y2="120" className="stroke-outline" strokeWidth="1" />

                {/* Balken zeichnen sich beim ersten Anzeigen einmal von links auf (400 ms). */}
                <defs>
                  <clipPath id={revealId}>
                    <rect className="chart-reveal" x="0" y="0" width="480" height="150" />
                  </clipPath>
                </defs>
                <g clipPath={`url(#${revealId})`} className="chart-lines">
                  <rect x="12" y="96" width="24" height="24" rx="2" className="fill-probable" opacity="0.85" />
                  <rect x="44" y="82" width="24" height="38" rx="2" className="fill-probable" opacity="0.85" />
                  <rect x="76" y="70" width="24" height="50" rx="2" className="fill-probable" opacity="0.85" />
                  <rect x="108" y="88" width="24" height="32" rx="2" className="fill-probable" opacity="0.85" />

                  <rect x="148" y="64" width="24" height="56" rx="2" className="fill-series-1" opacity="0.85" />
                  <rect x="180" y="52" width="24" height="68" rx="2" className="fill-series-1" opacity="0.85" />
                  <rect x="212" y="42" width="24" height="78" rx="2" className="fill-series-1" opacity="0.85" />
                  <rect x="244" y="28" width="24" height="92" rx="2" className="fill-series-1" opacity="0.9" />
                  <rect x="276" y="20" width="24" height="100" rx="2" className="fill-series-1" opacity="0.95" />
                  <rect x="308" y="34" width="24" height="86" rx="2" className="fill-series-1" opacity="0.9" />
                  <rect x="340" y="48" width="24" height="72" rx="2" className="fill-series-1" opacity="0.85" />
                  <rect x="372" y="58" width="24" height="62" rx="2" className="fill-series-1" opacity="0.85" />
                  <rect x="404" y="72" width="24" height="48" rx="2" className="fill-series-1" opacity="0.85" />
                  <rect x="436" y="86" width="24" height="34" rx="2" className="fill-series-1" opacity="0.85" />
                </g>

                <line x1="140" y1="8" x2="140" y2="128" className="stroke-quarantined" strokeWidth="2" strokeDasharray="4 3" />
                <rect x="102" y="-2" width="76" height="20" rx="4" className="fill-quarantined-container stroke-quarantined" strokeWidth="1" />
                <text x="140" y="12" textAnchor="middle" className="fill-on-quarantined-container font-mono" fontSize="12">
                  {pruneRetentionThreshold.toFixed(2)}
                </text>
              </svg>

              <div className="flex items-center justify-between">
                <span className="font-mono text-caption text-on-surface-variant tabular-nums">0.00</span>
                <span className="font-mono text-caption text-on-surface-variant tabular-nums">0.50</span>
                <span className="font-mono text-caption text-on-surface-variant tabular-nums">1.00</span>
              </div>
            </div>
            )}
          </div>

          {/* Hard Guards Toggle List: Die Schalter ändern nur die Demo, der Server kennt sie nicht. */}
          {!isLive && (
          <section aria-label="Sicherheits-Sperren (Hard Guards)" className="flex flex-col gap-2">
            <span className="text-caption font-medium uppercase tracking-[0.02em] text-on-surface-variant">
              Sicherheits-Sperren (Hard Guards)
            </span>

            <div className="bg-surface border border-outline-variant rounded-lg divide-y divide-outline-variant">
              {[
                {
                  key: 'protectSafetyCritical' as const,
                  title: 'Sicherheitskritische Tags schützen',
                  desc: 'Nimmt Tier-1-Sensor- und Vorfall-Episoden vom Verfall aus',
                },
                {
                  key: 'rollbackOnErrorSpike' as const,
                  title: 'Rollback bei >4 % Fehleranstieg',
                  desc: 'Stellt automatisch den vorherigen Snapshot wieder her (Circuit-Breaker)',
                },
                {
                  key: 'topologicalBridgeGuard' as const,
                  title: 'Topologie-Brückenschutz',
                  desc: 'Erhält verbindende Schlüsselkanten im semantischen Graphen',
                },
              ].map((g) => {
                const enabled = state.guards[g.key];
                return (
                  <div key={g.key} className="px-4 py-3 flex items-center justify-between gap-3">
                    <div className="flex flex-col gap-1">
                      <span className="text-label font-medium text-on-surface">{g.title}</span>
                      <span className="text-label text-on-surface-variant">{g.desc}</span>
                    </div>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={enabled}
                      aria-label={g.title}
                      onClick={() => onToggleGuard(g.key)}
                      className={`w-10 h-5 rounded-full p-1 flex items-center transition-colors shrink-0 ${
                        enabled ? 'bg-primary justify-end' : 'bg-surface-container-high justify-start'
                      }`}
                    >
                      <span
                        className={`w-3.5 h-3.5 rounded-full ${
                          enabled ? 'bg-on-primary' : 'bg-on-surface-variant'
                        }`}
                      />
                    </button>
                  </div>
                );
              })}
            </div>
          </section>
          )}
        </article>

        {/* Right Card: GDPR / Machine Unlearning Console */}
        <article className="@5xl:col-span-6 bg-surface-container-low border border-outline-variant rounded-lg p-5 flex flex-col justify-between gap-5">
          <div className="flex flex-col gap-4">
            <header className="flex items-center justify-between gap-2">
              <div className="flex flex-col gap-1">
                <h2 className="text-body font-semibold text-on-surface">
                  DSGVO / Deterministisches Verlernen (Unlearning)
                </h2>
                <p className="text-label text-on-surface-variant">
                  Entfernt passende Episoden und verknüpfte Graph-Elemente unwiderruflich.
                </p>
              </div>
              <span className="font-mono text-caption text-quarantined shrink-0">UNWIDERRUFLICH</span>
            </header>

            <div className="flex flex-col gap-1">
              <label
                htmlFor="unlearn-tag-input"
                className="text-caption font-medium uppercase tracking-[0.02em] text-on-surface-variant"
              >
                Ziel-Tag auswählen
              </label>
              <input
                id="unlearn-tag-input"
                type="text"
                value={tagInput}
                onChange={(e) => setTagInput(e.target.value)}
                className="w-full bg-surface border border-outline-variant rounded-md px-3 py-2 font-mono text-label text-on-surface focus:border-primary focus:outline-none"
              />
            </div>

            <div className="flex flex-col gap-2">
              <span className="text-caption font-medium uppercase tracking-[0.02em] text-on-surface-variant">
                Geschätzter Löschumfang ({isLive ? 'unter den zuletzt geladenen Notizen' : 'Demo-Schätzung'})
              </span>
              <div className={`grid gap-3 ${isLive ? 'grid-cols-1' : 'grid-cols-3'}`}>
                <div className="bg-surface border border-outline-variant rounded-lg p-3 flex flex-col gap-1">
                  <span className="font-mono text-metric text-on-surface tabular-nums">
                    {blastEpisodes}
                  </span>
                  <span className="text-label text-on-surface-variant">Episoden</span>
                </div>
                {!isLive && (<>
                <div className="bg-surface border border-outline-variant rounded-lg p-3 flex flex-col gap-1">
                  <span className="font-mono text-metric text-on-surface tabular-nums">
                    {blastNodes}
                  </span>
                  <span className="text-label text-on-surface-variant">Knoten (ca.)</span>
                </div>
                <div className="bg-surface border border-outline-variant rounded-lg p-3 flex flex-col gap-1">
                  <span className="font-mono text-metric text-on-surface tabular-nums">
                    {blastEdges}
                  </span>
                  <span className="text-label text-on-surface-variant">Kanten (ca.)</span>
                </div>
                </>)}
              </div>
            </div>

            <button
              ref={triggerBtnRef}
              type="button"
              disabled={!cleanTag}
              onClick={() => {
                setConfirmText('');
                setConfirmOpen(true);
              }}
              className="w-full inline-flex items-center justify-center gap-2 px-4 py-2 rounded-md bg-quarantined text-on-quarantined text-label font-medium disabled:opacity-40 transition-colors hover:bg-on-quarantined-container focus-visible:outline focus-visible:outline-2 focus-visible:outline-quarantined"
            >
              <Trash2 className="w-4 h-4 shrink-0" aria-hidden="true" />
              <span>Kaskadierend löschen &amp; prüfen</span>
            </button>
          </div>

          <section
            aria-label="Lösch-Zertifikate (Audit-Log)"
            className="bg-surface border border-outline-variant rounded-lg p-4 flex flex-col gap-3"
          >
            <header className="flex items-center justify-between gap-2 pb-2 border-b border-outline-variant">
              <span className="text-caption font-medium uppercase tracking-[0.02em] text-on-surface-variant">
                Audit-Zertifikate
              </span>
              {!isLive && (
              <span className="font-mono text-caption text-verified tabular-nums">
                Rest-Rekonstruierbarkeit = 0.00
              </span>
              )}
            </header>
            {certificates.length === 0 ? (
              <p className="text-label text-on-surface-variant">{isLive ? 'In dieser Sitzung wurde nichts gelöscht.' : 'Noch keine Lösch-Zertifikate protokolliert.'}</p>
            ) : (
              <ul className="flex flex-col gap-2">
                {certificates.slice(0, 5).map((cert) => (
                  <li key={cert.id} className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-mono text-caption text-on-surface-variant tabular-nums">
                      {cert.timestampUtc} UTC · {cert.tag}
                    </span>
                    <span className="font-mono text-caption text-verified tabular-nums">
                      {isLive
                        ? `${cert.purgedCount} Notizen gelöscht`
                        : `VERIFIZIERT · ${cert.purgedCount} entfernt · ${cert.residualReconstructability}`}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </article>
      </section>

      {/* Bestätigung vor dem Löschen: am body eingehängt (kein transform eines Fensters verschiebt ihn),
          erscheint wie die Befehlspalette, mittig; schließt in 100 ms. */}
      {createPortal(
        <AnimatePresence>
          {confirmOpen && (
            <motion.div
              key="unlearn-confirm"
              role="dialog"
              aria-modal="true"
              aria-labelledby="unlearn-confirm-title"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1, transition: tween(DURATION_MS.fast, 'out', reduced) }}
              exit={{ opacity: 0, transition: tween(TIMING_MS.overlayOut, 'in', reduced) }}
              className="fixed inset-0 z-[100] bg-black/70 flex items-center justify-center p-4"
              onClick={closeModal}
            >
              <motion.div
                initial={pose({ opacity: 0, y: -8, scale: 0.98 }, reduced)}
                animate={{ ...pose({ opacity: 1, y: 0, scale: 1 }, reduced), transition: tween(TIMING_MS.overlayIn, 'out', reduced) }}
                exit={{ ...pose({ opacity: 0, scale: 0.98 }, reduced), transition: tween(TIMING_MS.overlayOut, 'in', reduced) }}
                className="w-full max-w-md rounded-lg bg-surface-container border border-quarantined shadow-3 p-5 flex flex-col gap-4"
                onClick={(e) => e.stopPropagation()}
              >
                <div className="flex items-start justify-between gap-3">
                  <div className="flex items-center gap-2 text-quarantined">
                    <AlertTriangle className="w-5 h-5 shrink-0" aria-hidden="true" />
                    <h3 id="unlearn-confirm-title" className="text-body font-semibold text-on-surface">
                      Löschvorgang bestätigen (Unlearning)
                    </h3>
                  </div>
                  <button
                    type="button"
                    onClick={closeModal}
                    aria-label="Dialog schließen"
                    className="p-1 rounded-sm text-on-surface-variant hover:text-on-surface"
                  >
                    <X className="w-4 h-4" aria-hidden="true" />
                  </button>
                </div>

                <p className="text-label text-on-surface-variant leading-5">
                  Dieser Vorgang löscht alle Einträge mit dem Tag{' '}
                  <code className="font-mono text-quarantined px-1 py-1 rounded bg-quarantined-container">
                    {cleanTag}
                  </code>{' '}
                  {isLive
                    ? 'dauerhaft in der SQLite-Datenbank (POST /unlearn).'
                    : 'in der lokalen Demo-Sandbox.'}{' '}
                  Geschätzter Umfang: <strong className="text-on-surface">{blastEpisodes}</strong> Episoden, ca.{' '}
                  <strong className="text-on-surface">{blastNodes}</strong> Knoten und{' '}
                  <strong className="text-on-surface">{blastEdges}</strong> Kanten.
                </p>

                <div className="flex flex-col gap-1">
                  <label htmlFor="unlearn-confirm-input" className="text-label text-on-surface-variant">
                    Zur Bestätigung bitte den Tag <strong className="font-mono text-on-surface">{cleanTag}</strong> eintippen:
                  </label>
                  <input
                    ref={confirmInputRef}
                    id="unlearn-confirm-input"
                    type="text"
                    autoComplete="off"
                    value={confirmText}
                    onChange={(e) => setConfirmText(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && canConfirm) handleConfirmPurge();
                    }}
                    placeholder={cleanTag}
                    className="w-full bg-surface border border-outline-variant rounded-md px-3 py-2 font-mono text-caption text-on-surface focus:border-quarantined focus:outline-none"
                  />
                </div>

                <div className="flex items-center justify-end gap-2 pt-1">
                  <button
                    type="button"
                    onClick={closeModal}
                    className="px-3 py-1 rounded-md bg-surface border border-outline-variant text-label text-on-surface hover:border-primary"
                  >
                    Abbrechen
                  </button>
                  <button
                    type="button"
                    disabled={!canConfirm}
                    onClick={handleConfirmPurge}
                    className="px-3 py-1 rounded-md bg-quarantined text-on-quarantined text-label font-medium disabled:opacity-40"
                  >
                    Endgültig löschen
                  </button>
                </div>
              </motion.div>
            </motion.div>
          )}
        </AnimatePresence>,
        document.body
      )}
    </div>
  );
}
