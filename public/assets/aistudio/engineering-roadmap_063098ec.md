# SYNAPSE-CLS — Technisches Gesamtaudit & Engineering-Roadmap

**Stand:** 2026-12-20  
**Modus:** Strikte Analyse-Phase (kein Produktivcode geändert)  
**Scope:** Python-Core (`synapse_cls/`), FastAPI (`synapse_cls/synapse_cls/api/app.py`), FastMCP (`synapse_cls/synapse_cls/mcp/server.py`), Observatory-UI (`src/`), Express-OS-Bridge (`src/server/osBridge.ts`), Launcher/Packaging (`server.ts`, `electron/main.cjs`, `installers/`, `scripts/`)

---

## 1. Executive Summary

`SYNAPSE-CLS` verfügt über eine durchdachte Zwei-Schicht-Architektur (RAM-Compute-Kernel aus `InvertedSDRIndex`, `WorkingMemoryBuffer`, `HippocampalMemorySystem`, `NeocorticalSemanticMemory`, `BasalGangliaProceduralMemory` + `SQLiteWALManager` mit Content-Hash-Verifikation und 4-%-Circuit-Breaker) sowie eine visuell konsistente Multi-Window-Observatory-UI.

Die ganzheitliche Code- und Laufzeitprüfung zeigt jedoch **kritische Integrationsbrüche zwischen den Schichten** sowie **unvollständige v5.0-Refaktorierungen**, die den produktiven Einsatz als Antigravity-MCP-Plugin und als Live-Observatory aktuell blockieren:

1. **Blockierende v5.0-Core-Inkonsistenzen (Python):** Nach dem v5.0-Upgrade fehlen in `QuantumMathConfig` (`synapse_cls/synapse_cls/config.py`) mehrere Attribute (`low_rank_bond_dim`, `qubo_redundancy_weight`, `use_quantum_walk_reasoning`, `quantum_walk_max_subgraph`), die von `sdr.py`, `engine.py`, `extensions.py` und `app.py` gelesen werden. Zudem weichen Signaturen und Felder in `quantum_math.py` (`QuantumWalkGraphReasoner`, `qubo_select_diverse_replay_batch`, `LowRankTensorProjector`) von `extensions.py`, `engine.py`, `models.py` (`QuantumWalkHit`) und `test_quantum_and_benchmarks.py` ab.
2. **MCP-Server noch nicht LLM-/Plugin-reif:** Alle 14 `@mcp.tool()`-Funktionen in `synapse_cls/synapse_cls/mcp/server.py` haben **keine Docstrings**, nutzen untypisierte `str`/`dict`-Parameter statt `Literal`/`SemanticTriple`-Schemas, besitzen **keine** Fehlerbehandlung und teilen beim Parallelbetrieb mit dem API-Daemon nicht den RAM-Index (Cross-Prozess-Desynchronisation). Eine Antigravity-Plugin-Struktur (`plugin.json`, `mcp_config.json`, `skills/`, `rules/AGENTS.md`) fehlt vollständig.
3. **Frontend ↔ Backend Contract-Brüche & stille Demo-Fallbacks:** Drei zentrale Live-Endpunkte (`/api/conflicts/detailed`, `/api/reason`, `/api/quantum/status`) passen strukturell nicht zu den TypeScript-Typen in `src/types/synapse.ts`. Bearer-Auth (`SYNAPSE_API_TOKEN`) fehlt im Frontend komplett, 7 Backend-Endpunkte/Features bleiben ungenutzt (u. a. `/audit`, `/policies/procedural`, `/api/quantum/config`, `/api/obsidian/sync`, `/agents/{id}/policy`-Liste), und bei Fehlern oder leerer DB fällt `src/App.tsx` still auf statische Demo-Daten zurück.
4. **OS-Bridge-Simulatoren statt echtem Python-Lifecycle:** `src/server/osBridge.ts` erkennt keine `.venv`-Umgebungen, besitzt kein Prozessprofil für den FastAPI-Daemon (`--mode api`) und startet stattdessen drei Node-Mock-Worker (`scripts/synapse-worker.mjs`) mit hartcodierten Fantasiezahlen.
5. **Hohe kognitive Last & fehlende Baseline-Verifizierbarkeit:** Verschachtelte 3-Ebenen-Navigation (Fenster → Main-Tabs → Kognition-Tabs), unerklärte Neuro-/Quanten-Akronyme, fehlende Bestätigung vor destruktivem Unlearning und eine auf dem Zielsystem nicht installierte Python-/Node-Toolchain verhindern aktuell einen reibungslosen First-Run und grüne CI-Checks vor Ort.

---

## 2. Detailanalyse entlang der 4 Prüfachsen

### Achse 1: MCP-Plugin-Fähigkeit

#### 1.1 Bewertung der 14 Tools & Resource `synapse://context/briefing` (`synapse_cls/synapse_cls/mcp/server.py`)

| Bereich | Beobachteter Ist-Zustand (`server.py`) | Bewertung & Auswirkung auf LLMs |
| :--- | :--- | :--- |
| **Tool-Docstrings & LLM-Guidance** | Weder die 14 `@mcp.tool()`-Wrapper (`Z. 302–505`) noch `SynapseMCPTools` (`Z. 22–290`) besitzen Docstrings. | **Kritisch.** FastMCP exportiert den Python-Docstring als MCP-`description`. LLMs erhalten 14 Tools ohne Zweck, Vorbedingungen, Rückgabeformat oder Abgrenzung (z. B. `recall` vs. `recall_formatted`, `reconsolidate` vs. `resolve_memory_conflict`). |
| **Parameter-Schemata (`Literal`, `Field`, `SemanticTriple`)** | `create_mcp_server` degradiert `output_format` (`Z. 343, 362`), `decision` (`Z. 438`) und `preset_name` (`Z. 458`) zu plain `str` mit `# type: ignore[arg-type]`. `triples`, `new_triples`, `confirmed_triples` sind untypisierte `list[dict[str, Any]]`. | **Hoch.** Im generierten JSON-Schema fehlen `enum`-Constraints für `preset_name`, `decision`, `output_format`, `role_preset`, `semantic_backend`, `hash_algorithm` sowie das Subschema für `SemanticTriple` (`subject`, `predicate`, `object`, `confidence`). |
| **Tool-Redundanz & -Lücken** | `recall` (`Z. 335`) und `recall_formatted` (`Z. 359`) rufen dieselbe Methode auf. Umgekehrt existieren zu `resolve_memory_conflict` und `review_hypothesis` **keine** Read-Tools zum Auflisten offener Konflikte (`list_open_conflicts_detailed`) oder Hypothesen (`list_hypotheses`). Auch `audit`, `sleep` und `obsidian_sync` fehlen als MCP-Tools. | **Hoch.** Ein Agent kann `review_hypothesis` oder `resolve_memory_conflict` ohne vorheriges Auslesen der IDs kaum aufrufen (`get_agent_briefing` zeigt max. 3 Konflikte und keine `triple_id`s für Hypothesen). |
| **Versteckte Schema-/Config-Bugs** | `set_quantum_config` (`Z. 285, 491`) übergibt `use_quantum_walk_reasoning`, während `QuantumMathConfig` (`config.py:17`) `use_quantum_walk` definiert -> Parameter wird durch Pydantic still verworfen. Zudem defaultet `agent_id="system_admin"` (`Z. 258, 486`). | **Hoch.** Toggle ist wirkungslos; Default `"system_admin"` erlaubt es unprivilegierten MCP-Clients, sich als Admin auszugeben, sofern der Host keinen festen `agent_id` erzwingt. |
| **Resource `synapse://context/briefing`** | `briefing_resource()` (`Z. 506–508`) ohne Docstring, ohne `mime_type="text/markdown"` und starr auf `max_chars=2400`. | **Mittel.** Funktional vorhanden, aber ohne MIME-Metadaten und Beschreibung im Resource-Listing. |
| **Fehlerbehandlung** | Keine `try/except`-Blöcke in `SynapseMCPTools` oder den Wrapper-Funktionen. | **Hoch.** `GovernanceDeniedError`, `RateLimitExceededError`, `EpisodeNotFoundError`, Pydantic `ValidationError` und `ValueError` schlagen als rohe Stacktrace-Exceptions durch statt strukturierter MCP-Fehler mit Handlungshinweis. |

#### 1.2 `SYNAPSE_DB_PATH`-Konsistenz & Multi-Prozess-Verhalten

