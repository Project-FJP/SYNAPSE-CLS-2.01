import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  Download,
  FileText,
  Gauge,
  GitBranch,
  Lock,
  RefreshCw,
  Scale,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  UploadCloud,
  Workflow,
  XCircle,
} from 'lucide-react';
import {
  getBackendJson,
  getBackendText,
  postBackendJson,
  putBackendJson,
  type BackendConnectionStatus,
} from '../engine/apiClient';
import type { SynapseObservatoryState } from '../engine/synapseEngine';
import type {
  AuditLogEntryRecord,
  BridgeDirection,
  BridgeStateSummaryRecord,
  BridgeSyncResultRecord,
  ConflictResolutionDecision,
  ConflictResolutionResult,
  EvalLatestResponse,
  EvalSuiteName,
  FormattedMemoryExport,
  MemoryPresetConfig,
  MemoryPresetName,
  MultiHopReasoningResult,
  OpenConflictDetail,
  OutputFormatMode,
  PartitionStatsRecord,
  ProceduralPolicySummaryRecord,
  QuantumStatusPayload,
  ScopeACLRecord,
  TemporalEventRecord,
  TemporalSemanticTripleRecord,
  TrustBucketName,
} from '../types/synapse';
import {
  buildLocalBridgeStatuses,
  buildLocalBriefingText,
  buildLocalEvalReport,
  buildLocalHypotheses,
  buildLocalMarkdownExport,
  buildLocalOpenConflicts,
  buildLocalPartitionStats,
  buildLocalProceduralPolicies,
  buildLocalScopeAcls,
  buildLocalTimelineEvents,
  DEFAULT_LOCAL_QUANTUM_STATUS,
  formatTriplesLocally,
  PRESET_CONFIGS,
  runLocalMultiHopReason,
} from '../utils/cognitiveSeed';
import { saveTextFile } from '../adapters/shell';
import { TermHint } from './TermHint';
import { TabFade, TabUnderline, tabClass } from './TabMotion';
import { Spinner, useBusyPhase } from './Busy';
import {
  BridgesProceduralPanel,
  EvalMetricsPanel,
  ScopesPartitionsPanel,
} from './V6ObservabilityPanels';

type CognitiveTab =
  | 'timeline'
  | 'reason'
  | 'conflicts'
  | 'hypotheses'
  | 'scopes'
  | 'bridges'
  | 'eval'
  | 'audit';

