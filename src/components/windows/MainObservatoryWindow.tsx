import { useEffect, useRef, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  Brain,
  CheckCircle2,
  GitBranch,
  Layers,
  Moon,
  Rocket,
  Search,
  Wand2,
} from 'lucide-react';
import { isDesktopShell } from '../../adapters/shell';
import { hasOsBridge } from '../../engine/osClient';
import { getBackendApiToken, type BackendConnectionStatus } from '../../engine/apiClient';
import type { HostAdapterMode, SystemInfoSnapshot } from '../../core/types';
import type { HardGuards, ProceduralPolicy, SynapseObservatoryState } from '../../engine/synapseEngine';
import { CognitiveOverview } from '../CognitiveOverview';
import { CognitiveObservatoryPanel } from '../CognitiveObservatoryPanel';
import { RetrievalAudit } from '../RetrievalAudit';
import { ConsolidationPruning } from '../ConsolidationPruning';
import { TraceSimulator } from '../TraceSimulator';
import { TermHint } from '../TermHint';
import { TabFade, TabUnderline, tabClass } from '../TabMotion';

export type ObservatorySubView = 'overview' | 'retrieval' | 'consolidation' | 'simulator' | 'cognitive';

const LS_QUICKSTART_HIDDEN_KEY = 'synapse_quickstart_hidden_v1';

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
    verdict: string;
    trustBucket: string | null;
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
  onRunDiagnostics?: () => void;
  requestedSubView?: { view: ObservatorySubView; nonce: number } | null;
  onNotify: (msg: string) => void;
}

