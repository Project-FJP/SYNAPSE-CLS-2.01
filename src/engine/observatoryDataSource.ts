import {
  getBackendJson,
  getBackendText,
  postBackendJson,
  probeBackendHealth,
  putBackendJson,
} from './apiClient.ts';
import {
  rememberTextEpisode,
  runSleepReplay,
  type SynapseObservatoryState,
} from './synapseEngine.ts';
import type {
  BridgeDirection,
  BridgeStateSummaryRecord,
  BridgeSyncResultRecord,
  EvalLatestResponse,
  EvalSuiteName,
  MemoryPresetConfig,
  MemoryPresetName,
  OpenConflictDetail,
  PartitionStatsRecord,
  ProceduralPolicySummaryRecord,
  ScopeACLRecord,
  TemporalEventRecord,
  TemporalSemanticTripleRecord,
  TrustBucketName,
} from '../types/synapse.ts';
import {
  buildLocalBridgeStatuses,
  buildLocalBriefingText,
  buildLocalEvalReport,
  buildLocalHypotheses,
  buildLocalOpenConflicts,
  buildLocalPartitionStats,
  buildLocalProceduralPolicies,
  buildLocalScopeAcls,
  buildLocalTimelineEvents,
  PRESET_CONFIGS,
} from '../utils/cognitiveSeed.ts';

const EVAL_RUN_TIMEOUT_MS = 30_000;

export interface TimelineQueryOptions {
  asOfEventIso?: string;
  asOfWriteIso?: string;
  includeHistory?: boolean;
  tenantId?: string;
  projectId?: string;
  userId?: string;
  agentId?: string;
}

export interface ObservatoryDataSource {
  readonly mode: 'live' | 'mock';
  readonly isDemoMock: boolean;
  readonly label: string;
  probeHealth: () => Promise<{ ok: boolean; semanticBackend?: string }>;
  triggerSleep: (agentId: string) => Promise<{ episodesReplayed: number }>;
  rememberText: (params: {
    text: string;
    agentId: string;
    trustTier: number;
    trustedInternal: boolean;
    tags?: string[];
  }) => Promise<{ traceId: string | null; tripleCount: number; dropped?: boolean }>;
  setPreset: (presetName: MemoryPresetName, agentId: string) => Promise<MemoryPresetConfig>;
  syncObsidianVault: (
    agentId: string,
    options?: { bidirectional?: boolean; tenantId?: string; projectId?: string; userId?: string }
  ) => Promise<{
    notesWritten: number;
    conceptsWritten: number;
    notesUnchanged?: number;
    importedNotes?: number;
    blockedSecrets?: number;
  }>;
  listConflicts: () => Promise<OpenConflictDetail[]>;
  listHypotheses: () => Promise<TemporalSemanticTripleRecord[]>;
  queryTimeline: (
    startTs: number,
    endTs: number,
    locationFilter?: string,
    options?: TimelineQueryOptions
  ) => Promise<TemporalEventRecord[]>;
  getBriefing: (presetName: MemoryPresetName) => Promise<string>;
  listScopeAcls: (tenantId?: string, projectId?: string) => Promise<ScopeACLRecord[]>;
  upsertScopeAcl: (params: {
    adminAgentId: string;
    tenantId: string;
    projectId: string;
    targetAgentId: string;
    canRead: boolean;
    canWrite: boolean;
    canReadUsers?: string[];
    canCrossProject?: boolean;
    maxTrustBucket?: TrustBucketName;
  }) => Promise<ScopeACLRecord>;
  getPartitionStats: () => Promise<PartitionStatsRecord>;
  listBridgeStatus: (bridgeName?: string) => Promise<BridgeStateSummaryRecord[]>;
  syncAgentMarkdown: (params: {
    agentId: string;
    filePath: string;
    direction?: BridgeDirection;
    maxChars?: number;
    tenantId?: string;
    projectId?: string;
    userId?: string;
  }) => Promise<BridgeSyncResultRecord>;
  listProceduralPolicies: () => Promise<ProceduralPolicySummaryRecord[]>;
  getLatestEvalReport: () => Promise<EvalLatestResponse>;
  runEvalSuite: (params: {
    agentId: string;
    suite?: EvalSuiteName;
    seed?: number;
  }) => Promise<EvalLatestResponse>;
}

export class LivePythonDataSource implements ObservatoryDataSource {
  readonly mode = 'live' as const;
  readonly isDemoMock = false;
  readonly label = 'Live Python-Backend';
  private readonly apiBase: string;
  private readonly tokenOverride?: string;

  constructor(apiBase: string, tokenOverride?: string) {
    this.apiBase = apiBase.trim().replace(/\/+$/, '');
    this.tokenOverride = tokenOverride;
  }

