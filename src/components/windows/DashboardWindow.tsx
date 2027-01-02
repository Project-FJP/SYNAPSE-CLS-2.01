import { useId, useMemo, useState } from 'react';
import { Download, RefreshCw } from 'lucide-react';
import type { TimeSeriesPoint } from '../../core/types';
import type { SynapseObservatoryState, VerificationStatus } from '../../engine/synapseEngine';
import { TermHint } from '../TermHint';
import { FlashOnChange } from '../LiveValue';

interface DashboardWindowProps {
  state: SynapseObservatoryState;
  /** Beispieldaten im Browser. Sonst zeigt die Zeitreihe nur gemessene Antwortzeiten. */
  isDemo: boolean;
  timeSeries: TimeSeriesPoint[];
  autoRefreshEnabled: boolean;
  refreshIntervalMs: number;
  lastUpdatedIso: string;
  onToggleAutoRefresh: () => void;
  onManualRefresh: () => void;
  onExportMetrics: (format: 'csv' | 'json', rows: Record<string, unknown>[]) => void;
}

type TrustFilter = 'ALL' | VerificationStatus;
type SubsystemFilter = 'all' | 'episodic' | 'consolidated' | 'conflicts';

export function DashboardWindow({
  state,
  isDemo,
  timeSeries,
  autoRefreshEnabled,
  refreshIntervalMs,
  lastUpdatedIso,
  onToggleAutoRefresh,
  onManualRefresh,
  onExportMetrics,
}: DashboardWindowProps) {
  const [trustFilter, setTrustFilter] = useState<TrustFilter>('ALL');
  const [subsystemFilter, setSubsystemFilter] = useState<SubsystemFilter>('all');
  const [windowSize, setWindowSize] = useState<10 | 20 | 30>(20);
  const [searchTerm, setSearchTerm] = useState('');

  const filteredEpisodes = useMemo(() => {
    const q = searchTerm.trim().toLowerCase();
    return state.episodes.filter((ep) => {
      if (trustFilter !== 'ALL' && ep.verificationStatus !== trustFilter) return false;
      if (subsystemFilter === 'consolidated' && !ep.consolidated) return false;
      if (subsystemFilter === 'episodic' && ep.consolidated) return false;
      if (subsystemFilter === 'conflicts' && !ep.conflictWith && ep.verificationStatus !== 'CONFLICTING') {
        return false;
      }
      if (q) {
        const hay = `${ep.traceId} ${ep.sourceOrigin} ${ep.summary} ${ep.tags.join(' ')}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [state.episodes, trustFilter, subsystemFilter, searchTerm]);

  const seriesSlice = timeSeries.slice(-windowSize);
  const width = 460;
  const height = 110;
  // Eindeutige, in url(#…) gültige ID für die Maske des Aufzeichnens.
  const revealId = `chart-reveal-${useId().replace(/[^a-zA-Z0-9_-]/g, '')}`;
  const maxLatency = Math.max(20, ...seriesSlice.map((p) => p.retrievalLatencyMs));
  const maxErr = Math.max(0.25, ...seriesSlice.map((p) => p.predictionError ?? 0));

  const latencyPath = seriesSlice
    .map((pt, idx) => {
      const x = seriesSlice.length > 1 ? Math.round((idx / (seriesSlice.length - 1)) * width) : 0;
      const y = Math.round(height - 12 - (pt.retrievalLatencyMs / maxLatency) * (height - 24));
      return `${idx === 0 ? 'M' : 'L'} ${x} ${y}`;
    })
    .join(' ');

  const errorPath = (isDemo ? seriesSlice : [])
    .map((pt, idx) => {
      const x = seriesSlice.length > 1 ? Math.round((idx / (seriesSlice.length - 1)) * width) : 0;
      const y = Math.round(height - 12 - ((pt.predictionError ?? 0) / maxErr) * (height - 24));
      return `${idx === 0 ? 'M' : 'L'} ${x} ${y}`;
    })
    .join(' ');

  const avgLatency =
    seriesSlice.length > 0
      ? (seriesSlice.reduce((acc, p) => acc + p.retrievalLatencyMs, 0) / seriesSlice.length).toFixed(1)
      : null;
  const latestThroughput = seriesSlice[seriesSlice.length - 1]?.throughputOps ?? 0;

  function handleExport(fmt: 'csv' | 'json') {
    const rows = filteredEpisodes.map((ep) => ({
      traceId: ep.traceId,
      timestamp: ep.timestamp,
      sourceOrigin: ep.sourceOrigin,
      verificationStatus: ep.verificationStatus,
      trustTier: ep.sourceTrustTier,
      consolidated: ep.consolidated,
      salience: ep.salience,
      summary: ep.summary,
    }));
    onExportMetrics(fmt, rows);
  }

  return (
    <div className="flex flex-col gap-4">
      {/* Toolbar: Refresh & Export */}
      <div className="bg-surface-container-low border border-outline-variant rounded-lg p-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={onManualRefresh}
            className="inline-flex items-center gap-2 px-3 py-1 rounded-md bg-primary text-on-primary text-label font-medium hover:bg-on-primary-container whitespace-nowrap"
          >
            <RefreshCw className="w-3.5 h-3.5" aria-hidden="true" />
            <span>Aktualisieren</span>
          </button>

          <button
            type="button"
            onClick={onToggleAutoRefresh}
            aria-pressed={autoRefreshEnabled}
            className={`px-3 py-1 rounded-md border text-caption font-mono whitespace-nowrap ${
              autoRefreshEnabled
                ? 'bg-verified-container border-verified text-on-verified-container'
                : 'bg-surface border-outline-variant text-on-surface-variant'
            }`}
          >
            Auto-Refresh: {autoRefreshEnabled ? `AN (${Math.round(refreshIntervalMs / 1000)}s)` : 'AUS'}
          </button>

          <span className="font-mono text-caption text-on-surface-variant tabular-nums">
            Stand: {lastUpdatedIso.slice(11, 19)}
          </span>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => handleExport('csv')}
            className="inline-flex items-center gap-1 px-3 py-1 rounded-md bg-surface border border-outline-variant text-caption font-mono text-on-surface hover:border-primary"
          >
            <Download className="w-3 h-3 text-primary" aria-hidden="true" />
            <span>CSV Export</span>
          </button>
          <button
            type="button"
            onClick={() => handleExport('json')}
            className="inline-flex items-center gap-1 px-3 py-1 rounded-md bg-surface border border-outline-variant text-caption font-mono text-on-surface hover:border-primary"
          >
            <Download className="w-3 h-3 text-primary" aria-hidden="true" />
            <span>JSON Export</span>
          </button>
        </div>
      </div>

      {/* KPI Row */}
      <div className={`grid grid-cols-2 gap-3 ${isDemo ? '@sm:grid-cols-4' : '@sm:grid-cols-3'}`}>
        <div className="bg-surface-container-low border border-outline-variant rounded-lg p-3">
          <div className="text-label text-on-surface-variant">Gefilterte Traces</div>
          <div className="font-mono text-metric text-on-surface tabular-nums">
            <FlashOnChange value={`${filteredEpisodes.length}/${state.episodes.length}`}>
              {filteredEpisodes.length} / {state.episodes.length}
            </FlashOnChange>
          </div>
        </div>
        <div className="bg-surface-container-low border border-outline-variant rounded-lg p-3">
          <div className="text-label text-on-surface-variant">{isDemo ? 'Ø Recall-Latenz (Demo)' : 'Ø Antwortzeit des Servers'}</div>
          <div className="font-mono text-metric text-primary tabular-nums">
            <FlashOnChange value={avgLatency ?? ''}>{avgLatency === null ? '–' : `${avgLatency} ms`}</FlashOnChange>
          </div>
        </div>
        {isDemo && (
          <div className="bg-surface-container-low border border-outline-variant rounded-lg p-3">
            <div className="text-label text-on-surface-variant">Durchsatz (Demo)</div>
            <div className="font-mono text-metric text-verified tabular-nums">
              <FlashOnChange value={latestThroughput}>{latestThroughput} ops/s</FlashOnChange>
            </div>
          </div>
        )}
        <div className="bg-surface-container-low border border-outline-variant rounded-lg p-3">
          <div className="text-label text-on-surface-variant">Konflikte</div>
          <div className="font-mono text-metric text-probable tabular-nums">
            <FlashOnChange value={state.conflictCount}>{state.conflictCount}</FlashOnChange>
          </div>
        </div>
      </div>

      {/* Time-Series Chart */}
      <section className="bg-surface-container-low border border-outline-variant rounded-lg p-4 flex flex-col gap-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-label font-semibold text-on-surface flex items-center">
              {isDemo ? 'Zeitreihe: Recall-Latenz (ms) & Prädiktionsfehler (Beispieldaten)' : 'Antwortzeit des Servers (ms)'}
              {isDemo && <TermHint term="RPE" />}
            </h3>
            <p className="text-label text-on-surface-variant">
              {isDemo
                ? 'Cyan = Latenz (ms) · Violett = Prädiktionsfehler (RPE)'
                : 'Gemessen bei jeder Aktualisierung, seit dieses Fenster verbunden ist.'}
            </p>
          </div>
          <div className="flex items-center gap-1 p-1 rounded-md bg-surface border border-outline-variant">
            {([10, 20, 30] as const).map((sz) => (
              <button
                key={sz}
                type="button"
                onClick={() => setWindowSize(sz)}
                className={`px-2 py-1 rounded-sm font-mono text-caption ${
                  windowSize === sz ? 'bg-primary text-on-primary' : 'text-on-surface-variant hover:text-on-surface'
                }`}
              >
                {sz}T
              </button>
            ))}
          </div>
        </div>

        <svg
          viewBox={`0 0 ${width} ${height}`}
          role="img"
          aria-label={isDemo ? 'Beispiel-Zeitreihe für Recall-Latenz und Prädiktionsfehler' : 'Verlauf der gemessenen Antwortzeit'}
          className="w-full h-32 bg-surface border border-outline-variant rounded-md p-2"
        >
          <line x1="0" y1="28" x2={width} y2="28" className="stroke-outline-variant" strokeWidth="1" />
          <line x1="0" y1="56" x2={width} y2="56" className="stroke-outline-variant" strokeWidth="1" />
          <line x1="0" y1="84" x2={width} y2="84" className="stroke-outline-variant" strokeWidth="1" />
          {/* Zeichnet sich beim ersten Anzeigen einmal von links auf (400 ms); neue Werte erscheinen sofort. */}
          <defs>
            <clipPath id={revealId}>
              <rect className="chart-reveal" x="0" y="0" width={width} height={height} />
            </clipPath>
          </defs>
          <g clipPath={`url(#${revealId})`} className="chart-lines">
            {latencyPath && <path d={latencyPath} fill="none" className="stroke-series-1" strokeWidth="2" />}
            {errorPath && <path d={errorPath} fill="none" className="stroke-series-2" strokeWidth="1.75" strokeDasharray="4 3" />}
          </g>
        </svg>
      </section>

      {/* Filters + Live Trace Table */}
      <section className="bg-surface-container-low border border-outline-variant rounded-lg p-3 flex flex-col gap-3">
        {/* Suche bekommt Platz: schmal über die ganze Breite, breit doppelt so viel wie jeder Filter. */}
        <div className="grid grid-cols-1 @sm:grid-cols-2 @3xl:grid-cols-[2fr_1fr_1fr] gap-2">
          <input
            type="search"
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            aria-label="Traces durchsuchen"
            placeholder="Trace-ID, Quelle oder Tag suchen …"
            className="@sm:col-span-2 @3xl:col-span-1 bg-surface border border-outline-variant rounded-md px-3 py-1 text-label text-on-surface focus:border-primary focus:outline-none"
          />

          <select
            aria-label="Subsystem-Filter"
            value={subsystemFilter}
            onChange={(e) => setSubsystemFilter(e.target.value as SubsystemFilter)}
            className="bg-surface border border-outline-variant rounded-md px-3 py-1 text-label text-on-surface focus:border-primary focus:outline-none"
          >
            <option value="all">Subsystem: Alle</option>
            <option value="episodic">Nur Episodisch (CA3)</option>
            <option value="consolidated">Nur Konsolidiert (Neokortex)</option>
            <option value="conflicts">Nur Konflikte</option>
          </select>

          <select
            aria-label="Vertrauensstatus-Filter"
            value={trustFilter}
            onChange={(e) => setTrustFilter(e.target.value as TrustFilter)}
            className="bg-surface border border-outline-variant rounded-md px-3 py-1 text-label text-on-surface focus:border-primary focus:outline-none"
          >
            <option value="ALL">Status: Alle</option>
            <option value="VERIFIED">VERIFIED</option>
            <option value="UNVERIFIED">UNVERIFIED</option>
            <option value="CONFLICTING">CONFLICTING</option>
            <option value="QUARANTINED">QUARANTINED</option>
          </select>
        </div>

        <div className="overflow-x-auto max-h-56 overflow-y-auto border border-outline-variant rounded-md">
          <table className="w-full text-left border-collapse">
            <thead className="bg-surface text-caption font-mono text-on-surface-variant border-b border-outline-variant sticky top-0">
              <tr>
                <th className="py-2 px-3">Trace-ID</th>
                <th className="py-2 px-3">Status</th>
                <th className="py-2 px-3">Trust</th>
                <th className="py-2 px-3">Quelle</th>
                <th className="py-2 px-3">Inhalt</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-outline-variant text-label">
              {filteredEpisodes.length === 0 ? (
                <tr>
                  <td colSpan={5} className="py-6 px-3 text-center">
                    <div className="flex flex-col items-center gap-2">
                      <span className="text-label text-on-surface-variant">
                        {state.episodes.length === 0
                          ? 'Noch keine episodischen Traces gespeichert.'
                          : 'Keine passenden Einträge für die aktuellen Filter gefunden.'}
                      </span>
                      {(searchTerm || subsystemFilter !== 'all' || trustFilter !== 'ALL') && (
                        <button
                          type="button"
                          onClick={() => {
                            setSearchTerm('');
                            setSubsystemFilter('all');
                            setTrustFilter('ALL');
                          }}
                          className="px-3 py-1 rounded-md bg-surface border border-outline text-label text-primary hover:border-primary"
                        >
                          Filter zurücksetzen
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              ) : (
                filteredEpisodes.map((ep) => (
                  <tr key={ep.traceId} className="hover:bg-surface-container">
                    <td className="py-1 px-3 font-mono text-caption text-primary whitespace-nowrap">
                      {ep.traceId}
                    </td>
                    <td className="py-1 px-3 font-mono text-caption whitespace-nowrap">
                      <span
                        className={
                          ep.verificationStatus === 'VERIFIED'
                            ? 'text-verified'
                            : ep.verificationStatus === 'QUARANTINED'
                              ? 'text-quarantined'
                              : 'text-probable'
                        }
                      >
                        {ep.verificationStatus}
                      </span>
                    </td>
                    <td className="py-1 px-3 font-mono text-caption tabular-nums">
                      {ep.sourceTrustTier.toFixed(2)}
                    </td>
                    <td className="py-1 px-3 font-mono text-caption text-on-surface-variant whitespace-nowrap">
                      {ep.sourceOrigin}
                    </td>
                    <td className="py-1 px-3 text-on-surface max-w-[260px] truncate" title={ep.summary}>
                      {ep.superseded && <span className="text-on-surface-variant">Nicht mehr gültig: </span>}
                      <span className={ep.superseded ? 'line-through opacity-60' : undefined}>{ep.summary}</span>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
