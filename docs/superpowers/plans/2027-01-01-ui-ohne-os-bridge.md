# Oberfläche ohne OS-Bridge – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Kommt die Seite vom Python-Server, fragt die Oberfläche `/api/os/*` nicht mehr ab und zeigt nichts, was nur
mit der Node-Bridge geht.

**Architecture:**
- Ein Signal `hasOsBridge` in `src/engine/osClient.ts`. Es ist wahr genau dann, wenn `server.ts` das Meta-Token
  eingesetzt hat.
- `requestJson` fragt ohne Token nicht an.
- App und Bereiche blenden ihre Bridge-Teile über dieses Signal aus. Das Fenster `logs` verschwindet ohne Bridge aus
  dem Fensterzustand.

**Tech Stack:** React + TypeScript (Vite), Tests mit `node:test` über `tsx --test`, Typprüfung mit `tsc --noEmit`.

**Spec:** `docs/superpowers/specs/2027-01-01-ui-ohne-os-bridge-design.md`

## Global Constraints

- Nur Oberfläche: kein Python-Code, `--mode mcp` unverändert.
- Mit Bridge ändert sich nichts. Das gilt für den Node-Server und für `installers/windows/SYNAPSE-Observatory.bat`.
- `npm test` und `npm run lint` bleiben grün.
- Commits auf Deutsch mit
  `git -c user.name=Tuan -c user.email="$(git log -1 --format=%ae)" commit …`, gefolgt von der Zeile
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Kein Push, kein PR.
- Probeläufe nur mit `SYNAPSE_CONFIG_DIR`, `SYNAPSE_DATA_DIR` und `--db-path` im Scratchpad.
  - Installierte EXE und gemeinsame Datenbank nie anfassen.
  - In „Integrationen“ nie auf „Verbinden“ klicken.
  - Nur selbst gestartete Prozesse per PID beenden.

## Review Focus

1. **Altes gespeichertes Layout:** In `synapse_observatory_windows_v2` ist `logs` offen und zuoberst. Beim Start ohne
   Bridge zeigt die Fokusansicht „Übersicht“, nicht „Log & Terminal“ (Task 4, Schritt 3).
2. **Alt+4 ohne Bridge:** Der Druck tut nichts, es kommt kein Toast. Die Seitenleiste zeigt „Einstellungen (Alt+5)“,
   und Alt+5 öffnet die Einstellungen (Task 4, Schritt 3).
3. **„Fensterlayout zurücksetzen“ ohne Bridge:** Danach steht „Log & Terminal“ nicht wieder in der Seitenleiste
   (Task 4, Schritt 3).
4. **Node-Server mit `?shell=desktop`:** Alle Bridge-Teile sind sichtbar. Die Befehlspalette hat „Log & Terminal“ und
   „Diagnose-Selbsttest starten“, aber weiter nicht „API-Server starten“ (Task 4, Schritt 5).
5. **Einstellungen speichern ohne Bridge:** Es kommt der Erfolgs-Toast und kein Fehler-Toast. Nach dem Neuladen der
   Seite ist der Wert noch da (Task 4, Schritt 3).

---

### Task 1: `osClient` fragt ohne Token nicht an

**Files:**
- Modify: `src/engine/osClient.ts`
- Create: `src/engine/osClient.test.ts`
- Modify: `package.json`: den neuen Test in die Dateiliste von `"test"` eintragen

**Interfaces:**
- Produces: `export const hasOsBridge: boolean` in `src/engine/osClient.ts`.
  - Ausgewertet beim Laden des Moduls: `Boolean(getOsBridgeToken())`.
  - Ohne Bridge weist jede `osClient`-Methode mit einem `Error` ab, dessen Text `OS-Bridge` enthält.

- [ ] **Step 1: Failing test.** Neue Datei `src/engine/osClient.test.ts`.
  - Sie ersetzt `globalThis.fetch` durch eine Attrappe. Die zeichnet URL und Header auf und antwortet mit
    `new Response('{"status":"ok"}', { status: 200 })`.
  - `t.after` stellt `fetch` wieder her und ruft `setOsBridgeToken(undefined)`.
  - `osClient fragt ohne OS-Token nicht an (Seite vom Python-Server)`:
    `await assert.rejects(osClient.getHealth(), /OS-Bridge/)`, ebenso für `osClient.saveWindows([])`, danach
    `assert.equal(calls.length, 0)`.
  - `osClient schickt mit OS-Token das Token mit (Node-Server)`: erst `setOsBridgeToken('bridge-token')`, dann
    `await osClient.getHealth()`. Danach gilt `calls.length === 1`, `calls[0].url === '/api/os/health'` und
    `calls[0].headers.get('X-Synapse-OS-Token') === 'bridge-token'`.
- [ ] **Step 2:** `npx tsx --test src/engine/osClient.test.ts`. Erwartet: Test 1 ist FAIL, weil die Ablehnung
  ausbleibt; Test 2 ist PASS.
- [ ] **Step 3: Umsetzen.**
  - In `requestJson`, nach der Prüfung von `timeoutMs`: Ohne `getOsBridgeToken()` wirf
    `new Error('Keine OS-Bridge: nur mit dem Node-Server verfügbar (npm run dev / npm start).')`. Dabei kein
    `fetch`.
  - Mit Token setzt `requestJson` den Header wie bisher.
  - Dazu `export const hasOsBridge`.
  - Eine Kommentarzeile sagt, warum: Nur `server.ts` setzt das Token ein.
- [ ] **Step 4:** `npx tsx --test src/engine/osClient.test.ts`, dann `npm test`. Erwartet: PASS, 82 Tests.
- [ ] **Step 5:** `npm run lint` ist grün. Commit: `fix(ui): Ohne OS-Bridge fragt osClient /api/os nicht mehr ab`.

