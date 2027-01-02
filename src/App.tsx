import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import {
  Activity,
  AppWindow,
  Cpu,
  Layers,
  LayoutGrid,
  LifeBuoy,
  Plug,
  Moon,
  Network,
  PanelLeftClose,
  PanelTop,
  Play,
  PlusSquare,
  RefreshCw,
  Rocket,
  RotateCcw,
  Search,
  Settings,
  Terminal,
  Wand2,
} from 'lucide-react';
import { HOST_ADAPTERS } from './adapters/platformAdapter';
import {
  isDesktopShell,
  isSecondaryShellWindow,
  openShellWindow,
  saveTextFile,
  setShellTitle,
  type SaveResult,
} from './adapters/shell';
import { CommandPalette, type CommandPaletteAction } from './components/CommandPalette';
import { DesktopShell } from './components/DesktopShell';
import { PanelErrorBoundary } from './components/PanelErrorBoundary';
import { MAX_TOASTS, toastLifetimeMs, type ToastItem } from './core/shellStatus';
import { WindowFrame } from './components/WindowFrame';
import { useMotionPrefs } from './components/MotionPrefs';
import { useWindowFlip } from './components/useWindowFlip';
import { DURATION_MS, pose, tween } from './core/motion';
import { appendMeasuredLatency, describeRecall } from './engine/liveValues';
import { DashboardWindow } from './components/windows/DashboardWindow';
import { DetachedSessionWindow } from './components/windows/DetachedSessionWindow';
import { IntegrationsWindow } from './components/windows/IntegrationsWindow';
import { HelpDiagnosticsWindow } from './components/windows/HelpDiagnosticsWindow';
import { LogTerminalWindow } from './components/windows/LogTerminalWindow';
import { MainObservatoryWindow, type ObservatorySubView } from './components/windows/MainObservatoryWindow';
import { SessionsAgentsWindow } from './components/windows/SessionsAgentsWindow';
import { SettingsWindow } from './components/windows/SettingsWindow';
import { DEFAULT_OBSERVATORY_SETTINGS, validateObservatorySettings } from './core/settingsValidator';
import type {
  AppNotificationItem,
  DesktopWindowState,
  DiagnosticCheckResult,
  HostAdapterMode,
  ManagedProcessInfo,
  ObservatorySettings,
  StructuredLogEntry,
  SystemInfoSnapshot,
  TimeSeriesPoint,
} from './core/types';
import {
  cascadeWindows,
  closeWindow,
  createDefaultWindows,
  focusWindow,
  getTopZIndex,
  mergePersistedWindows,
  moveWindow,
  openDetachedSessionWindow,
  openOrFocusWindow,
  resizeWindow,
  tileOpenWindows,
  toggleMaximizeWindow,
  toggleMinimizeWindow,
  type ViewportBounds,
} from './core/windowManager';
import {
  classifyBackendError,
  getBackendApiToken,
  getBackendJson,
  isLoopbackUrl,
  postBackendJson,
  probeBackendHealth,
  putBackendJson,
  setBackendApiToken,
  type BackendConnectionStatus,
} from './engine/apiClient';
import { redeemLaunchCode, takeLaunchCode } from './engine/launchCode';
import { rememberToken, takeLaunchToken } from './engine/launchToken';
import { createObservatoryDataSource } from './engine/observatoryDataSource';
import type { AgentPolicyRecord, ProceduralPolicySummaryRecord } from './types/synapse';
import { hasOsBridge, osClient } from './engine/osClient';
import { startUiStateSync, uiStateServer } from './engine/uiState';
import {
  cascadeUnlearnTag,
  createInitialObservatoryState,
  executeSafePruning,
  reconsolidateEpisode,
  toggleAchMode,
  type ConnectedAgent,
  type EpisodicRecord,
  type HardGuards,
  type ProceduralPolicy,
  type SynapseObservatoryState,
  type VerificationStatus,
} from './engine/synapseEngine';
import { WINDOW_SHORT_LABELS } from './core/windowLabels';

const LS_WINDOWS_KEY = 'synapse_observatory_windows_v2';
const LS_SETTINGS_KEY = 'synapse_observatory_settings_v2';
const LS_ENGINE_STATE_KEY = 'synapse_observatory_engine_v2';
const LS_LAYOUT_MODE_KEY = 'synapse_observatory_layout_mode_v1';
const LS_SIDEBAR_KEY = 'synapse_observatory_sidebar_collapsed_v1';

// Maße der Hülle (DesktopShell): Kopfzeile h-12, Seitenleiste w-55 offen bzw. w-14 eingeklappt.
const HEADER_HEIGHT = 48;
const SIDEBAR_WIDTH = { open: 220, collapsed: 56 } as const;

// Schmaler als das (etwa 1024 px bei 125 % Windows-Skalierung): Die Seitenleiste zeigt nur Symbole.
const SIDEBAR_AUTO_COLLAPSE_BELOW = 900;

function readSidebarCollapsed(): boolean {
  try {
    return localStorage.getItem(LS_SIDEBAR_KEY) === '1';
  } catch {
    return false;
  }
}

function isNarrowWindow(): boolean {
  return typeof window !== 'undefined' && window.innerWidth < SIDEBAR_AUTO_COLLAPSE_BELOW;
}

/** Kontextmenü am Mauszeiger, aber ganz im Fenster: misst sich nach dem Einhängen und rückt bei Bedarf zurück. */
function keepMenuInWindow(el: HTMLElement | null) {
  if (!el) return;
  const margin = 8;
  const rect = el.getBoundingClientRect();
  if (rect.right > window.innerWidth - margin) el.style.left = `${Math.max(margin, window.innerWidth - rect.width - margin)}px`;
  if (rect.bottom > window.innerHeight - margin) el.style.top = `${Math.max(margin, window.innerHeight - rect.height - margin)}px`;
}

/** Fläche für die Fenster im Modus „Fenster“: alles neben der Seitenleiste und unter der Kopfzeile. */
function getViewportBounds(sidebarCollapsed: boolean = readSidebarCollapsed()): ViewportBounds {
  if (typeof window === 'undefined') return { width: 1380, height: 780 };
  const sidebar = sidebarCollapsed || isNarrowWindow() ? SIDEBAR_WIDTH.collapsed : SIDEBAR_WIDTH.open;
  return {
    width: Math.max(360, window.innerWidth - sidebar),
    height: Math.max(320, window.innerHeight - HEADER_HEIGHT),
  };
}

function buildInitialTimeSeries(state: SynapseObservatoryState): TimeSeriesPoint[] {
  const now = Date.now();
  return state.predictionErrorHistory.slice(-20).map((err, idx, arr) => {
    const ts = now - (arr.length - 1 - idx) * 5000;
    return {
      tsLabel: new Date(ts).toISOString().slice(11, 19),
      timestampMs: ts,
      predictionError: err,
      retrievalLatencyMs: Number((4.8 + err * 32).toFixed(1)),
      throughputOps: Math.round(52 + (0.25 - Math.min(0.24, err)) * 90),
    };
  });
}

// Vor dem ersten Rendern, damit die Eingabefelder das Token schon kennen.
const launchToken = takeLaunchToken(window.location, window.history, window.sessionStorage);
if (launchToken) setBackendApiToken(launchToken.token);
const launchCode = takeLaunchCode(window.location, window.history);

/** Ohne OS-Bridge (Seite vom Python-Server) gibt es den Bereich „Log & Terminal“ nicht. */
function availableWindows(list: DesktopWindowState[]): DesktopWindowState[] {
  return hasOsBridge ? list : list.filter((w) => w.kind !== 'logs');
}

/**
 * Einstellungen und Layout auch beim Python-Server ablegen, damit sie einen Portwechsel überstehen. Nicht mit der
 * Node-Bridge (die hat ihre eigene Ablage) und nicht in gelösten Fenstern (sie teilen den Speicher des Hauptfensters).
 */
function keepUiStateOnServer(apiBase: string): void {
  if (hasOsBridge || isSecondaryShellWindow) return;
  void startUiStateSync(uiStateServer(apiBase), window.localStorage, { reload: () => window.location.reload() });
}