  async probeHealth(): Promise<{ ok: boolean; semanticBackend?: string }> {
    const res = await probeBackendHealth(this.apiBase, this.tokenOverride);
    return { ok: res.ok, semanticBackend: res.semanticBackend };
  }

  async triggerSleep(agentId: string): Promise<{ episodesReplayed: number }> {
    const res = await postBackendJson<{ episodes_replayed?: number }>(this.apiBase, '/sleep', {
      agent_id: agentId.trim() || 'system_admin',
      batch_size: 50,
      consolidation_step: 0.5,
      cycles: 1,
    });
    return { episodesReplayed: res.episodes_replayed ?? 0 };
  }

  async rememberText(params: {
    text: string;
    agentId: string;
    trustTier: number;
    trustedInternal: boolean;
    tags?: string[];
  }): Promise<{ traceId: string | null; tripleCount: number; dropped?: boolean }> {
    const cleanOrigin = params.agentId.trim() || 'hermes';
    const res = await postBackendJson<{
      accepted?: boolean;
      episode_id?: string | null;
      dropped_by_predictive_coding?: boolean;
    }>(this.apiBase, '/remember', {
      agent_id: params.trustedInternal ? 'system_admin' : cleanOrigin,
      text: params.text,
      tags: params.tags ?? [cleanOrigin],
      requested_trust: params.trustedInternal
        ? 'TRUSTED_INTERNAL'
        : params.trustTier >= 0.7
          ? 'VERIFIED_AGENT'
          : 'UNVERIFIED_CHAT',
    });
    const dropped = Boolean(res.dropped_by_predictive_coding || !res.accepted);
    return {
      traceId: dropped ? null : (res.episode_id ?? null),
      tripleCount: dropped ? 0 : 1,
      dropped,
    };
  }

  async setPreset(presetName: MemoryPresetName, agentId: string): Promise<MemoryPresetConfig> {
    return await postBackendJson<MemoryPresetConfig>(this.apiBase, '/preset', {
      agent_id: agentId.trim() || 'system_admin',
      preset_name: presetName,
    });
  }

  async syncObsidianVault(
    agentId: string,
    options?: { bidirectional?: boolean; tenantId?: string; projectId?: string; userId?: string }
  ): Promise<{
    notesWritten: number;
    conceptsWritten: number;
    notesUnchanged?: number;
    importedNotes?: number;
    blockedSecrets?: number;
  }> {
    const res = await postBackendJson<{
      notes_written?: number;
      concepts_written?: number;
      notes_unchanged?: number;
      imported_notes?: number;
      blocked_secrets?: number;
    }>(this.apiBase, '/api/obsidian/sync', {
      agent_id: agentId.trim() || 'system_admin',
      bidirectional: Boolean(options?.bidirectional),
      tenant_id: options?.tenantId?.trim() || 'default',
      project_id: options?.projectId?.trim() || 'default',
      user_id: options?.userId?.trim() || 'default',
    });
    return {
      notesWritten: res.notes_written ?? 0,
      conceptsWritten: res.concepts_written ?? 0,
      notesUnchanged: res.notes_unchanged ?? 0,
      importedNotes: res.imported_notes ?? 0,
      blockedSecrets: res.blocked_secrets ?? 0,
    };
  }

  async listConflicts(): Promise<OpenConflictDetail[]> {
    return await getBackendJson<OpenConflictDetail[]>(this.apiBase, '/api/conflicts/detailed');
  }

  async listHypotheses(): Promise<TemporalSemanticTripleRecord[]> {
    return await getBackendJson<TemporalSemanticTripleRecord[]>(
      this.apiBase,
      '/api/hypotheses?status=hypothesis'
    );
  }

  async queryTimeline(
    startTs: number,
    endTs: number,
    locationFilter = '',
    options?: TimelineQueryOptions
  ): Promise<TemporalEventRecord[]> {
    const params = new URLSearchParams({
      start_ts: String(startTs),
      end_ts: String(endTs),
      limit: '25',
    });
    if (locationFilter.trim()) {
      params.set('location', locationFilter.trim());
    }
    if (options?.asOfEventIso?.trim()) {
      params.set('as_of_event_iso', options.asOfEventIso.trim());
    }
    if (options?.asOfWriteIso?.trim()) {
      params.set('as_of_write_iso', options.asOfWriteIso.trim());
    }
    if (options?.includeHistory) {
      params.set('include_history', 'true');
    }
    if (options?.tenantId?.trim()) {
      params.set('tenant_id', options.tenantId.trim());
    }
    if (options?.projectId?.trim()) {
      params.set('project_id', options.projectId.trim());
    }
    if (options?.userId?.trim()) {
      params.set('user_id', options.userId.trim());
    }
    if (options?.agentId?.trim()) {
      params.set('agent_id', options.agentId.trim());
    }
    return await getBackendJson<TemporalEventRecord[]>(this.apiBase, `/api/timeline?${params.toString()}`);
  }

