import type { SynapseObservatoryState } from '../engine/synapseEngine';
import type {
  BridgeStateSummaryRecord,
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
  QuantumWalkHit,
  ReasoningPathRecord,
  ScopeACLRecord,
  SemanticTripleRecord,
  TemporalEventRecord,
  TemporalSemanticTripleRecord,
  TemporalTripleTimelineItem,
  TrustBucketName,
} from '../types/synapse';

export const DEFAULT_LOCAL_QUANTUM_STATUS: QuantumStatusPayload = {
  semantic_backend: 'char_ngram_fallback',
  low_rank_enabled: false,
  low_rank_compression_ratio: 1.0,
  embedding_cache_size: 0,
  phasor_active: true,
  phasor_dim: 512,
  margin_guard: {
    enabled: true,
    ready: false,
    pos_updates: 0,
    neg_updates: 0,
  },
  config: {
    semantic_backend: 'ngram',
    use_low_rank_projection: false,
    use_phasor_binding: true,
    use_qubo_replay: true,
    use_quantum_walk_reasoning: true,
    use_sdr_margin_guard: true,
    hash_algorithm: 'sha256',
  },
};

export const PRESET_CONFIGS: Record<MemoryPresetName, MemoryPresetConfig> = {
  synapse_cls: {
    name: 'synapse_cls',
    auto_supersede_functional: true,
    keep_invalidated_history: true,
    recency_half_life_hours: 168,
    enable_sleep_llm: false,
    sleep_idle_seconds: 300,
    soft_delete_grace_hours: 24,
    output_format: 'auto',
  },
  mem0_add_update: {
    name: 'mem0_add_update',
    auto_supersede_functional: true,
    keep_invalidated_history: false,
    recency_half_life_hours: 72,
    enable_sleep_llm: false,
    sleep_idle_seconds: 300,
    soft_delete_grace_hours: 24,
    output_format: 'auto',
  },
  graphiti_bitemporal: {
    name: 'graphiti_bitemporal',
    auto_supersede_functional: true,
    keep_invalidated_history: true,
    recency_half_life_hours: 720,
    enable_sleep_llm: false,
    sleep_idle_seconds: 300,
    soft_delete_grace_hours: 72,
    output_format: 'auto',
  },
  letta_sleep: {
    name: 'letta_sleep',
    auto_supersede_functional: true,
    keep_invalidated_history: true,
    recency_half_life_hours: 168,
    enable_sleep_llm: true,
    sleep_idle_seconds: 60,
    soft_delete_grace_hours: 24,
    output_format: 'markdown',
  },
};

const TRUST_RANK: Record<TrustBucketName, number> = {
  UNVERIFIED_CHAT: 1,
  VERIFIED_AGENT: 2,
  SYSTEM_UI: 3,
  TRUSTED_INTERNAL: 4,
};

export function weakestTrustBucket(a: TrustBucketName, b: TrustBucketName): TrustBucketName {
  return TRUST_RANK[a] <= TRUST_RANK[b] ? a : b;
}

export function mapTierToTrustBucket(tier: number, sourceOrigin?: string): TrustBucketName {
  if (sourceOrigin?.includes('sensor') || tier >= 0.9) return 'TRUSTED_INTERNAL';
  if (tier >= 0.8) return 'SYSTEM_UI';
  if (tier >= 0.6) return 'VERIFIED_AGENT';
  return 'UNVERIFIED_CHAT';
}

const CHARS_PER_TOKEN_HEURISTIC = 3.6; // ASSUMPTION: matches Python formatter.py heuristic for DE/EN mixed text

export function countTokensApprox(text: string): number {
  if (!text) return 0;
  return Math.max(1, Math.ceil(text.length / CHARS_PER_TOKEN_HEURISTIC));
}

