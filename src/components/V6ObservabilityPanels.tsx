import { useState } from 'react';
import {
  CheckCircle2,
  Database,
  FileCode2,
  Gauge,
  Lock,
  Play,
  RefreshCw,
  UploadCloud,
  Workflow,
  XCircle,
} from 'lucide-react';
import type {
  BridgeDirection,
  BridgeStateSummaryRecord,
  BridgeSyncResultRecord,
  EvalLatestResponse,
  EvalSuiteName,
  PartitionStatsRecord,
  ProceduralPolicySummaryRecord,
  ScopeACLRecord,
  TrustBucketName,
} from '../types/synapse';

function classifyProceduralRecommendation(
  qValue: number,
  successRate: number,
  executionCount: number
): 'PREFERRED' | 'NEUTRAL' | 'AVOID' {
  if (qValue >= 0.25 && successRate >= 0.5) return 'PREFERRED';
  if (qValue <= -0.25 || (executionCount >= 2 && successRate <= 0.25)) return 'AVOID';
  return 'NEUTRAL';
}

function formatUnixSecUtc(sec: number | null | undefined): string {
  if (!sec || !Number.isFinite(sec)) return '—';
  return new Date(sec * 1000).toISOString().replace('T', ' ').slice(0, 19) + ' UTC';
}

interface ScopesPartitionsPanelProps {
  isLive: boolean;
  loading: boolean;
  actorAgentId: string;
  scopeAcls: ScopeACLRecord[];
  partitionStats: PartitionStatsRecord | null;
  onUpsertScopeAcl: (params: {
    tenantId: string;
    projectId: string;
    targetAgentId: string;
    canRead: boolean;
    canWrite: boolean;
    canReadUsers: string[];
    canCrossProject: boolean;
    maxTrustBucket: TrustBucketName;
  }) => Promise<void>;
  onRefresh: () => void;
}

