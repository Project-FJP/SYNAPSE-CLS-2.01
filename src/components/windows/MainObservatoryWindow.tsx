import { useRef, useState } from 'react';
import {
  Activity,
  Brain,
  CheckCircle2,
  GitBranch,
  Layers,
  Moon,
  Rocket,
  Search,
  Wand2,
} from 'lucide-react';
import { getBackendApiToken, type BackendConnectionStatus } from '../../engine/apiClient';
import type { HostAdapterMode, SystemInfoSnapshot } from '../../core/types';
import type { HardGuards, ProceduralPolicy, SynapseObservatoryState } from '../../engine/synapseEngine';
import { CognitiveOverview } from '../CognitiveOverview';
import { CognitiveObservatoryPanel } from '../CognitiveObservatoryPanel';
import { RetrievalAudit } from '../RetrievalAudit';
import { ConsolidationPruning } from '../ConsolidationPruning';
import { TraceSimulator } from '../TraceSimulator';
import { TermHint } from '../TermHint';

type ObservatorySubView = 'overview' | 'retrieval' | 'consolidation' | 'simulator' | 'cognitive';

interface MainObservatoryWindowProps {
  state: SynapseObservatoryState;
  backend: BackendConnectionStatus;
  adapterMode: HostAdapterMode;
  pruneRetentionThreshold: number;
  systemInfo?: SystemInfoSnapshot | null;
  onStartAndConnectApi?: (url: string, token?: string) => void;
  onConnectBackend: (url: string, token?: string) => void;
  onDisconnectBackend: () => void;
  onToggleAchMode: () => void;
  onRunSleepReplay: () => void;
  onExecutePruning: () => void;
  onRecallText?: (query: string) => Promise<{
    matchedTraceId: string | null;
    confidence: number;
    verified: boolean;
    gapRatioPct: number;
    summary: string;
    sourceOrigin: string;
    trustTier: number;
    sequenceEpoch: string;
    semanticBackend?: string;
  } | null>;
  onReconsolidate: (params: {
    traceId: string;
    subject: string;
    predicate: string;
    object: string;
    trustedInternal: boolean;
  }) => Promise<{ accepted: boolean; reason?: string }>;
  onToggleGuard: (guardKey: keyof HardGuards) => void;
  onCascadePurge: (rawTag: string) => void;
  onEncodeFreeText: (params: {
    text: string;
    sourceOrigin: string;
    sourceTrustTier: number;
    trustedInternal: boolean;
  }) => Promise<{ traceId: string | null; tripleCount: number; dropped?: boolean; error?: string }>;
  onQueryPolicy?: (tokens: string[]) => Promise<ProceduralPolicy | null>;
  onOpenDesktopWindow?: (windowId: string) => void;
  onNotify: (msg: string) => void;
}

const SUB_TABS: { id: ObservatorySubView; label: string; icon: React.ComponentType<{ className?: string }> }[] = [
  { id: 'overview', label: 'Übersicht & Topologie', icon: Brain },
  { id: 'retrieval', label: 'Abruf & Audit', icon: Search },
  { id: 'consolidation', label: 'Schlaf & Bereinigung', icon: Layers },
  { id: 'simulator', label: 'Trace-Simulator', icon: Activity },
  { id: 'cognitive', label: 'Kognition v5.0', icon: GitBranch },
];