  async getBriefing(): Promise<string> {
    return await getBackendText(this.apiBase, '/api/briefing?max_chars=2400');
  }

  async listScopeAcls(tenantId?: string, projectId?: string): Promise<ScopeACLRecord[]> {
    const params = new URLSearchParams();
    if (tenantId?.trim()) params.set('tenant_id', tenantId.trim());
    if (projectId?.trim()) params.set('project_id', projectId.trim());
    const qs = params.toString();
    return await getBackendJson<ScopeACLRecord[]>(
      this.apiBase,
      qs ? `/api/scopes/acls?${qs}` : '/api/scopes/acls'
    );
  }

  async upsertScopeAcl(params: {
    adminAgentId: string;
    tenantId: string;
    projectId: string;
    targetAgentId: string;
    canRead: boolean;
    canWrite: boolean;
    canReadUsers?: string[];
    canCrossProject?: boolean;
    maxTrustBucket?: TrustBucketName;
  }): Promise<ScopeACLRecord> {
    return await putBackendJson<ScopeACLRecord>(this.apiBase, '/api/scopes/acls', {
      admin_agent_id: params.adminAgentId.trim() || 'system_admin',
      tenant_id: params.tenantId.trim() || 'default',
      project_id: params.projectId.trim() || 'default',
      target_agent_id: params.targetAgentId.trim(),
      can_read: params.canRead,
      can_write: params.canWrite,
      can_read_users: params.canReadUsers ?? ['self'],
      can_cross_project: Boolean(params.canCrossProject),
      max_trust_bucket: params.maxTrustBucket ?? 'VERIFIED_AGENT',
    });
  }

  async getPartitionStats(): Promise<PartitionStatsRecord> {
    return await getBackendJson<PartitionStatsRecord>(this.apiBase, '/api/partitions/stats');
  }

  async listBridgeStatus(bridgeName?: string): Promise<BridgeStateSummaryRecord[]> {
    const qs = bridgeName?.trim() ? `?bridge_name=${encodeURIComponent(bridgeName.trim())}` : '';
    return await getBackendJson<BridgeStateSummaryRecord[]>(this.apiBase, `/api/bridges/status${qs}`);
  }

  async syncAgentMarkdown(params: {
    agentId: string;
    filePath: string;
    direction?: BridgeDirection;
    maxChars?: number;
    tenantId?: string;
    projectId?: string;
    userId?: string;
  }): Promise<BridgeSyncResultRecord> {
    return await postBackendJson<BridgeSyncResultRecord>(this.apiBase, '/api/bridges/agent-md/sync', {
      agent_id: params.agentId.trim() || 'system_admin',
      file_path: params.filePath.trim(),
      direction: params.direction ?? 'both',
      max_chars: params.maxChars ?? 3200,
      tenant_id: params.tenantId?.trim() || 'default',
      project_id: params.projectId?.trim() || 'default',
      user_id: params.userId?.trim() || 'default',
    });
  }

  async listProceduralPolicies(): Promise<ProceduralPolicySummaryRecord[]> {
    return await getBackendJson<ProceduralPolicySummaryRecord[]>(this.apiBase, '/policies/procedural');
  }

  async getLatestEvalReport(): Promise<EvalLatestResponse> {
    return await getBackendJson<EvalLatestResponse>(this.apiBase, '/api/eval/latest');
  }

  async runEvalSuite(params: {
    agentId: string;
    suite?: EvalSuiteName;
    seed?: number;
  }): Promise<EvalLatestResponse> {
    return await postBackendJson<EvalLatestResponse>(
      this.apiBase,
      '/api/eval/run',
      {
        agent_id: params.agentId.trim() || 'system_admin',
        suite: params.suite ?? 'bitemporal',
        seed: params.seed ?? 42,
      },
      EVAL_RUN_TIMEOUT_MS
    );
  }
}

export class LocalMockDataSource implements ObservatoryDataSource {
  readonly mode = 'mock' as const;
  readonly isDemoMock = true;
  readonly label = 'Demo / Mock-Modus';
  private readonly getState: () => SynapseObservatoryState;
  private readonly setState: (updater: (prev: SynapseObservatoryState) => SynapseObservatoryState) => void;

  constructor(
    getState: () => SynapseObservatoryState,
    setState: (updater: (prev: SynapseObservatoryState) => SynapseObservatoryState) => void
  ) {
    this.getState = getState;
    this.setState = setState;
  }

  async probeHealth(): Promise<{ ok: boolean; semanticBackend?: string }> {
    return { ok: true, semanticBackend: 'browser-mock' };
  }