1. **Einheitlicher Default, aber fehlendes `.env`-Auto-Loading in Python:**  
   `__main__.py` (`Z. 88, 100–144`) und `cli.py` nutzen `resolve_runtime_paths()` (`ops.py:41–102`), was `SYNAPSE_DB_PATH` → `SYNAPSE_DATA_DIR/synapse.db` → `XDG_DATA_HOME/synapse-cls/synapse.db` auflöst. Obwohl `synapse-ctl init` (`cli.py:44–63`) eine `.env` in `~/.config/synapse-cls/.env` erzeugt, laden weder `__main__.py` noch `cli.py` diese Datei automatisch (im Gegensatz zu `osBridge.ts:112–130` und `scripts/update.sh:20–25`).
2. **Windows-Tilde-Inkonsistenz:**  
   `setupGenerator.ts:87` setzt `SYNAPSE_DB_PATH` auf `'~/.local/share/synapse-cls/synapse.db'`. Python `Path.expanduser()` löst `~` auf Windows auf (`C:\Users\<user>\.local\share\...`), aber `osBridge.ts:105–152` expandiert ein eventuell in `.env` stehendes `~` **nicht**, und MCP-Hosts reichen `env`-Strings unverändert an Node/andere Tools weiter.
3. **Cross-Prozess-RAM-Desynchronisation (Architektur-Lücke):**  
   `SynapseEngine` hält `InvertedSDRIndex`, `WorkingMemoryBuffer`, `HippocampalMemorySystem`, `NeocorticalSemanticMemory` und `BasalGangliaProceduralMemory` **pro Prozess im RAM** und hydriert nur bei `initialize(hydrate=True)` (`engine.py:330–373`). Laufen FastAPI (`--mode api`) und MCP (`--mode mcp`) als getrennte Prozesse gegen dieselbe `SYNAPSE_DB_PATH`-SQLite-WAL-Datei, sieht die jeweils andere Instanz neue Episoden/Konflikte/Unlearns **nicht** in ihrem RAM-Index (`/recall`, `/api/reason` bleiben stale). Zudem liefert `server.py` kein eigenes `__main__`-Entrypoint-Skript (`python -m synapse_cls.mcp.server` schlägt still ohne Output fehl).

#### 1.3 Eignung als Antigravity-Plugin

Gemäß den Antigravity-Plugin-Spezifikationen (`plugin.json`, `mcp_config.json`, `skills/*/SKILL.md`, `rules/AGENTS.md`) existiert im Repo aktuell **kein** Plugin-Paket. Für ein natives Antigravity-Plugin sind folgende Punkte entscheidend:
- **`plugin.json`:** Darf ausschließlich bekannte Top-Level-Felder (`name`, `displayName`, `version`, `description`, `author`, `homepage`, `repository`, `logo`, `suggestedPrompts` [max. 3], `disabled`) führen; unbekannte Felder werden laut Spec still verworfen.
- **`mcp_config.json`:** Server-Key muss mit dem Plugin-Namen präfixiert sein (`"synapse-cls"`), da MCP-Servernamen global kollidieren. Ein starrer `.venv/bin/python`-Pfad funktioniert nicht plattformübergreifend (Windows `.venv\Scripts\python.exe` vs. Unix `.venv/bin/python`) — benötigt wird ein portabler Launcher oder ein per `console_scripts` im PATH registriertes `synapse-cls-mcp` bzw. `synapse-cls --mode mcp`.
- **`rules/AGENTS.md`:** Plain Markdown ohne Frontmatter (< 24 KB), stets aktiv bei aktiviertem Plugin; ideal für verbindliche Memory-Regeln (Agent-ID, Recall-first, Schreibdisziplin, Bestätigungspflicht bei `unlearn_tag` und `resolve_memory_conflict`).
- **`skills/<skill>/SKILL.md`:** Progressive Disclosure mit YAML-Frontmatter (`name`, `description`) für Workflows rund um Session-Briefing/Recall, Konflikt-/Hypothesen-Triage und Vault-Sync/Maintenance.

---

### Achse 2: Anwendungsfunktionen (Frontend ↔ Backend / OS-Bridge)

#### 2.1 Vollständige Endpunkt-Abdeckung (`synapse_cls/api/app.py` vs. `src/`)

| Backend-Endpunkt (`app.py`) | Frontend-Nutzung | Synchronisationsstatus & konkrete Defekte |
| :--- | :--- | :--- |
| `GET /health` | `apiClient.ts:9–23` | **Teilweise:** Bei aktiver Bearer-Auth liefert `/health` nur `{"status":"ok"}` (`app.py:288`), ohne `semantic_backend`. |
| `GET /api/state` | `App.tsx:342–409` | **Teilweise:** Übernimmt Zähler, lässt aber `ca3LoadPct`, `dopamineRpe`, `noradrenalineSurprise`, `acetylcholineGate`, `hardware`, `auditLog`, `policies`, `agents` auf lokalen Demo-Daten. `preset` wird ignoriert. |
| `GET /api/episodes/recent` | `App.tsx:353–396` | **Fehlerhaft:** Bei leerer DB (`episodes.length === 0`) fällt `App.tsx:379,407` still auf Demo-Episoden zurück. `app.py:358` sendet `conflict_links` nicht, obwohl `App.tsx:365,394` es erwartet. |
| `POST /remember` | `App.tsx:751–781` | **Fehlerhaft:** Fire-and-forget ohne `await`; Fehler (`403`/`429`) und `dropped_by_predictive_coding` werden verschluckt. UI zeigt Ergebnis der lokalen Regex-Simulation. `symbols`, `triples`, `context`, `ttl_seconds`, `role_preset` fehlen in `TraceSimulator.tsx`. |
| `POST /recall` | `App.tsx:783–820`, `RetrievalAudit.tsx` | **Fehlerhaft:** Bei Fehler (`return null`) stiller Fallback auf lokalen Mock (`RetrievalAudit.tsx:87`). `shaDigest`, 64-Bit-SDR-Grid, `Conflict Quarantine Alert` (`L406` hardcoded) und `Replay Consolidation` (`L393` hardcoded) aktualisieren sich im Live-Modus nicht. |
| `POST /reconsolidate` | `App.tsx:725–749`, `RetrievalAudit.tsx` | **Fehlerhaft:** Nur wenn `trustedInternal === true`; fire-and-forget mit stillem `.catch(() => {})` plus paralleler lokaler Demo-Mutation. |
| `POST /unlearn` | `App.tsx:703–723`, `ConsolidationPruning.tsx` | **Teilweise:** Fehler werden verschluckt; UI erzeugt gefälschtes lokales `unlearnCertificate` statt echte Zähler aus `UnlearnResult` anzuzeigen. Blast-Radius im UI ist reine Client-Schätzung (`* 3`, `* 8`). |
| `POST /sleep` | `App.tsx:642–663` | **Teilweise:** Funktioniert im Live-Modus, fällt bei API-Fehler aber kommentarlos auf lokalen Mock zurück. |
| `POST /prune` | `App.tsx:665–694` | **Teilweise:** Ignoriert `settings.pruneRetentionThreshold` und `compress_only`; übernimmt `baseline_error_rate` / `post_prune_error_rate` nicht in `state.lastValidationErrorDelta`. |
| `POST /api/policy/select` | `App.tsx:822–845`, `TraceSimulator.tsx` | **Teilweise:** Sendet nur `tags: tokens` (`context_cues: []`, `goal: ''`), Fehler fallen still auf lokalen Mock zurück. |
| `GET /policies/procedural` | **Nicht angebunden** | **Fehlt:** `TraceSimulator` nutzt statische Demo-Policies (`pol_b2_park_recall` etc.), solange kein `/api/policy/select`-Klick erfolgt; Gesamtliste fehlt komplett. |
| `GET /conflicts` | **Nicht angebunden** | **Redundant zu `/api/conflicts/detailed`:** Nicht direkt genutzt. |
| `GET /api/conflicts/detailed` | `CognitiveObservatoryPanel.tsx:151` | **Kritischer Contract-Bruch:** Backend (`models.py:314–332`) liefert flache Felder (`existing_target_id`, `new_episode_id`, ...); UI (`src/types/synapse.ts:105–121`, `CognitiveObservatoryPanel.tsx:928–984`) erwartet verschachtelte `existing_target` / `new_episode`-Objekte → UI zeigt im Live-Modus „unbekannt“ und 0 Tripel. |
| `POST /api/conflicts/resolve` | `CognitiveObservatoryPanel.tsx:358` | **Funktional im Panel**, aber ohne zentrale Fehler-/Auth-Pipeline (`raw fetch`) und ohne `confirmed_triples`-Editor. |
| `GET /audit` | **Nicht angebunden** | **Fehlt:** `CognitiveOverview.tsx` / `synapseEngine.ts` zeigen hartcodierte Fake-Audit-Einträge. |
| `GET/PUT /agents/{agent_id}/policy` | `App.tsx:847–886` (`PUT` only) | **Fehlerhaft:** Kein Backend-Endpoint `GET /agents` zum Listen aller Agent-Policies; `GET /agents/{id}/policy` ungenutzt. UI zeigt nur Demo-Agenten (`claude`, `chatgpt`, `gemini`, `local_llama`), nicht `system_admin`/`hermes`/`dashboard_ui`. `PUT` auf `local_llama` scheitert still (`404`/`.catch`). `handleAddClient` (`App.tsx:888`) persistiert nicht im Backend. |
| `GET /api/timeline` | `CognitiveObservatoryPanel.tsx:296` | **Teilweise:** `include_quarantined` und `limit` nicht konfigurierbar; Eingabe erfordert rohe Unix-Sekunden. |
| `POST /api/reason` | `CognitiveObservatoryPanel.tsx:324` | **Kritischer Crash + Contract-Bruch:** 1) Backend crasht bei `use_quantum_walk=True` wegen Signatur-/Modell-Mismatches in `extensions.py` vs. `quantum_math.py` & `models.py` (`QuantumWalkHit`). 2) `ReasoningPathRecord.readable_chain` ist ein `@property` und fehlt im JSON (nur `chain_text` wird gesendet), UI rendert `p.readable_chain` → leere Pfadkarten. |
| `GET /api/quantum/status` | `CognitiveObservatoryPanel.tsx:153` | **Contract-Mismatch:** UI erwartet `config.use_quantum_walk_reasoning` (`src/types/synapse.ts:99`), Backend liefert `config.use_quantum_walk` (`config.py:17`). |
| `POST /api/quantum/config` | **Nicht angebunden** | **Fehlt im UI** (keine Toggles für Phasor/QUBO/Low-Rank/MarginGuard/Hash). **Bug im Backend:** `app.py:141–147` deklariert 4 Felder, die in `QuantumMathConfig` nicht existieren. |
| `GET/POST /preset` | `CognitiveObservatoryPanel.tsx:150,187` | **Teilweise:** Preset-Wechsel möglich, aber keine UI für Preset-Overrides (`recency_half_life_hours`, `sleep_idle_seconds`, `enable_sleep_llm`). |
| `GET /api/hypotheses`, `POST /api/hypotheses/{id}/review` | `CognitiveObservatoryPanel.tsx:152,395` | **Funktional (vorbehaltlich Auth)**, nutzt jedoch `raw fetch` ohne Bearer-Token. |
| `GET /api/briefing`, `/api/export/markdown`, `/api/formatted-export` | `CognitiveObservatoryPanel.tsx:216,241,264` | **Funktional (vorbehaltlich Auth)**, nutzt `raw fetch` ohne Bearer-Token. |
| `POST /api/obsidian/sync` | **Nicht angebunden** | **Fehlt im UI:** „Obsidian .md“ lädt nur eine einzelne lokale Datei im Browser herunter, statt serverseitig `00_Synapse_Memory/` atomar zu synchronisieren. |
| **Bearer-Auth (`SYNAPSE_API_TOKEN`)** | **Komplett fehlend** | `apiClient.ts` und die 12 `fetch()`-Calls in `CognitiveObservatoryPanel.tsx` senden keinen `Authorization: Bearer <token>`-Header; `SettingsWindow.tsx` hat kein Token-Feld. |

