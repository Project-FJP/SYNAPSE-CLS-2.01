import assert from 'node:assert/strict';
import { test } from 'node:test';
import { MAX_TOASTS, summarizeConnection, toastLifetimeMs } from './shellStatus.ts';

test('Status-Punkt: Python-API verbunden zählt, die fehlende OS-Bridge des Node-Servers nicht', () => {
  assert.equal(summarizeConnection(true, 'offline', 0, true).state, 'connected');
  assert.equal(summarizeConnection(true, 'ok', 3, false).state, 'connected');
  assert.match(summarizeConnection(true, 'ok', 3, false).detail, /3 Prozesse/);
});

test('Status-Punkt: eingeschränkt bei Bridge ohne Rechte oder bei Beispieldaten mit Bridge', () => {
  assert.equal(summarizeConnection(true, 'degraded', 0, true).state, 'limited');
  assert.equal(summarizeConnection(false, 'ok', 1, false).state, 'limited');
});

test('Status-Punkt: getrennt nennt im eigenen Fenster keine Verbindungsschritte', () => {
  const desktop = summarizeConnection(false, 'offline', 0, true);
  assert.equal(desktop.state, 'disconnected');
  assert.doesNotMatch(desktop.detail, /Einstellungen/);
  assert.match(summarizeConnection(false, 'offline', 0, false).detail, /Einstellungen/);
});

test('Status-Punkt: „Verbindet …“ nur, solange keine Verbindung steht', () => {
  const starting = summarizeConnection(false, 'offline', 0, true, true);
  assert.equal(starting.state, 'connecting');
  assert.equal(starting.label, 'Verbindet …');
  assert.doesNotMatch(starting.detail, /Einstellungen/);
  // Neu verbinden bei bestehender Verbindung: bleibt „Verbunden“, der Punkt pulsiert nicht.
  assert.equal(summarizeConnection(true, 'offline', 0, true, true).state, 'connected');
  assert.equal(summarizeConnection(false, 'offline', 0, true, false).state, 'disconnected');
});

test('Meldungen: Erfolg 4 s, Warnung 6 s, Fehler bleibt bis zum Schließen', () => {
  assert.equal(toastLifetimeMs('success'), 4000);
  assert.equal(toastLifetimeMs('info'), 4000);
  assert.equal(toastLifetimeMs('warn'), 6000);
  assert.equal(toastLifetimeMs('error'), null);
  assert.ok(MAX_TOASTS >= 3);
});