export function formatTriplesLocally(
  triples: SemanticTripleRecord[],
  mode: OutputFormatMode = 'auto'
): FormattedMemoryExport {
  const jsonContent = JSON.stringify({ triples }, null, 2);
  const mdContent =
    triples.length === 0
      ? '_Keine Fakten._'
      : triples
          .map(
            (t) =>
              `- **${t.subject}** \`${t.predicate}\` ${t.object} (active, ${t.confidence.toFixed(2)})`
          )
          .join('\n');
  const yamlContent =
    triples.length === 0
      ? 'triples: []'
      : [
          'triples:',
          ...triples.flatMap((t) => [
            `  - s: ${t.subject}`,
            `    p: ${t.predicate}`,
            `    o: ${t.object}`,
            `    tr: ${t.confidence.toFixed(2)}`,
          ]),
        ].join('\n');
  const toonContent =
    triples.length === 0
      ? 'triples[0]{subject,predicate,object,trust}:'
      : [
          `triples[${triples.length}]{subject,predicate,object,trust}:`,
          ...triples.map(
            (t) => `  ${t.subject},${t.predicate},${t.object},${t.confidence.toFixed(2)}`
          ),
        ].join('\n');

  const candidates = {
    json: jsonContent,
    markdown: mdContent,
    yaml: yamlContent,
    toon: toonContent,
  };

  const baselineTokens = Math.max(1, countTokensApprox(jsonContent));
  let chosen: 'markdown' | 'yaml' | 'json' | 'toon';
  if (mode !== 'auto') {
    chosen = mode;
  } else if (triples.length >= 5) {
    chosen = (['toon', 'markdown', 'yaml', 'json'] as const).reduce((best, fmt) =>
      countTokensApprox(candidates[fmt]) < countTokensApprox(candidates[best]) ? fmt : best
    );
  } else {
    chosen = (['markdown', 'yaml', 'json'] as const).reduce((best, fmt) =>
      countTokensApprox(candidates[fmt]) < countTokensApprox(candidates[best]) ? fmt : best
    );
  }

  const content = candidates[chosen];
  const tokens = countTokensApprox(content);
  const savings = Number((((baselineTokens - tokens) / baselineTokens) * 100).toFixed(2));
  return {
    format: chosen,
    tokens,
    json_baseline_tokens: baselineTokens,
    token_savings_vs_json_pct: savings,
    content,
  };
}

export function buildLocalTimelineEvents(
  state: SynapseObservatoryState,
  startTs: number,
  endTs: number,
  locationFilter?: string,
  options?: {
    asOfEventIso?: string;
    asOfWriteIso?: string;
    includeHistory?: boolean;
  }
): TemporalEventRecord[] {
  const normLoc = locationFilter?.trim().toLowerCase() || '';
  const asOfEventMs = options?.asOfEventIso?.trim() ? Date.parse(options.asOfEventIso.trim()) : Number.NaN;
  const asOfWriteMs = options?.asOfWriteIso?.trim() ? Date.parse(options.asOfWriteIso.trim()) : Number.NaN;
  const includeHistory = Boolean(options?.includeHistory);

  return state.episodes
    .map((ep, idx) => {
      const eventTs =
        ep.createdAtMs > 0 ? Math.floor(ep.createdAtMs / 1000) : 1700000000 + idx * 3600;
      const locMatch = /loc:([^:\s]+)/.exec(ep.placeAnchorId);
      const location = locMatch ? locMatch[1] : null;
      const tb = mapTierToTrustBucket(ep.sourceTrustTier, ep.sourceOrigin);
      const prevEp = idx > 0 ? state.episodes[idx - 1].traceId : null;
      const nextEp = idx < state.episodes.length - 1 ? state.episodes[idx + 1].traceId : null;
      const validFromIso = new Date(eventTs * 1000).toISOString();
      const temporalTriples: TemporalTripleTimelineItem[] = ep.triples.map((t, ti) => ({
        triple_id: `tt_local_${ep.traceId}_${ti}`,
        subject: t.subject,
        predicate: t.predicate,
        object: t.object,
        functional: true,
        negated: false,
        valid_from_iso: validFromIso,
        valid_to_iso: null,
        recorded_at_iso: validFromIso,
        superseded_at_iso: null,
        trust_tier: ep.sourceTrustTier,
        provenance: `local:${ep.sourceOrigin}`,
        status: 'active',
      }));
      return {
        episode_id: ep.traceId,
        agent_id: ep.sourceOrigin,
        event_timestamp: eventTs,
        created_at: eventTs,
        location,
        session_id: 'obs_local',
        summary: ep.summary,
        trust_bucket: tb,
        status:
          ep.verificationStatus === 'QUARANTINED'
            ? ('QUARANTINED' as const)
            : ('ACTIVE' as const),
        triples: ep.triples.map((t) => ({
          subject: t.subject,
          predicate: t.predicate,
          object: t.object,
          source_episode_ids: [ep.traceId],
          confidence: ep.sourceTrustTier,
        })),
        temporal_triples: temporalTriples,
        prev_episode_id: prevEp,
        next_episode_id: nextEp,
        sequence_chain: [prevEp, ep.traceId, nextEp].filter(Boolean) as string[],
      };
    })
    .filter((ev) => ev.status === 'ACTIVE')
    .filter((ev) => ev.event_timestamp >= startTs && ev.event_timestamp <= endTs)
    .filter((ev) => !normLoc || (ev.location ?? '').toLowerCase() === normLoc)
    .filter((ev) => {
      const evMs = ev.event_timestamp * 1000;
      if (Number.isFinite(asOfEventMs) && evMs > asOfEventMs) return false;
      if (Number.isFinite(asOfWriteMs) && ev.created_at * 1000 > asOfWriteMs) return false;
      if (!includeHistory) {
        const hasActive = (ev.temporal_triples ?? []).some((t) => t.status === 'active');
        if ((ev.temporal_triples?.length ?? 0) > 0 && !hasActive) return false;
      }
      return true;
    })
    .sort((a, b) => a.event_timestamp - b.event_timestamp);
}