#### 2.2 Rein lokal simulierte Funktionen & wirkungslose Einstellungen

- **Statische / rein simulierte UI-Teile:**
  - `TraceSimulator.tsx` (`Z. 118–165, 322–355`): Alle 4 Szenario-Simulationen (`parking`, `port`, `adversarial`, `outage`) sind fest verdrahtete Schritt-Texte aus `SIMULATION_SCENARIOS` (`synapseEngine.ts:157–290`).
  - `CognitiveOverview.tsx`: `GRAPH_NODE_INSPECTOR` (`1,420 tok/s`, `1.9 ms`, ...), Neuromodulator-Balken (`Dopamine`, `Noradrenaline`, `Acetylcholine`), Hardware-Box (`VRAM 11.2/16 GB`) und `Recent Episodic Encodings` (bei Offline/leerer DB) sind statische Mockwerte.
  - `ConsolidationPruning.tsx`: `Next Macro-Cycle in 03:42h` (`Z. 45`), Retention-Score-Histogramm (`Z. 89–121`, statische SVG-`<rect>`s) und die 3 `Hard Guards`-Switches (`Z. 138–180`) beeinflussen das Backend nicht.
  - `DashboardWindow.tsx` / `App.tsx:420–433`: `TimeSeriesPoint` generiert synthetischen Jitter (`(now % 17) - 8`) auf `predictionErrorHistory` statt realer API-Telemetrie.
- **Persistierte, aber funktionslose Settings (`SettingsWindow.tsx` / `settingsValidator.ts`):**
  `autoConnectBackend` (wird in `App.tsx` nirgends gelesen!), `pruneRetentionThreshold` (wird nicht an `POST /prune` gesendet; `synapseEngine.ts:667` und `ConsolidationPruning.tsx:74` hardcoden `0.28`), `maxPruningErrorDelta` und `wmCapacity` (werden nicht an die Python-Engine übertragen).

#### 2.3 Fehler & Lücken in `src/server/osBridge.ts` (und Launcher/Packaging)

1. **Python- & `.venv`-Erkennung (`osBridge.ts:157, 192, 495–506`):**  
   `createDefaultProfiles` und `probePython()` prüfen nur `'python'` (Windows) bzw. `'python3'` (Unix) im globalen `PATH`. Es findet **keine** Suche nach `.venv\Scripts\python.exe` (Windows), `.venv/bin/python` (macOS/Linux), `~/.local/share/synapse-cls-app/.venv/bin/python`, `SYNAPSE_PYTHON_BIN` oder dem Windows-Launcher `py -3` statt. Zudem prüft `probePython()` nur `--version`, nicht ob `synapse_cls`, `fastapi` und `mcp` importierbar sind. Auf Windows triggert bloßes `python` zudem oft den nicht-ausführbaren Microsoft-Store-App-Alias.
2. **Simulierte OS-Worker statt echtem FastAPI-/MCP-Prozess (`osBridge.ts:154–203`, `scripts/synapse-worker.mjs`):**  
   Die Profile `synapse-memory-worker`, `synapse-sleep-daemon` und `synapse-mcp-bridge` starten `scripts/synapse-worker.mjs`, einen reinen Node-Heartbeat-Generator mit statischen Scheinwerten (`indexedTraces: 1842 + tick`, `activeClients: 2`), ohne jede Verbindung zur SQLite-WAL-DB oder `synapse_cls`. Ein Profil zum Starten von `python -m synapse_cls --mode api` fehlt gänzlich.
3. **Prozess-Lifecycle & Windows-Spezifika (`osBridge.ts:322–471`):**
   - `stopProcess` (`Z. 435–451`) schreibt `'shutdown\n'` nach `stdin` (nur von `synapse-worker.mjs` verstanden) und sendet `SIGTERM` / `SIGKILL`. Unter Windows terminiert Node `child.kill('SIGTERM')` hart ohne Graceful-Shutdown, sodass Python `engine.close()` / `MarginGuard`-Persistenz / `BackgroundSleepScheduler.stop()` überspringt.
   - `startProcess` (`Z. 399–405`) wartet pauschal `120 ms` und meldet danach `running` (HTTP 200), auch wenn Python nach 200 ms mit `ModuleNotFoundError` abstürzt.
   - One-Shot-Befehle wie `python-core-selftest` fallen bei Exit-Code `0` sofort zurück auf `status: 'stopped'` statt eines eigenen `completed`/`passed`-Zustands.
   - `diagnostics/run` (`Z. 925–933`) startet/stoppt `synapse-memory-worker` direkt über die Runtime-Map und manipuliert damit Prozesszustand und Logs während des Betriebs.
4. **Datenpfad- & Launcher-Diskrepanzen:**
   - `server.ts:12–14` speichert OS-Bridge-Daten in `<repo>/.synapse-data`, während `resolveUnifiedSynapseEnv()` (`osBridge.ts:105–152`) `SYNAPSE_DB_PATH` auf `~/.local/share/synapse-cls/synapse.db` auflöst (ohne `~`-Expansion bei expliziter `.env`-Angabe).
   - `electron/main.cjs:68` spawnt `process.execPath` (= Electron-Binary) mit `server.ts` (TypeScript-Quelle!), und `package.json` `"start": "node server.ts"` (ebenso `start.sh:15`, `SYNAPSE-Observatory.bat:16`) scheitert unter Node 20 LTS (in `DOCS_DESKTOP.md:33` als unterstützt dokumentiert) bzw. benötigt `tsx` oder ein transpiliertes `dist-server/`.

---

### Achse 3: Benutzerfreundlichkeit (UX/UI) & Kognitive Last

