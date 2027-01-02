import type { TimeSeriesPoint } from '../core/types.ts';

const MAX_POINTS = 30;

/** Hängt eine gemessene Antwortzeit an. Beispielpunkte aus dem Demo-Modus fallen dabei weg. */
export function appendMeasuredLatency(
  series: TimeSeriesPoint[],
  latencyMs: number,
  now: number = Date.now()
): TimeSeriesPoint[] {
  return [
    ...series.filter((p) => p.predictionError === null).slice(-(MAX_POINTS - 1)),
    {
      tsLabel: new Date(now).toISOString().slice(11, 19),
      timestampMs: now,
      predictionError: null,
      retrievalLatencyMs: latencyMs,
      throughputOps: null,
    },
  ];
}

interface RecallAnswer {
  semantic_triples: { subject: string; predicate: string; object: string }[];
  provenance?: { text?: string | null }[];
  formatted_output?: { content?: string } | null;
}

/** Text des besten Treffers. Viele Notizen haben keine Tripel, dann zählt ihr Originaltext. */
export function describeRecall(res: RecallAnswer): string {
  return (
    res.formatted_output?.content ||
    res.provenance?.[0]?.text ||
    res.semantic_triples.map((t) => `${t.subject} ${t.predicate} ${t.object}`).join(' · ') ||
    'Keine passende Notiz gefunden.'
  );
}