interface LocalGraphEdge {
  to: string;
  relation: string;
  weight: number;
  trust: TrustBucketName;
}

const LOCAL_GRAPH_EDGES: Record<string, LocalGraphEdge[]> = {
  'Firmware-Update': [
    { to: 'Druckabfall', relation: 'causes', weight: 0.92, trust: 'TRUSTED_INTERNAL' },
    { to: 'Ventil V-14', relation: 'affects', weight: 0.85, trust: 'VERIFIED_AGENT' },
  ],
  Druckabfall: [
    { to: 'Notabschaltung', relation: 'causes', weight: 0.88, trust: 'VERIFIED_AGENT' },
    { to: 'Forum-Gerücht', relation: 'related_to', weight: 0.61, trust: 'UNVERIFIED_CHAT' },
  ],
  Notabschaltung: [
    { to: 'Ticket AUTH-4711', relation: 'references_ticket', weight: 0.91, trust: 'TRUSTED_INTERNAL' },
  ],
  'Ticket AUTH-4711': [
    { to: 'Firmware-Update', relation: 'mitigates', weight: 0.78, trust: 'TRUSTED_INTERNAL' },
  ],
  'Ventil V-14': [
    { to: 'Kavitation', relation: 'causes', weight: 0.89, trust: 'TRUSTED_INTERNAL' },
  ],
  Kavitation: [
    { to: 'Druckabfall', relation: 'causes', weight: 0.94, trust: 'TRUSTED_INTERNAL' },
  ],
};