| Bewertungsdimension | Beobachtete Problemlage | Konkrete Auswirkung |
| :--- | :--- | :--- |
| **First-Run & Einstiegshürde** | Keine geführte Ersteinrichtung, kein „Python-Backend hier starten“-Button. Nutzer startet auf 3 offenen Fenstern mit komplexen Metriken; Live-Verbindung erfordert manuelles CLI-Setup, manuelles Starten von `--mode api` und manuelles Klicken auf „Python API verbinden“ (da `autoConnectBackend` per Default `false` ist und in `App.tsx` ignoriert wird). | Hohe Abbruchrate für Erstnutzer; Unklarheit, warum das System nach Installation noch nichts „weiß“. |
| **Transparenz Demo vs. Live** | Standardmäßig sind 42.810 Traces, 8.420 Semantik-Knoten, 4 Agenten und 3 „OS-Prozesse“ sichtbar, garniert mit Labels wie `System OK`, `LIVE GAIN`, `Live-Metriken`, `ATTESTED`. Selbst bei aktivem Backend bleiben Sub-Module bei leerer DB (`App.tsx:379`), bei Fehlern (`RetrievalAudit.tsx:66–100`) oder bei fehlenden Endpunkten (`/audit`, `/agents`) still auf Demo-Daten. | **Schweres Vertrauens- und Debugging-Problem:** Nutzer können echte Daten nicht zuverlässig von Demo-Fakes unterscheiden. |
| **Fenster-Überladung & Navigation** | 3 offene Fenster beim Start + 5 Sub-Tabs in `MainObservatoryWindow` + 4 Sub-Sub-Tabs in `CognitiveObservatoryPanel` (= 3 Navigationsebenen). Doppelte Fenster-Leiste (Footer-Taskbar + Buttons in `MainObservatoryWindow.tsx:160–182`). Zwei nahezu identische Popout-Buttons in `WindowFrame.tsx:164–186`. Unter `< 960px` stapeln sich alle Fenster zu langen Scroll-Wänden. | Kognitive Überfrachtung, Orientierungsverlust bei kleinen Bildschirmen (`1280×720` / Laptops). |
| **Fachbegriffe & Sprachmix** | Ungeklärte Akronyme (`SDR`, `CA3`, `k-WTA`, `MarginGuard`, `Phasor`, `QUBO`, `Low-Rank`, `RPE`, `ACh`, `4%-Circuit-Breaker`, `TOON`) ohne Tooltips oder Glossar. Mix aus Deutsch und Englisch innerhalb derselben Ansicht (`Schlaf & Pruning` vs. `Safe Pruning`, `Cascade Purge & Verify`). Rohe Unix-Sekunden-Inputs in der Timeline (`CognitiveObservatoryPanel.tsx:648–669`) und roher JSON-Array-String für `modality_tokens` (`TraceSimulator.tsx:182`). | Ohne Hintergrundwissen zu Neuroscience/VSA-Mathematik kaum bedienbar; fehleranfällige Eingaben. |
| **Fehler-Feedback & Destruktivität** | Viele API-Fehler werden durch `.catch(() => {})` geschluckt (`App.tsx:739,769,858,873`). „Cascade Purge & Verify“ (`ConsolidationPruning.tsx:242`) ist als `IRREVERSIBLE` markiert, feuert aber sofort ohne Bestätigungsdialog. Bei `401 Unauthorized` fehlt jeglicher Hinweis auf `SYNAPSE_API_TOKEN`. | Risiko versehentlicher Datenlöschung; „stille“ Schreibfehler im Live-Betrieb. |
| **Tastaturbedienung & A11y** | Global Shortcuts (`Ctrl/Cmd+Shift+N`, `Ctrl/Cmd+1..6`, `F1`, `Escape`) kollidieren teils mit Browser-Shortcuts (Tab-Wechsel, Inkognito-Fenster). `WindowFrame` hat kein Keyboard-Move/-Resize und kein `Ctrl+W`/`Alt+F4`. Klickbare Prozesskarten (`SessionsAgentsWindow.tsx:94` `<article onClick>`) sind nicht per Tastatur fokussierbar. `role="tablist"`-Komponenten (`MainObservatoryWindow`, `CognitiveObservatoryPanel`, `ClaudeSetupPanel`) fehlen Arrow-Key-Navigation und `aria-controls`. | Eingeschränkte Tastaturnutzung und Screenreader-Konformität. |

---

### Achse 4: Test- & Build-Baseline (Ist-Zustand)

#### 4.1 Direkt beobachtete Prüfläufe (Windows-Host / Sandbox, Stand 2026-12-20)

| Prüfkommando | Ergebnis | Beobachtete Ausgabe / Ursache |
| :--- | :--- | :--- |
| `pytest synapse_cls/tests -v -m "not benchmark"` | **Nicht ausführbar (Exit 1)** | `pytest` ist nicht installiert; `python` verweist nur auf den nicht zugänglichen Windows-Store-App-Execution-Alias (`python3.exe` unter `WindowsApps`), kein `.venv/` im Repo vorhanden, kein `ruff` auf PATH. |
| `npm run lint` (via `npm.ps1` / `npm.cmd run lint`) | **Fehlgeschlagen (Exit 1)** | `npm.ps1` durch PowerShell-ExecutionPolicy blockiert; `npm.cmd run lint` meldet `'tsc' ist entweder falsch geschrieben oder konnte nicht gefunden werden`, weil `node_modules/` im Workspace fehlt (`False`). |
| `npx --yes tsx --test ...` (via `npx.cmd`) | **Fehlgeschlagen (Exit 1)** | `npm error code E403 Forbidden - GET https://registry.npmjs.org/tsx` (lokales `node_modules/` fehlt; Sandbox ohne Registry-Zugriff). |
| `node --test` (Node.js `v26.14.0` nativ) auf 6 TS-Testdateien | **4/8 Einzeltests bestanden (1 von 6 Dateien)** | `src/engine/setupGenerator.test.ts`: **4/4 PASS**. `settingsValidator.test.ts`, `windowManager.test.ts`, `synapseEngine.test.ts`, `cognitiveSeed.test.ts`: **FAIL** mit `ERR_MODULE_NOT_FOUND` wegen fehlender `.ts`-Dateiendung in relativen ES-Imports (`./settingsValidator` statt `./settingsValidator.ts` unter Node ohne `tsx`). `osBridge.test.ts`: **FAIL** (`Cannot find package 'express'`, da `node_modules/` fehlt). |
| `dist/` (Produktions-Build) | **Nicht vorhanden** | `Test-Path dist` = `False` (Build-Step nicht ausgeführt, da Analyse-Phase & fehlendes `node_modules/`). |

#### 4.2 Statisch identifizierte Test- & Code-Blocker (Python & CI)

Auch bei installierter `.venv` würden Teile der Python-Testsuite (`pytest synapse_cls/tests -v -m "not benchmark"`) und des v5.0-Cores aufgrund folgender verifizierter Inkonsistenzen fehlschlagen:
1. **`QuantumMathConfig`-Attributfehler (`config.py:10–26`):** `sdr.py:208,248` (`low_rank_bond_dim`), `engine.py:2202` (`qubo_redundancy_weight`) und `extensions.py:391,396` (`use_quantum_walk_reasoning`, `quantum_walk_max_subgraph`) greifen auf Attribute zu, die in `QuantumMathConfig` nicht existieren (`AttributeError` bereits bei `SynapseEngine(...)`-Instanziierung!).
2. **`qubo_select_diverse_replay_batch`-Signaturfehler:** `engine.py:2198–2204` und `test_quantum_and_benchmarks.py:87–93` übergeben `relevances=` und `redundancy_weight=`, während `quantum_math.py:111–119` `priorities=` und `diversity_penalty=` definiert.
3. **`QuantumWalkGraphReasoner` & `QuantumWalkHit`-Bruch:** `extensions.py:466–484` und `test_quantum_and_benchmarks.py:147–194` rufen `QuantumWalkGraphReasoner(gamma=1.0).propagate(nodes=..., edges=..., seed_nodes=...)` auf, lesen `.top_nodes` und instanziieren `QuantumWalkHit(label=..., is_seed=...)`, während `quantum_math.py:243–340` `(max_nodes=...)` / `.propagate(adjacency_edges, seed_weights, ...)` -> `.hits` definiert und `models.py:294–301` `QuantumWalkHit(node_id, concept_label, probability, trust_bucket)` vorschreibt.
4. **`LowRankTensorProjector`-Testbruch:** `test_quantum_and_benchmarks.py:270–271` prüft `proj._u` und `proj._v`, während `quantum_math.py:451–452` `self.U` und `self.V` definiert.
5. **CI-Testlücke Frontend (`ci.yml:61`):** Die CI prüft `settingsValidator.test.ts`, `windowManager.test.ts` und `osBridge.test.ts` **nicht** (im Gegensatz zum Kommando in `README.md:199`).

