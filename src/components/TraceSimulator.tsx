import { useState } from 'react';
import { Play, Plus, X } from 'lucide-react';
import {
  selectMatchingPolicy,
  SIMULATION_SCENARIOS,
  type ProceduralPolicy,
  type ScenarioKey,
  type SynapseObservatoryState,
} from '../engine/synapseEngine';
import { CANONICAL_PREDICATE_NAMES } from './TermHint';

interface TraceSimulatorProps {
  state: SynapseObservatoryState;
  isLive?: boolean;
  onEncodeFreeText: (params: {
    text: string;
    sourceOrigin: string;
    sourceTrustTier: number;
    trustedInternal: boolean;
  }) => Promise<{ traceId: string | null; tripleCount: number; dropped?: boolean; error?: string }>;
  onQueryPolicy?: (tokens: string[]) => Promise<ProceduralPolicy | null>;
  onNotify: (msg: string) => void;
}

export function TraceSimulator({ state, isLive = false, onEncodeFreeText, onQueryPolicy, onNotify }: TraceSimulatorProps) {
  const [scenarioKey, setScenarioKey] = useState<ScenarioKey>('parking');
  const scenario = SIMULATION_SCENARIOS[scenarioKey];

  const [modalityChips, setModalityChips] = useState<string[]>(scenario.modalityTokens);
  const [chipDraft, setChipDraft] = useState('');
  const [placeAnchorId, setPlaceAnchorId] = useState(scenario.placeAnchorId);
  const [sourceOrigin, setSourceOrigin] = useState(scenario.sourceOrigin);
  const [verificationStatus, setVerificationStatus] = useState<string>(scenario.verificationStatus);
  const [rewardOutcome, setRewardOutcome] = useState(
    scenario.rewardOutcome >= 0 ? `+${scenario.rewardOutcome.toFixed(2)}` : scenario.rewardOutcome.toFixed(2)
  );
  const [selectedPredicate, setSelectedPredicate] = useState<string>('uses_port');

  // Quick Free-Text Encode
  const [freeText, setFreeText] = useState('Server rack B2 runs on port 9443 with TLS enabled.');
  const [ftSource, setFtSource] = useState('cli_operator');
  const [ftTrust, setFtTrust] = useState('0.72');
  const [ftTrustedInternal, setFtTrustedInternal] = useState(false);
  const [ftResult, setFtResult] = useState<{ text: string; ok: boolean | null }>({
    text: 'Bereit · Extrahierte Tripel & trace_id erscheinen hier',
    ok: null,
  });

  // Policy Match
  // Leer bei frischer Datenbank: Bis eine Policy gelernt ist, zeigt der Abschnitt einen Hinweis statt abzustürzen.
  const [matchedPolicy, setMatchedPolicy] = useState<ProceduralPolicy | undefined>(state.policies[0]);
  const shownPolicy = matchedPolicy ?? state.policies[0];

  function addChip(raw: string) {
    const clean = raw.trim();
    if (!clean || modalityChips.includes(clean)) return;
    setModalityChips((prev) => [...prev, clean]);
    setChipDraft('');
  }

  function removeChip(chip: string) {
    setModalityChips((prev) => prev.filter((c) => c !== chip));
  }

  function handleSelectScenario(key: ScenarioKey) {
    setScenarioKey(key);
    const s = SIMULATION_SCENARIOS[key];
    setModalityChips(s.modalityTokens);
    setPlaceAnchorId(s.placeAnchorId);
    setSourceOrigin(s.sourceOrigin);
    setVerificationStatus(s.verificationStatus);
    setRewardOutcome(s.rewardOutcome >= 0 ? `+${s.rewardOutcome.toFixed(2)}` : s.rewardOutcome.toFixed(2));
    setMatchedPolicy(selectMatchingPolicy(state, s.modalityTokens));
  }

  function handleRunSimulation() {
    const tokens = modalityChips.length > 0 ? modalityChips : scenario.modalityTokens;
    setMatchedPolicy(selectMatchingPolicy(state, tokens));
    onNotify('Trace-Simulation ausgeführt');
  }

  async function handleExtractAndEncode() {
    if (!freeText.trim()) return;
    const res = await onEncodeFreeText({
      text: freeText.trim(),
      sourceOrigin: ftSource.trim() || 'cli_operator',
      sourceTrustTier: parseFloat(ftTrust) || 0.72,
      trustedInternal: ftTrustedInternal,
    });
    if (res.error) {
      setFtResult({
        text: `Fehler: ${res.error}`,
        ok: false,
      });
    } else if (res.dropped) {
      setFtResult({
        text: 'Durch Predictive-Coding-Gate verworfen (zu geringe Salienz)',
        ok: false,
      });
    } else if (res.traceId) {
      setFtResult({
        text: `Gespeichert als ${res.traceId} · ${res.tripleCount} Tripel`,
        ok: true,
      });
    } else {
      setFtResult({
        text: 'Keine gültigen Tripel aus dem Eingabetext extrahiert',
        ok: false,
      });
    }
  }

  async function handleQueryPolicy() {
    const tokens = modalityChips.length > 0 ? modalityChips : scenario.modalityTokens;
    if (isLive && onQueryPolicy) {
      const livePol = await onQueryPolicy(tokens);
      if (livePol) {
        setMatchedPolicy(livePol);
        onNotify(`Live-Policy ${livePol.policyId} ausgewählt`);
      } else {
        onNotify('Keine passende Live-Policy im Backend gefunden');
      }
      return;
    }
    const selected = selectMatchingPolicy(state, tokens);
    setMatchedPolicy(selected);
    onNotify(selected ? `Policy ${selected.policyId} ausgewählt (Demo)` : 'Noch keine Policy gelernt');
  }

  const passBadgeCls =
    'inline-flex items-center px-2 py-1 rounded-full bg-verified-container border border-verified text-on-verified-container font-mono text-caption shrink-0';
  const failBadgeCls =
    'inline-flex items-center px-2 py-1 rounded-full bg-quarantined-container border border-quarantined text-on-quarantined-container font-mono text-caption shrink-0';

  const serializedPreview = JSON.stringify(
    {
      place_anchor_id: placeAnchorId,
      source_origin: sourceOrigin.split(' ')[0],
      verification_status: verificationStatus,
      reward_outcome: Number(rewardOutcome) || 0,
    },
    null,
    2
  );

  return (
    <div className="flex flex-col gap-5 flex-1">
      {/* Top Scenario Selector Bar */}
      <section
        aria-label="Simulation Scenarios"
        className="bg-surface-container-low border border-outline-variant rounded-lg p-4 flex flex-wrap items-center justify-between gap-3"
      >
        <div className="flex flex-wrap items-center gap-2 min-w-0">
          {(Object.keys(SIMULATION_SCENARIOS) as ScenarioKey[]).map((key) => {
            const s = SIMULATION_SCENARIOS[key];
            const isActive = scenarioKey === key;
            return (
              <button
                key={key}
                type="button"
                onClick={() => handleSelectScenario(key)}
                className={`px-3 py-1 rounded-full border font-mono text-caption whitespace-nowrap transition-colors duration-120 ${
                  isActive
                    ? 'bg-primary-container border-primary text-on-primary-container'
                    : 'bg-surface border-outline-variant text-on-surface-variant hover:text-on-surface hover:border-outline'
                }`}
              >
                {s.label}
              </button>
            );
          })}
        </div>

        <button
          type="button"
          onClick={handleRunSimulation}
          className="shrink-0 inline-flex items-center justify-center gap-2 px-4 py-2 rounded-md bg-primary text-on-primary text-label font-medium whitespace-nowrap transition-colors duration-120 hover:bg-on-primary-container focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary"
        >
          <Play className="w-4 h-4 shrink-0" aria-hidden="true" />
          <span>Run Trace Simulation</span>
        </button>
      </section>

      {/* Split Workspace (5/11 Left, 6/11 Right) */}
      <section aria-label="Sensory Frame Builder and Pipeline Log" className="grid grid-cols-1 @5xl:grid-cols-11 gap-5 flex-1 items-stretch">
        {/* Left Panel: Input Sensory Frame Builder */}
        <article className="@5xl:col-span-5 bg-surface-container-low border border-outline-variant rounded-lg p-5 flex flex-col justify-between gap-4">
          <div className="flex flex-col gap-4">
            <header className="flex items-center justify-between gap-2">
              <h2 className="text-body font-semibold text-on-surface">Input Sensory Frame Builder</h2>
              <span className="font-mono text-caption text-primary">JSON SCHEMA v2</span>
            </header>

            <div className="flex flex-col gap-3">
              <div className="flex flex-col gap-2">
                <label htmlFor="input-modality-chip" className="font-mono text-caption text-on-surface-variant">
                  Tokens / Tags (Enter zum Hinzufügen)
                </label>
                <div className="flex flex-wrap gap-2 p-2 rounded-md bg-surface border border-outline-variant min-h-[38px]">
                  {modalityChips.map((chip) => (
                    <span
                      key={chip}
                      className="inline-flex items-center gap-1 px-2 py-1 rounded-sm bg-primary-container border border-primary text-on-primary-container font-mono text-caption"
                    >
                      <span>{chip}</span>
                      <button
                        type="button"
                        onClick={() => removeChip(chip)}
                        aria-label={`Tag ${chip} entfernen`}
                        className="hover:text-quarantined"
                      >
                        <X className="w-3 h-3" aria-hidden="true" />
                      </button>
                    </span>
                  ))}
                  <div className="flex items-center gap-1 flex-1 min-w-[120px]">
                    <input
                      id="input-modality-chip"
                      type="text"
                      value={chipDraft}
                      onChange={(e) => setChipDraft(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ',') {
                          e.preventDefault();
                          addChip(chipDraft);
                        }
                      }}
                      placeholder="z. B. port:9443"
                      className="flex-1 bg-transparent font-mono text-caption text-on-surface focus:outline-none"
                    />
                    <button
                      type="button"
                      onClick={() => addChip(chipDraft)}
                      aria-label="Tag hinzufügen"
                      className="p-1 rounded-sm text-primary hover:bg-surface-container"
                    >
                      <Plus className="w-3.5 h-3.5" aria-hidden="true" />
                    </button>
                  </div>
                </div>
              </div>

              <div className="flex flex-col gap-1">
                <label htmlFor="input-predicate" className="font-mono text-caption text-on-surface-variant">
                  Kanonisches Prädikat (Relation)
                </label>
                <select
                  id="input-predicate"
                  value={selectedPredicate}
                  onChange={(e) => setSelectedPredicate(e.target.value)}
                  className="w-full bg-surface border border-outline-variant rounded-md px-3 py-1 font-mono text-caption text-on-surface focus:border-primary focus:outline-none"
                >
                  {CANONICAL_PREDICATE_NAMES.map((pred) => (
                    <option key={pred} value={pred}>
                      {pred}
                    </option>
                  ))}
                </select>
              </div>

              <div className="flex flex-col gap-1">
                <label htmlFor="input-place" className="font-mono text-caption text-on-surface-variant">
                  place_anchor_id
                </label>
                <input
                  id="input-place"
                  type="text"
                  value={placeAnchorId}
                  onChange={(e) => setPlaceAnchorId(e.target.value)}
                  className="w-full bg-surface border border-outline-variant rounded-md px-3 py-2 font-mono text-caption text-on-surface focus:border-primary focus:outline-none"
                />
              </div>

              <div className="flex flex-col gap-1">
                <label htmlFor="input-source" className="font-mono text-caption text-on-surface-variant">
                  source_origin
                </label>
                <input
                  id="input-source"
                  type="text"
                  value={sourceOrigin}
                  onChange={(e) => setSourceOrigin(e.target.value)}
                  className="w-full bg-surface border border-outline-variant rounded-md px-3 py-2 font-mono text-caption text-on-surface focus:border-primary focus:outline-none"
                />
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div className="flex flex-col gap-1">
                  <label htmlFor="input-verification" className="font-mono text-caption text-on-surface-variant">
                    verification_status
                  </label>
                  <input
                    id="input-verification"
                    type="text"
                    value={verificationStatus}
                    onChange={(e) => setVerificationStatus(e.target.value)}
                    className="w-full bg-surface border border-outline-variant rounded-md px-3 py-2 font-mono text-caption text-verified focus:border-primary focus:outline-none"
                  />
                </div>
                <div className="flex flex-col gap-1">
                  <label htmlFor="input-reward" className="font-mono text-caption text-on-surface-variant">
                    reward_outcome
                  </label>
                  <input
                    id="input-reward"
                    type="text"
                    value={rewardOutcome}
                    onChange={(e) => setRewardOutcome(e.target.value)}
                    className="w-full bg-surface border border-outline-variant rounded-md px-3 py-2 font-mono text-caption text-on-surface tabular-nums focus:border-primary focus:outline-none"
                  />
                </div>
              </div>
            </div>
          </div>

          <div className="bg-surface border border-outline-variant rounded-lg p-3 flex flex-col gap-1">
            <span className="text-caption font-medium uppercase tracking-[0.02em] text-on-surface-variant">
              Serialized Frame
            </span>
            <pre className="font-mono text-caption text-on-surface-variant overflow-x-auto leading-relaxed">
              {serializedPreview}
            </pre>
          </div>

          {/* Quick Free-Text Encode */}
          <section
            aria-label="Quick Free-Text Encode"
            className="bg-surface border border-outline-variant rounded-lg p-3 flex flex-col gap-2"
          >
            <header className="flex items-center justify-between gap-2">
              <span className="text-caption font-medium uppercase tracking-[0.02em] text-on-surface-variant">
                Quick Free-Text Encode
              </span>
              <span className="font-mono text-caption text-primary">POST /remember</span>
            </header>
            <input
              type="text"
              value={freeText}
              onChange={(e) => setFreeText(e.target.value)}
              aria-label="Free-text fact input"
              className="w-full bg-surface-container-low border border-outline-variant rounded-sm px-3 py-1 font-mono text-caption text-on-surface focus:border-primary focus:outline-none"
            />
            <div className="grid grid-cols-2 gap-2">
              <input
                type="text"
                value={ftSource}
                onChange={(e) => setFtSource(e.target.value)}
                aria-label="source_origin"
                className="bg-surface-container-low border border-outline-variant rounded-sm px-3 py-1 font-mono text-caption text-on-surface focus:border-primary focus:outline-none"
              />
              <input
                type="text"
                value={ftTrust}
                onChange={(e) => setFtTrust(e.target.value)}
                aria-label="source_trust_tier"
                className="bg-surface-container-low border border-outline-variant rounded-sm px-3 py-1 font-mono text-caption text-on-surface tabular-nums focus:border-primary focus:outline-none"
              />
            </div>
            <div className="flex items-center justify-between gap-2">
              <label className="inline-flex items-center gap-2 font-mono text-caption text-on-surface-variant">
                <input
                  type="checkbox"
                  checked={ftTrustedInternal}
                  onChange={(e) => setFtTrustedInternal(e.target.checked)}
                  className="rounded bg-surface-container-low border-outline-variant accent-primary"
                />
                <span>trusted_internal</span>
              </label>
              <button
                type="button"
                onClick={handleExtractAndEncode}
                className="inline-flex items-center gap-2 px-3 py-1 rounded-md bg-primary text-on-primary font-mono text-caption font-medium hover:bg-on-primary-container transition-colors"
              >
                <span>Extract &amp; Encode</span>
              </button>
            </div>
            <p
              className={`font-mono text-caption tabular-nums ${
                ftResult.ok === true
                  ? 'text-verified'
                  : ftResult.ok === false
                    ? 'text-quarantined'
                    : 'text-on-surface-variant'
              }`}
            >
              {ftResult.text}
            </p>
          </section>
        </article>

        {/* Right Panel: Step-by-Step Pipeline Execution Log */}
        <article className="@5xl:col-span-6 bg-surface-container-low border border-outline-variant rounded-lg p-5 flex flex-col justify-between gap-4">
          <div className="flex flex-col gap-4">
            <header className="flex items-center justify-between gap-2">
              <div className="flex flex-col gap-1">
                <h2 className="text-body font-semibold text-on-surface">
                  Step-by-Step Pipeline Execution Log
                </h2>
                <p className="text-label text-on-surface-variant">{scenario.subtitle}</p>
              </div>
              <span className={scenario.overall === 'PASS' ? passBadgeCls : failBadgeCls}>
                {scenario.overall}
              </span>
            </header>

            <ol className="flex flex-col gap-3">
              {scenario.steps.map((st, idx) => (
                <li
                  key={st.title}
                  className="bg-surface border border-outline-variant rounded-lg p-3 flex items-start justify-between gap-3"
                >
                  <div className="flex items-start gap-3 min-w-0">
                    <span className="w-6 h-6 rounded-full bg-primary-container border border-primary text-on-primary-container font-mono text-caption flex items-center justify-center shrink-0">
                      {idx + 1}
                    </span>
                    <div className="flex flex-col gap-1 min-w-0">
                      <h3 className="text-body font-semibold text-on-surface">{st.title}</h3>
                      <p className="font-mono text-caption text-on-surface-variant tabular-nums">{st.detail}</p>
                    </div>
                  </div>
                  <span className={st.status === 'PASS' ? passBadgeCls : failBadgeCls}>{st.status}</span>
                </li>
              ))}
            </ol>
          </div>

          <section
            aria-label="Matched Procedural Policy"
            className="bg-surface border border-outline-variant rounded-lg p-3 flex flex-col gap-2"
          >
            <header className="flex items-center justify-between gap-2">
              <span className="text-caption font-medium uppercase tracking-[0.02em] text-on-surface-variant">
                Matched Procedural Policy
              </span>
              <button
                type="button"
                onClick={handleQueryPolicy}
                className="font-mono text-caption text-primary hover:text-on-primary-container transition-colors"
              >
                Query /api/policy/select
              </button>
            </header>
            {shownPolicy ? (
              <div className="grid grid-cols-3 gap-3">
                <div className="flex flex-col gap-1">
                  <span className="text-label text-on-surface-variant">policy_id</span>
                  <span className="font-mono text-caption text-on-surface truncate">{shownPolicy.policyId}</span>
                </div>
                <div className="flex flex-col gap-1">
                  <span className="text-label text-on-surface-variant">q_value_estimate</span>
                  <span className="font-mono text-caption text-verified tabular-nums">
                    {shownPolicy.qValueEstimate.toFixed(2)}
                  </span>
                </div>
                <div className="flex flex-col gap-1">
                  <span className="text-label text-on-surface-variant">action_sequence</span>
                  <span className="font-mono text-caption text-primary truncate">
                    [{shownPolicy.actionSequence.join(', ')}]
                  </span>
                </div>
              </div>
            ) : (
              <p className="text-label text-on-surface-variant">
                Noch keine Procedural Policy gelernt. Sie entstehen aus bewerteten Handlungen
                (<code className="font-mono text-caption">record_action_outcome</code>).
              </p>
            )}
          </section>
        </article>
      </section>
    </div>
  );
}