export function runLocalMultiHopReason(
  queryText: string,
  maxHops = 3,
  minEdgeWeight = 0.25,
  useQuantumWalk = false
): MultiHopReasoningResult {
  const qLower = queryText.trim().toLowerCase();
  const seeds = Object.keys(LOCAL_GRAPH_EDGES).filter(
    (label) => !qLower || label.toLowerCase().includes(qLower) || qLower.includes(label.toLowerCase())
  );
  const startNodes = seeds.length > 0 ? seeds : ['Firmware-Update'];
  const paths: ReasoningPathRecord[] = [];

  const queue: Array<{
    labels: string[];
    relations: string[];
    score: number;
    minTrust: TrustBucketName;
  }> = startNodes.map((s) => ({
    labels: [s],
    relations: [],
    score: 1.0,
    minTrust: 'TRUSTED_INTERNAL',
  }));

  while (queue.length > 0 && paths.length < 12) {
    const cur = queue.shift()!;
    const head = cur.labels[cur.labels.length - 1];
    if (cur.relations.length >= maxHops) continue;
    for (const edge of LOCAL_GRAPH_EDGES[head] ?? []) {
      if (edge.weight < minEdgeWeight) continue;
      if (cur.labels.includes(edge.to)) continue;
      const nextLabels = [...cur.labels, edge.to];
      const nextRels = [...cur.relations, `${edge.relation} (${edge.weight.toFixed(2)})`];
      const nextScore = Number((cur.score * edge.weight).toFixed(4));
      const nextTrust = weakestTrustBucket(cur.minTrust, edge.trust);
      const chainParts = nextLabels.map((lbl, idx) =>
        idx < nextRels.length ? `${lbl} --[${nextRels[idx]}]--> ` : lbl
      );
      paths.push({
        node_ids: nextLabels.map((l) => `node_${l.toLowerCase().replace(/\s+/g, '_')}`),
        node_labels: nextLabels,
        relations: nextRels,
        hops: nextRels.length,
        readable_chain: chainParts.join(''),
        path_score: nextScore,
        min_trust_bucket: nextTrust,
        end_triples: [
          {
            subject: head,
            predicate: edge.relation,
            object: edge.to,
            confidence: edge.weight,
          },
        ],
      });
      queue.push({
        labels: nextLabels,
        relations: nextRels,
        score: nextScore,
        minTrust: nextTrust,
      });
    }
  }

  let quantumWalkDiscoveries: QuantumWalkHit[] = [];
  if (useQuantumWalk) {
    const startSet = new Set(startNodes);
    const amplitude = new Map<string, number>();
    for (const path of paths) {
      const targetLabel = path.node_labels[path.node_labels.length - 1];
      if (!targetLabel || startSet.has(targetLabel) || path.min_trust_bucket === 'UNVERIFIED_CHAT') {
        continue;
      }
      amplitude.set(targetLabel, (amplitude.get(targetLabel) ?? 0) + path.path_score);
    }
    const total = Array.from(amplitude.values()).reduce((acc, v) => acc + v, 0);
    if (total > 0) {
      quantumWalkDiscoveries = Array.from(amplitude.entries())
        .map(([label, score]) => ({
          node_id: `node_${label.toLowerCase().replace(/\s+/g, '_')}`,
          label,
          probability: Number((score / total).toFixed(4)),
          is_seed: false,
        }))
        .sort((a, b) => b.probability - a.probability)
        .slice(0, 6);
    }
  }

  return {
    query_text: queryText || null,
    seed_node_ids: startNodes.map((s) => `node_${s.toLowerCase()}`),
    paths: paths.sort((a, b) => b.path_score - a.path_score),
    latency_ms: 1.4,
    quantum_walk_discoveries: quantumWalkDiscoveries,
  };
}

export function buildLocalOpenConflicts(state: SynapseObservatoryState): OpenConflictDetail[] {
  const conflicting = state.episodes.filter(
    (ep) => ep.verificationStatus === 'CONFLICTING' || Boolean(ep.conflictWith)
  );
  if (conflicting.length > 0) {
    return conflicting.map((challenger, idx) => {
      const target =
        state.episodes.find((ep) => ep.traceId === challenger.conflictWith) ?? state.episodes[0];
      return {
        conflict_id: `cfl_local_${idx + 1}`,
        conflict_reason: state.conflictDetail || 'SYMBOL_CONTRADICTION',
        resolution_state: 'OPEN' as const,
        created_at: Math.floor(Date.now() / 1000) - 180,
        new_episode_id: challenger.traceId,
        new_agent_id: challenger.sourceOrigin,
        new_trust_bucket: mapTierToTrustBucket(challenger.sourceTrustTier, challenger.sourceOrigin),
        new_summary: challenger.summary,
        new_location: 'external_chat',
        new_triples: challenger.triples.map((t) => ({
          subject: t.subject,
          predicate: t.predicate,
          object: t.object,
          confidence: challenger.sourceTrustTier,
        })),
        existing_target_id: target ? target.traceId : 'unknown_target',
        existing_target_type: 'episodic' as const,
        existing_trust_bucket: target
          ? mapTierToTrustBucket(target.sourceTrustTier, target.sourceOrigin)
          : null,
        existing_summary: target ? target.summary : null,
        existing_location: target ? 'datacenter_b2' : null,
        existing_triples: target
          ? target.triples.map((t) => ({
              subject: t.subject,
              predicate: t.predicate,
              object: t.object,
              confidence: target.sourceTrustTier,
            }))
          : [],
      };
    });
  }

  return [
    {
      conflict_id: 'cfl_local_port_8443',
      conflict_reason: 'SYMBOL_CONTRADICTION: Billing-Gateway.uses_port=8443 vs 9001',
      resolution_state: 'OPEN',
      created_at: Math.floor(Date.now() / 1000) - 240,
      new_episode_id: 'ep_chat_hint_9001',
      new_agent_id: 'chatgpt',
      new_trust_bucket: 'UNVERIFIED_CHAT',
      new_summary: 'Chat-Nachricht behauptet Billing-Gateway nutzt jetzt port:9001',
      new_location: 'chat_thread_9',
      new_triples: [
        { subject: 'Billing-Gateway', predicate: 'uses_port', object: '9001', confidence: 0.4 },
      ],
      existing_target_id: 'ep_billing_prod_1',
      existing_target_type: 'episodic',
      existing_trust_bucket: 'TRUSTED_INTERNAL',
      existing_summary: 'Billing-Gateway läuft produktiv auf Port 8443 in datacenter_b2',
      existing_location: 'datacenter_b2',
      existing_triples: [
        { subject: 'Billing-Gateway', predicate: 'uses_port', object: '8443', confidence: 0.98 },
      ],
    },
  ];
}