---

## 3. Befund-Matrix (Konsolidiert)

| ID | Achse | Schwere | Betroffene Dateien / Symbole | Ist-Zustand | Soll-Zustand |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **F-01** | Core / Baseline | **Kritisch** | `synapse_cls/synapse_cls/config.py` (`QuantumMathConfig`), `core/sdr.py:208,248`, `core/engine.py:2198–2204`, `core/extensions.py:391,396,466–484`, `models.py:294–301`, `core/quantum_math.py`, `tests/test_quantum_and_benchmarks.py` | Fehlende Config-Felder (`low_rank_bond_dim`, `qubo_redundancy_weight`, `use_quantum_walk_reasoning`, `quantum_walk_max_subgraph`), abweichende Funktionssignaturen & Modellfelder (`QuantumWalkHit` vs. `label`/`is_seed`, `priorities`/`diversity_penalty` vs. `relevances`/`redundancy_weight`, `U`/`V` vs. `_u`/`_v`). | Einheitliches `QuantumMathConfig`-Schema, abgestimmte Signaturen zwischen `quantum_math.py`, `engine.py`, `extensions.py`, `models.py`, `app.py`, `mcp/server.py` und grüne `pytest`-Suite. |
| **F-02** | MCP | **Kritisch** | `synapse_cls/synapse_cls/mcp/server.py` (`create_mcp_server`, `SynapseMCPTools`) | Alle 14 `@mcp.tool()`-Wrapper ohne Docstrings; `Literal`-Typen und `SemanticTriple`-Strukturen auf `str`/`list[dict]` abgeschwächt; keinerlei `try/except`-Fehlerbehandlung. | Aussagekräftige LLM-Docstrings pro Tool & Resource, strikte Pydantic/`Literal`/`Annotated`-Schemata, strukturierte MCP-Fehlerobjekte mit Korrekturhinweisen. |
| **F-03** | MCP | **Hoch** | `synapse_cls/synapse_cls/mcp/server.py`, `synapse_cls/synapse_cls/core/engine.py` | Fehlende Read-/Ops-Tools im MCP (`list_open_conflicts_detailed`, `list_hypotheses`, `get_audit_log`, `trigger_sleep`, `sync_obsidian`); Redundanz zwischen `recall` und `recall_formatted`; `set_quantum_config` mit `agent_id="system_admin"`-Default. | Vollständiges, redundanzfreies MCP-Tool-Set inkl. Triage-Read-Tools; explizite Governance-Absicherung von Admin-Tools über Env/Konfiguration. |
| **F-04** | MCP / Core | **Kritisch** | `synapse_cls/synapse_cls/core/engine.py`, `ops.py`, `__main__.py`, `cli.py`, `mcp/server.py` | Multi-Prozess-Desynchronisation: MCP (`--mode mcp`) und API (`--mode api`) teilen zwar `SYNAPSE_DB_PATH` (WAL), aktualisieren aber ihren jeweiligen RAM-Compute-Kernel (`InvertedSDRIndex`, `semantic_memory`, `ca3`) nicht bei Fremdschreibvorgängen. `.env` wird in Python nicht automatisch geladen. | WAL-Änderungsdetektion (`PRAGMA data_version` / Audit-Watermark-Sync vor Reads oder optionaler MCP-Streamable-HTTP-Proxy auf laufende API-Instanz) + automatisches Laden von `~/.config/synapse-cls/.env`. |
| **F-05** | MCP-Plugin | **Hoch** | Repo-Root (fehlend: `plugins/synapse-cls/...`), `src/engine/setupGenerator.ts` | Kein Antigravity-Plugin-Bundle (`plugin.json`, `mcp_config.json`, `skills/`, `rules/AGENTS.md`) vorhanden; nur manueller Claude-JSON-Generator mit starrem `.venv`-Pfad und `~` in Windows-Config. | Vollständiges Antigravity-Plugin unter `plugins/synapse-cls/` (bzw. `.agents/plugins/synapse-cls/`) mit portablem MCP-Launcher und aktualisiertem Setup-Generator. |
| **F-06** | App-Sync | **Kritisch** | `synapse_cls/synapse_cls/models.py:314–332`, `src/types/synapse.ts:105–121`, `src/components/CognitiveObservatoryPanel.tsx:928–984` | Schema-Bruch bei `GET /api/conflicts/detailed`: Backend sendet flaches `OpenConflictDetail`, UI liest verschachtelte `existing_target` / `new_episode`-Objekte. | Einheitliches, zwischen Backend, `src/types/synapse.ts` und `cognitiveSeed.ts` geteiltes JSON-Contract-Format. |
| **F-07** | App-Sync | **Kritisch** | `synapse_cls/synapse_cls/models.py:275–291`, `src/types/synapse.ts:60,66–71`, `src/components/CognitiveObservatoryPanel.tsx:815–868` | `POST /api/reason`: `ReasoningPathRecord.readable_chain` ist ein nicht-serialisiertes `@property` (UI rendert leere Pfade); `QuantumWalkHit` nutzt `concept_label`/`trust_bucket` statt `label`/`is_seed`. | `@computed_field` oder einheitliches Feld `chain_text`/`readable_chain` + abgestimmtes `QuantumWalkHit`-Schema in Backend & Frontend. |
| **F-08** | App-Sync | **Kritisch** | `synapse_cls/synapse_cls/api/app.py:210–284`, `src/engine/apiClient.ts`, `src/components/CognitiveObservatoryPanel.tsx`, `src/components/windows/SettingsWindow.tsx` | Bearer-Auth (`SYNAPSE_API_TOKEN`) im Frontend vollständig nicht implementiert; `CognitiveObservatoryPanel.tsx` umgeht `apiClient.ts` mit 12 rohen `fetch()`-Aufrufen. | Zentraler `apiClient.ts` mit optionalem Bearer-Token (`sessionStorage`/Memory + Settings-Eingabe), einheitlicher Fehlerbehandlung und `401`-Feedback; alle Calls über `apiClient.ts`. |
| **F-09** | App-Sync | **Hoch** | `src/App.tsx:339–440, 642–909`, `RetrievalAudit.tsx`, `TraceSimulator.tsx`, `ConsolidationPruning.tsx`, `CognitiveOverview.tsx`, `DashboardWindow.tsx` | Stille Demo-Fallbacks bei leerer DB (`episodes.length === 0`) oder API-Fehlern; Fire-and-forget bei `/remember` & `/reconsolidate`; fehlende Integration von `/audit`, `/policies/procedural`, `/api/quantum/config`, `/api/obsidian/sync`, `GET /agents`; wirkungslose Settings (`autoConnectBackend`, `pruneRetentionThreshold`, `maxPruningErrorDelta`, `wmCapacity`). | Strikte Modus-Trennung ohne stille Fallbacks, `await`-basierte Mutationsflüsse mit echten Server-Antworten, vollständige Endpunkt-Anbindung inkl. `GET /agents` im Backend und Entfernung von Schein-Telemetrie im Live-Modus. |
| **F-10** | OS-Bridge | **Kritisch** | `src/server/osBridge.ts:154–203, 322–506`, `scripts/synapse-worker.mjs`, `server.ts`, `electron/main.cjs`, `package.json`, `installers/` | `osBridge.ts` erkennt kein `.venv` / `py -3` und prüft keine Python-Imports; 3 „Worker“ sind simulierte Node-Heartbeats; kein Profil für `--mode api`; Windows `SIGTERM` ohne Graceful-Shutdown; 120ms-Start-Race; `electron/main.cjs` spawnt Electron auf `.ts`; `node server.ts` bricht auf Node 20 LTS. | Cross-Plattform-Python-Resolver (`.venv` → `SYNAPSE_PYTHON_BIN` → `py -3` → `python3`/`python`), echtes `synapse-api-server`-Profil, sauberer Shutdown (inkl. HTTP `/shutdown` oder `CTRL_BREAK_EVENT`/Job-Object-Handling), korrigierter Server-Build für Electron & Node 20+. |
| **F-11** | UX/UI | **Hoch** | `src/App.tsx`, `DesktopShell.tsx`, `MainObservatoryWindow.tsx`, `CognitiveOverview.tsx`, `SessionsAgentsWindow.tsx` | Demo-Zustand täuscht Live-System vor (`42,810` Traces, `LIVE GAIN`, `System OK`); keine geführte Ersteinrichtung; 3-Ebenen-Navigation und doppelte Fenster/Popout-Controls. | Expliziter „DEMO-MODUS“- vs. „LIVE-MODUS“-Status-Banner, First-Run-Checkliste mit 1-Klick-Backend-Start, verschlankte Navigation (max. 2 Ebenen) und Konsolidierung doppelter Controls. |
| **F-12** | UX/UI | **Mittel** | `CognitiveOverview.tsx`, `RetrievalAudit.tsx`, `ConsolidationPruning.tsx`, `TraceSimulator.tsx`, `CognitiveObservatoryPanel.tsx` | Unerklärte Neuro-/Quanten-Begriffe (SDR, CA3, MarginGuard, Phasor, QUBO, 4%-Circuit-Breaker), DE/EN-Mischsprache, Unix-Sekunden-Inputs in Timeline, JSON-String-Input in Simulator, destruktives Unlearning ohne Bestätigungsdialog. | Einheitliche Sprache + Inline-Tooltips/Glossar, DateTime-Picker + Zeitfenster-Presets, Tag-Chips statt JSON-Array, Bestätigungs-Modal mit echtem Blast-Radius-Preview vor `POST /unlearn`. |
| **F-13** | UX/UI / A11y | **Mittel** | `WindowFrame.tsx`, `SessionsAgentsWindow.tsx:94`, `MainObservatoryWindow.tsx:102`, `CognitiveObservatoryPanel.tsx:600`, `ClaudeSetupPanel.tsx:90`, `App.tsx:470–497` | Browser-Shortcut-Kollisionen (`Ctrl+1..6`, `Ctrl+Shift+N`), keine Keyboard-Steuerung für Fenster, `<article onClick>` ohne `role="button"`/`tabIndex`, Tablists ohne Arrow-Key-Steuerung/`aria-controls`. | Konfliktfreie Alt-/App-Shortcuts, vollständige Tastaturbedienbarkeit (Tablist-Pfeiltasten, interaktive Prozesskarten, Escape-Focus-Return). |
| **F-14** | Packaging / CI | **Niedrig** | `.github/workflows/ci.yml:61`, `synapse_cls.zip`, `README.md:199` | Frontend-CI führt nur 3 von 6 `.test.ts`-Dateien aus (`settingsValidator.test.ts`, `windowManager.test.ts`, `osBridge.test.ts` fehlen in `ci.yml`); `synapse_cls.zip` droht bei Code-Änderungen zu veralten. | Alle 6 Frontend-Tests + `tsc --noEmit` + `vite build` in `ci.yml`; `synapse_cls.zip` als CI-Build-Artefakt oder per Build-Skript aktuell halten. |