### Task 2: App ohne Bridge – keine Abfragen, kein „Log & Terminal“

**Files:**
- Modify: `src/App.tsx`
- Modify: `src/components/DesktopShell.tsx`

**Interfaces:**
- Consumes: `hasOsBridge` (Task 1).
- Produces: Das Modul `App.tsx` bekommt `function availableWindows(list: DesktopWindowState[]): DesktopWindowState[]`.
  Ohne Bridge entfernt sie die Einträge mit `kind === 'logs'`, mit Bridge gibt sie `list` unverändert zurück.

- [ ] **Step 1: App-Zustand und Abfragen.**
  - `useState` für `osHealthStatus` startet mit `hasOsBridge ? 'ok' : 'offline'`.
  - `refreshOsData` kehrt ohne Bridge sofort zurück.
  - `warnHydrationError` warnt nur mit Bridge.
  - `persistWindows` schreibt ohne Bridge nur nach localStorage und plant kein `saveWindows`.
- [ ] **Step 2: Fenster.**
  - Beide Rückgaben des Anfangszustands von `windows` laufen durch `availableWindows`.
  - Ebenso das Ergebnis von `updater(prev)` in `updateWindows`. Das deckt auch „Layout zurücksetzen“ an allen drei
    Stellen ab.
- [ ] **Step 3: Aktionen.**
  - `handleOpenDiagnosticsAndRun` startet `handleRunDiagnostics` nur mit Bridge.
  - Die Befehlspalette lässt ohne Bridge `nav-logs`, `ops-start-api` und `ops-selftest` weg. Die bestehende Regel
    „ohne `ops-start-api` bei `isDesktopShell`“ bleibt.
  - Die Beschreibung von `nav-diagnostics` lautet ohne Bridge `'Tastaturkürzel und Glossar'`.
- [ ] **Step 4: Seitenleiste.** In `DesktopShell` ist die Kürzel-Nummer
  `(AREA_ORDER as readonly string[]).indexOf(win.id) + 1` statt `i + 1`.
- [ ] **Step 5:** `npm run lint` und `npm test` sind grün. Commit:
  `fix(ui): Ohne OS-Bridge kein Abfragen, kein Bereich „Log & Terminal“`.

### Task 3: Bereiche blenden ihre Bridge-Teile aus

**Files:** Modify `src/components/windows/SessionsAgentsWindow.tsx`, `HelpDiagnosticsWindow.tsx`,
`SettingsWindow.tsx` und `MainObservatoryWindow.tsx`.

**Interfaces:**
- Consumes: `hasOsBridge` (Task 1), per Import wie `isDesktopShell`.
- Die Teile werden ohne Neueinrücken umschlossen, so wie es `SettingsWindow` schon mit `{!isDesktopShell && (…)}`
  tut.

- [ ] **Step 1:**
  - **Sitzungen & Agenten:** Die Section „Hintergrundprozesse & System-Dienste“ erscheint nur mit Bridge.
  - **Hilfe & Diagnose:** Die Sections „Systeminformationen & Diagnose-Selbsttests“ und „Dateisystem-Inspektor“
    erscheinen nur mit Bridge.
  - **Einstellungen:** Der Knopf „Neu laden“ und die Felder „Export-Unterordner“ und „Max. gespeicherte
    Log-Einträge“ erscheinen nur mit Bridge.
  - **Übersicht, Fehlerfeld:** Die Knöpfe „Selftest starten“ und „Logs öffnen“ bzw. „Diagnose öffnen“ erscheinen nur
    mit Bridge.
- [ ] **Step 2:** `npm run lint`, `npm test` und `npm run build` sind grün. Commit:
  `fix(ui): Ohne OS-Bridge keine Prozesse, Selbsttests und Bridge-Einstellungen`.

### Task 4: Probeläufe

- [ ] **Step 1:** Python-Server aus diesem Worktree in der Sandbox starten.
  - Aufruf: `--mode api --static-dir <worktree>/dist --port 18765`, mit `PYTHONPATH=<worktree>/synapse_cls`.
  - Einen Einmalcode holen: `POST /api/launch-code` mit dem `secret` aus `running-ui.json`.
- [ ] **Step 2:** Im eingebauten Browser `http://127.0.0.1:18765/?shell=desktop#code=<code>` öffnen und 20 s
  warten. Erwartet: `read_network_requests` mit `/api/os` findet nichts.
- [ ] **Step 3: Prüfen.**
  - Seitenleiste ohne „Log & Terminal“, „Einstellungen (Alt+5)“.
  - Befehlspalette ohne „Log & Terminal“, „API-Server starten“ und „Diagnose-Selbsttest starten“.
  - Die ausgeblendeten Teile aus Task 3 fehlen.
  - Review Focus 1, 2, 3 und 5. Für Punkt 1 das Layout per `javascript_tool` in localStorage setzen und die Seite
    neu laden.
  - Server per `/api/shutdown` beenden, den Tab vorher schließen.
- [ ] **Step 4:** Node-Server aus diesem Worktree mit `node --import tsx server.ts` starten.
  - Umgebung: `PORT=3917`, `SYNAPSE_DATA_DIR` und `SYNAPSE_CONFIG_DIR` im Scratchpad.
  - Nichts starten oder verbinden.
- [ ] **Step 5:** `http://127.0.0.1:3917/?shell=desktop` öffnen. Erwartet:
  - `/api/os/*` antwortet mit 200.
  - „Log & Terminal“ zeigt Einträge.
  - Prozessbereich, Selbsttest und „Neu laden“ sind da.
  - Review Focus 4 ist erfüllt.
  - Dann den Server per PID beenden.