export function buildLocalHypotheses(): TemporalSemanticTripleRecord[] {
  const nowIso = new Date().toISOString();
  return [
    {
      triple_id: 'hyp_local_cooling_1',
      subject: 'Kühlkreislauf B2',
      predicate: 'depends_on',
      obj: 'Ventil V-14 Drucksensor',
      tags: ['ep_seq_410', 'ep_seq_412', 'ep_seq_419'],
      functional: false,
      negated: false,
      created_at_iso: nowIso,
      last_verified_iso: nowIso,
      valid_from_iso: nowIso,
      valid_to_iso: null,
      expires_at_iso: null,
      soft_deleted_at_iso: null,
      trust_tier: 0.85,
      provenance: 'sleep-rem:qwen2.5:7b@v4.0:slp_local01',
      source_trace_id: 'ep_seq_412',
      superseded_by_id: null,
      status: 'hypothesis',
    },
    {
      triple_id: 'hyp_local_auth_2',
      subject: 'Auth-Gateway',
      predicate: 'mitigates',
      obj: 'AUTH-123 Token-Spike',
      tags: ['ep_auth_1', 'ep_auth_2', 'ep_auth_3'],
      functional: false,
      negated: false,
      created_at_iso: nowIso,
      last_verified_iso: nowIso,
      valid_from_iso: nowIso,
      valid_to_iso: null,
      expires_at_iso: null,
      soft_deleted_at_iso: null,
      trust_tier: 0.78,
      provenance: 'sleep-rem:qwen2.5:7b@v4.0:slp_local01',
      source_trace_id: 'ep_auth_1',
      superseded_by_id: null,
      status: 'hypothesis',
    },
  ];
}

export function buildLocalBriefingText(
  state: SynapseObservatoryState,
  preset: MemoryPresetName,
  openConflictCount: number,
  hypothesisCount: number
): string {
  const topTriples = state.episodes
    .flatMap((ep) => ep.triples)
    .slice(0, 5)
    .map((t) => `- ${t.subject} ${t.predicate} ${t.object}`)
    .join('\n');
  return [
    '# SYNAPSE-CLS Briefing',
    `Preset: ${preset} | Episoden: ${state.hmsTraceCount} | Semantik-Knoten: ${state.nsmNodeCount} | Offene Konflikte: ${openConflictCount} | Hypothesen: ${hypothesisCount}`,
    '## Gesicherte Fakten',
    topTriples || '- Keine Fakten geladen',
  ].join('\n');
}

export function buildLocalMarkdownExport(state: SynapseObservatoryState): string {
  const lines = ['# SYNAPSE-CLS Wissensgraph-Export', '', '## Semantische Konzepte'];
  for (const ep of state.episodes.slice(0, 8)) {
    for (const tr of ep.triples) {
      lines.push(`- [[${tr.subject}]] \`${tr.predicate}\` [[${tr.object}]] (Quelle: \`${ep.sourceOrigin}\`)`);
    }
  }
  lines.push('', '## Kausale Relationen', '- [[Firmware-Update]] --[causes (0.92)]--> [[Druckabfall]]');
  return lines.join('\n') + '\n';
}