---

## 4. Konkretes Ziel-Layout für das Antigravity MCP-Plugin

Das Plugin wird sowohl direkt im Repository (versioniert unter `plugins/synapse-cls/` bzw. verlinkbar nach `.agents/plugins/synapse-cls/` oder `~/.gemini/config/plugins/synapse-cls/`) als auch als Python-Entrypoint gepflegt.

```text
plugins/synapse-cls/
├── plugin.json                              # Strikt nach Antigravity-Manifest-Spec
├── mcp_config.json                          # Global eindeutiger Servername "synapse-cls"
├── README.md                                # Installations- & Konfigurationsdoku für Nutzer
├── assets/
│   └── logo.svg                             # Quadratisches Icon (>=128x128, ~10% Margin)
├── rules/
│   └── AGENTS.md                            # Always-on Memory-Governance & Hygiene (<24 KB, kein Frontmatter)
└── skills/
    ├── synapse-memory-workflow/
    │   ├── SKILL.md                         # Briefing-Start, Recall-first, strukturiertes Remember
    │   └── references/
    │       └── predicates-and-trust.md      # CANONICAL_PREDICATES, TrustBuckets & Role Presets
    ├── synapse-conflict-and-hypothesis-review/
    │   └── SKILL.md                         # Triage offener Konflikte & Phase-3 REM-Hypothesen
    └── synapse-ops-and-vault/
        ├── SKILL.md                         # Sleep, Pruning-Check, GDPR-Unlearn, Obsidian-Sync & Doctor
        └── scripts/
            └── launch_mcp.mjs               # Portabler OS-agnostischer Python/.venv-Stdio-Launcher
```

### 4.1 Entwurf `plugin.json` (valide Top-Level-Felder)

```json
{
  "name": "synapse-cls",
  "displayName": "SYNAPSE-CLS Memory",
  "version": "5.0.0",
  "description": "Continual hybrid memory for AI agents with 8,192-bit SDR recall, bi-temporal knowledge graphs, conflict governance, and deterministic unlearning.",
  "author": "Project-FJP",
  "repository": "https://github.com/Project-FJP/SYNAPSE-CLS-0.01",
  "logo": "assets/logo.svg",
  "suggestedPrompts": [
    "Load the SYNAPSE memory briefing and recall current architecture facts for this project",
    "Review open SYNAPSE memory conflicts and pending sleep hypotheses with me",
    "Run a SYNAPSE knowledge health check and sync consolidated notes to the Obsidian vault"
  ]
}
```

### 4.2 Entwurf `mcp_config.json` (Portabilität & DB-Konsistenz)

Problem im Ist-Zustand: Ein direkter Eintrag wie `.venv/bin/python` bricht unter Windows (`.venv\Scripts\python.exe`), und `~` wird in Node/Hosts ohne Python-Wrapper nicht überall expandiert.  
**Ziel-Lösung:** Ein schlanker Node-Stdio-Shim `plugins/synapse-cls/skills/synapse-ops-and-vault/scripts/launch_mcp.mjs` (Node ist durch Antigravity/Observatory verfügbar; alternativ konsolenregistriertes `synapse-cls-mcp`), der beim Start:
1. `~/.config/synapse-cls/.env` (inkl. `SYNAPSE_DB_PATH`, `SYNAPSE_VAULT_DIR`) lädt und `~` sauber in absolute OS-Pfade auflöst,
2. den passenden Python-Interpreter in fester Reihenfolge sucht (`SYNAPSE_PYTHON_BIN` → `<repo>/.venv/Scripts/python.exe` bzw. `.venv/bin/python` → `~/.local/share/synapse-cls-app/.venv/...` → `py -3` → `python3`/`python`) und vorab `import synapse_cls, mcp` prüft,
3. `python -m synapse_cls --mode mcp` mit sauberem `stdio`-Passthrough (ohne Logs auf `stdout`!) startet.

```json
{
  "mcpServers": {
    "synapse-cls": {
      "command": "node",
      "args": ["${PLUGIN_ROOT}/skills/synapse-ops-and-vault/scripts/launch_mcp.mjs"]
    }
  }
}
```
*(Hinweis: Bei Installation via `agy` / Plugin-Distribution ist zu prüfen, ob relative/absolute Pfade oder ein globales `synapse-cls-mcp`-CLI-Binary im `PATH` bevorzugt werden — für Marketplace-Distribution ohne Repo-Bindung ist `command: "synapse-cls-mcp"` aus `pyproject.toml [project.scripts]` die robusteste Standardform).*

### 4.3 Vorgesehene MCP-Tools & Resource (Ziel-Set: 16 Tools + 2 Resources)

- **Core Memory:** `remember`, `recall` (mit optionalem `output_format` — `recall_formatted` wird als deprecated Alias behalten oder konsolidiert), `reconsolidate`, `unlearn_tag`
- **Temporal & Graph Reasoning:** `query_timeline`, `reason_multi_hop`
- **Governance & Human-in-the-Loop (neu ergänzt):** `list_open_conflicts`, `resolve_memory_conflict`, `list_hypotheses`, `review_hypothesis`, `get_audit_log`
- **Briefing, Presets, Ops & Telemetry:** `get_agent_briefing`, `export_knowledge_markdown`, `set_memory_preset`, `trigger_sleep_consolidation`, `sync_obsidian_vault`, `get_quantum_status`, `set_quantum_config`
- **Resources:** `synapse://context/briefing` (`text/markdown`), `synapse://context/health` (`application/json`)

---

## 5. Priorisierter Umsetzungsplan

> **Vorab-Blocker (Phase 0 — Hotfix-Fundament, vor Paket A/B):**  
> Behebung von **F-01** (`QuantumMathConfig`, `quantum_math.py`, `extensions.py`, `engine.py`, `models.py`, `test_quantum_and_benchmarks.py`) und Einrichtung von `.venv` + `npm install`, sodass `pytest synapse_cls/tests -v -m "not benchmark"`, `ruff`, `npm run lint`, `tsx --test` und `npm run build` als verlässliche Regressionsschranke grün laufen.

### Paket A: MCP-Plugin & Multi-Prozess-Konsistenz

**Ziel:** `synapse_cls` läuft deterministisch als vollwertiges Antigravity-MCP-Plugin mit klar typisierten Tool-Schemas, sicherer Fehlerbehandlung und synchronem DB/RAM-Zustand.

