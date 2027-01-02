import test from 'node:test';
import assert from 'node:assert/strict';
import { appendMeasuredLatency, describeRecall } from './liveValues.ts';

test('appendMeasuredLatency keeps only measured points', () => {
  const demo = { tsLabel: 'x', timestampMs: 1, predictionError: 0.2, retrievalLatencyMs: 9, throughputOps: 60 };
  let series = appendMeasuredLatency([demo], 12, 1000);
  assert.deepEqual(series.map((p) => p.retrievalLatencyMs), [12]);
  assert.equal(series[0]?.throughputOps, null);
  for (let i = 0; i < 40; i++) series = appendMeasuredLatency(series, i, 2000 + i);
  assert.equal(series.length, 30);
  assert.equal(series.at(-1)?.retrievalLatencyMs, 39);
});

test('describeRecall shows a note that has no triples', () => {
  const note = 'Ich trinke Kaffee am liebsten schwarz.';
  assert.equal(describeRecall({ semantic_triples: [], provenance: [{ text: note }] }), note);
  assert.equal(
    describeRecall({ semantic_triples: [{ subject: 'A', predicate: 'uses_port', object: '1' }], provenance: [] }),
    'A uses_port 1'
  );
  assert.equal(describeRecall({ semantic_triples: [], provenance: [] }), 'Keine passende Notiz gefunden.');
});