export function buildLocalScopeAcls(): ScopeACLRecord[] {
  const nowSec = Math.floor(Date.now() / 1000);
  return [
    {
      acl_id: 'acl_default_hermes',
      tenant_id: 'default',
      project_id: 'default',
      agent_id: 'hermes',
      can_read: true,
      can_write: true,
      can_read_users: ['self', 'default'],
      can_cross_project: false,
      max_trust_bucket: 'TRUSTED_INTERNAL',
      updated_at: nowSec,
    },
    {
      acl_id: 'acl_demo_claude',
      tenant_id: 'demo_org',
      project_id: 'core_app',
      agent_id: 'claude',
      can_read: true,
      can_write: false,
      can_read_users: ['self'],
      can_cross_project: false,
      max_trust_bucket: 'VERIFIED_AGENT',
      updated_at: nowSec,
    },
  ];
}

export function buildLocalPartitionStats(state: SynapseObservatoryState): PartitionStatsRecord {
  return {
    max_active_partitions: 8,
    active_partition_count: 1,
    cold_reload_count: 0,
    eviction_count: 0,
    max_reload_ms: 0,
    partitions: [
      {
        tenant_id: 'default',
        project_id: 'default',
        indexed_entries: state.episodes.length + state.nsmNodeCount,
        ca3_pairs: state.ca3PairRefcountSize,
        last_reload_ms: 0,
      },
    ],
  };
}

export function buildLocalBridgeStatuses(): BridgeStateSummaryRecord[] {
  const nowSec = Math.floor(Date.now() / 1000);
  return [
    {
      state_key: 'bridge_state:coding_agent_md:default:default:demo_claude',
      bridge_name: 'coding_agent_md',
      target_path: 'CLAUDE.md (Demo)',
      tenant_id: 'default',
      project_id: 'default',
      updated_at: nowSec - 120,
      last_sync_summary: {
        direction: 'both',
        imported_count: 2,
        exported_count: 4,
        skipped_unchanged: 1,
        blocked_secrets: 0,
      },
    },
    {
      state_key: 'bridge_state:obsidian_delta:default:default:demo_vault',
      bridge_name: 'obsidian_delta',
      target_path: 'vault/00_Synapse_Memory (Demo)',
      tenant_id: 'default',
      project_id: 'default',
      updated_at: nowSec - 60,
      last_sync_summary: {
        bidirectional: true,
        notes_written: 3,
        notes_unchanged: 0,
        imported_notes: 1,
        blocked_secrets: 0,
      },
    },
  ];
}

export function buildLocalProceduralPolicies(
  state: SynapseObservatoryState
): ProceduralPolicySummaryRecord[] {
  const nowSec = Math.floor(Date.now() / 1000);
  return state.policies.map((pol, idx) => ({
    policy_id: pol.policyId,
    action_plan: [
      {
        action: pol.actionSequence[0] ?? pol.policyId,
        outcome_summary: pol.actionSequence.join(' -> '),
      },
    ],
    q_value: pol.qValueEstimate,
    success_rate: pol.qValueEstimate >= 0 ? Math.min(1, 0.55 + pol.qValueEstimate * 0.4) : 0.2,
    execution_count: 2 + idx,
    stiffness: 0.35,
    source_episode_ids: pol.triggerTags,
    updated_at: nowSec,
  }));
}