| Arbeitspaket | Konkrete Aufgaben | Betroffene Dateien |
| :--- | :--- | :--- |
| **A1. Schema- & Docstring-Härtung** | Alle `@mcp.tool()`-Funktionen in `create_mcp_server` mit präzisen englischen LLM-Docstrings versehen (Zweck, wann nutzen, Seiteneffekte, Rückgabefelder). `str` durch `Literal[...]` und `Annotated[..., Field(description=...)]` ersetzen; `SemanticTriple` direkt als Pydantic-Input nutzen. `recall_formatted` konsolidieren bzw. klar abgrenzen. | `synapse_cls/synapse_cls/mcp/server.py`, `synapse_cls/synapse_cls/models.py` |
| **A2. Fehlende Triage- & Ops-Tools** | MCP-Tools `list_open_conflicts`, `list_hypotheses`, `get_audit_log`, `trigger_sleep_consolidation` und `sync_obsidian_vault` ergänzen; `synapse://context/briefing` mit `mime_type="text/markdown"` und Docstring ausstatten. | `synapse_cls/synapse_cls/mcp/server.py` |
| **A3. Strukturierte MCP-Fehler & Governance** | Zentralen Decorator/Wrapper für `SynapseMCPTools` bauen, der `GovernanceDeniedError`, `RateLimitExceededError`, `EpisodeNotFoundError`, `ValidationError`, `ValueError` abfängt und maschinenlesbare Fehler-Payloads (`{"error": ..., "code": ..., "hint": ...}`) zurückgibt. `set_quantum_config` nicht mehr still auf `"system_admin"` defaulten, sondern über `SYNAPSE_MCP_AGENT_ID` / explizite Policy steuern. | `synapse_cls/synapse_cls/mcp/server.py`, `synapse_cls/tests/test_api_and_mcp.py` |
| **A4. `.env`-Auto-Load & Cross-Prozess-Sync** | Auto-Loader für `~/.config/synapse-cls/.env` (ohne bestehende Env-Vars zu überschreiben) in `ops.py` integrieren und in `__main__.py` / `cli.py` aufrufen. In `SynapseEngine` mittels `PRAGMA data_version` (pro Lese-/Write-Zyklus) prüfen, ob ein anderer Prozess in die SQLite-WAL-DB geschrieben hat, und bei Änderung `self.hydrate()` selektiv/atomar anstoßen. `synapse-cls-mcp` Script-Entrypoint in `pyproject.toml` und `__main__` in `mcp/server.py` ergänzen. | `synapse_cls/synapse_cls/ops.py`, `synapse_cls/synapse_cls/__main__.py`, `synapse_cls/synapse_cls/core/engine.py`, `synapse_cls/pyproject.toml` |
| **A5. Antigravity-Plugin-Bundle** | `plugins/synapse-cls/` mit `plugin.json`, `mcp_config.json`, `assets/logo.svg`, `rules/AGENTS.md` und den 3 Skills (`synapse-memory-workflow`, `synapse-conflict-and-hypothesis-review`, `synapse-ops-and-vault`) samt plattformübergreifendem Launcher erstellen. | `plugins/synapse-cls/**` |
| **A6. Setup-Generator-Abgleich** | `src/engine/setupGenerator.ts` und `ClaudeSetupPanel.tsx` auf vollständige 16+ MCP-Tools, OS-korrekte DB-Pfad-Anzeige ohne Windows-Tilde-Fallen und optionalen Antigravity-Plugin-Export aktualisieren. | `src/engine/setupGenerator.ts`, `src/components/ClaudeSetupPanel.tsx`, `src/engine/setupGenerator.test.ts` |

**Akzeptanzkriterien für Paket A:**
1. Alle MCP-Tools liefern im MCP-Inspector/`list_tools()` nicht-leere `description`-Texte, JSON-Schema-`enum`s für alle Choice-Felder und vollständige Objekt-Schemata für `triples`.
2. Ungültige Inputs (falsches `preset_name`, fehlende Rechte, unbekannte `conflict_id`/`triple_id`) führen zu keinem Crash, sondern liefern strukturierte Fehlerrückgaben mit `code` und `hint`.
3. Ein Episode-Write (`remember`) über `--mode mcp` ist innerhalb von < 1s im parallel laufenden `--mode api`-Prozess über `POST /recall` und `POST /api/reason` abrufbar (Cross-Prozess-Test in `test_api_and_mcp.py` grün).
4. Das Plugin unter `plugins/synapse-cls/` wird von Antigravity fehlerfrei erkannt; `mcp_config.json` startet den Server sowohl unter Windows als auch unter Linux/macOS gegen die einheitliche `SYNAPSE_DB_PATH`.

---

### Paket B: Funktions-Sync (Core ↔ FastAPI ↔ Observatory-UI ↔ OS-Bridge)

**Ziel:** Jede UI-Funktion arbeitet im Live-Modus konsistent und verlustfrei gegen die echten FastAPI- und OS-Bridge-Endpunkte ohne Contract-Mismatches oder stille Mock-Fallbacks.

| Arbeitspaket | Konkrete Aufgaben | Betroffene Dateien |
| :--- | :--- | :--- |
| **B1. Core- & REST-Contract-Bereinigung** | `QuantumMathConfig` um `low_rank_bond_dim`, `qubo_redundancy_weight`, `quantum_walk_max_subgraph` ergänzen; `use_quantum_walk` / `use_quantum_walk_reasoning` konsolidieren. `ReasoningPathRecord.readable_chain` als `@computed_field` serialisieren. `QuantumWalkHit` zwischen `models.py`, `extensions.py`, `test_quantum_and_benchmarks.py` und `src/types/synapse.ts` angleichen. `OpenConflictDetail` und `/api/episodes/recent` (`conflict_links`) zwischen `app.py` / `models.py` und `src/types/synapse.ts` synchronisieren. | `synapse_cls/synapse_cls/config.py`, `models.py`, `core/quantum_math.py`, `core/extensions.py`, `core/engine.py`, `api/app.py`, `src/types/synapse.ts`, `src/utils/cognitiveSeed.ts` |
| **B2. Backend-Erweiterungen für echte UI-Steuerung** | `GET /agents` (Liste aller `AgentPolicy`-Einträge aus `agent_policies`) und optional `POST /api/shutdown` (für sauberen Windows-Prozess-Stopp) in `app.py` ergänzen. Optional: `/api/state` um `last_prune_delta`, `sleep_scheduler_running`, `next_sleep_in_sec` anreichern. | `synapse_cls/synapse_cls/api/app.py`, `synapse_cls/tests/test_api_and_mcp.py` |
| **B3. Zentraler `apiClient.ts` + Bearer-Auth** | `apiClient.ts` um `Authorization: Bearer <token>`-Support und einheitliches Error-Parsing erweitern (inkl. `401`-Erkennung). Alle 12 direkten `fetch()`-Calls aus `CognitiveObservatoryPanel.tsx` in `apiClient.ts` verlagern. Token-Eingabe im Backend-Connector und `SettingsWindow.tsx` (speicherbar nur in `sessionStorage` oder explizit geschützt) nachrüsten. | `src/engine/apiClient.ts`, `src/components/CognitiveObservatoryPanel.tsx`, `src/components/windows/MainObservatoryWindow.tsx`, `src/components/windows/SettingsWindow.tsx` |
| **B4. Entfernung stiller Demo-Fallbacks & echte Mutations-Flows** | In `App.tsx`: `syncFromBackend` überschreibt bei `episodes: []` explizit mit `[]` (kein Rückfall auf Demo-Episoden!). `handleEncodeFreeText`, `handleReconsolidate`, `handleCascadePurge`, `handleRunSleepReplay`, `handleExecutePruning`, `handleRecallText`, `handleUpdateAgentTrust`, `handleToggleAgentQuarantine` sauber auf `async/await` umstellen: im Live-Modus nur echte Server-Antwort anzeigen, Fehler sichtbar per Toast/Banner melden. | `src/App.tsx`, `src/components/RetrievalAudit.tsx`, `src/components/TraceSimulator.tsx`, `src/components/windows/DetachedSessionWindow.tsx` |
| **B5. Anbindung fehlender Endpunkte & Settings** | `GET /audit`, `GET /policies/procedural`, `GET /agents`, `POST /api/quantum/config`, `POST /api/obsidian/sync` in UI integrieren. `autoConnectBackend` beim App-Start in `App.tsx` ausführen; `pruneRetentionThreshold` an `POST /prune` übergeben. | `src/App.tsx`, `src/components/CognitiveOverview.tsx`, `src/components/CognitiveObservatoryPanel.tsx`, `src/components/windows/SessionsAgentsWindow.tsx`, `src/components/ConsolidationPruning.tsx` |
| **B6. OS-Bridge Python/`.venv`-Erkennung & echtes API-Profil** | `resolvePythonRuntime(workspaceDir)` in `osBridge.ts` implementieren (Prüfreihenfolge: `SYNAPSE_PYTHON_BIN` → `.venv` im Workspace → XDG-App-`.venv` → `py -3` → `python3`/`python` + Modul-Check `synapse_cls, fastapi, mcp`). Neues Prozessprofil `synapse-api-server` (`-m synapse_cls --mode api`) hinzufügen; `synapse-worker.mjs`-Mocks als reine Sandbox-Simulatoren kennzeichnen oder durch echte `synapse-ctl` / MCP-Prozesse ersetzen. Tilde-Expansion in `resolveUnifiedSynapseEnv()` ergänzen. | `src/server/osBridge.ts`, `src/server/osBridge.test.ts` |
| **B7. OS-Bridge Lifecycle, Electron & Node-Kompatibilität** | `startProcess` prüft Exit-Code über kurzes Stabilitätsfenster + Unterscheidung One-Shot (`selftest`) vs. Daemon. `stopProcess` auf Windows sauber über HTTP-Shutdown/Prozessbaum-Kill absichern. `electron/main.cjs` und `package.json` `start` so umbauen, dass gebündeltes JS (`dist-server/server.js`) oder `tsx` genutzt wird (Node 20 LTS kompatibel!). | `src/server/osBridge.ts`, `electron/main.cjs`, `package.json`, `installers/unix/start.sh`, `installers/windows/SYNAPSE-Observatory.bat` |