export function ScopesPartitionsPanel({
  isLive,
  loading,
  actorAgentId,
  scopeAcls,
  partitionStats,
  onUpsertScopeAcl,
  onRefresh,
}: ScopesPartitionsPanelProps) {
  const [tenantId, setTenantId] = useState('acme');
  const [projectId, setProjectId] = useState('alpha');
  const [targetAgentId, setTargetAgentId] = useState('hermes');
  const [usersInput, setUsersInput] = useState('self');
  const [maxTrustBucket, setMaxTrustBucket] = useState<TrustBucketName>('VERIFIED_AGENT');
  const [canRead, setCanRead] = useState(true);
  const [canWrite, setCanWrite] = useState(false);
  const [canCrossProject, setCanCrossProject] = useState(false);

  async function handleSubmitAcl(e: React.FormEvent) {
    e.preventDefault();
    const cleanUsers = usersInput
      .split(',')
      .map((u) => u.trim())
      .filter(Boolean);
    await onUpsertScopeAcl({
      tenantId: tenantId.trim() || 'default',
      projectId: projectId.trim() || 'default',
      targetAgentId: targetAgentId.trim() || 'hermes',
      canRead,
      canWrite,
      canReadUsers: cleanUsers.length > 0 ? cleanUsers : ['self'],
      canCrossProject,
      maxTrustBucket,
    });
  }

  return (
    <section
      id="cog-panel-scopes"
      role="tabpanel"
      aria-labelledby="cog-tab-scopes"
      aria-label="Mandanten-Isolation, Scope-ACLs und Partition-LRU"
      className="bg-surface-container-low border border-outline-variant rounded-[8px] p-4 flex flex-col gap-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Lock className="w-4 h-4 text-primary" aria-hidden="true" />
          <span className="text-[12px] font-semibold text-on-surface">
            Mandanten-ACLs &amp; RAM-Partition-LRU (Write-Time Isolation)
          </span>
        </div>
        <button
          type="button"
          onClick={onRefresh}
          disabled={loading}
          className="inline-flex items-center gap-1 px-2.5 py-1 rounded-[5px] bg-surface border border-outline-variant text-[11px] text-on-surface hover:border-primary cursor-pointer disabled:opacity-50"
        >
          <RefreshCw className="w-3 h-3 text-primary" aria-hidden="true" />
          <span>Aktualisieren</span>
        </button>
      </div>

      {/* Partition-LRU KPIs */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
        <div className="bg-surface border border-outline-variant rounded-[6px] p-2.5">
          <div className="text-[10px] font-mono text-on-surface-variant">Aktive Partitionen</div>
          <div className="font-mono text-[15px] font-semibold text-on-surface tabular-nums">
            {partitionStats ? `${partitionStats.active_partition_count} / ${partitionStats.max_active_partitions}` : '—'}
          </div>
        </div>
        <div className="bg-surface border border-outline-variant rounded-[6px] p-2.5">
          <div className="text-[10px] font-mono text-on-surface-variant">LRU Evictions</div>
          <div className="font-mono text-[15px] font-semibold text-primary tabular-nums">
            {partitionStats?.eviction_count ?? 0}
          </div>
        </div>
        <div className="bg-surface border border-outline-variant rounded-[6px] p-2.5">
          <div className="text-[10px] font-mono text-on-surface-variant">Cold Reloads</div>
          <div className="font-mono text-[15px] font-semibold text-probable tabular-nums">
            {partitionStats?.cold_reload_count ?? 0}
          </div>
        </div>
        <div className="bg-surface border border-outline-variant rounded-[6px] p-2.5">
          <div className="text-[10px] font-mono text-on-surface-variant">Max Cold-Reload</div>
          <div className="font-mono text-[15px] font-semibold text-verified tabular-nums">
            {partitionStats ? `${partitionStats.max_reload_ms.toFixed(1)} ms` : '—'}
          </div>
        </div>
      </div>

      {/* Loaded Partitions Table */}
      <div className="flex flex-col gap-1.5">
        <span className="inline-flex items-center gap-1.5 text-[11px] font-medium text-on-surface-variant">
          <Database className="w-3.5 h-3.5 text-primary" aria-hidden="true" />
          <span>Geladene RAM-Partitionen (GET /api/partitions/stats)</span>
        </span>
        <div className="overflow-x-auto bg-surface border border-outline-variant rounded-[6px]">
          <table className="w-full text-left font-mono text-[11px] border-collapse">
            <thead>
              <tr className="border-b border-outline-variant text-on-surface-variant">
                <th className="py-1.5 px-3">Tenant / Projekt</th>
                <th className="py-1.5 px-3">Index-Einträge</th>
                <th className="py-1.5 px-3">CA3-Paare</th>
                <th className="py-1.5 px-3">Letzter Cold-Reload</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-outline-variant/60">
              {(partitionStats?.partitions ?? []).length === 0 ? (
                <tr>
                  <td colSpan={4} className="py-3 px-3 text-center text-on-surface-variant">
                    Keine Partitionen geladen.
                  </td>
                </tr>
              ) : (
                partitionStats?.partitions.map((p) => (
                  <tr key={`${p.tenant_id}/${p.project_id}`} className="hover:bg-surface-container-low/60">
                    <td className="py-1.5 px-3 text-primary font-semibold">
                      {p.tenant_id} / {p.project_id}
                    </td>
                    <td className="py-1.5 px-3 tabular-nums">{p.indexed_entries}</td>
                    <td className="py-1.5 px-3 tabular-nums">{p.ca3_pairs}</td>
                    <td className="py-1.5 px-3 tabular-nums">{p.last_reload_ms.toFixed(2)} ms</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Scope ACLs Table */}
      <div className="flex flex-col gap-1.5">
        <span className="text-[11px] font-medium text-on-surface-variant">
          Scope-Zugriffsregeln (GET /api/scopes/acls)
        </span>
        <div className="overflow-x-auto bg-surface border border-outline-variant rounded-[6px]">
          <table className="w-full text-left font-mono text-[11px] border-collapse">
            <thead>
              <tr className="border-b border-outline-variant text-on-surface-variant">
                <th className="py-1.5 px-3">Tenant / Projekt</th>
                <th className="py-1.5 px-3">Agent</th>
                <th className="py-1.5 px-3">Rechte</th>
                <th className="py-1.5 px-3">User-Filter</th>
                <th className="py-1.5 px-3">Max Trust</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-outline-variant/60">
              {scopeAcls.length === 0 ? (
                <tr>
                  <td colSpan={5} className="py-3 px-3 text-center text-on-surface-variant">
                    Keine expliziten Scope-ACLs konfiguriert (nur Default/Admin aktiv).
                  </td>
                </tr>
              ) : (
                scopeAcls.map((acl) => (
                  <tr key={acl.acl_id} className="hover:bg-surface-container-low/60">
                    <td className="py-1.5 px-3 text-primary">
                      {acl.tenant_id} / {acl.project_id}
                    </td>
                    <td className="py-1.5 px-3 text-on-surface font-semibold">{acl.agent_id}</td>
                    <td className="py-1.5 px-3">
                      {acl.can_read ? 'READ' : '—'}
                      {acl.can_write ? ' + WRITE' : ''}
                    </td>
                    <td className="py-1.5 px-3 text-on-surface-variant">
                      {acl.can_read_users.join(', ')}
                    </td>
                    <td className="py-1.5 px-3">{acl.max_trust_bucket}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Inline ScopeACL Admin Form */}
      <form
        onSubmit={(e) => void handleSubmitAcl(e)}
        className="bg-surface border border-outline-variant rounded-[6px] p-3 flex flex-col gap-2.5"
      >
        <div className="text-[11px] font-medium text-on-surface">
          Scope-ACL setzen / aktualisieren (Admin: <code className="font-mono text-primary">{actorAgentId || 'system_admin'}</code>)
        </div>
        <div className="flex flex-wrap items-end gap-2">
          <div className="flex flex-col gap-1 w-28">
            <label htmlFor="acl-tenant-input" className="text-[10px] text-on-surface-variant">
              tenant_id
            </label>
            <input
              id="acl-tenant-input"
              type="text"
              value={tenantId}
              onChange={(e) => setTenantId(e.target.value)}
              className="bg-surface-container-low border border-outline-variant rounded-[5px] px-2 py-1 font-mono text-[11px] text-on-surface"
            />
          </div>
          <div className="flex flex-col gap-1 w-28">
            <label htmlFor="acl-project-input" className="text-[10px] text-on-surface-variant">
              project_id
            </label>
            <input
              id="acl-project-input"
              type="text"
              value={projectId}
              onChange={(e) => setProjectId(e.target.value)}
              className="bg-surface-container-low border border-outline-variant rounded-[5px] px-2 py-1 font-mono text-[11px] text-on-surface"
            />
          </div>
          <div className="flex flex-col gap-1 w-28">
            <label htmlFor="acl-agent-input" className="text-[10px] text-on-surface-variant">
              target_agent_id
            </label>
            <input
              id="acl-agent-input"
              type="text"
              value={targetAgentId}
              onChange={(e) => setTargetAgentId(e.target.value)}
              className="bg-surface-container-low border border-outline-variant rounded-[5px] px-2 py-1 font-mono text-[11px] text-on-surface"
            />
          </div>
          <div className="flex flex-col gap-1 flex-1 min-w-[130px]">
            <label htmlFor="acl-users-input" className="text-[10px] text-on-surface-variant">
              can_read_users
            </label>
            <input
              id="acl-users-input"
              type="text"
              value={usersInput}
              onChange={(e) => setUsersInput(e.target.value)}
              placeholder="self, alice"
              className="bg-surface-container-low border border-outline-variant rounded-[5px] px-2 py-1 font-mono text-[11px] text-on-surface"
            />
          </div>
          <div className="flex flex-col gap-1">
            <label htmlFor="acl-trust-select" className="text-[10px] text-on-surface-variant">
              max_trust_bucket
            </label>
            <select
              id="acl-trust-select"
              value={maxTrustBucket}
              onChange={(e) => setMaxTrustBucket(e.target.value as TrustBucketName)}
              className="bg-surface-container-low border border-outline-variant rounded-[5px] px-2 py-1 font-mono text-[11px] text-on-surface"
            >
              <option value="UNVERIFIED_CHAT">UNVERIFIED_CHAT</option>
              <option value="VERIFIED_AGENT">VERIFIED_AGENT</option>
              <option value="SYSTEM_UI">SYSTEM_UI</option>
              <option value="TRUSTED_INTERNAL">TRUSTED_INTERNAL</option>
            </select>
          </div>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-3 text-[11px] font-mono">
            <label className="inline-flex items-center gap-1.5 cursor-pointer">
              <input
                type="checkbox"
                checked={canRead}
                onChange={(e) => setCanRead(e.target.checked)}
                className="accent-primary"
              />
              <span>can_read</span>
            </label>
            <label className="inline-flex items-center gap-1.5 cursor-pointer">
              <input
                type="checkbox"
                checked={canWrite}
                onChange={(e) => setCanWrite(e.target.checked)}
                className="accent-primary"
              />
              <span>can_write</span>
            </label>
            <label className="inline-flex items-center gap-1.5 cursor-pointer">
              <input
                type="checkbox"
                checked={canCrossProject}
                onChange={(e) => setCanCrossProject(e.target.checked)}
                className="accent-primary"
              />
              <span>can_cross_project</span>
            </label>
          </div>
          <button
            type="submit"
            disabled={!isLive || loading}
            title={isLive ? 'PUT /api/scopes/acls' : 'Nur im verbundenen Live-Modus verfügbar'}
            className="px-3 py-1 rounded-[5px] bg-primary text-on-primary text-[11px] font-medium hover:bg-on-primary-container cursor-pointer disabled:opacity-50"
          >
            ACL speichern
          </button>
        </div>
      </form>
    </section>
  );
}

interface BridgesProceduralPanelProps {
  isLive: boolean;
  loading: boolean;
  actorAgentId: string;
  bridgeStatuses: BridgeStateSummaryRecord[];
  proceduralPolicies: ProceduralPolicySummaryRecord[];
  lastAgentMdSync: BridgeSyncResultRecord | null;
  obsidianBidirectional: boolean;
  onChangeObsidianBidirectional: (next: boolean) => void;
  onSyncObsidian: () => void;
  onSyncAgentMarkdown: (params: {
    filePath: string;
    direction: BridgeDirection;
    maxChars: number;
    tenantId: string;
    projectId: string;
  }) => Promise<void>;
  onRefresh: () => void;
}

export function BridgesProceduralPanel({
  isLive,
  loading,
  bridgeStatuses,
  proceduralPolicies,
  lastAgentMdSync,
  obsidianBidirectional,
  onChangeObsidianBidirectional,
  onSyncObsidian,
  onSyncAgentMarkdown,
  onRefresh,
}: BridgesProceduralPanelProps) {
  const [filePath, setFilePath] = useState('CLAUDE.md');
  const [direction, setDirection] = useState<BridgeDirection>('both');
  const [maxChars, setMaxChars] = useState(3200);
  const [tenantId, setTenantId] = useState('default');
  const [projectId, setProjectId] = useState('default');

  return (
    <section
      id="cog-panel-bridges"
      role="tabpanel"
      aria-labelledby="cog-tab-bridges"
      aria-label="Welle-1 Lokale Bridges und Prozedurale Action-Outcomes"
      className="bg-surface-container-low border border-outline-variant rounded-[8px] p-4 flex flex-col gap-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Workflow className="w-4 h-4 text-primary" aria-hidden="true" />
          <span className="text-[12px] font-semibold text-on-surface">
            Welle-1 Lokale Bridges &amp; Prozedurale Action-Outcome-Policies
          </span>
        </div>
        <button
          type="button"
          onClick={onRefresh}
          disabled={loading}
          className="inline-flex items-center gap-1 px-2.5 py-1 rounded-[5px] bg-surface border border-outline-variant text-[11px] text-on-surface hover:border-primary cursor-pointer disabled:opacity-50"
        >
          <RefreshCw className="w-3 h-3 text-primary" aria-hidden="true" />
          <span>Aktualisieren</span>
        </button>
      </div>

      {/* Bridge Sync Controls */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
        {/* Coding-Agent Markdown Bridge */}
        <div className="bg-surface border border-outline-variant rounded-[6px] p-3 flex flex-col gap-2.5">
          <div className="flex items-center gap-1.5 text-[11px] font-semibold text-on-surface">
            <FileCode2 className="w-3.5 h-3.5 text-primary" aria-hidden="true" />
            <span>Coding-Agent Markdown Bridge (CLAUDE.md / MEMORY.md / AGENTS.md)</span>
          </div>
          <div className="flex flex-wrap items-end gap-2">
            <div className="flex flex-col gap-1 flex-1 min-w-[140px]">
              <label htmlFor="bridge-md-path" className="text-[10px] text-on-surface-variant">
                Zieldatei im Workspace
              </label>
              <input
                id="bridge-md-path"
                type="text"
                value={filePath}
                onChange={(e) => setFilePath(e.target.value)}
                placeholder="CLAUDE.md"
                className="bg-surface-container-low border border-outline-variant rounded-[5px] px-2 py-1 font-mono text-[11px] text-on-surface"
              />
            </div>
            <div className="flex flex-col gap-1">
              <label htmlFor="bridge-md-dir" className="text-[10px] text-on-surface-variant">
                Richtung
              </label>
              <select
                id="bridge-md-dir"
                value={direction}
                onChange={(e) => setDirection(e.target.value as BridgeDirection)}
                className="bg-surface-container-low border border-outline-variant rounded-[5px] px-2 py-1 font-mono text-[11px] text-on-surface"
              >
                <option value="both">both</option>
                <option value="pull">pull</option>
                <option value="push">push</option>
              </select>
            </div>
            <div className="flex flex-col gap-1 w-20">
              <label htmlFor="bridge-md-budget" className="text-[10px] text-on-surface-variant">
                Budget
              </label>
              <input
                id="bridge-md-budget"
                type="number"
                min={256}
                max={32000}
                value={maxChars}
                onChange={(e) => setMaxChars(Math.max(256, Number(e.target.value) || 3200))}
                className="bg-surface-container-low border border-outline-variant rounded-[5px] px-2 py-1 font-mono text-[11px] text-on-surface tabular-nums"
              />
            </div>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-1.5 font-mono text-[10px]">
              <input
                type="text"
                aria-label="Bridge Tenant"
                value={tenantId}
                onChange={(e) => setTenantId(e.target.value)}
                className="w-20 bg-surface-container-low border border-outline-variant rounded-[4px] px-1.5 py-0.5 text-on-surface"
              />
              <span className="text-on-surface-variant">/</span>
              <input
                type="text"
                aria-label="Bridge Projekt"
                value={projectId}
                onChange={(e) => setProjectId(e.target.value)}
                className="w-20 bg-surface-container-low border border-outline-variant rounded-[4px] px-1.5 py-0.5 text-on-surface"
              />
            </div>
            <button
              type="button"
              disabled={!isLive || loading || !filePath.trim()}
              onClick={() =>
                void onSyncAgentMarkdown({
                  filePath: filePath.trim(),
                  direction,
                  maxChars,
                  tenantId: tenantId.trim() || 'default',
                  projectId: projectId.trim() || 'default',
                })
              }
              title={isLive ? 'POST /api/bridges/agent-md/sync' : 'Nur im Live-Modus verfügbar'}
              className="px-3 py-1 rounded-[5px] bg-primary text-on-primary text-[11px] font-medium hover:bg-on-primary-container cursor-pointer disabled:opacity-50"
            >
              Agent-MD syncen
            </button>
          </div>
          {lastAgentMdSync && (
            <div className="font-mono text-[10px] px-2 py-1 rounded-[4px] bg-surface-container-low border border-outline-variant text-on-surface-variant tabular-nums">
              Letzter Lauf: +{lastAgentMdSync.imported_count} Import · +{lastAgentMdSync.exported_count} Export ·{' '}
              {lastAgentMdSync.skipped_unchanged} unverändert · {lastAgentMdSync.blocked_secrets} Secrets blockiert
            </div>
          )}
        </div>

        {/* Obsidian 2-Way Delta Control */}
        <div className="bg-surface border border-outline-variant rounded-[6px] p-3 flex flex-col justify-between gap-2.5">
          <div className="flex flex-col gap-1">
            <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold text-on-surface">
              <UploadCloud className="w-3.5 h-3.5 text-primary" aria-hidden="true" />
              <span>Obsidian 2-Wege-Delta-Sync (00_Synapse_Memory/)</span>
            </span>
            <p className="text-[11px] text-on-surface-variant">
              Schreibt per SHA-256-Manifest nur geänderte Notizen und importiert optional neue Inbox-/Opt-in-Notizen unter Secret-Guard.
            </p>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
            <label className="inline-flex items-center gap-1.5 text-[11px] font-mono text-on-surface cursor-pointer">
              <input
                type="checkbox"
                checked={obsidianBidirectional}
                onChange={(e) => onChangeObsidianBidirectional(e.target.checked)}
                className="accent-primary"
              />
              <span>2-Wege-Delta (Inbox &amp; synapse_sync)</span>
            </label>
            <button
              type="button"
              disabled={!isLive || loading}
              onClick={onSyncObsidian}
              title={isLive ? 'POST /api/obsidian/sync' : 'Nur im Live-Modus verfügbar'}
              className="inline-flex items-center gap-1.5 px-3 py-1 rounded-[5px] bg-primary text-on-primary text-[11px] font-medium hover:bg-on-primary-container cursor-pointer disabled:opacity-50"
            >
              <UploadCloud className="w-3.5 h-3.5" aria-hidden="true" />
              <span>Obsidian syncen</span>
            </button>
          </div>
        </div>
      </div>

      {/* Persisted Bridge States */}
      <div className="flex flex-col gap-1.5">
        <span className="text-[11px] font-medium text-on-surface-variant">
          Persistierte Delta-Manifeste (GET /api/bridges/status)
        </span>
        <div className="overflow-x-auto bg-surface border border-outline-variant rounded-[6px]">
          <table className="w-full text-left font-mono text-[11px] border-collapse">
            <thead>
              <tr className="border-b border-outline-variant text-on-surface-variant">
                <th className="py-1.5 px-3">Bridge</th>
                <th className="py-1.5 px-3">Zielpfad</th>
                <th className="py-1.5 px-3">Scope</th>
                <th className="py-1.5 px-3">Zuletzt gesynct</th>
                <th className="py-1.5 px-3">Delta-Zusammenfassung</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-outline-variant/60">
              {bridgeStatuses.length === 0 ? (
                <tr>
                  <td colSpan={5} className="py-3 px-3 text-center text-on-surface-variant">
                    Noch keine Bridge-Syncs protokolliert.
                  </td>
                </tr>
              ) : (
                bridgeStatuses.map((b) => (
                  <tr key={b.state_key} className="hover:bg-surface-container-low/60">
                    <td className="py-1.5 px-3 text-primary font-semibold whitespace-nowrap">{b.bridge_name}</td>
                    <td className="py-1.5 px-3 break-all">{b.target_path || '—'}</td>
                    <td className="py-1.5 px-3 whitespace-nowrap">
                      {b.tenant_id}/{b.project_id}
                    </td>
                    <td className="py-1.5 px-3 whitespace-nowrap tabular-nums">
                      {formatUnixSecUtc(b.updated_at)}
                    </td>
                    <td className="py-1.5 px-3 text-on-surface-variant break-all">
                      {JSON.stringify(b.last_sync_summary)}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Learned Procedural Policies */}
      <div className="flex flex-col gap-1.5">
        <span className="text-[11px] font-medium text-on-surface-variant">
          Prozedurale Handlungs-Muster (PREFERRED / NEUTRAL / AVOID · GET /policies/procedural)
        </span>
        {proceduralPolicies.length === 0 ? (
          <p className="text-[12px] text-on-surface-variant py-4 text-center bg-surface rounded-[6px] border border-outline-variant">
            Noch keine prozeduralen Action-Outcome-Policies vorhanden.
          </p>
        ) : (
          <div className="flex flex-col gap-2">
            {proceduralPolicies.map((pol) => {
              const rec = classifyProceduralRecommendation(
                pol.q_value,
                pol.success_rate,
                pol.execution_count
              );
              const badgeCls =
                rec === 'PREFERRED'
                  ? 'bg-verified-container border-verified text-on-verified-container'
                  : rec === 'AVOID'
                    ? 'bg-quarantined-container border-quarantined text-on-quarantined-container'
                    : 'bg-surface-container border-outline-variant text-on-surface-variant';
              const step0 = pol.action_plan[0] as Record<string, unknown> | undefined;
              const actionName = String(step0?.action ?? pol.policy_id);
              const summary = step0?.outcome_summary ? String(step0.outcome_summary) : '';
              return (
                <article
                  key={pol.policy_id}
                  className="bg-surface border border-outline-variant rounded-[6px] p-2.5 flex flex-col gap-1"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2 font-mono text-[11px]">
                      <span className={`px-1.5 py-0.5 rounded-[4px] border text-[10px] font-semibold ${badgeCls}`}>
                        {rec}
                      </span>
                      <span className="text-primary font-semibold">{actionName}</span>
                      <span className="text-on-surface-variant">({pol.policy_id})</span>
                    </div>
                    <div className="font-mono text-[10px] text-on-surface-variant tabular-nums">
                      Q={pol.q_value >= 0 ? `+${pol.q_value.toFixed(2)}` : pol.q_value.toFixed(2)} · Erfolg{' '}
                      {(pol.success_rate * 100).toFixed(0)}% · n={pol.execution_count} · Steifigkeit{' '}
                      {pol.stiffness.toFixed(2)}
                    </div>
                  </div>
                  {summary && <p className="text-[11px] text-on-surface-variant">{summary}</p>}
                </article>
              );
            })}
          </div>
        )}
      </div>
    </section>
  );
}

interface EvalMetricsPanelProps {
  isLive: boolean;
  loading: boolean;
  evalState: EvalLatestResponse | null;
  onRunEval: (suite: EvalSuiteName, seed: number) => Promise<void>;
  onRefresh: () => void;
}

export function EvalMetricsPanel({
  isLive,
  loading,
  evalState,
  onRunEval,
  onRefresh,
}: EvalMetricsPanelProps) {
  const [suite, setSuite] = useState<EvalSuiteName>('bitemporal');
  const [seed, setSeed] = useState(42);
  const report = evalState?.report ?? null;

  return (
    <section
      id="cog-panel-eval"
      role="tabpanel"
      aria-labelledby="cog-tab-eval"
      aria-label="Deterministisches Eval-Harness und Evidence-Gating"
      className="bg-surface-container-low border border-outline-variant rounded-[8px] p-4 flex flex-col gap-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Gauge className="w-4 h-4 text-primary" aria-hidden="true" />
          <span className="text-[12px] font-semibold text-on-surface">
            Deterministisches Eval-Harness &amp; Evidence-Gating
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <label htmlFor="eval-suite-select" className="text-[11px] text-on-surface-variant">
            Suite:
          </label>
          <select
            id="eval-suite-select"
            value={suite}
            onChange={(e) => setSuite(e.target.value as EvalSuiteName)}
            className="bg-surface border border-outline-variant rounded-[5px] px-2 py-1 font-mono text-[11px] text-on-surface"
          >
            <option value="bitemporal">bitemporal</option>
            <option value="isolation">isolation</option>
            <option value="core_ablation">core_ablation</option>
            <option value="retrieval_baseline">retrieval_baseline</option>
            <option value="all">all</option>
          </select>
          <label htmlFor="eval-seed-input" className="text-[11px] text-on-surface-variant">
            Seed:
          </label>
          <input
            id="eval-seed-input"
            type="number"
            min={0}
            value={seed}
            onChange={(e) => setSeed(Math.max(0, Number(e.target.value) || 42))}
            className="w-16 bg-surface border border-outline-variant rounded-[5px] px-2 py-1 font-mono text-[11px] text-on-surface tabular-nums"
          />
          <button
            type="button"
            disabled={loading}
            onClick={() => void onRunEval(suite, seed)}
            className="inline-flex items-center gap-1.5 px-3 py-1 rounded-[5px] bg-primary text-on-primary text-[11px] font-medium hover:bg-on-primary-container cursor-pointer disabled:opacity-50"
          >
            <Play className="w-3 h-3" aria-hidden="true" />
            <span>{isLive ? 'Eval ausführen' : 'Eval-Report (Demo)'}</span>
          </button>
          <button
            type="button"
            disabled={loading}
            onClick={onRefresh}
            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-[5px] bg-surface border border-outline-variant text-[11px] text-on-surface hover:border-primary cursor-pointer disabled:opacity-50"
          >
            <RefreshCw className="w-3 h-3 text-primary" aria-hidden="true" />
            <span>Laden</span>
          </button>
        </div>
      </div>

      {!evalState?.available || !report ? (
        <p className="text-[12px] text-on-surface-variant py-6 text-center bg-surface rounded-[6px] border border-outline-variant">
          Noch kein persistierter Eval-Report vorhanden. Starte eine Suite über &bdquo;Eval ausführen&ldquo; oder{' '}
          <code className="font-mono">synapse-ctl eval --suite all</code>.
        </p>
      ) : (
        <div className="flex flex-col gap-3">
          <div className="flex flex-wrap items-center justify-between gap-2 bg-surface border border-outline-variant rounded-[6px] p-2.5">
            <div className="flex items-center gap-2">
              {report.passed ? (
                <span className="inline-flex items-center gap-1 font-mono text-[11px] px-2 py-0.5 rounded-[4px] bg-verified-container border border-verified text-on-verified-container font-semibold">
                  <CheckCircle2 className="w-3.5 h-3.5" aria-hidden="true" />
                  <span>PASSED</span>
                </span>
              ) : (
                <span className="inline-flex items-center gap-1 font-mono text-[11px] px-2 py-0.5 rounded-[4px] bg-quarantined-container border border-quarantined text-on-quarantined-container font-semibold">
                  <XCircle className="w-3.5 h-3.5" aria-hidden="true" />
                  <span>FAILED</span>
                </span>
              )}
              <span className="font-mono text-[11px] text-on-surface">
                suite={report.suite} · seed={report.seed}
              </span>
            </div>
            <span className="font-mono text-[10px] text-on-surface-variant tabular-nums">
              Stand: {formatUnixSecUtc(evalState.updated_at)}
            </span>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {report.bitemporal && (
              <div className="bg-surface border border-outline-variant rounded-[6px] p-3 flex flex-col gap-1.5">
                <div className="text-[11px] font-semibold text-primary">Bi-Temporal Time-Travel Suite</div>
                <div className="grid grid-cols-2 gap-1.5 font-mono text-[11px] tabular-nums">
                  <span>
                    Exact Match: {report.bitemporal.exact_matches}/{report.bitemporal.total_queries} (
                    {(report.bitemporal.temporal_exact_match * 100).toFixed(0)}%)
                  </span>
                  <span>p95: {report.bitemporal.p95_ms.toFixed(2)} ms</span>
                  <span>Event-Time: {(report.bitemporal.event_time_accuracy * 100).toFixed(0)}%</span>
                  <span>Write-Time: {(report.bitemporal.write_time_accuracy * 100).toFixed(0)}%</span>
                  <span>Boundary: {(report.bitemporal.boundary_accuracy * 100).toFixed(0)}%</span>
                  <span>Abstention: {(report.bitemporal.abstention_accuracy * 100).toFixed(0)}%</span>
                </div>
              </div>
            )}

            {report.isolation && (
              <div className="bg-surface border border-outline-variant rounded-[6px] p-3 flex flex-col gap-1.5">
                <div className="text-[11px] font-semibold text-primary">Tenant, User &amp; Partition-LRU Suite</div>
                <div className="grid grid-cols-2 gap-1.5 font-mono text-[11px] tabular-nums">
                  <span>
                    Leaks: {report.isolation.leaks_detected}/{report.isolation.total_probes} (
                    {(report.isolation.isolation_leak_rate * 100).toFixed(1)}%)
                  </span>
                  <span>ACL-Denials: {report.isolation.acl_denials_verified}</span>
                  <span>User-Isolation: {report.isolation.user_isolation_verified ? 'True' : 'False'}</span>
                  <span>Evictions: {report.isolation.eviction_count}</span>
                  <span>Cold Reloads: {report.isolation.cold_reload_count}</span>
                  <span>Cold-Reload: {report.isolation.cold_reload_ms.toFixed(1)} ms</span>
                </div>
              </div>
            )}
          </div>

          {report.retrieval_baseline && (
            <div className="overflow-x-auto bg-surface border border-outline-variant rounded-[6px]">
              <table className="w-full text-left font-mono text-[11px] border-collapse">
                <caption className="text-left font-sans text-[11px] font-semibold text-primary px-3 pt-2.5 pb-1">
                  Vergleich mit einfacher Stichwortsuche ({report.retrieval_baseline.notes} Notizen, Treffer auf Platz 1)
                </caption>
                <thead>
                  <tr className="border-b border-outline-variant text-on-surface-variant">
                    <th className="py-1.5 px-3">System</th>
                    <th className="py-1.5 px-3">Wörtliche Fragen</th>
                    <th className="py-1.5 px-3">Umschriebene Fragen</th>
                    <th className="py-1.5 px-3">Fremdes abgelehnt</th>
                    <th className="py-1.5 px-3">p50</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-outline-variant/60 tabular-nums">
                  {report.retrieval_baseline.systems.map((s) => (
                    <tr key={s.system} className="hover:bg-surface-container-low/60">
                      <td className="py-1.5 px-3 text-primary font-semibold">{s.system}</td>
                      <td className="py-1.5 px-3">{(s.direct_hit_at_1 * 100).toFixed(0)}%</td>
                      <td className="py-1.5 px-3">{(s.paraphrase_hit_at_1 * 100).toFixed(0)}%</td>
                      <td className="py-1.5 px-3">{(s.unrelated_rejected * 100).toFixed(0)}%</td>
                      <td className="py-1.5 px-3">{s.p50_ms.toFixed(2)} ms</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {report.core_ablation && report.core_ablation.evidence_gates.length > 0 && (
            <div className="overflow-x-auto bg-surface border border-outline-variant rounded-[6px]">
              <table className="w-full text-left font-mono text-[11px] border-collapse">
                <thead>
                  <tr className="border-b border-outline-variant text-on-surface-variant">
                    <th className="py-1.5 px-3">Feature</th>
                    <th className="py-1.5 px-3">Zielmetrik</th>
                    <th className="py-1.5 px-3">Baseline → Variante</th>
                    <th className="py-1.5 px-3">Delta</th>
                    <th className="py-1.5 px-3">p95 Overhead</th>
                    <th className="py-1.5 px-3">Gate-Empfehlung</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-outline-variant/60 tabular-nums">
                  {report.core_ablation.evidence_gates.map((g) => (
                    <tr key={g.feature} className="hover:bg-surface-container-low/60">
                      <td className="py-1.5 px-3 text-primary font-semibold">{g.feature}</td>
                      <td className="py-1.5 px-3">{g.target_metric}</td>
                      <td className="py-1.5 px-3">
                        {g.baseline_value.toFixed(2)} → {g.variant_value.toFixed(2)}
                      </td>
                      <td className="py-1.5 px-3">
                        {g.delta >= 0 ? `+${g.delta.toFixed(2)}` : g.delta.toFixed(2)}
                      </td>
                      <td className="py-1.5 px-3">
                        {g.p95_overhead_ms >= 0
                          ? `+${g.p95_overhead_ms.toFixed(2)} ms`
                          : `${g.p95_overhead_ms.toFixed(2)} ms`}
                      </td>
                      <td className="py-1.5 px-3">
                        <span
                          className={`px-1.5 py-0.5 rounded-[4px] border text-[10px] ${
                            g.decision === 'CORE_DEFAULT'
                              ? 'bg-verified-container border-verified text-on-verified-container'
                              : g.decision === 'CANDIDATE_DEFER'
                                ? 'bg-quarantined-container border-quarantined text-on-quarantined-container'
                                : 'bg-probable-container border-probable text-on-probable-container'
                          }`}
                        >
                          {g.decision}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
