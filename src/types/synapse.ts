export type MemoryPresetName =
  | 'synapse_cls'
  | 'mem0_add_update'
  | 'graphiti_bitemporal'
  | 'letta_sleep';

export type OutputFormatMode = 'auto' | 'markdown' | 'yaml' | 'json' | 'toon';

export type TrustBucketName =
  | 'UNVERIFIED_CHAT'
  | 'VERIFIED_AGENT'
  | 'SYSTEM_UI'
  | 'TRUSTED_INTERNAL';

export type ConflictResolutionDecision =
  | 'keep_existing_quarantine_new'
  | 'accept_new_reconsolidate'
  | 'keep_both_separate';

export interface MemoryPresetConfig {
  name: MemoryPresetName;
  auto_supersede_functional: boolean;
  keep_invalidated_history: boolean;
  recency_half_life_hours: number;
  enable_sleep_llm: boolean;
  sleep_idle_seconds: number;
  soft_delete_grace_hours: number;
  output_format: OutputFormatMode;
}

export interface SemanticTripleRecord {
  subject: string;
  predicate: string;
  object: string;
  source_episode_ids?: string[];
  confidence: number;
}

export interface TemporalTripleTimelineItem {
  triple_id: string;
  subject: string;
  predicate: string;
  object: string;
  functional?: boolean;
  negated?: boolean;
  valid_from_iso: string;
  valid_to_iso: string | null;
  recorded_at_iso?: string | null;
  superseded_at_iso?: string | null;
  trust_tier: number;
  provenance: string;
  status: string;
}

export interface TemporalEventRecord {
  episode_id: string;
  agent_id: string;
  event_timestamp: number;
  created_at: number;
  location: string | null;
  session_id: string | null;
  summary: string | null;
  trust_bucket: TrustBucketName;
  status: 'ACTIVE' | 'QUARANTINED' | 'CORRUPTED';
  triples: SemanticTripleRecord[];
  temporal_triples?: TemporalTripleTimelineItem[];
  prev_episode_id: string | null;
  next_episode_id: string | null;
  sequence_chain: string[];
}

export interface ReasoningPathRecord {
  node_ids: string[];
  node_labels: string[];
  relations: string[];
  hops: number;
  chain_text?: string;
  readable_chain: string;
  path_score: number;
  min_trust_bucket: TrustBucketName;
  end_triples: SemanticTripleRecord[];
}

export interface QuantumWalkHit {
  node_id: string;
  label: string;
  probability: number;
  is_seed: boolean;
}

export interface MultiHopReasoningResult {
  query_text: string | null;
  seed_node_ids: string[];
  paths: ReasoningPathRecord[];
  latency_ms: number;
  quantum_walk_discoveries?: QuantumWalkHit[];
}

export interface QuantumStatusPayload {
  semantic_backend: string;
  low_rank_enabled: boolean;
  low_rank_compression_ratio: number;
  embedding_cache_size: number;
  phasor_active: boolean;
  phasor_dim: number;
  margin_guard: {
    enabled: boolean;
    ready: boolean;
    pos_updates: number;
    neg_updates: number;
  };
  config: {
    semantic_backend: 'auto' | 'onnx' | 'ngram';
    use_low_rank_projection: boolean;
    low_rank_bond_dim?: number;
    use_phasor_binding: boolean;
    use_qubo_replay: boolean;
    qubo_redundancy_weight?: number;
    use_quantum_walk_reasoning: boolean;
    quantum_walk_max_subgraph?: number;
    use_sdr_margin_guard: boolean;
    margin_guard_threshold?: number;
    hash_algorithm: 'sha256' | 'sha3_256' | 'blake2b';
  };
}

export interface OpenConflictDetail {
  conflict_id: string;
  conflict_reason: string;
  resolution_state: 'OPEN' | 'RECONSOLIDATED' | 'REJECTED';
  created_at: number;
  new_episode_id: string;
  new_agent_id?: string | null;
  new_trust_bucket: TrustBucketName;
  new_summary?: string | null;
  new_location?: string | null;
  new_triples: SemanticTripleRecord[];
  existing_target_id: string;
  existing_target_type: 'episodic' | 'semantic';
  existing_trust_bucket?: TrustBucketName | null;
  existing_summary?: string | null;
  existing_location?: string | null;
  existing_triples: SemanticTripleRecord[];
}

export interface AgentPolicyRecord {
  agent_id: string;
  max_trust_bucket: TrustBucketName;
  can_write: boolean;
  can_reconsolidate: boolean;
  can_unlearn: boolean;
  is_quarantined: boolean;
  rate_limit_per_min: number;
  updated_at: number;
}

export interface ProceduralPolicySummaryRecord {
  policy_id: string;
  action_plan: Array<Record<string, unknown>>;
  q_value: number;
  success_rate: number;
  execution_count: number;
  stiffness: number;
  source_episode_ids: string[];
  updated_at: number;
}

export interface AuditLogEntryRecord {
  id?: number;
  log_id?: number;
  timestamp?: number | string;
  created_at?: number | string;
  operation?: string;
  agent_id?: string | null;
  target_id?: string | null;
  details?: string | Record<string, unknown> | null;
  [key: string]: unknown;
}

export interface ConflictResolutionResult {
  conflict_id: string;
  decision: ConflictResolutionDecision;
  resolution_state: 'OPEN' | 'RECONSOLIDATED' | 'REJECTED';
  quarantined_episode_id: string | null;
  reconsolidated_target_id: string | null;
  affected_triple_ids: string[];
  audit_log_id: number | null;
}