**Akzeptanzkriterien für Paket B:**
1. Bei aktiver Verbindung zu `python -m synapse_cls --mode api --require-auth` mit `SYNAPSE_API_TOKEN` lassen sich alle Masken (Dashboard, Episoden, Recall, Remember, Reconsolidate, Conflicts, Hypotheses, Timeline, Reasoning inkl. Quantum Walk, Quantum Config, Agent Policies, Audit, Obsidian Sync) ohne `401` oder `undefined`-Felder bedienen.
2. Eine leere SQLite-DB zeigt im Live-Modus 0 Episoden/Konflikte/Audit-Logs statt versteckter Demo-Daten; Netzwerk-/Governance-Fehler (`403`/`429`/`401`) erzeugen immer eine sichtbare Fehlermeldung ohne lokale Schein-Erfolge.
3. `osBridge.ts` erkennt eine lokale `.venv` automatisch auf Windows, macOS und Linux, startet den echten FastAPI-Daemon aus dem UI heraus (`SessionsAgentsWindow`) und beendet ihn sauber bei `shutdownAll()`.
4. Alle 6 Frontend-Testsuiten (`tsx --test ...`), `npm run lint`, `npm run build` und `pytest synapse_cls/tests -v -m "not benchmark"` laufen in CI und lokal ohne Fehler.

---

### Paket C: UX/UI & Reduktion der kognitiven Last

**Ziel:** Niedrige Einstiegshürde für Erstnutzer, zweifelsfreie Transparenz zwischen Demo- und Live-Betrieb, aufgeräumte Navigation, verständliche Fachterminologie, sichere destruktive Flows und volle Tastaturzugänglichkeit.

| Arbeitspaket | Konkrete Aufgaben | Betroffene Dateien |
| :--- | :--- | :--- |
| **C1. Eindeutiger Modus-Indikator & First-Run-Onboarding** | Prominenter Banner/Badge in `DesktopShell.tsx` und `MainObservatoryWindow.tsx`: **„DEMO-SANDBOX (Beispieldaten im Browser)“** vs. **„LIVE PYTHON-API (SQLite-WAL)“**. First-Run-Startkarte mit 3 Schritten (1. Python/`.venv`-Status aus OS-Bridge, 2. 1-Klick „API-Server starten & verbinden“, 3. Erste Episode speichern). | `src/components/DesktopShell.tsx`, `src/components/windows/MainObservatoryWindow.tsx`, `src/App.tsx` |
| **C2. Navigation & Fenster-Layout entschlacken** | Standardstart von 3 auf 1 fokussiertes Hauptfenster (oder aufgeräumtes 2-Pane-Layout) reduzieren; doppelte Fenster-Starterleiste in `MainObservatoryWindow.tsx:160–182` entfernen (Taskleiste im Footer reicht). Doppelte Popout-Buttons in `WindowFrame.tsx` auf einen klaren Action-Button reduzieren. `Kognition v5.0` Sub-Sub-Tabs besser mit Hauptnavigation verzahnen (max. 2 Ebenen). | `src/core/windowManager.ts`, `src/components/WindowFrame.tsx`, `src/components/windows/MainObservatoryWindow.tsx`, `src/core/windowManager.test.ts` |
| **C3. Terminologie-Glossar & einheitliche Sprache** | UI-Sprache durchgängig auf Deutsch (mit Fachbegriffen in Klammern) vereinheitlichen. Info-Tooltips (`?`-Badge) für `SDR`, `CA3`, `Dentate Gyrus`, `MarginGuard`, `Phasor`, `QUBO`, `Low-Rank`, `4-%-Circuit-Breaker`, `TOON` und `ACh-Gate` direkt an den Karten und als kompaktes Glossar im Hilfe-Fenster ergänzen. | `src/components/CognitiveOverview.tsx`, `RetrievalAudit.tsx`, `ConsolidationPruning.tsx`, `CognitiveObservatoryPanel.tsx`, `HelpDiagnosticsWindow.tsx` |
| **C4. Menschliche Eingabefelder statt Raw-JSON/Unix** | Timeline in `CognitiveObservatoryPanel.tsx`: `datetime-local`-Inputs + Schnellfilter („Letzte Stunde“, „Heute“, „7 Tage“, „Alles“) statt roher Unix-Sekunden. `TraceSimulator.tsx`: Token-/Tag-Chips-Eingabe und vordefinierte Prädikat-Dropdowns (`CANONICAL_PREDICATES`) statt rohem JSON-Array. | `src/components/CognitiveObservatoryPanel.tsx`, `src/components/TraceSimulator.tsx` |
| **C5. Sicherheitsabfrage & echtes Blast-Radius-Feedback** | Vor „Cascade Purge & Verify“ (`POST /unlearn`) Bestätigungs-Modal mit Eingabe des Ziel-Tags und echtem (serverseitig ermitteltem oder klar als Schätzung markiertem) Blast Radius. Einheitliche Error-Banner bei Backend-Ablehnungen (`403`, `429`, `409`). | `src/components/ConsolidationPruning.tsx`, `src/App.tsx` |
| **C6. Tastaturbedienung & Accessibility (WCAG/A11y)** | Konfliktfreie Shortcuts (z. B. `Alt+1..6` statt `Ctrl+1..6` Browser-Tab-Konflikt; `Alt+N` statt Inkognito-Konflikt). Alle `role="tablist"`-Leisten mit `Left`/`Right`-Pfeilnavigation, `aria-controls` und `role="tabpanel"` ausstatten. Klickbare Karten (`SessionsAgentsWindow.tsx:94`) als echte `<button>` oder mit `tabIndex={0}` + `onKeyDown` umsetzen. Focus-Return bei `Escape` für Kontextmenü und Benachrichtigungen. | `src/App.tsx`, `src/components/WindowFrame.tsx`, `src/components/windows/SessionsAgentsWindow.tsx`, `src/components/windows/MainObservatoryWindow.tsx`, `src/components/CognitiveObservatoryPanel.tsx`, `src/components/ClaudeSetupPanel.tsx` |

**Akzeptanzkriterien für Paket C:**
1. Zu jedem Zeitpunkt ist ohne Code-Kenntnis auf einen Blick erkennbar, ob angezeigte Daten aus der Browser-Sandbox (`DEMO`) oder aus der persistenten `synapse.db` (`LIVE`) stammen; ein Erstnutzer kann den lokalen Server mit maximal 2 Klicks aus der UI heraus verbinden (sofern Python/`.venv` vorhanden).
2. Alle neuro-inspirierten und quanten-mathematischen Kennzahlen besitzen verständliche Inline-Erklärungen; weder Unix-Timestamps noch rohe JSON-Strings sind für Standardaktionen erforderlich.
3. Destruktives `unlearn` erfordert eine explizite Bestätigung und zeigt danach reale Löschzahlen.
4. Die gesamte Observatory-UI (inkl. Tabs, Prozesskarten, Modals, Kontextmenü) ist vollständig ohne Maus per Tastatur bedienbar (`Tab`, `Enter`/`Space`, Pfeiltasten, `Escape`), ohne Browser-Tab-/Inkognito-Shortcuts zu kapern.