export function MainObservatoryWindow({
  state,
  backend,
  adapterMode,
  pruneRetentionThreshold,
  systemInfo,
  onStartAndConnectApi,
  onConnectBackend,
  onDisconnectBackend,
  onToggleAchMode,
  onRunSleepReplay,
  onExecutePruning,
  onRecallText,
  onReconsolidate,
  onToggleGuard,
  onCascadePurge,
  onEncodeFreeText,
  onQueryPolicy,
  onNotify,
}: MainObservatoryWindowProps) {
  const [subView, setSubView] = useState<ObservatorySubView>('overview');
  const [urlInput, setUrlInput] = useState(backend.apiBase);
  const [tokenInput, setTokenInput] = useState(() => getBackendApiToken());
  const [showOnboarding, setShowOnboarding] = useState(true);
  const tabRefs = useRef<(HTMLButtonElement | null)[]>([]);

  const isLive = backend.mode === 'connected';
  const pyAvailable = Boolean(systemInfo?.python?.available);
  const pyFastApiReady = Boolean(systemInfo?.python?.modules?.fastapi);

  function handleTabKeyDown(e: React.KeyboardEvent, idx: number) {
    let nextIdx = -1;
    if (e.key === 'ArrowRight') nextIdx = (idx + 1) % SUB_TABS.length;
    else if (e.key === 'ArrowLeft') nextIdx = (idx - 1 + SUB_TABS.length) % SUB_TABS.length;
    else if (e.key === 'Home') nextIdx = 0;
    else if (e.key === 'End') nextIdx = SUB_TABS.length - 1;
    if (nextIdx >= 0) {
      e.preventDefault();
      setSubView(SUB_TABS[nextIdx].id);
      tabRefs.current[nextIdx]?.focus();
    }
  }

  return (
    <div className="flex flex-col gap-4">
      {/* Unambiguous Demo vs. Live Mode Banner + Optional First-Run Checklist */}
      {!isLive ? (
        <section
          aria-label="Modus-Hinweis und Ersteinrichtung"
          className="bg-probable-container/25 border border-probable rounded-[8px] p-3 flex flex-col gap-2.5"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-col gap-0.5 min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-mono text-[11px] font-semibold text-probable">
                  DEMO-SANDBOX · Beispieldaten im Browser
                </span>
                <span className="text-[11px] text-on-surface-variant">
                  Adapter: {adapterMode.toUpperCase()}
                  {backend.mode === 'error' ? ` · Fehler: ${backend.errorMessage ?? 'Nicht erreichbar'}` : ''}
                </span>
              </div>
              <p className="text-[12px] text-on-surface">
                Änderungen betreffen aktuell nur die lokale Browser-Demo. Verbinde den lokalen Python-Server für echte persistente Daten (SQLite-WAL).
              </p>
            </div>
            <button
              type="button"
              onClick={() => setShowOnboarding((prev) => !prev)}
              className="text-[11px] font-mono text-on-surface-variant hover:text-on-surface cursor-pointer underline"
            >
              {showOnboarding ? 'Checkliste ausblenden' : 'Ersteinrichtung anzeigen'}
            </button>
          </div>

          {showOnboarding && (
            <div className="grid grid-cols-1 md:grid-cols-3 gap-2 pt-1 border-t border-probable/40">
              <div className="rounded-[6px] bg-surface border border-outline-variant p-2.5 flex items-start gap-2">
                <CheckCircle2
                  className={`w-4 h-4 shrink-0 mt-0.5 ${pyAvailable ? 'text-verified' : 'text-probable'}`}
                  aria-hidden="true"
                />
                <div className="flex flex-col gap-0.5 text-[11px]">
                  <span className="font-semibold text-on-surface">1. Python / .venv-Status</span>
                  <span className="text-on-surface-variant">
                    {pyAvailable
                      ? `${systemInfo?.python?.version ?? 'Python'} erkannt · FastAPI: ${pyFastApiReady ? 'bereit' : 'fehlt'}`
                      : 'Python noch nicht erkannt (OS-Bridge / .venv prüfen).'}
                  </span>
                </div>
              </div>

              <div className="rounded-[6px] bg-surface border border-outline-variant p-2.5 flex flex-col justify-between gap-2">
                <div className="text-[11px]">
                  <span className="font-semibold text-on-surface block">2. API-Server starten &amp; verbinden</span>
                  <span className="text-on-surface-variant">Startet das Backend lokal und wechselt in den Live-Modus.</span>
                </div>
                {onStartAndConnectApi && (
                  <button
                    type="button"
                    onClick={() => onStartAndConnectApi(urlInput, tokenInput)}
                    className="inline-flex items-center justify-center gap-1.5 px-2.5 py-1 rounded-[5px] bg-primary text-on-primary text-[11px] font-medium hover:bg-on-primary-container cursor-pointer"
                  >
                    <Rocket className="w-3.5 h-3.5" aria-hidden="true" />
                    <span>API-Server starten &amp; verbinden</span>
                  </button>
                )}
              </div>

              <div className="rounded-[6px] bg-surface border border-outline-variant p-2.5 flex flex-col justify-between gap-2">
                <div className="text-[11px]">
                  <span className="font-semibold text-on-surface block">3. Erste Episode speichern</span>
                  <span className="text-on-surface-variant">Lege eine Test-Erinnerung mit strukturierten Tripeln an.</span>
                </div>
                <button
                  type="button"
                  onClick={() => setSubView('simulator')}
                  className="inline-flex items-center justify-center gap-1.5 px-2.5 py-1 rounded-[5px] bg-surface-container border border-outline text-on-surface text-[11px] font-medium hover:border-primary cursor-pointer"
                >
                  <span>Zum Trace-Simulator</span>
                </button>
              </div>
            </div>
          )}
        </section>
      ) : (
        <div
          role="status"
          className="bg-verified-container/30 border border-verified rounded-[8px] px-3 py-2 flex flex-wrap items-center justify-between gap-2 text-[11px] font-mono text-on-verified-container"
        >
          <span>
            LIVE PYTHON-API (SQLite-WAL) · Verbunden mit {backend.apiBase} ({backend.latencyMs ?? 1} ms) · Adapter: {adapterMode.toUpperCase()}
          </span>
          <button
            type="button"
            onClick={onDisconnectBackend}
            className="px-2 py-0.5 rounded-[4px] bg-surface border border-outline-variant text-on-surface hover:border-primary cursor-pointer"
          >
            Trennen
          </button>
        </div>
      )}

      {/* Central Observatory Navigation & Primary Actions */}
      <section
        aria-label="Zentrale Observatory-Steuerung"
        className="bg-surface-container-low border border-outline-variant rounded-[8px] p-3 flex flex-col gap-3"
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div role="tablist" aria-label="Observatory-Ansichten" className="flex flex-wrap items-center gap-1">
            {SUB_TABS.map((tab, idx) => {
              const Icon = tab.icon;
              const active = subView === tab.id;
              return (
                <button
                  key={tab.id}
                  ref={(el) => {
                    tabRefs.current[idx] = el;
                  }}
                  id={`obs-tab-${tab.id}`}
                  type="button"
                  role="tab"
                  tabIndex={active ? 0 : -1}
                  aria-selected={active}
                  aria-controls={`obs-panel-${tab.id}`}
                  onClick={() => setSubView(tab.id)}
                  onKeyDown={(e) => handleTabKeyDown(e, idx)}
                  className={`inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-[6px] text-[12px] font-medium whitespace-nowrap cursor-pointer transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary ${
                    active
                      ? 'bg-primary text-on-primary'
                      : 'bg-surface border border-outline-variant text-on-surface-variant hover:text-on-surface'
                  }`}
                >
                  <Icon className="w-3.5 h-3.5" aria-hidden="true" />
                  <span>{tab.label}</span>
                </button>
              );
            })}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center">
              <button
                type="button"
                onClick={onToggleAchMode}
                className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-[6px] bg-primary-container border border-primary text-on-primary-container font-mono text-[11px] whitespace-nowrap cursor-pointer"
              >
                {state.achEncodingMode ? 'ACh: Aufnahme (0.88)' : 'ACh: Abruf (0.24)'}
              </button>
              <TermHint term="ACh-Gate" />
            </span>

            <button
              type="button"
              onClick={onRunSleepReplay}
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-[6px] bg-surface border border-outline-variant text-[12px] text-on-surface hover:border-primary whitespace-nowrap cursor-pointer"
            >
              <Moon className="w-3.5 h-3.5 text-primary" aria-hidden="true" />
              <span>Schlaf-Replay</span>
            </button>

            <button
              type="button"
              onClick={onExecutePruning}
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-[6px] bg-primary text-on-primary text-[12px] font-medium hover:bg-on-primary-container whitespace-nowrap cursor-pointer"
            >
              <Wand2 className="w-3.5 h-3.5" aria-hidden="true" />
              <span>Sicher bereinigen</span>
            </button>
          </div>
        </div>

        {/* Compact Backend Connector */}
        <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-outline-variant">
          <label htmlFor="main-python-url" className="text-[11px] text-on-surface-variant whitespace-nowrap">
            Python-API:
          </label>
          <input
            id="main-python-url"
            type="url"
            value={urlInput}
            onChange={(e) => setUrlInput(e.target.value)}
            placeholder="http://127.0.0.1:8000"
            className="flex-1 min-w-[180px] bg-surface border border-outline-variant rounded-[5px] px-2.5 py-1 font-mono text-[11px] text-on-surface focus:border-primary focus:outline-none"
          />
          <label htmlFor="main-python-token" className="sr-only">
            API Bearer Token (optional)
          </label>
          <input
            id="main-python-token"
            type="password"
            autoComplete="off"
            value={tokenInput}
            onChange={(e) => setTokenInput(e.target.value)}
            placeholder="Token (optional, nur RAM)"
            className="w-44 bg-surface border border-outline-variant rounded-[5px] px-2.5 py-1 font-mono text-[11px] text-on-surface focus:border-primary focus:outline-none"
          />
          <button
            type="button"
            onClick={() => onConnectBackend(urlInput, tokenInput)}
            className="px-2.5 py-1 rounded-[5px] bg-primary text-on-primary font-mono text-[11px] font-medium whitespace-nowrap cursor-pointer"
          >
            {isLive ? 'Neu synchronisieren' : 'Verbinden'}
          </button>
        </div>
      </section>

      {/* Active Sub-View Panel */}
      <div
        id={`obs-panel-${subView}`}
        role="tabpanel"
        aria-labelledby={`obs-tab-${subView}`}
        className="flex flex-col flex-1"
      >
        {subView === 'overview' && <CognitiveOverview state={state} isLive={isLive} />}
        {subView === 'retrieval' && (
          <RetrievalAudit
            state={state}
            isLive={isLive}
            onRecallText={onRecallText}
            onReconsolidate={onReconsolidate}
            onNotify={onNotify}
          />
        )}
        {subView === 'consolidation' && (
          <ConsolidationPruning
            state={state}
            isLive={isLive}
            pruneRetentionThreshold={pruneRetentionThreshold}
            onToggleGuard={onToggleGuard}
            onCascadePurge={onCascadePurge}
          />
        )}
        {subView === 'simulator' && (
          <TraceSimulator
            state={state}
            isLive={isLive}
            onEncodeFreeText={onEncodeFreeText}
            onQueryPolicy={onQueryPolicy}
            onNotify={onNotify}
          />
        )}
        {subView === 'cognitive' && (
          <CognitiveObservatoryPanel
            state={state}
            backend={backend}
            onNotify={onNotify}
          />
        )}
      </div>
    </div>
  );
}