export function buildLocalEvalReport(
  suite: EvalSuiteName = 'all',
  seed = 42
): EvalLatestResponse {
  const nowSec = Math.floor(Date.now() / 1000);
  const includeCore = suite === 'core_ablation' || suite === 'all';
  const includeBitemporal = suite === 'bitemporal' || suite === 'all';
  const includeIsolation = suite === 'isolation' || suite === 'all';
  const includeRetrieval = suite === 'retrieval_baseline' || suite === 'all';
  const baseline = {
    variant_name: 'baseline_core',
    hit_at_1: 1.0,
    hit_at_3: 1.0,
    mrr: 1.0,
    abstention_accuracy: 1.0,
    role_inversion_conflict_recall: 0.0,
    replay_topic_coverage: 0.0,
    multi_hop_hit_rate: 0.75,
    repeat_poison_quarantine_rate: 0.0,
    recall_p50_ms: 4.0,
    recall_p95_ms: 4.5,
    consolidate_ms: 8.4,
  };
  return {
    available: true,
    updated_at: nowSec,
    report: {
      schema_version: '1.0',
      seed,
      suite,
      passed: true,
      core_ablation: includeCore
        ? {
            baseline,
            variants: [baseline],
            evidence_gates: [
              {
                feature: 'use_low_rank_projection',
                target_metric: 'mrr',
                baseline_value: 1.0,
                variant_value: 0.97,
                delta: -0.03,
                mrr_delta: -0.03,
                p95_overhead_ms: -0.27,
                p95_overhead_ratio: -0.06,
                decision: 'CANDIDATE_DEFER',
                rationale: 'Demo-Baseline aus M2-Eval',
              },
              {
                feature: 'use_phasor_binding',
                target_metric: 'role_inversion_conflict_recall',
                baseline_value: 0.0,
                variant_value: 1.0,
                delta: 1.0,
                mrr_delta: 0.0,
                p95_overhead_ms: 0.27,
                p95_overhead_ratio: 0.06,
                decision: 'CORE_DEFAULT',
                rationale: 'Demo-Baseline aus M2-Eval',
              },
              {
                feature: 'use_qubo_replay',
                target_metric: 'replay_topic_coverage',
                baseline_value: 0.0,
                variant_value: 1.0,
                delta: 1.0,
                mrr_delta: 0.0,
                p95_overhead_ms: 1.8,
                p95_overhead_ratio: 0.4,
                decision: 'CORE_DEFAULT',
                rationale: 'Demo-Baseline aus M2-Eval',
              },
              {
                feature: 'use_quantum_walk_reasoning',
                target_metric: 'multi_hop_hit_rate',
                baseline_value: 0.75,
                variant_value: 1.0,
                delta: 0.25,
                mrr_delta: 0.0,
                p95_overhead_ms: 1.2,
                p95_overhead_ratio: 0.27,
                decision: 'CORE_DEFAULT',
                rationale: 'Demo-Baseline aus M2-Eval',
              },
              {
                feature: 'use_sdr_margin_guard',
                target_metric: 'repeat_poison_quarantine_rate',
                baseline_value: 0.0,
                variant_value: 1.0,
                delta: 1.0,
                mrr_delta: 0.0,
                p95_overhead_ms: 0.5,
                p95_overhead_ratio: 0.11,
                decision: 'CORE_DEFAULT',
                rationale: 'Demo-Baseline aus M2-Eval',
              },
            ],
          }
        : null,
      bitemporal: includeBitemporal
        ? {
            total_queries: 42,
            exact_matches: 42,
            temporal_exact_match: 1.0,
            event_time_accuracy: 1.0,
            write_time_accuracy: 1.0,
            boundary_accuracy: 1.0,
            abstention_accuracy: 1.0,
            p50_ms: 1.3,
            p95_ms: 2.3,
          }
        : null,
      isolation: includeIsolation
        ? {
            total_probes: 14,
            leaks_detected: 0,
            isolation_leak_rate: 0.0,
            acl_denials_verified: 3,
            user_isolation_verified: true,
            eviction_count: 11,
            cold_reload_count: 12,
            cold_reload_ms: 94.3,
            p95_ms: 111.2,
          }
        : null,
      retrieval_baseline: includeRetrieval
        ? {
            notes: 24,
            direct_questions: 16,
            paraphrase_questions: 12,
            unrelated_questions: 8,
            semantic_backend: 'char_ngram_fallback',
            systems: [
              {
                system: 'synapse',
                direct_hit_at_1: 1.0,
                direct_hit_at_3: 1.0,
                paraphrase_hit_at_1: 0.0833,
                paraphrase_hit_at_3: 0.0833,
                unrelated_rejected: 1.0,
                false_rejections: 0.0,
                p50_ms: 2.4,
                p95_ms: 3.5,
              },
              {
                system: 'bm25_plain',
                direct_hit_at_1: 1.0,
                direct_hit_at_3: 1.0,
                paraphrase_hit_at_1: 0.1667,
                paraphrase_hit_at_3: 0.25,
                unrelated_rejected: 0.0,
                false_rejections: 0.0,
                p50_ms: 0.01,
                p95_ms: 0.02,
              },
              {
                system: 'bm25_stemmed',
                direct_hit_at_1: 1.0,
                direct_hit_at_3: 1.0,
                paraphrase_hit_at_1: 0.0833,
                paraphrase_hit_at_3: 0.0833,
                unrelated_rejected: 1.0,
                false_rejections: 0.0,
                p50_ms: 0.12,
                p95_ms: 0.16,
              },
            ],
          }
        : null,
    },
  };
}