  async triggerSleep(_agentId?: string): Promise<{ episodesReplayed: number }> {
    const res = runSleepReplay(this.getState());
    this.setState(() => res.nextState);
    return { episodesReplayed: res.consolidatedCount };
  }

  async rememberText(params: {
    text: string;
    agentId: string;
    trustTier: number;
    trustedInternal: boolean;
    tags?: string[];
  }): Promise<{ traceId: string | null; tripleCount: number; dropped?: boolean }> {
    const res = rememberTextEpisode(this.getState(), {
      text: params.text,
      sourceOrigin: params.agentId,
      sourceTrustTier: params.trustTier,
      trustedInternal: params.trustedInternal,
    });
    this.setState(() => res.nextState);
    return {
      traceId: res.createdEpisode?.traceId ?? null,
      tripleCount: res.triples.length,
    };
  }

  async setPreset(presetName: MemoryPresetName, _agentId?: string): Promise<MemoryPresetConfig> {
    return PRESET_CONFIGS[presetName];
  }

  async syncObsidianVault(_agentId?: string): Promise<{
    notesWritten: number;
    conceptsWritten: number;
    notesUnchanged?: number;
    importedNotes?: number;
    blockedSecrets?: number;
  }> {
    throw new Error('Serverseitiger Obsidian-Vault-Sync ist im Demo / Mock-Modus deaktiviert.');
  }

  async listConflicts(): Promise<OpenConflictDetail[]> {
    return buildLocalOpenConflicts(this.getState());
  }

  async listHypotheses(): Promise<TemporalSemanticTripleRecord[]> {
    return buildLocalHypotheses();
  }

  async queryTimeline(
    startTs: number,
    endTs: number,
    locationFilter = '',
    options?: TimelineQueryOptions
  ): Promise<TemporalEventRecord[]> {
    return buildLocalTimelineEvents(this.getState(), startTs, endTs, locationFilter, options);
  }

  async getBriefing(presetName: MemoryPresetName): Promise<string> {
    const state = this.getState();
    const conflicts = buildLocalOpenConflicts(state);
    const hypotheses = buildLocalHypotheses();
    return buildLocalBriefingText(state, presetName, conflicts.length, hypotheses.length);
  }

  async listScopeAcls(tenantId?: string, projectId?: string): Promise<ScopeACLRecord[]> {
    return buildLocalScopeAcls().filter(
      (acl) =>
        (!tenantId?.trim() || acl.tenant_id === tenantId.trim()) &&
        (!projectId?.trim() || acl.project_id === projectId.trim())
    );
  }

  async upsertScopeAcl(_params: {
    adminAgentId: string;
    tenantId: string;
    projectId: string;
    targetAgentId: string;
    canRead: boolean;
    canWrite: boolean;
    canReadUsers?: string[];
    canCrossProject?: boolean;
    maxTrustBucket?: TrustBucketName;
  }): Promise<ScopeACLRecord> {
    throw new Error('Scope-ACL-Änderungen sind nur im verbundenen Live-Modus verfügbar.');
  }

  async getPartitionStats(): Promise<PartitionStatsRecord> {
    return buildLocalPartitionStats(this.getState());
  }

  async listBridgeStatus(bridgeName?: string): Promise<BridgeStateSummaryRecord[]> {
    return buildLocalBridgeStatuses().filter(
      (b) => !bridgeName?.trim() || b.bridge_name === bridgeName.trim()
    );
  }

  async syncAgentMarkdown(_params: {
    agentId: string;
    filePath: string;
    direction?: BridgeDirection;
    maxChars?: number;
    tenantId?: string;
    projectId?: string;
    userId?: string;
  }): Promise<BridgeSyncResultRecord> {
    throw new Error('Serverseitiger Agent-Markdown-Sync ist im Demo / Mock-Modus deaktiviert.');
  }

  async listProceduralPolicies(): Promise<ProceduralPolicySummaryRecord[]> {
    return buildLocalProceduralPolicies(this.getState());
  }

  async getLatestEvalReport(): Promise<EvalLatestResponse> {
    return buildLocalEvalReport('all', 42);
  }

  async runEvalSuite(params: {
    agentId: string;
    suite?: EvalSuiteName;
    seed?: number;
  }): Promise<EvalLatestResponse> {
    return buildLocalEvalReport(params.suite ?? 'bitemporal', params.seed ?? 42);
  }
}

export function createObservatoryDataSource(options: {
  connected: boolean;
  apiBase: string;
  tokenOverride?: string;
  getState: () => SynapseObservatoryState;
  setState: (updater: (prev: SynapseObservatoryState) => SynapseObservatoryState) => void;
}): ObservatoryDataSource {
  if (options.connected && options.apiBase.trim()) {
    return new LivePythonDataSource(options.apiBase, options.tokenOverride);
  }
  return new LocalMockDataSource(options.getState, options.setState);
}