const SUB_TABS: { id: ObservatorySubView; label: string; icon: React.ComponentType<{ className?: string }> }[] = [
  { id: 'overview', label: 'Übersicht & Topologie', icon: Brain },
  { id: 'retrieval', label: 'Abruf & Audit', icon: Search },
  { id: 'consolidation', label: 'Schlaf & Bereinigung', icon: Layers },
  { id: 'simulator', label: 'Trace-Simulator', icon: Activity },
  { id: 'cognitive', label: 'Kognition v6.0', icon: GitBranch },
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
  onOpenDesktopWindow,
  onRunDiagnostics,
  requestedSubView,
  onNotify,
}: MainObservatoryWindowProps) {
  const [subView, setSubView] = useState<ObservatorySubView>('overview');
  const [urlInput, setUrlInput] = useState(backend.apiBase);
  const [tokenInput, setTokenInput] = useState(() => getBackendApiToken());
  const [showOnboarding, setShowOnboarding] = useState<boolean>(() => {
    try {
      return localStorage.getItem(LS_QUICKSTART_HIDDEN_KEY) !== '1';
    } catch {
      return true;
    }
  });
  const tabRefs = useRef<(HTMLButtonElement | null)[]>([]);
  const tabListRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    setUrlInput(backend.apiBase);
  }, [backend.apiBase]);

  useEffect(() => {
    if (requestedSubView) {
      setSubView(requestedSubView.view);
    }
  }, [requestedSubView]);

  const toggleOnboarding = () => {
    setShowOnboarding((prev) => {
      const next = !prev;
      try {
        if (next) localStorage.removeItem(LS_QUICKSTART_HIDDEN_KEY);
        else localStorage.setItem(LS_QUICKSTART_HIDDEN_KEY, '1');
      } catch {
        // ignore storage errors
      }
      return next;
    });
  };

  const isLive = backend.mode === 'connected';
  const pyAvailable = Boolean(systemInfo?.python?.available);
  const pyFastApiReady = Boolean(systemInfo?.python?.modules?.fastapi);
  const step1Done = pyAvailable && pyFastApiReady;
  const step2Done = isLive;
  const step3Done = state.episodes.length > 0;
  const completedSteps = [step1Done, step2Done, step3Done, false].filter(Boolean).length;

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
      {/* Structured Error Guidance Banner with 1-Click Remediation */}
      {backend.mode === 'error' && (
        <section
          role="alert"
          aria-label="Verbindungsfehler und Lösungsvorschläge"
          className="bg-quarantined-container/35 border border-quarantined rounded-lg p-3 flex flex-col gap-2"
        >
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="flex items-start gap-2 min-w-0">
              <AlertTriangle className="w-4 h-4 text-quarantined shrink-0 mt-1" aria-hidden="true" />
              <div className="flex flex-col gap-1 text-label">
                <span className="font-semibold text-on-quarantined-container">
                  {backend.errorKind === 'auth'
                    ? 'Authentifizierung fehlgeschlagen (HTTP 401/403)'
                    : backend.errorKind === 'unreachable'
                      ? 'Python-Backend derzeit nicht erreichbar'
                      : 'Fehler bei der Backend-Kommunikation'}
                </span>
                <span className="text-label text-on-surface-variant">
                  {backend.errorKind === 'auth'
                    ? 'Das API-Token fehlt oder ist ungültig. Öffne den Link, den der API-Server beim Start anzeigt, oder trage SYNAPSE_API_TOKEN in den Einstellungen ein.'
                    : backend.errorKind === 'unreachable'
                      ? 'Stelle sicher, dass der API-Server läuft, kein anderer Dienst den Port belegt und die URL korrekt ist.'
                      : 'Die Python-API hat einen unerwarteten HTTP-Status zurückgegeben. Prüfe URL, Version und Server-Logs.'}
                </span>
                {backend.errorMessage && (
                  <span className="font-mono text-caption text-quarantined truncate" title={backend.errorMessage}>
                    Detail: {backend.errorMessage}
                  </span>
                )}
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-2 shrink-0">
              {backend.errorKind === 'auth' && onOpenDesktopWindow && (
                <button
                  type="button"
                  onClick={() => onOpenDesktopWindow('settings')}
                  className="px-3 py-1 rounded-md bg-primary text-on-primary text-label font-medium"
                >
                  Einstellungen öffnen
                </button>
              )}
              {!isDesktopShell && backend.errorKind === 'unreachable' && onStartAndConnectApi && (
                <button
                  type="button"
                  onClick={() => onStartAndConnectApi(urlInput, tokenInput)}
                  className="px-3 py-1 rounded-md bg-primary text-on-primary text-label font-medium"
                >
                  API-Server starten
                </button>
              )}
              <button
                type="button"
                onClick={() => onConnectBackend(urlInput, tokenInput)}
                className="px-3 py-1 rounded-md bg-surface border border-outline text-label text-on-surface hover:border-primary"
              >
                Neu versuchen
              </button>
              {/* Selbsttest, Protokoll und Diagnose gibt es nur über die OS-Bridge des Node-Servers. */}
              {onRunDiagnostics && hasOsBridge && (
                <button
                  type="button"
                  onClick={onRunDiagnostics}
                  className="px-3 py-1 rounded-md bg-surface border border-outline-variant text-label text-on-surface-variant hover:text-on-surface"
                >
                  Selftest starten
                </button>
              )}
              {onOpenDesktopWindow && hasOsBridge && (
                <button
                  type="button"
                  onClick={() => onOpenDesktopWindow(backend.errorKind === 'http' ? 'logs' : 'diagnostics')}
                  className="px-3 py-1 rounded-md bg-surface border border-outline-variant text-label text-on-surface-variant hover:text-on-surface"
                >
                  {backend.errorKind === 'http' ? 'Logs öffnen' : 'Diagnose öffnen'}
                </button>
              )}
            </div>
          </div>
        </section>
      )}

      {/* Demo-Hinweis und Quickstart nur im Browser: Im eigenen Fenster ist die App beim Öffnen verbunden. */}
      {isDesktopShell ? null : !isLive ? (
        <section
          aria-label="Modus-Hinweis und Quickstart-Assistent"
          className="bg-probable-container/25 border border-probable rounded-lg p-3 flex flex-col gap-3"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-col gap-1 min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-mono text-caption font-semibold text-probable">
                  Demo / Mock-Modus (Offline) · Beispieldaten im Browser
                </span>
                <span className="font-mono text-caption text-on-surface-variant">
                  Adapter: {adapterMode.toUpperCase()} · Quickstart: {completedSteps}/4
                </span>
              </div>
              <p className="text-label text-on-surface">
                Änderungen werden im Demo-Modus nicht dauerhaft in SQLite gespeichert. Verbinde die lokale Python-API für den Live-Betrieb.
              </p>
            </div>
            <button
              type="button"
              onClick={toggleOnboarding}
              aria-expanded={showOnboarding}
              className="text-caption font-mono text-on-surface-variant hover:text-on-surface underline"
            >
              {showOnboarding ? 'Quickstart ausblenden' : 'Quickstart anzeigen'}
            </button>
          </div>

          {showOnboarding && (
            <ol className="grid grid-cols-1 @sm:grid-cols-2 @5xl:grid-cols-4 gap-2 pt-2 border-t border-probable/40">
              {/* Step 1 */}
              <li className="rounded-md bg-surface border border-outline-variant p-3 flex flex-col justify-between gap-2">
                <div className="flex items-start gap-2">
                  <CheckCircle2
                    className={`w-4 h-4 shrink-0 mt-1 ${step1Done ? 'text-verified' : 'text-probable'}`}
                    aria-hidden="true"
                  />
                  <div className="flex flex-col gap-1 text-label">
                    <span className="font-semibold text-on-surface">1. Backend / OS-Bridge prüfen</span>
                    <span className="text-on-surface-variant">
                      {pyAvailable
                        ? `${systemInfo?.python?.version ?? 'Python'} · FastAPI: ${pyFastApiReady ? 'bereit' : 'fehlt'}`
                        : 'Python / .venv noch nicht erkannt.'}
                    </span>
                  </div>
                </div>
                {onOpenDesktopWindow && (
                  <button
                    type="button"
                    onClick={() => onOpenDesktopWindow('diagnostics')}
                    className="inline-flex items-center justify-center px-3 py-1 rounded-md bg-surface-container border border-outline text-on-surface text-label font-medium hover:border-primary"
                  >
                    Diagnose prüfen
                  </button>
                )}
              </li>

              {/* Step 2 */}
              <li className="rounded-md bg-surface border border-outline-variant p-3 flex flex-col justify-between gap-2">
                <div className="flex items-start gap-2">
                  <CheckCircle2
                    className={`w-4 h-4 shrink-0 mt-1 ${step2Done ? 'text-verified' : 'text-on-surface-variant'}`}
                    aria-hidden="true"
                  />
                  <div className="text-label">
                    <span className="font-semibold text-on-surface block">2. Verbindung herstellen</span>
                    <span className="text-on-surface-variant">Startet das Backend lokal und synchronisiert Live-Daten.</span>
                  </div>
                </div>
                {onStartAndConnectApi && (
                  <button
                    type="button"
                    onClick={() => onStartAndConnectApi(urlInput, tokenInput)}
                    className="inline-flex items-center justify-center gap-2 px-3 py-1 rounded-md bg-primary text-on-primary text-label font-medium hover:bg-on-primary-container"
                  >
                    <Rocket className="w-3.5 h-3.5" aria-hidden="true" />
                    <span>Starten &amp; verbinden</span>
                  </button>
                )}
              </li>

              {/* Step 3 */}
              <li className="rounded-md bg-surface border border-outline-variant p-3 flex flex-col justify-between gap-2">
                <div className="flex items-start gap-2">
                  <CheckCircle2
                    className={`w-4 h-4 shrink-0 mt-1 ${step3Done ? 'text-verified' : 'text-on-surface-variant'}`}
                    aria-hidden="true"
                  />
                  <div className="text-label">
                    <span className="font-semibold text-on-surface block">3. Erste Episode speichern</span>
                    <span className="text-on-surface-variant">
                      {step3Done
                        ? `${state.episodes.length} Episoden geladen. Teste neue Tripel.`
                        : 'Lege eine erste Erinnerung mit Tripeln an.'}
                    </span>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => setSubView('simulator')}
                  className="inline-flex items-center justify-center px-3 py-1 rounded-md bg-surface-container border border-outline text-on-surface text-label font-medium hover:border-primary"
                >
                  Trace-Simulator
                </button>
              </li>

              {/* Step 4 */}
              <li className="rounded-md bg-surface border border-outline-variant p-3 flex flex-col justify-between gap-2">
                <div className="flex items-start gap-2">
                  <Search className="w-4 h-4 shrink-0 mt-1 text-primary" aria-hidden="true" />
                  <div className="text-label">
                    <span className="font-semibold text-on-surface block">4. Recall &amp; MCP testen</span>
                    <span className="text-on-surface-variant">Prüfe Abrufqualität oder richte MCP für Agenten ein.</span>
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setSubView('retrieval')}
                    className="flex-1 inline-flex items-center justify-center px-2 py-1 rounded-md bg-surface-container border border-outline text-on-surface text-label font-medium hover:border-primary"
                  >
                    Recall testen
                  </button>
                  {onOpenDesktopWindow && (
                    <button
                      type="button"
                      onClick={() => onOpenDesktopWindow('diagnostics')}
                      className="inline-flex items-center justify-center px-2 py-1 rounded-md bg-surface border border-outline-variant text-on-surface-variant text-label hover:border-primary hover:text-on-surface"
                    >
                      MCP
                    </button>
                  )}
                </div>
              </li>
            </ol>
          )}
        </section>
      ) : (
        <div
          role="status"
          className="bg-verified-container/30 border border-verified rounded-lg px-3 py-2 flex flex-wrap items-center justify-between gap-2 text-caption font-mono text-on-verified-container"
        >
          <span>
            LIVE PYTHON-API (SQLite-WAL) · Verbunden mit {backend.apiBase} ({backend.latencyMs ?? 1} ms) · Adapter: {adapterMode.toUpperCase()}
          </span>
          <button
            type="button"
            onClick={onDisconnectBackend}
            className="px-2 py-1 rounded-sm bg-surface border border-outline-variant text-on-surface hover:border-primary"
          >
            Trennen
          </button>
        </div>
      )}

      {/* Central Observatory Navigation & Primary Actions */}
      <section
        aria-label="Zentrale Observatory-Steuerung"
        className="bg-surface-container-low border border-outline-variant rounded-lg p-3 flex flex-col gap-3"
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div ref={tabListRef} role="tablist" aria-label="Observatory-Ansichten" className="relative flex flex-wrap items-center gap-1">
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
                  className={tabClass(active)}
                >
                  <Icon className={`w-3.5 h-3.5 ${active ? 'text-primary' : ''}`} aria-hidden="true" />
                  <span>{tab.label}</span>
                </button>
              );
            })}
            <TabUnderline listRef={tabListRef} activeKey={subView} />
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {/* Wirkt nur auf die Beispieldaten, das Backend kennt diesen Schalter nicht. */}
            {!isLive && (
            <span className="inline-flex items-center">
              <button
                type="button"
                onClick={onToggleAchMode}
                className="inline-flex items-center gap-2 px-3 py-1 rounded-md bg-primary-container border border-primary text-on-primary-container font-mono text-caption whitespace-nowrap"
              >
                {state.achEncodingMode ? 'ACh: Aufnahme (0.88)' : 'ACh: Abruf (0.24)'}
              </button>
              <TermHint term="ACh-Gate" />
            </span>
            )}

            <button
              type="button"
              onClick={onRunSleepReplay}
              className="inline-flex items-center gap-2 px-3 py-1 rounded-md bg-surface border border-outline-variant text-label text-on-surface hover:border-primary whitespace-nowrap"
            >
              <Moon className="w-3.5 h-3.5 text-primary" aria-hidden="true" />
              <span>Schlaf-Replay</span>
            </button>

            <span className="inline-flex items-center">
              <button
                type="button"
                onClick={onExecutePruning}
                className="inline-flex items-center gap-2 px-3 py-1 rounded-md bg-primary text-on-primary text-label font-medium hover:bg-on-primary-container whitespace-nowrap"
              >
                <Wand2 className="w-3.5 h-3.5" aria-hidden="true" />
                <span>Sicher bereinigen</span>
              </button>
              <TermHint term="4-%-Circuit-Breaker" />
            </span>
          </div>
        </div>

        {/* Compact Backend Connector (nur im Browser; das Fenster spricht immer seinen eigenen Server an) */}
        {!isDesktopShell && (
        <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-outline-variant">
          <label htmlFor="main-python-url" className="text-label text-on-surface-variant whitespace-nowrap">
            Python-API:
          </label>
          <input
            id="main-python-url"
            type="url"
            value={urlInput}
            onChange={(e) => setUrlInput(e.target.value)}
            placeholder="http://127.0.0.1:8000"
            className="flex-1 min-w-[180px] bg-surface border border-outline-variant rounded-md px-3 py-1 font-mono text-caption text-on-surface focus:border-primary focus:outline-none"
          />
          <label htmlFor="main-python-token" className="sr-only">
            API-Token
          </label>
          <input
            id="main-python-token"
            type="password"
            autoComplete="off"
            value={tokenInput}
            onChange={(e) => setTokenInput(e.target.value)}
            placeholder="Leer lassen für automatisches Token"
            className="w-44 bg-surface border border-outline-variant rounded-md px-3 py-1 font-mono text-caption text-on-surface focus:border-primary focus:outline-none"
          />
          <button
            type="button"
            onClick={() => onConnectBackend(urlInput, tokenInput)}
            className="px-3 py-1 rounded-md bg-primary text-on-primary font-mono text-caption font-medium whitespace-nowrap"
          >
            {isLive ? 'Neu synchronisieren' : 'Verbinden'}
          </button>
        </div>
        )}
      </section>

      {/* Active Sub-View Panel */}
      <div
        id={`obs-panel-${subView}`}
        role="tabpanel"
        aria-labelledby={`obs-tab-${subView}`}
        className="relative flex flex-col flex-1"
      >
        <TabFade activeKey={subView} className="flex flex-col flex-1">
        {subView === 'overview' && (
          <CognitiveOverview
            state={state}
            isLive={isLive}
            onOpenSimulator={() => setSubView('simulator')}
          />
        )}
        {subView === 'retrieval' && (
          <RetrievalAudit
            key={isLive ? 'live' : 'demo'}
            state={state}
            isLive={isLive}
            onRecallText={onRecallText}
            onReconsolidate={onReconsolidate}
            onNotify={onNotify}
          />
        )}
        {subView === 'consolidation' && (
          <ConsolidationPruning
            key={isLive ? 'live' : 'demo'}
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
        </TabFade>
      </div>
    </div>
  );
}