export default function App() {
  const [sidebarCollapsed, setSidebarCollapsed] = useState<boolean>(readSidebarCollapsed);
  const [narrowWindow, setNarrowWindow] = useState<boolean>(isNarrowWindow);
  const [viewport, setViewport] = useState<ViewportBounds>(() => getViewportBounds());
  const isCompactViewport = viewport.width < 960;
  const notificationButtonRef = useRef<HTMLButtonElement | null>(null);
  const lastFocusBeforeContextRef = useRef<HTMLElement | null>(null);

  const [settings, setSettings] = useState<ObservatorySettings>(() => {
    try {
      const saved = localStorage.getItem(LS_SETTINGS_KEY);
      if (saved) {
        return validateObservatorySettings(JSON.parse(saved) as Partial<ObservatorySettings>).normalized;
      }
    } catch {
      // ignore invalid storage
    }
    return DEFAULT_OBSERVATORY_SETTINGS;
  });

  const [windows, setWindows] = useState<DesktopWindowState[]>(() => {
    try {
      const saved = localStorage.getItem(LS_WINDOWS_KEY);
      if (saved) {
        return availableWindows(mergePersistedWindows(JSON.parse(saved) as DesktopWindowState[], getViewportBounds()));
      }
    } catch {
      // ignore invalid storage
    }
    return availableWindows(createDefaultWindows(getViewportBounds()));
  });

  const [state, setState] = useState<SynapseObservatoryState>(() => {
    try {
      const saved = localStorage.getItem(LS_ENGINE_STATE_KEY);
      if (saved) {
        const parsed = JSON.parse(saved) as SynapseObservatoryState;
        if (
          parsed &&
          Array.isArray(parsed.episodes) &&
          Array.isArray(parsed.agents) &&
          Array.isArray(parsed.predictionErrorHistory) &&
          Array.isArray(parsed.policies)
        ) {
          return parsed;
        }
      }
    } catch {
      // ignore
    }
    return createInitialObservatoryState();
  });

  const [timeSeries, setTimeSeries] = useState<TimeSeriesPoint[]>(() => buildInitialTimeSeries(state));
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [lastUpdatedIso, setLastUpdatedIso] = useState(() => new Date().toISOString());

  const [osHealthStatus, setOsHealthStatus] = useState<'ok' | 'degraded' | 'offline'>(hasOsBridge ? 'ok' : 'offline');
  const [systemInfo, setSystemInfo] = useState<SystemInfoSnapshot | null>(null);
  const [processes, setProcesses] = useState<ManagedProcessInfo[]>([]);
  const [processBusyId, setProcessBusyId] = useState<string | null>(null);
  const [processError, setProcessError] = useState<string | null>(null);
  const [logs, setLogs] = useState<StructuredLogEntry[]>([]);
  const [diagnostics, setDiagnostics] = useState<DiagnosticCheckResult[]>([]);
  const [diagnosticsError, setDiagnosticsError] = useState<string | null>(null);
  const [runningDiagnostics, setRunningDiagnostics] = useState(false);
  const [savingSettings, setSavingSettings] = useState(false);

  const [notifications, setNotifications] = useState<AppNotificationItem[]>([]);
  const [showNotifications, setShowNotifications] = useState(false);
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const [contextMenu, setContextMenu] = useState<{ x: number; y: number; windowId?: string } | null>(null);
  const [commandPaletteOpen, setCommandPaletteOpen] = useState(false);
  const [requestedSubView, setRequestedSubView] = useState<{ view: ObservatorySubView; nonce: number } | null>(null);
  const [layoutMode, setLayoutMode] = useState<'focus' | 'desktop'>(() => {
    // Ein gelöstes OS-Fenster zeigt genau einen Bereich.
    if (isSecondaryShellWindow) return 'focus';
    try {
      const saved = localStorage.getItem(LS_LAYOUT_MODE_KEY);
      if (saved === 'desktop' || saved === 'focus') return saved;
    } catch {
      // ignore
    }
    return 'focus';
  });

  const [backend, setBackend] = useState<BackendConnectionStatus>({
    mode: 'local',
    apiBase: settings.backendUrl,
    latencyMs: null,
  });
  // Start mit Startlink oder Auto-Verbinden: Der Status zeigt „Verbindet …“ statt kurz „Getrennt“.
  const [backendConnecting, setBackendConnecting] = useState<boolean>(
    () => Boolean(launchToken || launchCode || settings.autoConnectBackend)
  );

  const stateRef = useRef(state);
  stateRef.current = state;

  const dataSource = useMemo(
    () =>
      createObservatoryDataSource({
        connected: backend.mode === 'connected',
        apiBase: backend.apiBase,
        getState: () => stateRef.current,
        setState,
      }),
    [backend.apiBase, backend.mode]
  );

  const toastTimersRef = useRef<Map<string, number>>(new Map());
  const windowSaveTimerRef = useRef<number | null>(null);
  const broadcastRef = useRef<BroadcastChannel | null>(null);

  const pushNotification = useCallback(
    (level: AppNotificationItem['level'], title: string, detail?: string) => {
      const item: AppNotificationItem = {
        id: `notif_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
        timestamp: new Date().toISOString(),
        level,
        title,
        detail,
      };
      setNotifications((prev) => [item, ...prev].slice(0, 30));

      if (
        settings.desktopNotifications &&
        typeof Notification !== 'undefined' &&
        Notification.permission === 'granted'
      ) {
        try {
          new Notification(`SYNAPSE-CLS: ${title}`, { body: detail });
        } catch {
          // ignore browser notification errors
        }
      }
    },
    [settings.desktopNotifications]
  );

  const dismissToast = useCallback((id: string) => {
    const timer = toastTimersRef.current.get(id);
    if (timer !== undefined) window.clearTimeout(timer);
    toastTimersRef.current.delete(id);
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const showToast = useCallback(
    (msg: string, level: AppNotificationItem['level'] = 'info') => {
      const id = `toast_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
      setToasts((prev) => [...prev, { id, message: msg, level }].slice(-MAX_TOASTS));
      pushNotification(level, msg);
      const lifetime = toastLifetimeMs(level);
      if (lifetime !== null) toastTimersRef.current.set(id, window.setTimeout(() => dismissToast(id), lifetime));
    },
    [dismissToast, pushNotification]
  );

  const toggleSidebar = useCallback(() => {
    setSidebarCollapsed((prev) => {
      const next = !prev;
      try {
        localStorage.setItem(LS_SIDEBAR_KEY, next ? '1' : '0');
      } catch {
        // Speicher gesperrt: gilt dann nur bis zum Neustart.
      }
      return next;
    });
  }, []);

  // Die Fensterfläche hängt an der Seitenleiste.
  useEffect(() => {
    setViewport(getViewportBounds(sidebarCollapsed));
  }, [sidebarCollapsed]);

  const persistWindows = useCallback(
    (nextWindows: DesktopWindowState[]) => {
      // Gelöste Fenster dürfen das gespeicherte Layout des Hauptfensters nicht überschreiben.
      if (!settings.persistWindowLayout || isSecondaryShellWindow) return;
      try {
        localStorage.setItem(LS_WINDOWS_KEY, JSON.stringify(nextWindows));
      } catch {
        // ignore quota errors
      }
      if (!hasOsBridge) return;
      if (windowSaveTimerRef.current !== null) window.clearTimeout(windowSaveTimerRef.current);
      windowSaveTimerRef.current = window.setTimeout(() => {
        osClient.saveWindows(nextWindows).catch((err) => {
          console.warn('Fensterlayout konnte nicht gespeichert werden:', err);
        });
      }, 250);
    },
    [settings.persistWindowLayout]
  );

  const updateWindows = useCallback(
    (updater: (prev: DesktopWindowState[]) => DesktopWindowState[]) => {
      setWindows((prev) => {
        const next = availableWindows(updater(prev));
        persistWindows(next);
        return next;
      });
    },
    [persistWindows]
  );

  const { reduced: reducedMotion } = useMotionPrefs();
  const captureWindowFlip = useWindowFlip(reducedMotion);
  /** Anordnen mit FLIP (Maximieren/Wiederherstellen, Kacheln, Kaskade, Zurücksetzen): vorher Lage merken. */
  const arrangeWindows = useCallback(
    (updater: (prev: DesktopWindowState[]) => DesktopWindowState[]) => {
      captureWindowFlip();
      updateWindows(updater);
    },
    [captureWindowFlip, updateWindows]
  );

  // Persist local engine state across restarts
  useEffect(() => {
    try {
      localStorage.setItem(LS_ENGINE_STATE_KEY, JSON.stringify(state));
    } catch {
      // ignore
    }
  }, [state]);

  // Viewport resize listener
  useEffect(() => {
    const onResize = () => {
      setNarrowWindow(isNarrowWindow());
      setViewport(getViewportBounds(readSidebarCollapsed()));
    };
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);

  // BroadcastChannel for Hermes multi-window sync
  useEffect(() => {
    if (typeof BroadcastChannel === 'undefined') return;
    const ch = new BroadcastChannel('synapse-observatory-sync');
    broadcastRef.current = ch;
    ch.onmessage = (ev) => {
      const data = ev.data as { type?: string; adapterMode?: HostAdapterMode };
      if (data?.type === 'adapter_changed' && data.adapterMode) {
        setSettings((prev) => ({ ...prev, adapterMode: data.adapterMode! }));
      }
    };
    return () => {
      ch.close();
      broadcastRef.current = null;
    };
  }, []);

  const refreshOsData = useCallback(async () => {
    if (!hasOsBridge) return;
    try {
      const [health, procs, logRes] = await Promise.all([
        osClient.getHealth(),
        osClient.getProcesses(),
        osClient.getLogs({ limit: settings.logRetentionLimit }),
      ]);
      setOsHealthStatus(
        health?.status === 'ok' || health?.status === 'degraded' ? health.status : 'offline'
      );
      if (Array.isArray(procs?.processes)) {
        setProcesses(procs.processes);
      }
      if (Array.isArray(logRes?.logs)) {
        setLogs(logRes.logs);
      }
    } catch {
      setOsHealthStatus('offline');
    }
  }, [settings.logRetentionLimit]);

  // Initial load from OS Bridge + URL query parameters (?window=...&adapter=...)
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const urlWin = params.get('window');
    const urlSession = params.get('session');
    const urlAdapter = params.get('adapter') as HostAdapterMode | null;
    // Alt+N im eigenen Fenster: Dieses OS-Fenster zeigt die neue Sitzung.
    const openRequested = (prev: DesktopWindowState[]): DesktopWindowState[] => {
      if (urlSession && !urlWin) {
        return openDetachedSessionWindow(
          prev,
          { sessionId: urlSession, title: `Sitzung · ${urlSession}`, subtitle: 'Eigenes Fenster (Alt+N)' },
          getViewportBounds()
        ).windows;
      }
      return urlWin ? openOrFocusWindow(prev, urlWin, getViewportBounds()) : prev;
    };

    const warnHydrationError = (label: string) => (err: unknown) => {
      // Ohne Bridge ist das erwartet: Es gelten die Werte aus dem Speicher des Fensters.
      if (hasOsBridge) {
        const detail = err instanceof Error ? err.message : String(err);
        console.warn(`[Observatory] Initial ${label} load failed; using local defaults: ${detail}`);
      }
      return null;
    };

    Promise.all([
      osClient.getSettings().catch(warnHydrationError('settings')),
      osClient.getWindows().catch(warnHydrationError('windows')),
      osClient.getSystemInfo().catch(warnHydrationError('system-info')),
    ]).then(([savedSettings, savedWinRes, sys]) => {
      if (savedSettings) {
        const validated = validateObservatorySettings(savedSettings).normalized;
        const effective =
          urlAdapter && ['standalone', 'hermes', 'claude'].includes(urlAdapter)
            ? { ...validated, adapterMode: urlAdapter }
            : validated;
        setSettings(effective);
        localStorage.setItem(LS_SETTINGS_KEY, JSON.stringify(effective));
      } else if (urlAdapter && ['standalone', 'hermes', 'claude'].includes(urlAdapter)) {
        setSettings((prev) => ({ ...prev, adapterMode: urlAdapter }));
      }

      if (savedWinRes?.layout && Array.isArray(savedWinRes.layout) && savedWinRes.layout.length > 0) {
        const merged = openRequested(mergePersistedWindows(savedWinRes.layout, getViewportBounds()));
        setWindows(merged);
        if (!isSecondaryShellWindow) localStorage.setItem(LS_WINDOWS_KEY, JSON.stringify(merged));
      } else if (urlWin || urlSession) {
        setWindows((prev) => openRequested(prev));
      }

      if (sys) setSystemInfo(sys);
    });

    void refreshOsData();
  }, [refreshOsData]);

  // Live Python backend sync (no silent demo fallbacks)
  const syncFromBackend = useCallback(async (apiBase: string, tokenOverride?: string) => {
    const cleanBase = apiBase.trim().replace(/\/+$/, '');
    if (tokenOverride !== undefined) {
      setBackendApiToken(tokenOverride);
    }
    try {
      if (!getBackendApiToken() && isLoopbackUrl(cleanBase)) {
        const issued = await osClient.getBackendToken().catch(() => null);
        if (issued?.token) setBackendApiToken(issued.token);
      }
      const health = await probeBackendHealth(cleanBase);
      const [liveState, recentRes, agentsRes, policiesRes] = await Promise.allSettled([
        getBackendJson<{
          semantic_backend?: string;
          hms_trace_count?: number;
          ca3_pair_refcount_size?: number;
          nsm_node_count?: number;
          nsm_edge_count?: number;
          bgpm_policy_count?: number;
          wm_slot_count?: number;
          conflict_trace_count?: number;
          sleep_scheduler_running?: boolean;
          next_sleep_in_sec?: number | null;
        }>(cleanBase, '/api/state'),
        getBackendJson<{
          episodes?: {
            trace_id: string;
            created_at_ms: number;
            source_origin: string;
            verification_status: VerificationStatus;
            source_trust_tier: number;
            summary: string;
            triples: { subject: string; predicate: string; object: string; source_trace_id?: string }[];
            tags: string[];
            salience: number;
            consolidated: boolean;
            superseded?: boolean;
            conflict_links?: string[];
          }[];
        }>(cleanBase, '/api/episodes/recent?limit=20'),
        getBackendJson<AgentPolicyRecord[]>(cleanBase, '/agents'),
        getBackendJson<ProceduralPolicySummaryRecord[]>(cleanBase, '/policies/procedural'),
      ]);

      if (liveState.status === 'rejected') {
        throw liveState.reason;
      }

      const statePayload = liveState.value;
      setTimeSeries((prev) => appendMeasuredLatency(prev, health.latencyMs));
      setBackend({
        mode: 'connected',
        apiBase: cleanBase,
        latencyMs: health.latencyMs,
        semanticBackend: statePayload.semantic_backend ?? health.semanticBackend,
        authEnabled: health.authEnabled,
        sleepSchedulerRunning: statePayload.sleep_scheduler_running ?? health.sleepSchedulerRunning,
        nextSleepInSec: statePayload.next_sleep_in_sec ?? null,
      });

      const trustWeight = (tb: string): number => {
        if (tb === 'TRUSTED_INTERNAL') return 1.0;
        if (tb === 'SYSTEM_UI') return 0.85;
        if (tb === 'VERIFIED_AGENT') return 0.75;
        return 0.4;
      };

      setState((prev) => {
        const nextEpisodes: EpisodicRecord[] =
          recentRes.status === 'fulfilled' && Array.isArray(recentRes.value.episodes)
            ? recentRes.value.episodes.map((ep) => ({
                traceId: ep.trace_id,
                timestamp: new Date(ep.created_at_ms || Date.now()).toISOString().slice(11, 19),
                createdAtMs: ep.created_at_ms || Date.now(),
                sourceOrigin: ep.source_origin,
                placeAnchorId: `trace:${ep.trace_id}`,
                verificationStatus: ep.verification_status,
                sourceTrustTier: ep.source_trust_tier,
                summary: ep.summary || `Trace ${ep.trace_id}`,
                triples: ep.triples,
                tags: ep.tags ?? [],
                salience: ep.salience ?? 0.5,
                consolidated: Boolean(ep.consolidated),
                superseded: Boolean(ep.superseded),
                sha256: `live:${ep.trace_id}`,
                conflictWith: ep.conflict_links?.[0],
              }))
            : prev.episodes;

        const nextAgents: ConnectedAgent[] =
          agentsRes.status === 'fulfilled' && Array.isArray(agentsRes.value)
            ? agentsRes.value.map((a) => ({
                id: a.agent_id,
                name: a.agent_id,
                modelLabel: a.max_trust_bucket,
                iconKey: a.max_trust_bucket === 'TRUSTED_INTERNAL' ? 'brain' : 'bot',
                sourceTrustTier: trustWeight(a.max_trust_bucket),
                permissions: !a.is_quarantined && a.can_write ? 'READ + WRITE' : 'READ ONLY',
                wmQuotaUsed: 0,
                wmQuotaMax: Math.max(1, a.rate_limit_per_min),
                quarantined: Boolean(a.is_quarantined),
                online: !a.is_quarantined,
              }))
            : prev.agents;

        const nextPolicies: ProceduralPolicy[] =
          policiesRes.status === 'fulfilled' && Array.isArray(policiesRes.value)
            ? policiesRes.value.map((p) => ({
                policyId: p.policy_id,
                qValueEstimate: Number(p.q_value ?? 0),
                actionSequence: (p.action_plan ?? []).map((step) =>
                  typeof step === 'string' ? step : JSON.stringify(step)
                ),
                triggerTags: p.source_episode_ids ?? [],
              }))
            : prev.policies;

        return {
          ...prev,
          hmsTraceCount: statePayload.hms_trace_count ?? 0,
          ca3PairRefcountSize: statePayload.ca3_pair_refcount_size ?? 0,
          nsmNodeCount: statePayload.nsm_node_count ?? 0,
          nsmEdgeCount: statePayload.nsm_edge_count ?? 0,
          bgpmPolicyCount: statePayload.bgpm_policy_count ?? 0,
          wmSlotsUsed: statePayload.wm_slot_count ?? 0,
          conflictCount: statePayload.conflict_trace_count ?? 0,
          episodes: nextEpisodes,
          agents: nextAgents,
          policies: nextPolicies,
        };
      });
    } catch (err) {
      const { errorKind, errorMessage } = classifyBackendError(err);
      setBackend({
        mode: 'error',
        apiBase: cleanBase,
        latencyMs: null,
        errorKind,
        errorMessage,
      });
    } finally {
      setBackendConnecting(false);
    }
  }, []);

  /** Verbinden auf Wunsch (Einstellungen, Befehlspalette): bis zur Antwort „Verbindet …“. */
  const connectBackend = useCallback(
    (apiBase: string, tokenOverride?: string) => {
      setBackendConnecting(true);
      return syncFromBackend(apiBase, tokenOverride);
    },
    [syncFromBackend]
  );

  const autoConnectTriggeredRef = useRef(false);
  useEffect(() => {
    if (autoConnectTriggeredRef.current) return;
    if (!launchToken && !launchCode && !settings.autoConnectBackend) return;
    autoConnectTriggeredRef.current = true;
    if (launchCode) {
      const origin = window.location.origin;
      void redeemLaunchCode(origin, launchCode)
        .then((token) => {
          rememberToken(window.sessionStorage, token);
          setBackendApiToken(token);
          keepUiStateOnServer(origin);
        })
        // Verbrauchter Link: Die Verbindung meldet unten selbst, dass die Anmeldung fehlt.
        .catch(() => undefined)
        .then(() => syncFromBackend(origin));
      return;
    }
    if (launchToken) keepUiStateOnServer(launchToken.apiBase);
    void syncFromBackend(launchToken?.apiBase ?? settings.backendUrl);
  }, [settings.autoConnectBackend, settings.backendUrl, syncFromBackend]);

  const handleManualRefresh = useCallback(() => {
    const now = Date.now();
    setLastUpdatedIso(new Date(now).toISOString());
    void refreshOsData();
    // Verbunden zählen nur gemessene Werte; syncFromBackend trägt sie ein.
    if (backend.mode === 'connected') {
      void syncFromBackend(backend.apiBase);
      return;
    }
    if (backend.mode === 'error') return;
    const lastErr = state.predictionErrorHistory[state.predictionErrorHistory.length - 1] ?? 0.08;
    const jitter = Number((((now % 17) - 8) * 0.004).toFixed(3));
    const nextErr = Math.max(0.02, Math.min(0.35, Number((lastErr + jitter).toFixed(3))));
    const nextPoint: TimeSeriesPoint = {
      tsLabel: new Date(now).toISOString().slice(11, 19),
      timestampMs: now,
      predictionError: nextErr,
      retrievalLatencyMs: Number((6 + nextErr * 30).toFixed(1)),
      throughputOps: Math.round(54 + (0.28 - Math.min(0.25, nextErr)) * 95),
    };
    setTimeSeries((prev) => [...prev.filter((p) => p.predictionError !== null).slice(-29), nextPoint]);
  }, [backend.apiBase, backend.mode, refreshOsData, state.predictionErrorHistory, syncFromBackend]);

  // Auto-Refresh Timer
  useEffect(() => {
    if (!autoRefresh) return;
    const timer = window.setInterval(() => {
      handleManualRefresh();
    }, Math.max(1000, settings.refreshIntervalMs));
    return () => window.clearInterval(timer);
  }, [autoRefresh, handleManualRefresh, settings.refreshIntervalMs]);

  const handleNewHermesWindow = useCallback(async () => {
    const firstAgent = state.agents[0];
    const targetId = `hermes_win_${Date.now().toString(36).slice(-4)}`;
    if (await openShellWindow({ session: targetId })) {
      showToast('Neues Sitzungsfenster geöffnet', 'success');
      return;
    }
    updateWindows((prev) => {
      const res = openDetachedSessionWindow(
        prev,
        {
          sessionId: targetId,
          title: `Hermes Fenster · ${firstAgent?.name ?? 'Neue Sitzung'}`,
          subtitle: 'Ausgelöste Mehrfenster-Sitzung (Alt+N)',
        },
        viewport
      );
      return res.windows;
    });
    void osClient
      .appendLog('INFO', 'window-manager', `Neues Hermes-Fenster geöffnet (${targetId})`)
      .then(() => refreshOsData())
      .catch(() => undefined);
    showToast('Neues Hermes-Fenster geöffnet', 'success');
  }, [refreshOsData, showToast, state.agents, updateWindows, viewport]);

  const handleChangeLayoutMode = useCallback((nextMode: 'focus' | 'desktop') => {
    setLayoutMode(nextMode);
    try {
      localStorage.setItem(LS_LAYOUT_MODE_KEY, nextMode);
    } catch {
      // ignore
    }
  }, []);

  const jumpToObservatorySubView = useCallback(
    (view: ObservatorySubView) => {
      updateWindows((prev) => openOrFocusWindow(prev, 'main', viewport));
      setRequestedSubView({ view, nonce: Date.now() });
    },
    [updateWindows, viewport]
  );

  // Global Keyboard Shortcuts (conflict-free: Ctrl/Cmd+K, Alt+N, Alt+1..7, F1, Escape)
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const isEditable =
        target &&
        (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT' || target.isContentEditable);

      if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setCommandPaletteOpen((prev) => !prev);
        return;
      }
      if (e.altKey && !e.ctrlKey && !e.metaKey && e.key.toLowerCase() === 'n') {
        e.preventDefault();
        void handleNewHermesWindow();
        return;
      }
      if (e.key === 'F1') {
        e.preventDefault();
        updateWindows((prev) => openOrFocusWindow(prev, 'diagnostics', viewport));
        return;
      }
      if (e.key === 'Escape') {
        if (commandPaletteOpen) {
          setCommandPaletteOpen(false);
          return;
        }
        if (contextMenu) {
          setContextMenu(null);
          lastFocusBeforeContextRef.current?.focus();
        }
        if (showNotifications) {
          setShowNotifications(false);
          notificationButtonRef.current?.focus();
        }
        return;
      }
      if (!isEditable && e.altKey && !e.ctrlKey && !e.metaKey && ['1', '2', '3', '4', '5', '6', '7'].includes(e.key)) {
        e.preventDefault();
        const ids = ['main', 'dashboard', 'sessions', 'logs', 'settings', 'integrations', 'diagnostics'];
        const nextId = ids[Number(e.key) - 1];
        if (nextId) updateWindows((prev) => openOrFocusWindow(prev, nextId, viewport));
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [commandPaletteOpen, contextMenu, handleNewHermesWindow, showNotifications, updateWindows, viewport]);

  // Dismiss context menu on click
  useEffect(() => {
    if (!contextMenu) return;
    const close = () => setContextMenu(null);
    window.addEventListener('click', close);
    return () => window.removeEventListener('click', close);
  }, [contextMenu]);

  const activeWindowId = useMemo(() => {
    const safeWindows = Array.isArray(windows) ? windows : [];
    const open = safeWindows.filter((w) => w.isOpen && !w.isMinimized);
    if (open.length === 0) return null;
    const topZ = getTopZIndex(open);
    return open.find((w) => w.zIndex === topZ)?.id ?? open[0].id;
  }, [windows]);

  // Fenstertitel folgt dem aktiven Bereich („Dashboard – SYNAPSE-CLS“).
  const titleWindowId = layoutMode === 'focus' ? (activeWindowId ?? windows[0]?.id) : activeWindowId;
  const titleWindow = windows.find((w) => w.id === titleWindowId);
  const titleArea = titleWindow ? (WINDOW_SHORT_LABELS[titleWindow.id] ?? titleWindow.title) : '';
  useEffect(() => {
    setShellTitle(titleArea);
  }, [titleArea]);

  // Handlers
  async function handleSaveSettings(next: ObservatorySettings) {
    setSavingSettings(true);
    try {
      const saved = await osClient.saveSettings(next).catch(() => next);
      setSettings(saved);
      localStorage.setItem(LS_SETTINGS_KEY, JSON.stringify(saved));
      broadcastRef.current?.postMessage({ type: 'adapter_changed', adapterMode: saved.adapterMode });
      // Der Adapter-Umschalter sitzt jetzt in den Einstellungen; der Wechsel landet weiter im Log.
      if (saved.adapterMode !== settings.adapterMode) {
        void osClient
          .appendLog('INFO', 'adapter', `Host-Adapter gewechselt auf: ${HOST_ADAPTERS[saved.adapterMode].label}`)
          .catch(() => undefined);
      }
      void refreshOsData();
      showToast('Einstellungen gespeichert', 'success');
    } finally {
      setSavingSettings(false);
    }
  }

  async function handleReloadSettings() {
    try {
      const loaded = await osClient.getSettings();
      const validated = validateObservatorySettings(loaded).normalized;
      setSettings(validated);
      localStorage.setItem(LS_SETTINGS_KEY, JSON.stringify(validated));
      showToast('Einstellungen vom Datenträger geladen', 'info');
    } catch (err) {
      showToast(err instanceof Error ? err.message : 'Laden fehlgeschlagen', 'error');
    }
  }

  async function handleProcessAction(id: string, action: 'start' | 'stop' | 'restart' | 'ping') {
    setProcessBusyId(id);
    setProcessError(null);
    try {
      if (action === 'start') await osClient.startProcess(id);
      else if (action === 'stop') await osClient.stopProcess(id);
      else if (action === 'restart') await osClient.restartProcess(id);
      else await osClient.sendProcessCommand(id, 'status');
      await refreshOsData();
      showToast(`Prozess ${id}: ${action.toUpperCase()} ausgeführt`, 'success');
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Prozessaktion fehlgeschlagen';
      setProcessError(msg);
      showToast(msg, 'error');
    } finally {
      setProcessBusyId(null);
    }
  }

  async function handleRunDiagnostics() {
    setRunningDiagnostics(true);
    setDiagnosticsError(null);
    try {
      const [sysRes, diagRes] = await Promise.allSettled([
        osClient.getSystemInfo(),
        osClient.runDiagnostics(),
      ]);
      if (sysRes.status === 'fulfilled') {
        setSystemInfo(sysRes.value);
      }
      if (diagRes.status === 'rejected') {
        const msg =
          diagRes.reason instanceof Error
            ? diagRes.reason.message
            : 'Diagnose fehlgeschlagen';
        setDiagnosticsError(msg);
        showToast(msg, 'error');
        return;
      }
      setDiagnostics(Array.isArray(diagRes.value?.checks) ? diagRes.value.checks : []);
      await refreshOsData();
      showToast('Systemdiagnose abgeschlossen', 'success');
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Diagnose fehlgeschlagen';
      setDiagnosticsError(msg);
      showToast(msg, 'error');
    } finally {
      setRunningDiagnostics(false);
    }
  }

  function reportSave(result: SaveResult, label: string) {
    // Abbrechen im Speichern-Dialog ist eine Entscheidung, kein Fehler: keine Meldung.
    if (result.kind === 'saved' || result.kind === 'downloaded') showToast(`${label} gespeichert (${result.name})`, 'success');
    else if (result.kind === 'failed') showToast(`${label} nicht gespeichert: ${result.error}`, 'error');
  }

  async function handleExportLogs(format: 'log' | 'json') {
    const stamp = new Date().toISOString().replace(/[:.]/g, '-');
    // Den Dateinamen vergibt die OS-Bridge (npm run dev); ohne sie, etwa in der Desktop-App, ein eigener.
    const fileName = await osClient
      .exportLogs(format)
      .then((res) => res.fileName)
      .catch(() => `synapse-logs-${stamp}.${format}`);
    const content =
      format === 'json'
        ? JSON.stringify(logs, null, 2)
        : logs.map((l) => `[${l.timestamp}] [${l.level}] [${l.source}] ${l.message}`).join('\n');
    reportSave(await saveTextFile(fileName, content, format === 'json' ? 'application/json' : 'text/plain'), 'Logs');
    void refreshOsData();
  }

  async function handleExportMetrics(format: 'csv' | 'json', rows: Record<string, unknown>[]) {
    const stamp = new Date().toISOString().replace(/[:.]/g, '-');
    const filename = `synapse-metrics-${stamp}.${format}`;
    let content = '';
    if (format === 'json') {
      content = JSON.stringify({ exportedAt: new Date().toISOString(), rows }, null, 2);
    } else {
      const headers = rows.length > 0 ? Object.keys(rows[0]) : ['traceId', 'status'];
      const csvRows = rows.map((r) =>
        headers.map((h) => `"${String(r[h] ?? '').replace(/"/g, '""')}"`).join(',')
      );
      content = [headers.join(','), ...csvRows].join('\n');
    }
    const result = await saveTextFile(filename, content, format === 'json' ? 'application/json' : 'text/csv');
    reportSave(result, 'Dashboard-Export');
    if (result.kind !== 'saved' && result.kind !== 'downloaded') return;
    try {
      await osClient.writeFile(`${settings.exportSubdir}/${filename}`, content);
      await osClient.appendLog('INFO', 'dashboard', `Metriken exportiert: ${filename}`);
      await refreshOsData();
    } catch {
      // Ohne OS-Bridge (Desktop-App) bleibt es bei der gespeicherten Datei.
    }
  }

  function handleDetachAgentSession(agent: ConnectedAgent) {
    updateWindows((prev) => {
      const res = openDetachedSessionWindow(
        prev,
        {
          sessionId: agent.id,
          title: `Sitzung · ${agent.name}`,
          subtitle: `${agent.modelLabel} · ${HOST_ADAPTERS[settings.adapterMode].label}`,
        },
        viewport
      );
      return res.windows;
    });
    showToast(`Sitzung "${agent.name}" in eigenes Fenster gelöst`, 'success');
  }

  // Cognitive engine handlers
  function handleToggleAchMode() {
    setState((prev) => toggleAchMode(prev));
  }

  async function handleRunSleepReplay() {
    if (backend.mode === 'connected') {
      try {
        const res = await dataSource.triggerSleep('system_admin');
        await syncFromBackend(backend.apiBase);
        showToast(`Sleep Replay abgeschlossen · ${res.episodesReplayed} replayed`, 'success');
      } catch (err) {
        showToast(
          `Sleep Replay fehlgeschlagen: ${err instanceof Error ? err.message : 'API-Fehler'}`,
          'error'
        );
      }
      return;
    }
    const res = await dataSource.triggerSleep('system_admin');
    showToast(`Sleep Replay abgeschlossen · ${res.episodesReplayed} Trace(s) konsolidiert (Demo)`, 'success');
    void osClient
      .appendLog('INFO', 'engine', 'Offline Sleep Replay Zyklus ausgeführt')
      .then(() => refreshOsData())
      .catch(() => undefined);
  }

  async function handleExecutePruning() {
    if (backend.mode === 'connected') {
      try {
        const res = await postBackendJson<{
          pruned_hippocampal_indices?: number;
          pruned_semantic_edges?: number;
          rolled_back?: boolean;
          baseline_error_rate?: number;
          post_prune_error_rate?: number;
        }>(backend.apiBase, '/prune', {
          agent_id: 'system_admin',
          retention_threshold: settings.pruneRetentionThreshold,
        });
        const delta = Number(
          Math.max(0, (res.post_prune_error_rate ?? 0) - (res.baseline_error_rate ?? 0)).toFixed(4)
        );
        setState((prev) => ({ ...prev, lastValidationErrorDelta: delta }));
        await syncFromBackend(backend.apiBase);
        const total = (res.pruned_hippocampal_indices ?? 0) + (res.pruned_semantic_edges ?? 0);
        showToast(
          res.rolled_back
            ? 'Live-Pruning per 4-%-Circuit-Breaker zurückgerollt'
            : `Bereinigung abgeschlossen · ${total} schwache Spuren entfernt, alle Notiztexte sind noch da`,
          res.rolled_back ? 'warn' : 'success'
        );
      } catch (err) {
        showToast(
          `Live-Pruning fehlgeschlagen: ${err instanceof Error ? err.message : 'API-Fehler'}`,
          'error'
        );
      }
      return;
    }
    setState((prev) => {
      const res = executeSafePruning(prev);
      showToast(`Safe Pruning abgeschlossen · ${res.prunedCount} bereinigt (Demo)`, 'success');
      return res.nextState;
    });
    void osClient
      .appendLog('INFO', 'engine', 'Safe Pruning mit 4%-Circuit-Breaker ausgeführt')
      .then(() => refreshOsData())
      .catch(() => undefined);
  }

  function handleToggleGuard(guardKey: keyof HardGuards) {
    setState((prev) => ({
      ...prev,
      guards: { ...prev.guards, [guardKey]: !prev.guards[guardKey] },
    }));
  }

  async function handleCascadePurge(rawTag: string) {
    const cleanTag = rawTag.replace(/^retention_tag:\s*/i, '').trim();
    if (!cleanTag) {
      showToast('Bitte einen gültigen Ziel-Tag angeben.', 'warn');
      return;
    }
    if (backend.mode === 'connected') {
      try {
        const res = await postBackendJson<{
          deleted_episodes?: number;
          deleted_semantic_nodes?: number;
          deleted_semantic_edges?: number;
        }>(backend.apiBase, '/unlearn', {
          agent_id: 'system_admin',
          tag: cleanTag,
          checkpoint_wal: true,
        });
        const deletedEp = res.deleted_episodes ?? 0;
        const tsUtc = new Date().toISOString().slice(11, 19);
        setState((prev) => ({
          ...prev,
          unlearnCertificates: [
            {
              id: `cert_${Date.now()}`,
              live: true,
              timestampUtc: tsUtc,
              tag: cleanTag,
              purgedCount: deletedEp,
              residualReconstructability: '0.00',
            },
            ...prev.unlearnCertificates,
          ].slice(0, 12),
        }));
        await syncFromBackend(backend.apiBase);
        showToast(
          `Live-Unlearn "${cleanTag}": ${deletedEp} Episoden, ${res.deleted_semantic_nodes ?? 0} Knoten, ${res.deleted_semantic_edges ?? 0} Kanten gelöscht`,
          'success'
        );
      } catch (err) {
        showToast(
          `Live-Unlearn abgelehnt: ${err instanceof Error ? err.message : 'API-Fehler'}`,
          'error'
        );
      }
      void osClient
        .appendLog('INFO', 'unlearn', `Live Cascade-Unlearning für Tag "${cleanTag}"`)
        .then(() => refreshOsData())
        .catch(() => undefined);
      return;
    }
    setState((prev) => {
      const res = cascadeUnlearnTag(prev, cleanTag);
      showToast(`${res.purgedCount} Trace(s) für "${cleanTag}" gelöscht (Demo)`, 'success');
      return res.nextState;
    });
    void osClient
      .appendLog('INFO', 'unlearn', `Offline Cascade-Unlearning für Tag "${cleanTag}"`)
      .then(() => refreshOsData())
      .catch(() => undefined);
  }

  async function handleReconsolidate(params: {
    traceId: string;
    subject: string;
    predicate: string;
    object: string;
    trustedInternal: boolean;
  }): Promise<{ accepted: boolean; reason?: string }> {
    if (backend.mode === 'connected') {
      if (!params.trustedInternal) {
        const msg = 'TRUSTED_INTERNAL erforderlich für Live-Rekonsolidierung';
        showToast(msg, 'warn');
        return { accepted: false, reason: msg };
      }
      try {
        await postBackendJson(backend.apiBase, '/reconsolidate', {
          agent_id: 'system_admin',
          target_episode_id: params.traceId,
          new_triples: [
            {
              subject: params.subject,
              predicate: params.predicate,
              object: params.object,
              confidence: 1.0,
            },
          ],
        });
        await syncFromBackend(backend.apiBase);
        showToast(`${params.traceId} live rekonsolidiert`, 'success');
        return { accepted: true };
      } catch (err) {
        const msg = err instanceof Error ? err.message : 'Rekonsolidierung fehlgeschlagen';
        showToast(msg, 'error');
        return { accepted: false, reason: msg };
      }
    }
    let result: { accepted: boolean; reason?: string } = { accepted: false, reason: 'Fehlgeschlagen' };
    setState((prev) => {
      const out = reconsolidateEpisode(prev, params);
      result = { accepted: out.accepted, reason: out.reason };
      showToast(out.accepted ? `${params.traceId} rekonsolidiert (Demo)` : out.reason ?? 'Blockiert', out.accepted ? 'success' : 'warn');
      return out.nextState;
    });
    return result;
  }

  async function handleEncodeFreeText(params: {
    text: string;
    sourceOrigin: string;
    sourceTrustTier: number;
    trustedInternal: boolean;
  }): Promise<{ traceId: string | null; tripleCount: number; dropped?: boolean; error?: string }> {
    if (backend.mode === 'connected') {
      try {
        const res = await dataSource.rememberText({
          text: params.text,
          agentId: params.sourceOrigin,
          trustTier: params.sourceTrustTier,
          trustedInternal: params.trustedInternal,
          tags: [params.sourceOrigin],
        });
        await syncFromBackend(backend.apiBase);
        if (res.dropped) {
          showToast('Durch Predictive-Coding-Gate verworfen', 'warn');
          return { traceId: null, tripleCount: 0, dropped: true };
        }
        showToast(res.traceId ? `${res.traceId} live gespeichert` : 'Live gespeichert', 'success');
        return { traceId: res.traceId, tripleCount: res.tripleCount };
      } catch (err) {
        const msg = err instanceof Error ? err.message : 'Speichern fehlgeschlagen';
        showToast(`POST /remember fehlgeschlagen: ${msg}`, 'error');
        return { traceId: null, tripleCount: 0, error: msg };
      }
    }
    const res = await dataSource.rememberText({
      text: params.text,
      agentId: params.sourceOrigin,
      trustTier: params.sourceTrustTier,
      trustedInternal: params.trustedInternal,
      tags: [params.sourceOrigin],
    });
    showToast(
      res.traceId ? `${res.traceId} kodiert (${res.tripleCount} Tripel, Demo)` : 'Keine gültigen Tripel extrahiert',
      res.traceId ? 'success' : 'warn'
    );
    return { traceId: res.traceId, tripleCount: res.tripleCount };
  }

  const handleRecallText =
    backend.mode === 'connected'
      ? async (query: string) => {
          try {
            const res = await postBackendJson<{
              verdict: string;
              semantic_triples: { subject: string; predicate: string; object: string }[];
              reconstructed_gap_ratio: number;
              provenance: {
                record_id: string;
                agent_id?: string | null;
                trust_bucket: string;
                text?: string | null;
              }[];
              formatted_output?: { content?: string } | null;
            }>(backend.apiBase, '/recall', { query_text: query, top_k: 5 });

            const primaryProv = res.provenance?.[0];
            const isVerified = res.verdict === 'gesichert' || res.verdict === 'wahrscheinlich';

            return {
              matchedTraceId: primaryProv?.record_id ?? null,
              confidence: Number(Math.max(0.1, 1 - (res.reconstructed_gap_ratio ?? 0.2)).toFixed(2)),
              verified: isVerified,
              gapRatioPct: Math.max(0, Math.min(100, Math.round((res.reconstructed_gap_ratio ?? 0.1) * 100))),
              summary: describeRecall(res),
              sourceOrigin: primaryProv?.agent_id || primaryProv?.trust_bucket || 'semantic_prior',
              trustTier: res.verdict === 'gesichert' ? 0.94 : isVerified ? 0.78 : 0.45,
              sequenceEpoch: primaryProv ? `trace:${primaryProv.record_id}` : 'semantic_prior',
              semanticBackend: backend.semanticBackend,
              verdict: res.verdict,
              trustBucket: primaryProv?.trust_bucket ?? null,
            };
          } catch (err) {
            showToast(
              `Live-Abruf fehlgeschlagen: ${err instanceof Error ? err.message : 'API-Fehler'}`,
              'error'
            );
            return null;
          }
        }
      : undefined;

  const handleQueryPolicy =
    backend.mode === 'connected'
      ? async (tokens: string[]): Promise<ProceduralPolicy | null> => {
          try {
            const res = await postBackendJson<{
              policy: {
                policy_id: string;
                expected_reward: number;
                action_sequence: string[];
                trigger_tags: string[];
              } | null;
            }>(backend.apiBase, '/api/policy/select', { context_cues: [], tags: tokens, goal: '' });
            if (!res.policy) return null;
            return {
              policyId: res.policy.policy_id,
              qValueEstimate: res.policy.expected_reward,
              actionSequence: res.policy.action_sequence,
              triggerTags: res.policy.trigger_tags,
            };
          } catch (err) {
            showToast(
              `Policy-Auswahl fehlgeschlagen: ${err instanceof Error ? err.message : 'API-Fehler'}`,
              'error'
            );
            return null;
          }
        }
      : undefined;

  async function handleUpdateAgentTrust(agentId: string, trust: number) {
    if (backend.mode === 'connected') {
      const maxTrustBucket =
        trust >= 0.9
          ? 'TRUSTED_INTERNAL'
          : trust >= 0.7
            ? 'VERIFIED_AGENT'
            : 'UNVERIFIED_CHAT';
      try {
        await putBackendJson(backend.apiBase, `/agents/${encodeURIComponent(agentId)}/policy`, {
          admin_agent_id: 'system_admin',
          max_trust_bucket: maxTrustBucket,
        });
        await syncFromBackend(backend.apiBase);
        showToast(`Trust für ${agentId} aktualisiert (${maxTrustBucket})`, 'success');
      } catch (err) {
        showToast(
          `Policy-Update fehlgeschlagen: ${err instanceof Error ? err.message : 'API-Fehler'}`,
          'error'
        );
      }
      return;
    }
    setState((prev) => ({
      ...prev,
      agents: prev.agents.map((a) => (a.id === agentId ? { ...a, sourceTrustTier: trust } : a)),
    }));
  }

  async function handleToggleAgentQuarantine(agentId: string) {
    const target = state.agents.find((a) => a.id === agentId);
    const nextQ = target ? !target.quarantined : true;
    if (backend.mode === 'connected') {
      try {
        await putBackendJson(backend.apiBase, `/agents/${encodeURIComponent(agentId)}/policy`, {
          admin_agent_id: 'system_admin',
          is_quarantined: nextQ,
        });
        await syncFromBackend(backend.apiBase);
        showToast(`${target?.name ?? agentId} ${nextQ ? 'unter Quarantäne' : 'freigegeben'}`, nextQ ? 'warn' : 'success');
      } catch (err) {
        showToast(
          `Quarantäne-Umschaltung fehlgeschlagen: ${err instanceof Error ? err.message : 'API-Fehler'}`,
          'error'
        );
      }
      return;
    }
    setState((prev) => {
      showToast(`${target?.name ?? agentId} ${nextQ ? 'unter Quarantäne' : 'freigegeben'} (Demo)`, nextQ ? 'warn' : 'success');
      return {
        ...prev,
        agents: prev.agents.map((a) =>
          a.id === agentId
            ? { ...a, quarantined: nextQ, permissions: nextQ ? 'READ ONLY' : 'READ + WRITE' }
            : a
        ),
      };
    });
  }

  async function handleAddClient(name: string, modelLabel: string, trust: number) {
    const safeId =
      name
        .trim()
        .toLowerCase()
        .replace(/[^a-z0-9_-]+/g, '_')
        .replace(/^_+|_+$/g, '') || `agent_${Date.now()}`;
    if (backend.mode === 'connected') {
      const maxTrustBucket =
        trust >= 0.9
          ? 'TRUSTED_INTERNAL'
          : trust >= 0.7
            ? 'VERIFIED_AGENT'
            : 'UNVERIFIED_CHAT';
      try {
        await putBackendJson(backend.apiBase, `/agents/${encodeURIComponent(safeId)}/policy`, {
          admin_agent_id: 'system_admin',
          max_trust_bucket: maxTrustBucket,
          can_write: trust >= 0.5,
          is_quarantined: trust < 0.5,
        });
        await syncFromBackend(backend.apiBase);
        showToast(`Agent-Policy im Backend gespeichert: ${safeId}`, 'success');
      } catch (err) {
        showToast(
          `Agent konnte nicht gespeichert werden: ${err instanceof Error ? err.message : 'API-Fehler'}`,
          'error'
        );
      }
      return;
    }
    setState((prev) => ({
      ...prev,
      agents: [
        ...prev.agents,
        {
          id: safeId,
          name,
          modelLabel,
          iconKey: 'bot',
          sourceTrustTier: trust,
          permissions: trust >= 0.5 ? 'READ + WRITE' : 'READ ONLY',
          wmQuotaUsed: 0,
          wmQuotaMax: 16,
          quarantined: trust < 0.5,
          online: true,
        },
      ],
    }));
    showToast(`Sitzung registriert: ${name} (Demo)`, 'success');
  }

  const safeProcesses = Array.isArray(processes) ? processes : [];
  const safeWindows = Array.isArray(windows) ? windows : [];
  const activeProcessCount = safeProcesses.filter((p) => p.status === 'running').length;
  const openVisibleCount = safeWindows.filter((w) => w.isOpen && !w.isMinimized).length;
  const effectiveFocusWindowId =
    activeWindowId && safeWindows.some((w) => w.id === activeWindowId)
      ? activeWindowId
      : safeWindows[0]?.id ?? 'main';
  const activeFocusWindow = safeWindows.find((w) => w.id === effectiveFocusWindowId) ?? safeWindows[0];

  const handleOpenDiagnosticsAndRun = () => {
    updateWindows((prev) => openOrFocusWindow(prev, 'diagnostics', viewport));
    if (hasOsBridge) void handleRunDiagnostics();
  };

  const handleStartAndConnectApi = async (url?: string, token?: string) => {
    const targetUrl = (url ?? settings.backendUrl).trim() || settings.backendUrl;
    showToast('Starte lokalen Python API-Server...', 'info');
    setBackendConnecting(true);
    try {
      await osClient.startProcess('synapse-api-server');
      await refreshOsData();
      await new Promise((r) => window.setTimeout(r, 900));
      await syncFromBackend(targetUrl, token);
    } catch (err) {
      setBackendConnecting(false);
      showToast(
        err instanceof Error ? err.message : 'Python API-Server konnte nicht gestartet werden',
        'error'
      );
    }
  };

  const renderWindowContent = (win: DesktopWindowState) => (
    <>
      {win.kind === 'main' && (
        <MainObservatoryWindow
          state={state}
          backend={backend}
          adapterMode={settings.adapterMode}
          pruneRetentionThreshold={settings.pruneRetentionThreshold}
          systemInfo={systemInfo}
          onStartAndConnectApi={(url, token) => void handleStartAndConnectApi(url, token)}
          onConnectBackend={(url, token) => void connectBackend(url.trim() || settings.backendUrl, token)}
          onDisconnectBackend={() => {
            setBackend((p) => ({ ...p, mode: 'local', latencyMs: null }));
            showToast('Auf lokale Demo-Engine umgeschaltet', 'info');
          }}
          onToggleAchMode={handleToggleAchMode}
          onRunSleepReplay={() => void handleRunSleepReplay()}
          onExecutePruning={() => void handleExecutePruning()}
          onRecallText={handleRecallText}
          onReconsolidate={handleReconsolidate}
          onToggleGuard={handleToggleGuard}
          onCascadePurge={(tag) => void handleCascadePurge(tag)}
          onEncodeFreeText={handleEncodeFreeText}
          onQueryPolicy={handleQueryPolicy}
          onOpenDesktopWindow={(id) => updateWindows((prev) => openOrFocusWindow(prev, id, viewport))}
          onRunDiagnostics={handleOpenDiagnosticsAndRun}
          requestedSubView={requestedSubView}
          onNotify={(m) => showToast(m, 'info')}
        />
      )}

      {win.kind === 'dashboard' && (
        <DashboardWindow
          state={state}
          isDemo={backend.mode === 'local'}
          timeSeries={timeSeries}
          autoRefreshEnabled={autoRefresh}
          refreshIntervalMs={settings.refreshIntervalMs}
          lastUpdatedIso={lastUpdatedIso}
          onToggleAutoRefresh={() => setAutoRefresh((p) => !p)}
          onManualRefresh={handleManualRefresh}
          onExportMetrics={(fmt, rows) => void handleExportMetrics(fmt, rows)}
        />
      )}

      {win.kind === 'sessions' && (
        <SessionsAgentsWindow
          state={state}
          isLive={backend.mode === 'connected'}
          processes={processes}
          processBusyId={processBusyId}
          processError={processError}
          onStartProcess={(id) => void handleProcessAction(id, 'start')}
          onStopProcess={(id) => void handleProcessAction(id, 'stop')}
          onRestartProcess={(id) => void handleProcessAction(id, 'restart')}
          onPingProcess={(id) => void handleProcessAction(id, 'ping')}
          onRefreshProcesses={() => void refreshOsData()}
          onUpdateAgentTrust={(id, t) => void handleUpdateAgentTrust(id, t)}
          onToggleAgentQuarantine={(id) => void handleToggleAgentQuarantine(id)}
          onAddClient={(n, m, t) => void handleAddClient(n, m, t)}
          onDetachSession={handleDetachAgentSession}
          onOpenDiagnostics={() => updateWindows((prev) => openOrFocusWindow(prev, 'diagnostics', viewport))}
          onOpenSettings={() => updateWindows((prev) => openOrFocusWindow(prev, 'settings', viewport))}
          onRunDiagnostics={handleOpenDiagnosticsAndRun}
        />
      )}

      {win.kind === 'logs' && (
        <LogTerminalWindow
          logs={logs}
          onRefreshLogs={() => void refreshOsData()}
          onClearLogs={() =>
            void osClient
              .clearLogs()
              .then((res) => {
                setLogs(Array.isArray(res?.logs) ? res.logs : []);
                showToast('Log-Puffer geleert', 'info');
              })
              .catch((err) => {
                showToast(
                  `Log-Puffer konnte nicht geleert werden: ${err instanceof Error ? err.message : 'OS-Bridge Fehler'}`,
                  'error'
                );
              })
          }
          onExportLogs={(fmt) => void handleExportLogs(fmt)}
          onRunTerminalCommand={async (cmd) => {
            const res = await osClient.runTerminalCommand(cmd);
            await refreshOsData();
            return res;
          }}
        />
      )}

      {win.kind === 'settings' && (
        <SettingsWindow
          settings={settings}
          panelApiBase={backend.mode === 'connected' ? backend.apiBase : null}
          saving={savingSettings}
          onSaveSettings={handleSaveSettings}
          onReloadSettings={handleReloadSettings}
        />
      )}

      {win.kind === 'integrations' && (
        <IntegrationsWindow apiBase={backend.mode === 'connected' ? backend.apiBase : null} />
      )}

      {win.kind === 'diagnostics' && (
        <HelpDiagnosticsWindow
          systemInfo={systemInfo}
          diagnostics={diagnostics}
          diagnosticsError={diagnosticsError}
          runningDiagnostics={runningDiagnostics}
          onRunDiagnostics={() => void handleRunDiagnostics()}
          onRefreshSystemInfo={() =>
            void osClient
              .getSystemInfo()
              .then((s) => {
                setSystemInfo(s);
                showToast('Systemdaten aktualisiert', 'info');
              })
              .catch((err) => {
                const msg = `Systemdaten nicht abrufbar: ${err instanceof Error ? err.message : 'OS-Bridge Fehler'}`;
                setDiagnosticsError(msg);
                showToast(msg, 'error');
              })
          }
          onNotify={(m) => showToast(m, 'info')}
        />
      )}

      {win.kind === 'detached_session' && (
        <DetachedSessionWindow
          sessionId={win.sessionId ?? win.id}
          agent={state.agents.find((a) => a.id === win.sessionId)}
          onEncodeEpisode={handleEncodeFreeText}
          onToggleQuarantine={(id) => void handleToggleAgentQuarantine(id)}
          onNotify={(m) => showToast(m, 'info')}
        />
      )}
    </>
  );

  const commandPaletteActions: CommandPaletteAction[] = [
    {
      id: 'nav-main',
      label: 'Hauptfenster (Observatory)',
      description: 'Übersicht, Quickstart und kognitive Steuerung öffnen',
      category: 'Navigation',
      shortcut: 'Alt+1',
      keywords: ['home', 'overview', 'synapse', 'haupt'],
      icon: Cpu,
      onSelect: () => updateWindows((prev) => openOrFocusWindow(prev, 'main', viewport)),
    },
    {
      id: 'nav-recall',
      label: 'Recall & Audit ausführen',
      description: 'Direkt zur Abrufprüfung und Re-Konsolidierung springen',
      category: 'Navigation',
      keywords: ['recall', 'suche', 'audit', 'abruf', 'ca3'],
      icon: Search,
      onSelect: () => jumpToObservatorySubView('retrieval'),
    },
    {
      id: 'nav-simulator',
      label: 'Trace-Simulator öffnen',
      description: 'Neue Episode mit strukturierten Tripeln erfassen',
      category: 'Navigation',
      keywords: ['episode', 'remember', 'speichern', 'trace'],
      icon: Activity,
      onSelect: () => jumpToObservatorySubView('simulator'),
    },
    {
      id: 'nav-dashboard',
      label: 'Dashboard & Zeitreihen',
      description: 'Metriken, Latenz-Verlauf, Filter und CSV/JSON-Export',
      category: 'Navigation',
      shortcut: 'Alt+2',
      keywords: ['chart', 'metrik', 'export', 'kpi'],
      icon: Activity,
      onSelect: () => updateWindows((prev) => openOrFocusWindow(prev, 'dashboard', viewport)),
    },
    {
      id: 'nav-sessions',
      label: 'Sitzungen & Agenten',
      description: 'OS-Prozesse, Trust-Tiers und Quarantäne verwalten',
      category: 'Navigation',
      shortcut: 'Alt+3',
      keywords: ['agent', 'prozess', 'worker', 'hermes', 'claude'],
      icon: Network,
      onSelect: () => updateWindows((prev) => openOrFocusWindow(prev, 'sessions', viewport)),
    },
    {
      id: 'nav-logs',
      label: 'Log & Terminal',
      description: 'Prozess-Logs einsehen und sichere Befehle ausführen',
      category: 'Navigation',
      shortcut: 'Alt+4',
      keywords: ['console', 'fehler', 'terminal', 'logs'],
      icon: Terminal,
      onSelect: () => updateWindows((prev) => openOrFocusWindow(prev, 'logs', viewport)),
    },
    {
      id: 'nav-settings',
      label: 'Einstellungen öffnen',
      description: isDesktopShell
        ? 'Oberflächengröße, Suche, Vault, Sicherung, Schwellenwerte und Adapter'
        : 'Backend-URL, Token (RAM), Schwellenwerte und Adapter',
      category: 'Navigation',
      shortcut: 'Alt+5',
      keywords: ['token', 'config', 'url', 'auth', 'pruning', 'zoom', 'größe', 'darstellung'],
      icon: Settings,
      onSelect: () => updateWindows((prev) => openOrFocusWindow(prev, 'settings', viewport)),
    },
    {
      id: 'nav-integrations',
      label: 'Integrationen öffnen',
      description: 'SYNAPSE mit Antigravity, Hermes, Claude und anderen Programmen verbinden',
      category: 'Navigation',
      shortcut: 'Alt+6',
      keywords: ['mcp', 'antigravity', 'hermes', 'claude', 'cursor', 'verbinden'],
      icon: Plug,
      onSelect: () => updateWindows((prev) => openOrFocusWindow(prev, 'integrations', viewport)),
    },
    {
      id: 'nav-diagnostics',
      label: 'Hilfe & Diagnose',
      description: hasOsBridge ? 'Selbsttests, Dateisystem-Inspektor und Glossar' : 'Tastaturkürzel und Glossar',
      category: 'Navigation',
      shortcut: 'F1',
      keywords: ['hilfe', 'glossar', 'diagnose'],
      icon: LifeBuoy,
      onSelect: () => updateWindows((prev) => openOrFocusWindow(prev, 'diagnostics', viewport)),
    },
    // Der Schalter wirkt nur auf die Beispieldaten, das Backend kennt ihn nicht.
    ...(backend.mode === 'connected' ? [] : [{
      id: 'act-ach',
      label: state.achEncodingMode ? 'ACh-Gate auf Abruf (0.24) umschalten' : 'ACh-Gate auf Aufnahme (0.88) umschalten',
      description: 'Wechselt zwischen schnellem Encoding und stabilem Recall',
      category: 'Aktionen' as const,
      keywords: ['ach', 'acetylcholin', 'gate', 'modus'],
      icon: RefreshCw,
      onSelect: handleToggleAchMode,
    }]),
    {
      id: 'act-sleep',
      label: 'Schlaf-Replay starten',
      description: 'Konsolidiert episodische Spuren in den semantischen Graphen',
      category: 'Aktionen',
      keywords: ['sleep', 'replay', 'konsolidieren', 'qubo'],
      icon: Moon,
      onSelect: () => void handleRunSleepReplay(),
    },
    {
      id: 'act-prune',
      label: 'Sicher bereinigen (Safe Pruning)',
      description: 'Entfernt schwache Spuren mit 4-%-Circuit-Breaker-Schutz',
      category: 'Aktionen',
      keywords: ['prune', 'bereinigen', 'circuit', 'cleanup'],
      icon: Wand2,
      onSelect: () => void handleExecutePruning(),
    },
    {
      id: 'act-new-hermes',
      label: 'Neues Sitzungsfenster öffnen',
      description: 'Erstellt eine ausgelöste Hermes-Sitzung',
      category: 'Aktionen',
      shortcut: 'Alt+N',
      keywords: ['hermes', 'neu', 'window', 'session'],
      icon: PlusSquare,
      onSelect: handleNewHermesWindow,
    },
    {
      id: 'layout-focus',
      label: 'Fokus-Modus (Tabs) aktivieren',
      description: 'Übersichtliche Einzelansicht für Laptops und schmale Displays',
      category: 'Layout',
      keywords: ['focus', 'tabs', 'einfach', 'kompakt'],
      icon: PanelTop,
      onSelect: () => handleChangeLayoutMode('focus'),
    },
    {
      id: 'layout-desktop',
      label: 'Multi-Fenster-Desktop aktivieren',
      description: 'Frei positionierbare und skalierbare Fenster für Power-User',
      category: 'Layout',
      keywords: ['desktop', 'multi', 'fenster', 'window'],
      icon: AppWindow,
      onSelect: () => handleChangeLayoutMode('desktop'),
    },
    {
      id: 'layout-tile',
      label: 'Alle Fenster kacheln',
      description: 'Ordnet offene Fenster im Desktop-Modus nebeneinander an',
      category: 'Layout',
      keywords: ['tile', 'grid', 'anordnen'],
      icon: LayoutGrid,
      onSelect: () => {
        handleChangeLayoutMode('desktop');
        arrangeWindows((prev) => tileOpenWindows(prev, viewport));
      },
    },
    {
      id: 'layout-cascade',
      label: 'Fenster kaskadieren',
      description: 'Stapelt offene Fenster versetzt im Desktop-Modus',
      category: 'Layout',
      keywords: ['cascade', 'stapel'],
      icon: Layers,
      onSelect: () => {
        handleChangeLayoutMode('desktop');
        arrangeWindows((prev) => cascadeWindows(prev, viewport));
      },
    },
    {
      id: 'layout-sidebar',
      label: sidebarCollapsed ? 'Seitenleiste ausklappen' : 'Seitenleiste einklappen',
      description: 'Zeigt die Bereiche mit Namen oder nur als Symbole',
      category: 'Layout',
      keywords: ['sidebar', 'navigation', 'seitenleiste', 'einklappen'],
      icon: PanelLeftClose,
      onSelect: toggleSidebar,
    },
    {
      id: 'layout-reset',
      label: 'Fensterlayout zurücksetzen',
      description: 'Stellt die Standardanordnung aller Fenster wieder her',
      category: 'Layout',
      keywords: ['reset', 'default', 'standard'],
      icon: RotateCcw,
      onSelect: () => arrangeWindows(() => createDefaultWindows(viewport)),
    },
    {
      id: 'ops-reconnect',
      label: 'Backend neu verbinden / synchronisieren',
      description: `Prüft ${settings.backendUrl} und lädt Live-Zustand`,
      category: 'Backend & Diagnose',
      keywords: ['sync', 'reconnect', 'verbinden', 'python', 'api'],
      icon: RefreshCw,
      onSelect: () => void connectBackend(settings.backendUrl),
    },
    {
      id: 'ops-start-api',
      label: 'API-Server starten & verbinden',
      description: 'Startet den lokalen Python FastAPI-Server über die OS-Bridge',
      category: 'Backend & Diagnose',
      keywords: ['start', 'server', 'fastapi', 'python'],
      icon: Rocket,
      onSelect: () => void handleStartAndConnectApi(),
    },
    {
      id: 'ops-selftest',
      label: 'Diagnose-Selbsttest starten',
      description: 'Prüft Rechte, Pfadschutz, Python und OS-Bridge',
      category: 'Backend & Diagnose',
      keywords: ['test', 'selftest', 'check', 'health'],
      icon: Play,
      onSelect: handleOpenDiagnosticsAndRun,
    },
  ];

  return (
    <>
      <DesktopShell
        windows={windows}
        activeWindowId={layoutMode === 'focus' ? effectiveFocusWindowId : activeWindowId}
        layoutMode={layoutMode}
        adapterMode={settings.adapterMode}
        osHealthStatus={osHealthStatus}
        pythonConnected={backend.mode === 'connected'}
        pythonConnecting={backendConnecting}
        activeProcessCount={activeProcessCount}
        notifications={notifications}
        showNotifications={showNotifications}
        onToggleNotifications={() => setShowNotifications((p) => !p)}
        onClearNotifications={() => setNotifications([])}
        sidebarCollapsed={sidebarCollapsed || narrowWindow}
        sidebarLocked={narrowWindow}
        onToggleSidebar={toggleSidebar}
        scrollable={layoutMode === 'focus' || isCompactViewport}
        onChangeLayoutMode={handleChangeLayoutMode}
        onOpenCommandPalette={() => setCommandPaletteOpen(true)}
        onOpenWindow={(id) => updateWindows((prev) => openOrFocusWindow(prev, id, viewport))}
        onTileWindows={() => arrangeWindows((prev) => tileOpenWindows(prev, viewport))}
        onCascadeWindows={() => arrangeWindows((prev) => cascadeWindows(prev, viewport))}
        onNewHermesWindow={handleNewHermesWindow}
        onDesktopContextMenu={(e) => {
          // Fenster und Dialoge (auch per Portal am body) haben eigene Menüs bzw. keines.
          if ((e.target as HTMLElement).closest('section[data-testid^="window-"], [role="dialog"]')) return;
          e.preventDefault();
          lastFocusBeforeContextRef.current = document.activeElement as HTMLElement | null;
          setContextMenu({ x: e.clientX, y: e.clientY });
        }}
        toasts={toasts}
        onDismissToast={dismissToast}
        notificationButtonRef={notificationButtonRef}
      >
        {layoutMode === 'focus' ? (
          activeFocusWindow ? (
            <section
              aria-label={activeFocusWindow.title}
              data-testid={`focus-view-${activeFocusWindow.id}`}
              className="mx-auto max-w-[1440px] flex flex-col gap-3 pb-4"
            >
              <div className="flex flex-wrap items-center justify-between gap-2 px-1">
                <div className="min-w-0">
                  <h1 className="text-heading text-on-surface truncate">{activeFocusWindow.title}</h1>
                  {activeFocusWindow.subtitle && (
                    <p className="text-label text-on-surface-variant truncate">
                      {activeFocusWindow.subtitle}
                    </p>
                  )}
                </div>
              </div>
              <div className="@container flex flex-col gap-4">
                <PanelErrorBoundary key={activeFocusWindow.id} area={activeFocusWindow.title}>
                  {renderWindowContent(activeFocusWindow)}
                </PanelErrorBoundary>
              </div>
            </section>
          ) : null
        ) : (
          <>
            {openVisibleCount === 0 && (
              <div className="h-full flex items-center justify-center p-6">
                <div className="bg-surface-container-low border border-outline-variant rounded-lg p-6 max-w-md text-center flex flex-col gap-3">
                  <h2 className="text-title font-semibold text-on-surface">Alle Fenster minimiert oder geschlossen</h2>
                  <p className="text-label text-on-surface-variant">
                    Wähle links in der Seitenleiste ein Fenster aus oder stelle die Standardansicht wieder her.
                  </p>
                  <button
                    type="button"
                    onClick={() => arrangeWindows(() => createDefaultWindows(viewport))}
                    className="px-4 py-2 rounded-md bg-primary text-on-primary text-label font-medium"
                  >
                    Standard-Fensterlayout wiederherstellen
                  </button>
                </div>
              </div>
            )}

            <div className={isCompactViewport ? 'flex flex-col gap-4 pb-4' : 'relative w-full h-full'}>
              {/* Statt „return null“: Verschwinden läuft zu Ende (schließen: fast; minimieren: zum Eintrag links).
                  custom = aktuelle Fenster, daraus liest das verschwindende Fenster den Grund. */}
              <AnimatePresence initial={false} custom={windows}>
              {windows.filter((win) => win.isOpen && !win.isMinimized).map((win) => (
                <WindowFrame
                  key={win.id}
                  win={win}
                  isActive={win.id === activeWindowId}
                  isCompactViewport={isCompactViewport}
                  viewport={viewport}
                  onFocus={(id) => updateWindows((prev) => focusWindow(prev, id))}
                  onClose={(id) => updateWindows((prev) => closeWindow(prev, id))}
                  onMinimize={(id) => updateWindows((prev) => toggleMinimizeWindow(prev, id))}
                  onToggleMaximize={(id) => arrangeWindows((prev) => toggleMaximizeWindow(prev, id))}
                  onMove={(id, x, y) => updateWindows((prev) => moveWindow(prev, id, x, y, viewport))}
                  onResize={(id, w, h) => updateWindows((prev) => resizeWindow(prev, id, w, h, viewport))}
                  onPopoutWindow={async (w) => {
                    // Im eigenen Fenster ein echtes OS-Fenster; im Browser ein weiteres Fenster in der App.
                    if (await openShellWindow({ window: w.kind === 'detached_session' ? undefined : w.id, session: w.sessionId })) {
                      return;
                    }
                    const res = openDetachedSessionWindow(
                      windows,
                      {
                        sessionId: w.sessionId ?? w.id,
                        title: `Ausgelöst · ${w.title}`,
                        subtitle: `${HOST_ADAPTERS[settings.adapterMode].label} · Eigenes Fenster`,
                      },
                      viewport
                    );
                    updateWindows(() => res.windows);
                    showToast(`${w.title} in neues Fenster dupliziert`, 'info');
                  }}
                  onContextMenu={(e, w) => {
                    e.preventDefault();
                    e.stopPropagation();
                    lastFocusBeforeContextRef.current = document.activeElement as HTMLElement | null;
                    setContextMenu({ x: e.clientX, y: e.clientY, windowId: w.id });
                  }}
                >
                  <PanelErrorBoundary area={win.title}>{renderWindowContent(win)}</PanelErrorBoundary>
                </WindowFrame>
              ))}
              </AnimatePresence>
            </div>
          </>
        )}

      </DesktopShell>

      {/* Kontextmenü (Fenster-Modus): außerhalb der Fläche, damit kein transform sein fixed verschiebt. */}
      <AnimatePresence>
        {layoutMode === 'desktop' && contextMenu && (
          <motion.div
            role="menu"
            aria-label="Desktop-Kontextmenü"
            key={`${contextMenu.x}:${contextMenu.y}`}
            ref={keepMenuInWindow}
            style={{ left: contextMenu.x, top: contextMenu.y, transformOrigin: 'top left' }}
            initial={pose({ opacity: 0, y: -4, scale: 0.98 }, reducedMotion)}
            animate={{ ...pose({ opacity: 1, y: 0, scale: 1 }, reducedMotion), transition: tween(DURATION_MS.fast, 'out', reducedMotion) }}
            exit={{ opacity: 0, transition: tween(DURATION_MS.fast, 'in', reducedMotion) }}
            className="fixed z-50 w-52 rounded-lg bg-surface-container border border-outline shadow-2 p-2 flex flex-col gap-1 text-label"
          >
            <button
              type="button"
              role="menuitem"
              onClick={() => arrangeWindows((prev) => tileOpenWindows(prev, viewport))}
              className="text-left px-3 py-1 rounded-md hover:bg-surface-container-high text-on-surface"
            >
              Alle Fenster kacheln
            </button>
            <button
              type="button"
              role="menuitem"
              onClick={() => arrangeWindows((prev) => cascadeWindows(prev, viewport))}
              className="text-left px-3 py-1 rounded-md hover:bg-surface-container-high text-on-surface"
            >
              Fenster kaskadieren
            </button>
            <button
              type="button"
              role="menuitem"
              onClick={handleNewHermesWindow}
              className="text-left px-3 py-1 rounded-md hover:bg-surface-container-high text-on-surface"
            >
              Neues Hermes-Fenster
            </button>
            {contextMenu.windowId && (
              <button
                type="button"
                role="menuitem"
                onClick={() => updateWindows((prev) => closeWindow(prev, contextMenu.windowId!))}
                className="text-left px-3 py-1 rounded-md hover:bg-quarantined-container text-quarantined"
              >
                Dieses Fenster schließen
              </button>
            )}
            <div className="my-1 border-t border-outline-variant" />
            <button
              type="button"
              role="menuitem"
              onClick={() => updateWindows((prev) => openOrFocusWindow(prev, 'diagnostics', viewport))}
              className="text-left px-3 py-1 rounded-md hover:bg-surface-container-high text-on-surface"
            >
              Hilfe &amp; Diagnose öffnen
            </button>
            <button
              type="button"
              role="menuitem"
              onClick={() => arrangeWindows(() => createDefaultWindows(viewport))}
              className="text-left px-3 py-1 rounded-md hover:bg-surface-container-high text-on-surface-variant"
            >
              Layout zurücksetzen
            </button>
          </motion.div>
        )}
      </AnimatePresence>

      <CommandPalette
        open={commandPaletteOpen}
        actions={commandPaletteActions.filter(
          (a) =>
            // Im eigenen Fenster läuft der Server schon; „API-Server starten“ gehört zum Browser-Weg.
            !(isDesktopShell && a.id === 'ops-start-api') &&
            // Log & Terminal, Server-Start und Selbsttest gibt es nur über die OS-Bridge.
            (hasOsBridge || !['nav-logs', 'ops-start-api', 'ops-selftest'].includes(a.id))
        )}
        onClose={() => setCommandPaletteOpen(false)}
      />
    </>
  );
}