function epochSecToLocalInput(sec: number): string {
  if (!Number.isFinite(sec) || sec <= 0) return '';
  const d = new Date(sec * 1000);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function localInputToEpochSec(raw: string): number {
  if (!raw) return 0;
  const ms = Date.parse(raw);
  return Number.isFinite(ms) ? Math.max(0, Math.floor(ms / 1000)) : 0;
}

function localInputToIsoUtc(raw: string): string | undefined {
  const trimmed = raw.trim();
  if (!trimmed) return undefined;
  const ms = Date.parse(trimmed);
  return Number.isFinite(ms) ? new Date(ms).toISOString() : undefined;
}

interface CognitiveObservatoryPanelProps {
  state: SynapseObservatoryState;
  backend: BackendConnectionStatus;
  onNotify: (msg: string) => void;
}

const TRUST_BADGE_CLASS: Record<TrustBucketName, string> = {
  TRUSTED_INTERNAL: 'bg-verified-container border-verified text-on-verified-container',
  SYSTEM_UI: 'bg-primary-container border-primary text-on-primary-container',
  VERIFIED_AGENT: 'bg-surface-container-high border-outline text-on-surface',
  UNVERIFIED_CHAT: 'bg-quarantined-container border-quarantined text-on-quarantined-container',
};

const PRESET_LABELS: Record<MemoryPresetName, string> = {
  synapse_cls: 'synapse_cls (Standard)',
  mem0_add_update: 'mem0_add_update',
  graphiti_bitemporal: 'graphiti_bitemporal',
  letta_sleep: 'letta_sleep',
};

export function CognitiveObservatoryPanel({
  state,
  backend,
  onNotify,
}: CognitiveObservatoryPanelProps) {
  const isLive = backend.mode === 'connected';
  const apiBase = backend.apiBase.replace(/\/+$/, '');

  const [activeTab, setActiveTab] = useState<CognitiveTab>('timeline');
  const cogTabRefs = useRef<(HTMLButtonElement | null)[]>([]);
  const cogTabListRef = useRef<HTMLDivElement | null>(null);
  const [loading, setLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Header State: Preset, Briefing & Formatted Export
  const [preset, setPreset] = useState<MemoryPresetConfig>(PRESET_CONFIGS.synapse_cls);
  const [exportFormat, setExportFormat] = useState<OutputFormatMode>('auto');
  const [briefingText, setBriefingText] = useState<string | null>(null);
  const [formattedExport, setFormattedExport] = useState<FormattedMemoryExport | null>(null);

  // Tab 1: Timeline (+ Bi-Temporal Time-Travel & Scope Filter)
  const nowSec = Math.floor(Date.now() / 1000);
  const [startTsInput, setStartTsInput] = useState<number>(0);
  const [endTsInput, setEndTsInput] = useState<number>(nowSec + 86400);
  const [locationFilter, setLocationFilter] = useState<string>('');
  const [asOfEventInput, setAsOfEventInput] = useState<string>('');
  const [asOfWriteInput, setAsOfWriteInput] = useState<string>('');
  const [includeHistory, setIncludeHistory] = useState<boolean>(false);
  const [timelineTenant, setTimelineTenant] = useState<string>('default');
  const [timelineProject, setTimelineProject] = useState<string>('default');
  const [timelineEvents, setTimelineEvents] = useState<TemporalEventRecord[]>(() =>
    buildLocalTimelineEvents(state, 0, nowSec + 86400)
  );

  // Tab 2: Graph Reasoning
  const [reasonQuery, setReasonQuery] = useState('Firmware-Update');
  const [reasonSymbols, setReasonSymbols] = useState('');
  const [maxHops, setMaxHops] = useState(3);
  const [useQuantumWalk, setUseQuantumWalk] = useState(true);
  const [quantumStatus, setQuantumStatus] = useState<QuantumStatusPayload>(
    DEFAULT_LOCAL_QUANTUM_STATUS
  );
  const [reasonResult, setReasonResult] = useState<MultiHopReasoningResult>(() =>
    runLocalMultiHopReason('Firmware-Update', 3, 0.25, true)
  );

  // Tab 3: Conflicts
  const [conflicts, setConflicts] = useState<OpenConflictDetail[]>(() =>
    buildLocalOpenConflicts(state)
  );
  const [actorAgentId, setActorAgentId] = useState('system_admin');

  // Tab 4: Sleep Hypotheses
  const [hypotheses, setHypotheses] = useState<TemporalSemanticTripleRecord[]>(() =>
    isLive ? [] : buildLocalHypotheses()
  );

  // Tab 5: Live Audit Log & v6.0 Observability (Scopes, Partitions, Bridges, Procedural, Eval)
  const [auditEntries, setAuditEntries] = useState<AuditLogEntryRecord[]>([]);
  const [scopeAcls, setScopeAcls] = useState<ScopeACLRecord[]>(() =>
    isLive ? [] : buildLocalScopeAcls()
  );
  const [partitionStats, setPartitionStats] = useState<PartitionStatsRecord | null>(() =>
    isLive ? null : buildLocalPartitionStats(state)
  );
  const [bridgeStatuses, setBridgeStatuses] = useState<BridgeStateSummaryRecord[]>(() =>
    isLive ? [] : buildLocalBridgeStatuses()
  );
  const [proceduralPolicies, setProceduralPolicies] = useState<ProceduralPolicySummaryRecord[]>(() =>
    isLive ? [] : buildLocalProceduralPolicies(state)
  );
  const [evalState, setEvalState] = useState<EvalLatestResponse | null>(() =>
    isLive ? null : buildLocalEvalReport('all', 42)
  );
  const [obsidianBidirectional, setObsidianBidirectional] = useState(false);
  const [lastAgentMdSync, setLastAgentMdSync] = useState<BridgeSyncResultRecord | null>(null);

  const allLocalTriples = useMemo(
    () =>
      state.episodes.flatMap((ep) =>
        ep.triples.map((t) => ({
          subject: t.subject,
          predicate: t.predicate,
          object: t.object,
          confidence: ep.sourceTrustTier,
        }))
      ),
    [state.episodes]
  );

  const loadLiveQueues = useCallback(async () => {
    if (!isLive) {
      return;
    }
    setLoading(true);
    setErrorMsg(null);
    try {
      const [
        pRes,
        cRes,
        hRes,
        qRes,
        aRes,
        aclRes,
        partRes,
        brRes,
        polRes,
        evalRes,
      ] = await Promise.allSettled([
        getBackendJson<MemoryPresetConfig>(apiBase, '/preset'),
        getBackendJson<OpenConflictDetail[]>(apiBase, '/api/conflicts/detailed'),
        getBackendJson<TemporalSemanticTripleRecord[]>(apiBase, '/api/hypotheses?status=hypothesis'),
        getBackendJson<QuantumStatusPayload>(apiBase, '/api/quantum/status'),
        getBackendJson<AuditLogEntryRecord[]>(apiBase, '/audit?limit=50'),
        getBackendJson<ScopeACLRecord[]>(apiBase, '/api/scopes/acls'),
        getBackendJson<PartitionStatsRecord>(apiBase, '/api/partitions/stats'),
        getBackendJson<BridgeStateSummaryRecord[]>(apiBase, '/api/bridges/status'),
        getBackendJson<ProceduralPolicySummaryRecord[]>(apiBase, '/policies/procedural'),
        getBackendJson<EvalLatestResponse>(apiBase, '/api/eval/latest'),
      ]);

      const errors: string[] = [];
      if (pRes.status === 'fulfilled') setPreset(pRes.value);
      else errors.push(`Preset: ${pRes.reason instanceof Error ? pRes.reason.message : 'Fehler'}`);

      if (cRes.status === 'fulfilled') setConflicts(cRes.value);
      else {
        setConflicts([]);
        errors.push(`Konflikte: ${cRes.reason instanceof Error ? cRes.reason.message : 'Fehler'}`);
      }

      if (hRes.status === 'fulfilled') setHypotheses(hRes.value);
      else {
        setHypotheses([]);
        errors.push(`Hypothesen: ${hRes.reason instanceof Error ? hRes.reason.message : 'Fehler'}`);
      }

      if (qRes.status === 'fulfilled') setQuantumStatus(qRes.value);
      else errors.push(`Quantum: ${qRes.reason instanceof Error ? qRes.reason.message : 'Fehler'}`);

      if (aRes.status === 'fulfilled') setAuditEntries(aRes.value);
      else setAuditEntries([]);

      if (aclRes.status === 'fulfilled') setScopeAcls(aclRes.value);
      if (partRes.status === 'fulfilled') setPartitionStats(partRes.value);
      if (brRes.status === 'fulfilled') setBridgeStatuses(brRes.value);
      if (polRes.status === 'fulfilled') setProceduralPolicies(polRes.value);
      if (evalRes.status === 'fulfilled') setEvalState(evalRes.value);

      if (errors.length > 0) {
        setErrorMsg(errors.join(' · '));
      }
    } finally {
      setLoading(false);
    }
  }, [apiBase, isLive]);

  const syncLocalDemoState = useCallback(() => {
    setTimelineEvents(
      buildLocalTimelineEvents(state, startTsInput, endTsInput, locationFilter, {
        asOfEventIso: localInputToIsoUtc(asOfEventInput),
        asOfWriteIso: localInputToIsoUtc(asOfWriteInput),
        includeHistory,
      })
    );
    setConflicts(buildLocalOpenConflicts(state));
    setHypotheses(buildLocalHypotheses());
    setQuantumStatus(DEFAULT_LOCAL_QUANTUM_STATUS);
    setScopeAcls(buildLocalScopeAcls());
    setPartitionStats(buildLocalPartitionStats(state));
    setBridgeStatuses(buildLocalBridgeStatuses());
    setProceduralPolicies(buildLocalProceduralPolicies(state));
    setEvalState((prev) => prev ?? buildLocalEvalReport('all', 42));
    setAuditEntries(
      state.unlearnCertificates.map((c, idx) => ({
        id: idx + 1,
        operation: 'UNLEARN',
        agent_id: 'system_admin',
        target_id: c.tag,
        details: `purged=${c.purgedCount}, residual=${c.residualReconstructability}`,
        timestamp: c.timestampUtc,
      }))
    );
  }, [asOfEventInput, asOfWriteInput, endTsInput, includeHistory, locationFilter, startTsInput, state]);

  const handleRefreshQueues = useCallback(async () => {
    if (isLive) {
      await loadLiveQueues();
      return;
    }
    setErrorMsg(null);
    syncLocalDemoState();
    onNotify('Demo / Mock-Daten aktualisiert');
  }, [isLive, loadLiveQueues, onNotify, syncLocalDemoState]);

  useEffect(() => {
    if (isLive) {
      void loadLiveQueues();
      return;
    }
    syncLocalDemoState();
  }, [isLive, loadLiveQueues, syncLocalDemoState]);

  async function handleChangePreset(nextName: MemoryPresetName) {
    setErrorMsg(null);
    if (!isLive) {
      setPreset(PRESET_CONFIGS[nextName]);
      onNotify(`Preset auf ${nextName} (Demo / Mock-Modus) umgestellt`);
      return;
    }
    setLoading(true);
    try {
      const updated = await postBackendJson<MemoryPresetConfig>(apiBase, '/preset', {
        agent_id: actorAgentId.trim() || 'system_admin',
        preset_name: nextName,
      });
      setPreset(updated);
      onNotify(`Preset auf ${updated.name} umgestellt`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Preset-Wechsel fehlgeschlagen');
    } finally {
      setLoading(false);
    }
  }

  async function handleToggleQuantumFlag(
    flag:
      | 'use_low_rank_projection'
      | 'use_phasor_binding'
      | 'use_qubo_replay'
      | 'use_quantum_walk_reasoning'
      | 'use_sdr_margin_guard'
  ) {
    const nextValue = !quantumStatus.config[flag];
    setErrorMsg(null);
    if (!isLive) {
      setQuantumStatus((prev) => ({
        ...prev,
        low_rank_enabled: flag === 'use_low_rank_projection' ? nextValue : prev.low_rank_enabled,
        phasor_active: flag === 'use_phasor_binding' ? nextValue : prev.phasor_active,
        margin_guard:
          flag === 'use_sdr_margin_guard'
            ? { ...prev.margin_guard, enabled: nextValue }
            : prev.margin_guard,
        config: { ...prev.config, [flag]: nextValue },
      }));
      onNotify(`${flag} = ${String(nextValue)} (Demo)`);
      return;
    }
    setLoading(true);
    try {
      const updated = await postBackendJson<QuantumStatusPayload>(apiBase, '/api/quantum/config', {
        agent_id: actorAgentId.trim() || 'system_admin',
        [flag]: nextValue,
      });
      setQuantumStatus(updated);
      onNotify(`${flag} auf ${nextValue ? 'Aktiv' : 'Aus'} gesetzt`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Quantum-Konfiguration abgelehnt');
    } finally {
      setLoading(false);
    }
  }

  async function handleLoadBriefing() {
    setErrorMsg(null);
    setFormattedExport(null);
    if (!isLive) {
      setBriefingText(
        buildLocalBriefingText(state, preset.name, conflicts.length, hypotheses.length)
      );
      onNotify('Briefing (Demo-Sandbox) erzeugt');
      return;
    }
    setLoading(true);
    try {
      const text = await getBackendText(apiBase, '/api/briefing?max_chars=2400');
      setBriefingText(text);
      onNotify('Live-Briefing vom Server geladen');
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Briefing konnte nicht geladen werden');
    } finally {
      setLoading(false);
    }
  }

  async function handleFormattedExport() {
    setErrorMsg(null);
    setBriefingText(null);
    if (!isLive) {
      const localFmt = formatTriplesLocally(allLocalTriples, exportFormat);
      setFormattedExport(localFmt);
      onNotify(`Formatierter Export (${localFmt.format}) erstellt`);
      return;
    }
    setLoading(true);
    try {
      const data = await getBackendJson<FormattedMemoryExport>(
        apiBase,
        `/api/formatted-export?format=${encodeURIComponent(exportFormat)}&purpose=uniform_table`
      );
      setFormattedExport(data);
      onNotify(`Export (${data.format}): ${data.token_savings_vs_json_pct}% Token-Ersparnis`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Format-Export fehlgeschlagen');
    } finally {
      setLoading(false);
    }
  }

  async function handleDownloadObsidian() {
    setErrorMsg(null);
    const announce = (result: Awaited<ReturnType<typeof saveTextFile>>, origin: string) => {
      if (result.kind === 'failed') setErrorMsg(`Markdown-Export nicht gespeichert: ${result.error}`);
      else if (result.kind !== 'cancelled') onNotify(`Obsidian Markdown-Export ${origin} gespeichert (${result.name})`);
    };
    if (!isLive) {
      announce(await saveTextFile('synapse_knowledge.md', buildLocalMarkdownExport(state), 'text/markdown;charset=utf-8'), '(Demo)');
      return;
    }
    setLoading(true);
    try {
      const md = await getBackendText(apiBase, '/api/export/markdown');
      announce(await saveTextFile('synapse_knowledge.md', md, 'text/markdown;charset=utf-8'), 'vom Server');
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Markdown-Download fehlgeschlagen');
    } finally {
      setLoading(false);
    }
  }

  async function handleSyncObsidianVault() {
    setErrorMsg(null);
    if (!isLive) {
      setErrorMsg('Serverseitiger Vault-Sync ist nur im verbundenen Live-Modus verfügbar.');
      return;
    }
    setLoading(true);
    try {
      const res = await postBackendJson<{
        memory_dir?: string;
        notes_written?: number;
        notes_unchanged?: number;
        concepts_written?: number;
        imported_notes?: number;
        blocked_secrets?: number;
        stale_concepts_removed?: number;
      }>(apiBase, '/api/obsidian/sync', {
        agent_id: actorAgentId.trim() || 'system_admin',
        bidirectional: obsidianBidirectional,
        tenant_id: timelineTenant.trim() || 'default',
        project_id: timelineProject.trim() || 'default',
      });
      const updatedStatuses = await getBackendJson<BridgeStateSummaryRecord[]>(
        apiBase,
        '/api/bridges/status'
      ).catch(() => null);
      if (updatedStatuses) setBridgeStatuses(updatedStatuses);
      onNotify(
        `Obsidian-Vault synchronisiert (${res.notes_written ?? 0} geschrieben, ${res.notes_unchanged ?? 0} unverändert, ${res.imported_notes ?? 0} importiert)`
      );
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Obsidian-Vault-Sync fehlgeschlagen');
    } finally {
      setLoading(false);
    }
  }

  async function handleUpsertScopeAcl(params: {
    tenantId: string;
    projectId: string;
    targetAgentId: string;
    canRead: boolean;
    canWrite: boolean;
    canReadUsers: string[];
    canCrossProject: boolean;
    maxTrustBucket: TrustBucketName;
  }) {
    setErrorMsg(null);
    if (!isLive) {
      setErrorMsg('Scope-ACL-Änderungen sind nur im verbundenen Live-Modus verfügbar.');
      return;
    }
    setLoading(true);
    try {
      await putBackendJson<ScopeACLRecord>(apiBase, '/api/scopes/acls', {
        admin_agent_id: actorAgentId.trim() || 'system_admin',
        tenant_id: params.tenantId,
        project_id: params.projectId,
        target_agent_id: params.targetAgentId,
        can_read: params.canRead,
        can_write: params.canWrite,
        can_read_users: params.canReadUsers,
        can_cross_project: params.canCrossProject,
        max_trust_bucket: params.maxTrustBucket,
      });
      const updatedAcls = await getBackendJson<ScopeACLRecord[]>(apiBase, '/api/scopes/acls');
      setScopeAcls(updatedAcls);
      onNotify(`ScopeACL für ${params.targetAgentId} (${params.tenantId}/${params.projectId}) gespeichert`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'ScopeACL-Speicherung fehlgeschlagen');
    } finally {
      setLoading(false);
    }
  }

  async function handleSyncAgentMarkdown(params: {
    filePath: string;
    direction: BridgeDirection;
    maxChars: number;
    tenantId: string;
    projectId: string;
  }) {
    setErrorMsg(null);
    if (!isLive) {
      setErrorMsg('Serverseitiger Agent-Markdown-Sync ist nur im verbundenen Live-Modus verfügbar.');
      return;
    }
    setLoading(true);
    try {
      const res = await postBackendJson<BridgeSyncResultRecord>(
        apiBase,
        '/api/bridges/agent-md/sync',
        {
          agent_id: actorAgentId.trim() || 'system_admin',
          file_path: params.filePath,
          direction: params.direction,
          max_chars: params.maxChars,
          tenant_id: params.tenantId,
          project_id: params.projectId,
        }
      );
      setLastAgentMdSync(res);
      const [brRes, polRes] = await Promise.allSettled([
        getBackendJson<BridgeStateSummaryRecord[]>(apiBase, '/api/bridges/status'),
        getBackendJson<ProceduralPolicySummaryRecord[]>(apiBase, '/policies/procedural'),
      ]);
      if (brRes.status === 'fulfilled') setBridgeStatuses(brRes.value);
      if (polRes.status === 'fulfilled') setProceduralPolicies(polRes.value);
      onNotify(
        `Agent-MD gesynct (+${res.imported_count} Import, +${res.exported_count} Export, ${res.blocked_secrets} Secrets blockiert)`
      );
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Agent-Markdown-Sync fehlgeschlagen');
    } finally {
      setLoading(false);
    }
  }

  async function handleRunEval(suite: EvalSuiteName, seed: number) {
    setErrorMsg(null);
    if (!isLive) {
      const demoEval = buildLocalEvalReport(suite, seed);
      setEvalState(demoEval);
      onNotify(`Eval-Report (${suite}, seed=${seed}) im Demo-Modus angezeigt`);
      return;
    }
    setLoading(true);
    try {
      const res = await postBackendJson<EvalLatestResponse>(
        apiBase,
        '/api/eval/run',
        {
          agent_id: actorAgentId.trim() || 'system_admin',
          suite,
          seed,
        },
        30_000
      );
      setEvalState(res);
      onNotify(`Eval (${suite}): ${res.report?.passed ? 'PASSED' : 'FAILED'}`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Eval-Lauf fehlgeschlagen');
    } finally {
      setLoading(false);
    }
  }

  async function handleQueryTimeline() {
    setErrorMsg(null);
    const asOfEventIso = localInputToIsoUtc(asOfEventInput);
    const asOfWriteIso = localInputToIsoUtc(asOfWriteInput);
    if (!isLive) {
      const items = buildLocalTimelineEvents(state, startTsInput, endTsInput, locationFilter, {
        asOfEventIso,
        asOfWriteIso,
        includeHistory,
      });
      setTimelineEvents(items);
      onNotify(`Timeline: ${items.length} Episoden im Zeitfenster (Demo)`);
      return;
    }
    setLoading(true);
    try {
      const params = new URLSearchParams({
        start_ts: String(startTsInput),
        end_ts: String(endTsInput),
        limit: '25',
      });
      if (locationFilter.trim()) {
        params.set('location', locationFilter.trim());
      }
      if (asOfEventIso) {
        params.set('as_of_event_iso', asOfEventIso);
      }
      if (asOfWriteIso) {
        params.set('as_of_write_iso', asOfWriteIso);
      }
      if (includeHistory) {
        params.set('include_history', 'true');
      }
      if (timelineTenant.trim() && timelineTenant.trim() !== 'default') {
        params.set('tenant_id', timelineTenant.trim());
      }
      if (timelineProject.trim() && timelineProject.trim() !== 'default') {
        params.set('project_id', timelineProject.trim());
      }
      if (
        (timelineTenant.trim() && timelineTenant.trim() !== 'default') ||
        (timelineProject.trim() && timelineProject.trim() !== 'default')
      ) {
        params.set('agent_id', actorAgentId.trim() || 'system_admin');
      }
      const items = await getBackendJson<TemporalEventRecord[]>(
        apiBase,
        `/api/timeline?${params.toString()}`
      );
      setTimelineEvents(items);
      onNotify(`Timeline geladen (${items.length} Ereignisse)`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Timeline-Abruf fehlgeschlagen');
    } finally {
      setLoading(false);
    }
  }

  async function handleMultiHopReason() {
    setErrorMsg(null);
    if (!isLive) {
      const res = runLocalMultiHopReason(reasonQuery, maxHops, 0.25, useQuantumWalk);
      setReasonResult(res);
      onNotify(`Graph-Suche (Demo): ${res.paths.length} Kausalpfade gefunden`);
      return;
    }
    setLoading(true);
    try {
      const syms = reasonSymbols
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean);
      const data = await postBackendJson<MultiHopReasoningResult>(apiBase, '/api/reason', {
        query_text: reasonQuery.trim() || null,
        symbols: syms.length > 0 ? syms : null,
        max_hops: maxHops,
        min_edge_weight: 0.25,
        max_paths: 10,
        use_quantum_walk: useQuantumWalk,
        evolution_time: 1.5,
      });
      setReasonResult(data);
      onNotify(`Multi-Hop-Reasoning: ${data.paths.length} Pfade`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Multi-Hop-Reasoning fehlgeschlagen');
    } finally {
      setLoading(false);
    }
  }

  async function handleResolveConflict(conflictId: string, decision: ConflictResolutionDecision) {
    setErrorMsg(null);
    if (!isLive) {
      setConflicts((prev) => prev.filter((c) => c.conflict_id !== conflictId));
      onNotify(`Konflikt ${conflictId} lokal aufgelöst (${decision})`);
      return;
    }
    setLoading(true);
    try {
      await postBackendJson<ConflictResolutionResult>(apiBase, '/api/conflicts/resolve', {
        agent_id: actorAgentId.trim() || 'system_admin',
        conflict_id: conflictId,
        decision,
      });
      setConflicts((prev) => prev.filter((c) => c.conflict_id !== conflictId));
      onNotify(`Konflikt ${conflictId}: ${decision}`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Konfliktauflösung abgelehnt');
    } finally {
      setLoading(false);
    }
  }

  async function handleReviewHypothesis(tripleId: string, approve: boolean) {
    setErrorMsg(null);
    if (!isLive) {
      setHypotheses((prev) => prev.filter((h) => h.triple_id !== tripleId));
      onNotify(
        approve
          ? `Hypothese ${tripleId} freigegeben (Demo)`
          : `Hypothese ${tripleId} verworfen (Demo)`
      );
      return;
    }
    setLoading(true);
    try {
      await postBackendJson(
        apiBase,
        `/api/hypotheses/${encodeURIComponent(tripleId)}/review`,
        {
          agent_id: actorAgentId.trim() || 'system_admin',
          approve,
        }
      );
      setHypotheses((prev) => prev.filter((h) => h.triple_id !== tripleId));
      onNotify(
        approve ? `Hypothese ${tripleId} freigegeben` : `Hypothese ${tripleId} abgelehnt`
      );
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Hypothesen-Prüfung fehlgeschlagen');
    } finally {
      setLoading(false);
    }
  }

  const loadingPhase = useBusyPhase(loading);

  return (
    <div className="flex flex-col gap-4" data-testid="cognitive-observatory-panel">
      {!isLive && (
        <div
          role="status"
          className="px-3 py-2 rounded-md bg-probable-container/30 border border-probable text-caption font-mono text-probable"
        >
          Demo / Mock-Modus: Angezeigte Kognitions-, Konflikt- und Quantum-Telemetrie stammt aus dem isolierten Browser-Mock-Adapter (keine Persistenz in SQLite).
        </div>
      )}
      {/* 1. Header: Briefing, Preset & Export */}
      <section
        aria-label="Kognitive Steuerung, Preset und Export"
        className="bg-surface-container-low border border-outline-variant rounded-lg p-4 flex flex-col gap-3"
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <SlidersHorizontal className="w-4 h-4 text-primary" aria-hidden="true" />
            <label htmlFor="memory-preset-select" className="text-label font-medium text-on-surface">
              Memory-Preset:
            </label>
            <select
              id="memory-preset-select"
              value={preset.name}
              onChange={(e) => void handleChangePreset(e.target.value as MemoryPresetName)}
              className="bg-surface border border-outline-variant rounded-md px-3 py-1 font-mono text-caption text-on-surface focus:border-primary focus:outline-none"
            >
              {(Object.keys(PRESET_LABELS) as MemoryPresetName[]).map((key) => (
                <option key={key} value={key}>
                  {PRESET_LABELS[key]}
                </option>
              ))}
            </select>
            <span className="font-mono text-caption px-2 py-1 rounded-md bg-surface border border-outline-variant text-on-surface-variant tabular-nums">
              History: {preset.keep_invalidated_history ? 'Bi-Temporal' : 'Soft-Delete'} · t½={preset.recency_half_life_hours}h
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => void handleLoadBriefing()}
              disabled={loading}
              className="inline-flex items-center gap-2 px-3 py-1 rounded-md bg-surface border border-outline-variant text-label text-on-surface hover:border-primary disabled:opacity-50"
            >
              <FileText className="w-3.5 h-3.5 text-primary" aria-hidden="true" />
              <span>Live-Briefing</span>
            </button>

            <div className="inline-flex items-center gap-1">
              <label htmlFor="export-format-select" className="sr-only">
                Export-Format wählen
              </label>
              <select
                id="export-format-select"
                value={exportFormat}
                onChange={(e) => setExportFormat(e.target.value as OutputFormatMode)}
                className="bg-surface border border-outline-variant rounded-md px-2 py-1 font-mono text-caption text-on-surface"
              >
                <option value="auto">auto</option>
                <option value="markdown">markdown</option>
                <option value="yaml">yaml</option>
                <option value="json">json</option>
                <option value="toon">toon</option>
              </select>
              <button
                type="button"
                onClick={() => void handleFormattedExport()}
                disabled={loading}
                className="inline-flex items-center gap-2 px-3 py-1 rounded-md bg-surface border border-outline-variant text-label text-on-surface hover:border-primary disabled:opacity-50"
              >
                <Sparkles className="w-3.5 h-3.5 text-primary" aria-hidden="true" />
                <span>Token-Export</span>
              </button>
            </div>

            <button
              type="button"
              onClick={() => void handleDownloadObsidian()}
              disabled={loading}
              className="inline-flex items-center gap-2 px-3 py-1 rounded-md bg-surface border border-outline-variant text-label text-on-surface hover:border-primary disabled:opacity-50"
            >
              <Download className="w-3.5 h-3.5 text-primary" aria-hidden="true" />
              <span>Obsidian .md</span>
            </button>

            <button
              type="button"
              onClick={() => void handleSyncObsidianVault()}
              disabled={loading || !isLive}
              title={isLive ? 'Server-Sync nach SYNAPSE_VAULT_DIR/00_Synapse_Memory/' : 'Nur im Live-Modus verfügbar'}
              className="inline-flex items-center gap-2 px-3 py-1 rounded-md bg-primary text-on-primary text-label font-medium hover:bg-on-primary-container disabled:opacity-50"
            >
              <UploadCloud className="w-3.5 h-3.5" aria-hidden="true" />
              <span>Vault syncen</span>
            </button>
          </div>
        </div>

        {/* v5.0 Runtime Math & Encoder Controls */}
        <div className="flex flex-wrap items-center gap-2 pt-1 border-t border-outline-variant/60 font-mono text-caption text-on-surface-variant">
          <span className="px-2 py-1 rounded-sm bg-surface border border-outline-variant">
            Semantik: {quantumStatus.semantic_backend}
          </span>
          <button
            type="button"
            disabled={loading}
            onClick={() => void handleToggleQuantumFlag('use_low_rank_projection')}
            className={`px-2 py-1 rounded-sm border tabular-nums ${
              quantumStatus.config.use_low_rank_projection
                ? 'bg-primary-container border-primary text-on-primary-container'
                : 'bg-surface border-outline-variant text-on-surface-variant hover:border-primary'
            }`}
          >
            Low-Rank: {quantumStatus.low_rank_enabled ? `Aktiv (${quantumStatus.low_rank_compression_ratio.toFixed(1)}x)` : 'Aus'}
          </button>
          <TermHint term="Low-Rank" />
          <button
            type="button"
            disabled={loading}
            onClick={() => void handleToggleQuantumFlag('use_phasor_binding')}
            className={`px-2 py-1 rounded-sm border ${
              quantumStatus.config.use_phasor_binding
                ? 'bg-primary-container border-primary text-on-primary-container'
                : 'bg-surface border-outline-variant text-on-surface-variant hover:border-primary'
            }`}
          >
            Phasor: {quantumStatus.phasor_active ? `Aktiv (${quantumStatus.phasor_dim}d)` : 'Aus'}
          </button>
          <TermHint term="Phasor" />
          <button
            type="button"
            disabled={loading}
            onClick={() => void handleToggleQuantumFlag('use_qubo_replay')}
            className={`px-2 py-1 rounded-sm border ${
              quantumStatus.config.use_qubo_replay
                ? 'bg-primary-container border-primary text-on-primary-container'
                : 'bg-surface border-outline-variant text-on-surface-variant hover:border-primary'
            }`}
          >
            QUBO-Replay: {quantumStatus.config.use_qubo_replay ? 'Aktiv' : 'Aus'}
          </button>
          <TermHint term="QUBO" />
          <button
            type="button"
            disabled={loading}
            onClick={() => void handleToggleQuantumFlag('use_quantum_walk_reasoning')}
            className={`px-2 py-1 rounded-sm border ${
              quantumStatus.config.use_quantum_walk_reasoning
                ? 'bg-primary-container border-primary text-on-primary-container'
                : 'bg-surface border-outline-variant text-on-surface-variant hover:border-primary'
            }`}
          >
            Q-Walk: {quantumStatus.config.use_quantum_walk_reasoning ? 'Aktiv' : 'Aus'}
          </button>
          <button
            type="button"
            disabled={loading}
            onClick={() => void handleToggleQuantumFlag('use_sdr_margin_guard')}
            className={`px-2 py-1 rounded-sm border ${
              quantumStatus.config.use_sdr_margin_guard
                ? 'bg-primary-container border-primary text-on-primary-container'
                : 'bg-surface border-outline-variant text-on-surface-variant hover:border-primary'
            }`}
          >
            MarginGuard: {quantumStatus.margin_guard.enabled ? (quantumStatus.margin_guard.ready ? 'Bereit' : 'Lernt') : 'Aus'}
          </button>
          <TermHint term="MarginGuard" />
          <span className="px-2 py-1 rounded-sm bg-surface border border-outline-variant inline-flex items-center">
            Hash: {quantumStatus.config.hash_algorithm}
            <TermHint term="TOON" />
          </span>
        </div>

        {/* Status / Loading / Error Banners */}
        {/* Unter 100 ms nichts, bis 1 s nur der Kreisel, danach mit Text. */}
        {loadingPhase !== 'idle' && loadingPhase !== 'quiet' && (
          <div
            role="status"
            className="flex items-center gap-2 text-caption font-mono text-primary bg-primary-container/50 border border-primary rounded-md px-3 py-1"
          >
            <Spinner />
            <span className={loadingPhase === 'long' ? '' : 'sr-only'}>Synchronisiere kognitive Endpunkte …</span>
          </div>
        )}
        {errorMsg && (
          <div
            role="alert"
            className="flex items-center justify-between gap-2 text-caption font-mono bg-quarantined-container border border-quarantined text-on-quarantined-container rounded-md px-3 py-1"
          >
            <span>Fehler: {errorMsg}</span>
            <button
              type="button"
              onClick={() => setErrorMsg(null)}
              className="underline"
            >
              Schließen
            </button>
          </div>
        )}

        {/* Collapsible Output Preview (Briefing or Formatted Token Export) */}
        {briefingText && (
          <div className="bg-surface border border-outline-variant rounded-md p-3 flex flex-col gap-2">
            <div className="flex items-center justify-between">
              <span className="font-mono text-caption text-primary font-semibold">
                Agenten-Briefing ({briefingText.length} Zeichen)
              </span>
              <button
                type="button"
                onClick={() => setBriefingText(null)}
                className="text-label text-on-surface-variant hover:text-on-surface"
              >
                Ausblenden
              </button>
            </div>
            <pre className="font-mono text-caption text-on-surface whitespace-pre-wrap leading-relaxed max-h-40 overflow-y-auto">
              {briefingText}
            </pre>
          </div>
        )}

        {formattedExport && (
          <div className="bg-surface border border-outline-variant rounded-md p-3 flex flex-col gap-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 font-mono text-caption">
                <span className="text-primary font-semibold">
                  Format: {formattedExport.format.toUpperCase()}
                </span>
                <span className="text-on-surface-variant tabular-nums">
                  {formattedExport.tokens} Tokens (JSON: {formattedExport.json_baseline_tokens})
                </span>
                <span className="px-2 py-1 rounded-sm bg-verified-container border border-verified text-on-verified-container tabular-nums">
                  Ersparnis: {formattedExport.token_savings_vs_json_pct}%
                </span>
              </div>
              <button
                type="button"
                onClick={() => setFormattedExport(null)}
                className="text-label text-on-surface-variant hover:text-on-surface"
              >
                Ausblenden
              </button>
            </div>
            <pre className="font-mono text-caption text-on-surface whitespace-pre-wrap leading-relaxed max-h-40 overflow-y-auto">
              {formattedExport.content}
            </pre>
          </div>
        )}
      </section>

      {/* Navigation Tabs */}
      <div
        ref={cogTabListRef}
        role="tablist"
        aria-label="Kognitive Module"
        className="relative flex flex-wrap items-center gap-1 border-b border-outline-variant pb-1"
      >
        {(
          [
            { id: 'timeline' as CognitiveTab, label: 'Zeitachse (Timeline)', icon: Clock, badge: timelineEvents.length },
            { id: 'reason' as CognitiveTab, label: 'Graph-Herleitung', icon: GitBranch, badge: reasonResult.paths.length },
            { id: 'conflicts' as CognitiveTab, label: 'Konfliktlöser', icon: Scale, badge: conflicts.length },
            { id: 'hypotheses' as CognitiveTab, label: 'Schlaf-Hypothesen', icon: Sparkles, badge: hypotheses.length },
            { id: 'scopes' as CognitiveTab, label: 'Scopes & Partitionen', icon: Lock, badge: scopeAcls.length },
            { id: 'bridges' as CognitiveTab, label: 'Bridges & Routinen', icon: Workflow, badge: bridgeStatuses.length + proceduralPolicies.length },
            { id: 'eval' as CognitiveTab, label: 'Eval & Gates', icon: Gauge, badge: evalState?.report?.passed ? 1 : 0 },
            { id: 'audit' as CognitiveTab, label: 'Audit-Log', icon: ShieldCheck, badge: auditEntries.length },
          ] as const
        ).map((tab, idx, arr) => {
          const Icon = tab.icon;
          const active = activeTab === tab.id;
          return (
            <button
              key={tab.id}
              ref={(el) => {
                cogTabRefs.current[idx] = el;
              }}
              id={`cog-tab-${tab.id}`}
              type="button"
              role="tab"
              tabIndex={active ? 0 : -1}
              aria-selected={active}
              aria-controls={`cog-panel-${tab.id}`}
              onClick={() => setActiveTab(tab.id)}
              onKeyDown={(e) => {
                let nextIdx = -1;
                if (e.key === 'ArrowRight') nextIdx = (idx + 1) % arr.length;
                else if (e.key === 'ArrowLeft') nextIdx = (idx - 1 + arr.length) % arr.length;
                else if (e.key === 'Home') nextIdx = 0;
                else if (e.key === 'End') nextIdx = arr.length - 1;
                if (nextIdx >= 0) {
                  e.preventDefault();
                  setActiveTab(arr[nextIdx].id);
                  cogTabRefs.current[nextIdx]?.focus();
                }
              }}
              className={tabClass(active)}
            >
              <Icon className={`w-3.5 h-3.5 ${active ? 'text-primary' : ''}`} aria-hidden="true" />
              <span>{tab.label}</span>
              <span
                className={`font-mono text-caption px-2 rounded-sm tabular-nums ${
                  active ? 'bg-primary-container text-on-primary-container' : 'bg-surface text-on-surface-variant'
                }`}
              >
                {tab.badge}
              </span>
            </button>
          );
        })}
        <TabUnderline listRef={cogTabListRef} activeKey={activeTab} />
      </div>

      {/* Inhalt des gewählten Moduls blendet über (120 ms), ohne zu schieben. */}
      <div className="relative">
        <TabFade activeKey={activeTab} className="flex flex-col gap-4">
          {/* 2. Timeline Tab */}
          {activeTab === 'timeline' && (
            <section
              id="cog-panel-timeline"
              role="tabpanel"
              aria-labelledby="cog-tab-timeline"
              className="bg-surface-container-low border border-outline-variant rounded-lg p-4 flex flex-col gap-3"
            >
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-label text-on-surface-variant mr-1">Schnellfilter:</span>
                {[
                  { label: 'Letzte Stunde', fn: () => { const n = Math.floor(Date.now() / 1000); setStartTsInput(n - 3600); setEndTsInput(n + 300); } },
                  { label: 'Heute', fn: () => { const d = new Date(); d.setHours(0, 0, 0, 0); setStartTsInput(Math.floor(d.getTime() / 1000)); setEndTsInput(Math.floor(Date.now() / 1000) + 3600); } },
                  { label: '7 Tage', fn: () => { const n = Math.floor(Date.now() / 1000); setStartTsInput(n - 7 * 86400); setEndTsInput(n + 3600); } },
                  { label: 'Alles', fn: () => { setStartTsInput(0); setEndTsInput(Math.floor(Date.now() / 1000) + 86400); } },
                ].map((p) => (
                  <button
                    key={p.label}
                    type="button"
                    onClick={p.fn}
                    className="px-2 py-1 rounded-sm bg-surface border border-outline-variant text-label text-on-surface-variant hover:text-on-surface hover:border-primary"
                  >
                    {p.label}
                  </button>
                ))}
              </div>

              <div className="flex flex-wrap items-end gap-3">
                <div className="flex flex-col gap-1">
                  <label htmlFor="tl-start-ts" className="text-label text-on-surface-variant">
                    Von (Datum &amp; Uhrzeit)
                  </label>
                  <input
                    id="tl-start-ts"
                    type="datetime-local"
                    value={epochSecToLocalInput(startTsInput)}
                    onChange={(e) => setStartTsInput(localInputToEpochSec(e.target.value))}
                    className="bg-surface border border-outline-variant rounded-md px-3 py-1 font-mono text-caption text-on-surface"
                  />
                </div>
                <div className="flex flex-col gap-1">
                  <label htmlFor="tl-end-ts" className="text-label text-on-surface-variant">
                    Bis (Datum &amp; Uhrzeit)
                  </label>
                  <input
                    id="tl-end-ts"
                    type="datetime-local"
                    value={epochSecToLocalInput(endTsInput)}
                    onChange={(e) => setEndTsInput(localInputToEpochSec(e.target.value))}
                    className="bg-surface border border-outline-variant rounded-md px-3 py-1 font-mono text-caption text-on-surface"
                  />
                </div>
                <div className="flex flex-col gap-1 flex-1 min-w-[160px]">
                  <label htmlFor="tl-location" className="text-label text-on-surface-variant">
                    Ort / Datacenter (optional)
                  </label>
                  <input
                    id="tl-location"
                    type="text"
                    value={locationFilter}
                    onChange={(e) => setLocationFilter(e.target.value)}
                    placeholder="z.B. datacenter_b2"
                    className="bg-surface border border-outline-variant rounded-md px-3 py-1 font-mono text-caption text-on-surface"
                  />
                </div>
                <button
                  type="button"
                  onClick={() => void handleQueryTimeline()}
                  className="px-3 py-1 rounded-md bg-primary text-on-primary text-label font-medium hover:bg-on-primary-container"
                >
                  Zeitfenster abrufen
                </button>
              </div>

              <div className="flex flex-wrap items-end gap-3 pt-1 border-t border-outline-variant/60">
                <div className="flex flex-col gap-1">
                  <label htmlFor="tl-as-of-event" className="text-label text-on-surface-variant">
                    Event-Time (as_of_event_iso)
                  </label>
                  <input
                    id="tl-as-of-event"
                    type="datetime-local"
                    value={asOfEventInput}
                    onChange={(e) => setAsOfEventInput(e.target.value)}
                    className="bg-surface border border-outline-variant rounded-md px-3 py-1 font-mono text-caption text-on-surface"
                  />
                </div>
                <div className="flex flex-col gap-1">
                  <label htmlFor="tl-as-of-write" className="text-label text-on-surface-variant">
                    Write-Time (as_of_write_iso)
                  </label>
                  <input
                    id="tl-as-of-write"
                    type="datetime-local"
                    value={asOfWriteInput}
                    onChange={(e) => setAsOfWriteInput(e.target.value)}
                    className="bg-surface border border-outline-variant rounded-md px-3 py-1 font-mono text-caption text-on-surface"
                  />
                </div>
                <div className="flex flex-col gap-1 w-28">
                  <label htmlFor="tl-tenant" className="text-label text-on-surface-variant">
                    tenant_id
                  </label>
                  <input
                    id="tl-tenant"
                    type="text"
                    value={timelineTenant}
                    onChange={(e) => setTimelineTenant(e.target.value)}
                    className="bg-surface border border-outline-variant rounded-md px-2 py-1 font-mono text-caption text-on-surface"
                  />
                </div>
                <div className="flex flex-col gap-1 w-28">
                  <label htmlFor="tl-project" className="text-label text-on-surface-variant">
                    project_id
                  </label>
                  <input
                    id="tl-project"
                    type="text"
                    value={timelineProject}
                    onChange={(e) => setTimelineProject(e.target.value)}
                    className="bg-surface border border-outline-variant rounded-md px-2 py-1 font-mono text-caption text-on-surface"
                  />
                </div>
                <label className="inline-flex items-center gap-2 px-3 py-1 rounded-md bg-surface border border-outline-variant text-caption font-mono text-on-surface select-none">
                  <input
                    type="checkbox"
                    checked={includeHistory}
                    onChange={(e) => setIncludeHistory(e.target.checked)}
                    className="accent-primary"
                  />
                  <span>Historie (superseded)</span>
                </label>
                {(asOfEventInput || asOfWriteInput) && (
                  <button
                    type="button"
                    onClick={() => {
                      setAsOfEventInput('');
                      setAsOfWriteInput('');
                    }}
                    className="px-2 py-1 rounded-sm bg-surface border border-outline-variant text-label text-on-surface-variant hover:text-on-surface"
                  >
                    Time-Travel zurücksetzen
                  </button>
                )}
              </div>

              {timelineEvents.length === 0 ? (
                <p className="text-label text-on-surface-variant py-6 text-center bg-surface rounded-md border border-outline-variant">
                  Keine aktiven Episoden im ausgewählten Zeitfenster gefunden.
                </p>
              ) : (
                <div className="flex flex-col gap-2">
                  {timelineEvents.map((ev) => (
                    <article
                      key={ev.episode_id}
                      className="bg-surface border border-outline-variant rounded-md p-3 flex flex-col gap-2"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2 font-mono text-caption">
                          <span className="text-primary font-semibold">{ev.episode_id}</span>
                          <span className="text-on-surface-variant tabular-nums">
                            {new Date(ev.event_timestamp * 1000).toISOString().replace('T', ' ').slice(0, 19)} UTC
                          </span>
                          {ev.location && (
                            <span className="px-2 py-1 rounded-sm bg-surface-container border border-outline-variant text-on-surface-variant">
                              @{ev.location}
                            </span>
                          )}
                        </div>
                        <span
                          className={`font-mono text-caption px-2 py-1 rounded-sm border ${
                            TRUST_BADGE_CLASS[ev.trust_bucket]
                          }`}
                        >
                          {ev.trust_bucket}
                        </span>
                      </div>
                      <p className="text-label text-on-surface">{ev.summary ?? 'Keine Zusammenfassung'}</p>
                      {ev.triples.length > 0 && (
                        <div className="flex flex-wrap gap-2">
                          {ev.triples.map((t, i) => (
                            <span
                              key={i}
                              className="font-mono text-caption px-2 py-1 rounded-sm bg-surface-container-low border border-outline-variant text-on-surface-variant"
                            >
                              {t.subject} · {t.predicate} → {t.object}
                            </span>
                          ))}
                        </div>
                      )}
                      {(ev.temporal_triples?.length ?? 0) > 0 && (
                        <div className="flex flex-wrap gap-2">
                          {ev.temporal_triples?.map((tt) => (
                            <span
                              key={tt.triple_id}
                              className={`font-mono text-caption px-2 py-1 rounded-sm border tabular-nums ${
                                tt.status === 'active'
                                  ? 'bg-verified-container/40 border-verified/60 text-on-verified-container'
                                  : 'bg-probable-container/40 border-probable/60 text-on-probable-container'
                              }`}
                            >
                              [{tt.status}] {tt.valid_from_iso.slice(0, 19)} →{' '}
                              {tt.valid_to_iso ? tt.valid_to_iso.slice(0, 19) : 'jetzt'}
                              {tt.superseded_at_iso ? ` (ersetzt ${tt.superseded_at_iso.slice(0, 10)})` : ''}
                            </span>
                          ))}
                        </div>
                      )}
                      <div className="font-mono text-caption text-on-surface-variant">
                        Sequenzkette: {ev.sequence_chain.join(' → ')}
                      </div>
                    </article>
                  ))}
                </div>
              )}
            </section>
          )}

          {/* 3. Graph Reasoning Tab */}
          {activeTab === 'reason' && (
            <section
              id="cog-panel-reason"
              role="tabpanel"
              aria-labelledby="cog-tab-reason"
              aria-label="Multi-Hop Graph Reasoning"
              className="bg-surface-container-low border border-outline-variant rounded-lg p-4 flex flex-col gap-3"
            >
              <div className="flex flex-wrap items-end gap-3">
                <div className="flex flex-col gap-1 flex-1 min-w-[200px]">
                  <label htmlFor="reason-query-input" className="text-label text-on-surface-variant">
                    Anfrage / Startkonzept
                  </label>
                  <input
                    id="reason-query-input"
                    type="text"
                    value={reasonQuery}
                    onChange={(e) => setReasonQuery(e.target.value)}
                    placeholder="z.B. Firmware-Update"
                    className="bg-surface border border-outline-variant rounded-md px-3 py-1 text-label text-on-surface"
                  />
                </div>
                <div className="flex flex-col gap-1 min-w-[160px]">
                  <label htmlFor="reason-symbols-input" className="text-label text-on-surface-variant">
                    Symbole (Komma-getrennt)
                  </label>
                  <input
                    id="reason-symbols-input"
                    type="text"
                    value={reasonSymbols}
                    onChange={(e) => setReasonSymbols(e.target.value)}
                    placeholder="service:gateway, port:8443"
                    className="bg-surface border border-outline-variant rounded-md px-3 py-1 font-mono text-caption text-on-surface"
                  />
                </div>
                <div className="flex flex-col gap-1 w-24">
                  <label htmlFor="reason-hops-select" className="text-label text-on-surface-variant">
                    max_hops
                  </label>
                  <select
                    id="reason-hops-select"
                    value={maxHops}
                    onChange={(e) => setMaxHops(Number(e.target.value))}
                    className="bg-surface border border-outline-variant rounded-md px-2 py-1 font-mono text-caption text-on-surface"
                  >
                    {[1, 2, 3, 4, 5].map((h) => (
                      <option key={h} value={h}>
                        {h} Hops
                      </option>
                    ))}
                  </select>
                </div>
                <label className="inline-flex items-center gap-2 px-3 py-1 rounded-md bg-surface border border-outline-variant text-label text-on-surface select-none">
                  <input
                    type="checkbox"
                    checked={useQuantumWalk}
                    onChange={(e) => setUseQuantumWalk(e.target.checked)}
                    className="accent-primary"
                  />
                  <span className="font-mono">Quantum Walk</span>
                </label>
                <button
                  type="button"
                  onClick={() => void handleMultiHopReason()}
                  className="px-3 py-1 rounded-md bg-primary text-on-primary text-label font-medium hover:bg-on-primary-container"
                >
                  Pfade berechnen
                </button>
              </div>

              {useQuantumWalk && (reasonResult.quantum_walk_discoveries?.length ?? 0) > 0 && (
                <div className="bg-surface border border-outline-variant rounded-md p-3 flex flex-col gap-2">
                  <span className="font-mono text-caption font-semibold text-primary">
                    Quantum-Walk-Interferenz (Hubs &amp; verdeckte Nachbarn, quarantaenisierte Knoten gesperrt)
                  </span>
                  <div className="flex flex-wrap gap-2">
                    {reasonResult.quantum_walk_discoveries?.map((hit) => (
                      <span
                        key={hit.node_id}
                        className="font-mono text-caption px-2 py-1 rounded-sm bg-primary-container/60 border border-primary/40 text-on-surface tabular-nums"
                      >
                        {hit.label} · p={(hit.probability * 100).toFixed(1)}%
                      </span>
                    ))}
                  </div>
                </div>
              )}

              {reasonResult.paths.length === 0 ? (
                <p className="text-label text-on-surface-variant py-6 text-center bg-surface rounded-md border border-outline-variant">
                  Keine Kausalpfade für diese Anfrage gefunden.
                </p>
              ) : (
                <div className="flex flex-col gap-2">
                  {reasonResult.paths.map((p, idx) => (
                    <article
                      key={`${idx}_${p.readable_chain}`}
                      className="bg-surface border border-outline-variant rounded-md p-3 flex flex-col gap-2"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-mono text-caption text-on-surface-variant tabular-nums">
                          {p.hops} Hop{p.hops > 1 ? 's' : ''} · Path-Score: {p.path_score.toFixed(3)}
                        </span>
                        <div className="flex items-center gap-2">
                          {p.min_trust_bucket === 'UNVERIFIED_CHAT' && (
                            <span className="inline-flex items-center gap-1 font-mono text-caption px-2 py-1 rounded-sm bg-probable-container border border-probable text-on-probable-container">
                              <AlertTriangle className="w-3 h-3" aria-hidden="true" />
                              <span>Warnung: schwächste Kante UNVERIFIED_CHAT</span>
                            </span>
                          )}
                          <span
                            className={`font-mono text-caption px-2 py-1 rounded-sm border ${
                              TRUST_BADGE_CLASS[p.min_trust_bucket]
                            }`}
                          >
                            min_trust: {p.min_trust_bucket}
                          </span>
                        </div>
                      </div>
                      <p className="font-mono text-caption text-primary break-words">
                        {p.readable_chain || p.chain_text || p.node_labels.join(' → ')}
                      </p>
                    </article>
                  ))}
                </div>
              )}
            </section>
          )}

          {/* 4. Conflict Resolver Tab */}
          {activeTab === 'conflicts' && (
            <section
              id="cog-panel-conflicts"
              role="tabpanel"
              aria-labelledby="cog-tab-conflicts"
              aria-label="Human-in-the-Loop Konfliktauflösung"
              className="bg-surface-container-low border border-outline-variant rounded-lg p-4 flex flex-col gap-3"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <label htmlFor="conflict-actor-input" className="text-label text-on-surface-variant">
                    Freigabe-Agent:
                  </label>
                  <input
                    id="conflict-actor-input"
                    type="text"
                    value={actorAgentId}
                    onChange={(e) => setActorAgentId(e.target.value)}
                    className="w-40 bg-surface border border-outline-variant rounded-md px-2 py-1 font-mono text-caption text-on-surface"
                  />
                </div>
                <button
                  type="button"
                  onClick={() => void handleRefreshQueues()}
                  className="inline-flex items-center gap-1 px-3 py-1 rounded-md bg-surface border border-outline-variant text-label text-on-surface hover:border-primary"
                >
                  <RefreshCw className="w-3 h-3 text-primary" aria-hidden="true" />
                  <span>Konflikte aktualisieren</span>
                </button>
              </div>

              {conflicts.length === 0 ? (
                <p className="text-label text-verified py-6 text-center bg-surface rounded-md border border-outline-variant">
                  Keine offenen Widersprüche vorhanden. Alle Speicherpfade sind konsistent.
                </p>
              ) : (
                <div className="flex flex-col gap-3">
                  {conflicts.map((c) => (
                    <article
                      key={c.conflict_id}
                      className="bg-surface border border-outline-variant rounded-lg p-3 flex flex-col gap-3"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-mono text-caption font-semibold text-probable">
                          {c.conflict_id} · {c.conflict_reason}
                        </span>
                        <span className="font-mono text-caption px-2 py-1 rounded-sm bg-probable-container border border-probable text-on-probable-container">
                          {c.resolution_state}
                        </span>
                      </div>

                      <div className="grid grid-cols-1 @lg:grid-cols-2 gap-3">
                        {/* Bestehende Spur */}
                        <div className="bg-surface-container-low border border-outline-variant rounded-md p-3 flex flex-col gap-2">
                          <div className="flex items-center justify-between gap-2">
                            <span className="text-label font-semibold text-on-surface">
                              Bestehende Spur ({c.existing_target_id || 'unbekannt'})
                            </span>
                            {c.existing_trust_bucket && (
                              <span
                                className={`font-mono text-caption px-2 py-1 rounded-sm border ${
                                  TRUST_BADGE_CLASS[c.existing_trust_bucket]
                                }`}
                              >
                                {c.existing_trust_bucket}
                              </span>
                            )}
                          </div>
                          <p className="text-label text-on-surface-variant">
                            {c.existing_summary ?? 'Keine Beschreibung'}
                          </p>
                          <div className="flex flex-wrap gap-1">
                            {(c.existing_triples ?? []).map((t, i) => (
                              <span
                                key={i}
                                className="font-mono text-caption px-2 py-1 rounded-sm bg-verified-container border border-verified text-on-verified-container"
                              >
                                {t.subject}.{t.predicate} = {t.object}
                              </span>
                            ))}
                          </div>
                        </div>

                        {/* Challenger */}
                        <div className="bg-surface-container-low border border-outline-variant rounded-md p-3 flex flex-col gap-2">
                          <div className="flex items-center justify-between gap-2">
                            <span className="text-label font-semibold text-on-surface">
                              Challenger ({c.new_episode_id || 'unbekannt'})
                            </span>
                            <span
                              className={`font-mono text-caption px-2 py-1 rounded-sm border ${
                                TRUST_BADGE_CLASS[c.new_trust_bucket]
                              }`}
                            >
                              {c.new_trust_bucket}
                            </span>
                          </div>
                          <p className="text-label text-on-surface-variant">
                            {c.new_summary ?? 'Keine Beschreibung'}
                          </p>
                          <div className="flex flex-wrap gap-1">
                            {(c.new_triples ?? []).map((t, i) => (
                              <span
                                key={i}
                                className="font-mono text-caption px-2 py-1 rounded-sm bg-quarantined-container border border-quarantined text-on-quarantined-container"
                              >
                                {t.subject}.{t.predicate} = {t.object}
                              </span>
                            ))}
                          </div>
                        </div>
                      </div>

                      <div className="flex flex-wrap items-center gap-2 pt-1">
                        <button
                          type="button"
                          onClick={() =>
                            void handleResolveConflict(c.conflict_id, 'keep_existing_quarantine_new')
                          }
                          className="px-3 py-1 rounded-md bg-surface-container-high border border-outline text-label text-on-surface hover:border-primary"
                        >
                          Bestehende behalten
                        </button>
                        <button
                          type="button"
                          onClick={() =>
                            void handleResolveConflict(c.conflict_id, 'accept_new_reconsolidate')
                          }
                          className="px-3 py-1 rounded-md bg-primary text-on-primary text-label font-medium hover:bg-on-primary-container"
                        >
                          Neu rekonsolidieren
                        </button>
                        <button
                          type="button"
                          onClick={() =>
                            void handleResolveConflict(c.conflict_id, 'keep_both_separate')
                          }
                          className="px-3 py-1 rounded-md bg-surface border border-outline-variant text-label text-on-surface-variant hover:text-on-surface"
                        >
                          Beide getrennt behalten
                        </button>
                      </div>
                    </article>
                  ))}
                </div>
              )}
            </section>
          )}

          {/* 5. Sleep Hypotheses Tab */}
          {activeTab === 'hypotheses' && (
            <section
              id="cog-panel-hypotheses"
              role="tabpanel"
              aria-labelledby="cog-tab-hypotheses"
              aria-label="REM-Schlaf-Hypothesen zur Freigabe"
              className="bg-surface-container-low border border-outline-variant rounded-lg p-4 flex flex-col gap-3"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-label text-on-surface-variant">
                  Phase-3 REM-Hypothesen benötigen mindestens 3 unabhängige Stütz-Episoden und eine explizite Freigabe.
                </span>
                <button
                  type="button"
                  onClick={() => void handleRefreshQueues()}
                  className="inline-flex items-center gap-1 px-3 py-1 rounded-md bg-surface border border-outline-variant text-label text-on-surface hover:border-primary"
                >
                  <RefreshCw className="w-3 h-3 text-primary" aria-hidden="true" />
                  <span>Warteschlange laden</span>
                </button>
              </div>

              {hypotheses.length === 0 ? (
                <p className="text-label text-on-surface-variant py-6 text-center bg-surface rounded-md border border-outline-variant">
                  Keine offenen Schlaf-Hypothesen in der Prüfliste.
                </p>
              ) : (
                <div className="flex flex-col gap-3">
                  {hypotheses.map((h) => (
                    <article
                      key={h.triple_id}
                      className="bg-surface border border-outline-variant rounded-md p-3 flex flex-col gap-2"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <p className="font-mono text-caption text-on-surface">
                          <span className="text-primary font-semibold">{h.subject}</span>{' '}
                          <span className="text-on-surface-variant">[{h.predicate}]</span>{' '}
                          <span className="text-verified font-semibold">{h.obj}</span>
                        </p>
                        <span className="font-mono text-caption px-2 py-1 rounded-sm bg-probable-container border border-probable text-on-probable-container tabular-nums">
                          Trust {h.trust_tier.toFixed(2)} · {h.status}
                        </span>
                      </div>
                      <div className="flex flex-wrap items-center justify-between gap-2 text-caption font-mono text-on-surface-variant">
                        <span>Provenienz: {h.provenance}</span>
                        <span>Belege ({h.tags.length}): {h.tags.join(', ')}</span>
                      </div>
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={() => void handleReviewHypothesis(h.triple_id, true)}
                          aria-label={`Hypothese ${h.subject} freigeben`}
                          className="inline-flex items-center gap-1 px-3 py-1 rounded-md bg-verified-container border border-verified text-on-verified-container text-label font-medium"
                        >
                          <CheckCircle2 className="w-3.5 h-3.5" aria-hidden="true" />
                          <span>Freigeben</span>
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleReviewHypothesis(h.triple_id, false)}
                          aria-label={`Hypothese ${h.subject} ablehnen`}
                          className="inline-flex items-center gap-1 px-3 py-1 rounded-md bg-quarantined-container border border-quarantined text-on-quarantined-container text-label font-medium"
                        >
                          <XCircle className="w-3.5 h-3.5" aria-hidden="true" />
                          <span>Ablehnen</span>
                        </button>
                      </div>
                    </article>
                  ))}
                </div>
              )}
            </section>
          )}

          {/* 5b. Scopes & Partitions Tab */}
          {activeTab === 'scopes' && (
            <ScopesPartitionsPanel
              isLive={isLive}
              loading={loading}
              actorAgentId={actorAgentId}
              scopeAcls={scopeAcls}
              partitionStats={partitionStats}
              onUpsertScopeAcl={handleUpsertScopeAcl}
              onRefresh={() => void handleRefreshQueues()}
            />
          )}

          {/* 5c. Bridges & Procedural Tab */}
          {activeTab === 'bridges' && (
            <BridgesProceduralPanel
              isLive={isLive}
              loading={loading}
              actorAgentId={actorAgentId}
              bridgeStatuses={bridgeStatuses}
              proceduralPolicies={proceduralPolicies}
              lastAgentMdSync={lastAgentMdSync}
              obsidianBidirectional={obsidianBidirectional}
              onChangeObsidianBidirectional={setObsidianBidirectional}
              onSyncObsidian={() => void handleSyncObsidianVault()}
              onSyncAgentMarkdown={handleSyncAgentMarkdown}
              onRefresh={() => void handleRefreshQueues()}
            />
          )}

          {/* 5d. Eval & Evidence-Gating Tab */}
          {activeTab === 'eval' && (
            <EvalMetricsPanel
              isLive={isLive}
              loading={loading}
              evalState={evalState}
              onRunEval={handleRunEval}
              onRefresh={() => void handleRefreshQueues()}
            />
          )}

          {/* 6. Live Audit Log Tab */}
          {activeTab === 'audit' && (
            <section
              id="cog-panel-audit"
              role="tabpanel"
              aria-labelledby="cog-tab-audit"
              aria-label="Governance & Speicher Audit-Log"
              className="bg-surface-container-low border border-outline-variant rounded-lg p-4 flex flex-col gap-3"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-label text-on-surface-variant">
                  {isLive
                    ? 'Unveränderliches Audit-Protokoll aus GET /audit (neueste Einträge zuerst).'
                    : 'Demo-Modus: Zeigt nur lokale Löschzertifikate. Verbinde die Live-API für das vollständige Audit-Log.'}
                </span>
                <button
                  type="button"
                  onClick={() => void handleRefreshQueues()}
                  className="inline-flex items-center gap-1 px-3 py-1 rounded-md bg-surface border border-outline-variant text-label text-on-surface hover:border-primary"
                >
                  <RefreshCw className="w-3 h-3 text-primary" aria-hidden="true" />
                  <span>Audit laden</span>
                </button>
              </div>

              {auditEntries.length === 0 ? (
                <p className="text-label text-on-surface-variant py-6 text-center bg-surface rounded-md border border-outline-variant">
                  Keine Audit-Einträge vorhanden.
                </p>
              ) : (
                <div className="overflow-x-auto bg-surface border border-outline-variant rounded-md">
                  <table className="w-full text-left font-mono text-caption border-collapse">
                    <thead>
                      <tr className="border-b border-outline-variant text-on-surface-variant">
                        <th className="py-2 px-3">Zeit</th>
                        <th className="py-2 px-3">Operation</th>
                        <th className="py-2 px-3">Agent</th>
                        <th className="py-2 px-3">Ziel / Details</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-outline-variant/60">
                      {auditEntries.map((entry, idx) => {
                        const rawTs = entry.timestamp ?? entry.created_at;
                        const tsLabel =
                          typeof rawTs === 'number'
                            ? new Date(rawTs * 1000).toISOString().replace('T', ' ').slice(0, 19)
                            : String(rawTs ?? '—');
                        const detailText =
                          typeof entry.details === 'string'
                            ? entry.details
                            : entry.details
                              ? JSON.stringify(entry.details)
                              : String(entry.target_id ?? '—');
                        return (
                          <tr key={entry.id ?? idx} className="hover:bg-surface-container-low/60">
                            <td className="py-1 px-3 text-on-surface-variant whitespace-nowrap tabular-nums">
                              {tsLabel}
                            </td>
                            <td className="py-1 px-3 text-primary font-semibold whitespace-nowrap">
                              {String(entry.operation ?? 'EVENT')}
                            </td>
                            <td className="py-1 px-3 text-on-surface whitespace-nowrap">
                              {String(entry.agent_id ?? '—')}
                            </td>
                            <td className="py-1 px-3 text-on-surface-variant break-all">
                              {detailText}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          )}
        </TabFade>
      </div>
    </div>
  );
}