export interface TemporalSemanticTripleRecord {
  triple_id: string;
  subject: string;
  predicate: string;
  obj: string;
  tags: string[];
  functional: boolean;
  negated: boolean;
  created_at_iso: string;
  last_verified_iso: string;
  valid_from_iso: string;
  valid_to_iso: string | null;
  expires_at_iso: string | null;
  soft_deleted_at_iso: string | null;
  trust_tier: number;
  provenance: string;
  source_trace_id: string;
  superseded_by_id: string | null;
  recorded_at_iso?: string | null;
  superseded_at_iso?: string | null;
  status: 'active' | 'superseded' | 'hypothesis' | 'quarantined' | 'rejected';
}

export interface ScopeACLRecord {
  acl_id: string;
  tenant_id: string;
  project_id: string;
  agent_id: string;
  can_read: boolean;
  can_write: boolean;
  can_read_users: string[];
  can_cross_project: boolean;
  max_trust_bucket: TrustBucketName;
  updated_at: number;
}

export interface PartitionEntryRecord {
  tenant_id: string;
  project_id: string;
  indexed_entries: number;
  ca3_pairs: number;
  last_reload_ms: number;
}

export interface PartitionStatsRecord {
  max_active_partitions: number;
  active_partition_count: number;
  cold_reload_count: number;
  eviction_count: number;
  max_reload_ms: number;
  partitions: PartitionEntryRecord[];
}

export type BridgeDirection = 'pull' | 'push' | 'both';

export interface BridgeStateSummaryRecord {
  state_key: string;
  bridge_name: string;
  target_path: string;
  tenant_id: string;
  project_id: string;
  updated_at: number;
  last_sync_summary: Record<string, unknown>;
}

export interface BridgeSyncResultRecord {
  bridge_name: string;
  target_path: string;
  direction: BridgeDirection;
  tenant_id: string;
  project_id: string;
  imported_count: number;
  exported_count: number;
  skipped_unchanged: number;
  removed_count: number;
  conflicts_detected: number;
  blocked_secrets: number;
  content_sha256: string;
  cursor_updated_at: number;
  details: Record<string, unknown>;
}

export type EvalSuiteName = 'core_ablation' | 'bitemporal' | 'isolation' | 'retrieval_baseline' | 'all';

export interface EvalVariantMetricsRecord {
  variant_name: string;
  hit_at_1: number;
  hit_at_3: number;
  mrr: number;
  abstention_accuracy: number;
  role_inversion_conflict_recall: number;
  replay_topic_coverage: number;
  multi_hop_hit_rate: number;
  repeat_poison_quarantine_rate: number;
  recall_p50_ms: number;
  recall_p95_ms: number;
  consolidate_ms: number;
}

export interface EvalEvidenceGateRecord {
  feature: string;
  target_metric: string;
  baseline_value: number;
  variant_value: number;
  delta: number;
  mrr_delta: number;
  p95_overhead_ms: number;
  p95_overhead_ratio: number;
  decision: 'CORE_DEFAULT' | 'OPT_IN' | 'CANDIDATE_DEFER';
  rationale: string;
}

export interface EvalBitemporalMetrics {
  total_queries: number;
  exact_matches: number;
  temporal_exact_match: number;
  event_time_accuracy: number;
  write_time_accuracy: number;
  boundary_accuracy: number;
  abstention_accuracy: number;
  p50_ms: number;
  p95_ms: number;
}

export interface EvalIsolationMetrics {
  total_probes: number;
  leaks_detected: number;
  isolation_leak_rate: number;
  acl_denials_verified: number;
  user_isolation_verified: boolean;
  eviction_count: number;
  cold_reload_count: number;
  cold_reload_ms: number;
  p95_ms: number;
}

export interface EvalRetrievalSystemRecord {
  system: 'synapse' | 'bm25_plain' | 'bm25_stemmed';
  direct_hit_at_1: number;
  direct_hit_at_3: number;
  paraphrase_hit_at_1: number;
  paraphrase_hit_at_3: number;
  unrelated_rejected: number;
  false_rejections: number;
  p50_ms: number;
  p95_ms: number;
}

export interface EvalRetrievalBaselineMetrics {
  notes: number;
  direct_questions: number;
  paraphrase_questions: number;
  unrelated_questions: number;
  semantic_backend: string;
  systems: EvalRetrievalSystemRecord[];
}

export interface EvalReportRecord {
  schema_version?: string;
  seed: number;
  suite: EvalSuiteName;
  passed: boolean;
  core_ablation?: {
    baseline: EvalVariantMetricsRecord;
    variants: EvalVariantMetricsRecord[];
    evidence_gates: EvalEvidenceGateRecord[];
  } | null;
  bitemporal?: EvalBitemporalMetrics | null;
  isolation?: EvalIsolationMetrics | null;
  retrieval_baseline?: EvalRetrievalBaselineMetrics | null;
}

export interface EvalLatestResponse {
  available: boolean;
  updated_at: number | null;
  report: EvalReportRecord | null;
}

export interface FormattedMemoryExport {
  format: 'markdown' | 'yaml' | 'json' | 'toon';
  tokens: number;
  json_baseline_tokens: number;
  token_savings_vs_json_pct: number;
  content: string;
}
