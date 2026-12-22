# SYNAPSE-CLS Observatory – Desktop-, Hermes-, Claude- & Antigravity-Anleitung (`v5.0.0`)

## 1. Übersicht & Architektur
Die Anwendung trennt strikt zwischen:
- **UI & Fenstermanager (`src/components/`, `src/core/windowManager.ts`)**: Frei bewegliche, skalierbare, minimier- und maximierbare Fenster mit Zustandspersistenz. Beim Start öffnet sich ein fokussiertes Hauptfenster (optionales Umschalten auf Mehrfenster-Desktop).
- **Adapter-Schicht (`src/adapters/platformAdapter.ts`)**: Plattformneutrale Steuerung für *Standalone Desktop*, *Hermes Desktop* (Mehrfenster & Sitzungsauslagerung über `Alt+N` / `BroadcastChannel`) und *Claude Desktop / Claude Code / Antigravity* (MCP-Konfiguration).
- **OS-Bridge & Server (`server.ts`, `src/server/osBridge.ts`)**: Echte Kindprozess-Verwaltung inkl. automatischer Python-/`.venv`-Erkennung (`SYNAPSE_PYTHON_BIN` → `.venv` → XDG-App-`.venv` → `py -3` → `python3`/`python`), echtem **`synapse-api-server`**-Profil (`python -m synapse_cls --mode api`), **`python-core-selftest`**, Loopback-Graceful-Shutdown (`POST /api/shutdown`), abgesicherten Datei-Lese-/Schreibzugriffen in `.synapse-data/`, strukturierten Logs und Diagnose-Terminal.

---

## 2. Alle 6 Fenster & zentrale UX-Funktionen

1. **Hauptfenster (`MainObservatoryWindow.tsx`)**:
   - Zentrale Navigation zwischen *Übersicht & Topologie*, *Retrieval & Audit*, *Schlaf & Pruning*, *Trace-Simulator* und *Kognition v5.0*.
   - **Modus-Transparenz**: Klarer Header-Badge & Banner (**`LIVE PYTHON-API (SQLite-WAL)`** vs. **`DEMO-SANDBOX (Browser)`**) sowie 3-Schritte-First-Run-Checkliste mit 1-Klick-Button *„API-Server starten & verbinden“*.
   - **Fachbegriff-Glossar & sichere Eingaben**: Inline-Tooltips (`SDR`, `CA3`, `Dentate Gyrus`, `ACh-Gate`, `MarginGuard`, `Phasor`, `QUBO`, `Low-Rank`, `4-%-Circuit-Breaker`, `TOON`), Datums-/Uhrzeit-Picker + Schnellfilter statt Unix-Sekunden, Tag-Chips + Prädikat-Dropdown (`CANONICAL_PREDICATES`) statt Raw-JSON sowie Bestätigungs-Modal mit exakter Tag-Eingabe vor destruktivem Unlearning (`POST /unlearn`).
2. **Dashboard (`DashboardWindow.tsx`)**:
   - Live-KPIs, interaktive SVG-Zeitreihen (Recall-Latenz & Prädiktionsfehler), Subsystem- & Trust-Filter, Volltextsuche, Auto-Refresh-Schalter, manuelle Aktualisierung sowie **CSV- & JSON-Export** (Download + Speicherung im Datenordner).
3. **Sitzungen & Agenten (`SessionsAgentsWindow.tsx`)**:
   - Echte OS-Prozesse (`synapse-api-server`, `python-core-selftest`, sowie als `[Sandbox-Simulator]` gekennzeichnete Node-Worker) mit **Start**, **Stopp**, **Neustart**, PID, Uptime, Status (`completed` für One-Shot-Selftests) und Live-Ausgabe.
   - Verwaltung aller Agenten-Richtlinien (`GET /agents`, `PUT /agents/{agent_id}/policy`), Trust-Tier, Quarantäne, neue Sitzung anlegen und **Herauslösen in eigenes Fenster**.
4. **Log & Terminal (`LogTerminalWindow.tsx`)**:
   - Strukturierte Zeitstempel-Logs (`INFO`, `WARN`, `ERROR`, `DEBUG`), Volltextsuche, Level-Filter, Löschen, Export als `.log` oder `.json` sowie sicheres Diagnose-Terminal (`help`, `health`, `sysinfo`, `ps`, `ls`, `cat`, `python-check`).
5. **Einstellungen (`SettingsWindow.tsx`)**:
   - Validierte Konfiguration (Adapter-Modus, Python-API-URL, **Bearer-Token `SYNAPSE_API_TOKEN` ausschließlich im RAM**, Auto-Connect, Aktualisierungsintervall, Pruning-Schwelle, Circuit-Breaker-Limit, WM-Kapazität, Export-Ordner, Benachrichtigungen, Fensterlayout-Speicherung) mit atomarer Persistenz in `.synapse-data/settings.json` und `localStorage` *(ohne Token-Speicherung auf Disk!)*.
6. **Hilfe & Diagnose (`HelpDiagnosticsWindow.tsx`)**:
   - Echtzeit-Systemdaten (OS, Architektur, CPU, RAM, Node.js, Python + Modul-Prüfung `synapse_cls`/`fastapi`/`mcp`), ausführbare Selbsttests, Fehler-Simulation, Dateimanager-Editor, Tastaturkürzel-Legende, **Glossar wichtiger Fachbegriffe** und **Claude / Antigravity / GitHub Setup-Generator (`v5.0.0`)**.

### Globale Tastaturkürzel (konfliktfrei)
- **`Ctrl/Cmd + K`**: Command Palette (Schnellnavigation & Aktionen)
- **`Alt + N`**: Neues ausgelöstes Hermes-Sitzungsfenster öffnen
- **`Alt + 1..6`**: Fenster 1–6 direkt öffnen oder fokussieren (außerhalb von Eingabefeldern)
- **`Pfeiltasten` / `Home` / `End`**: Navigation in allen Tab-Leisten (`role="tablist"`)
- **`F1`**: Hilfe & Diagnose öffnen
- **`Escape`**: Modals, Command Palette, Kontextmenü oder Benachrichtigungen schließen (mit Focus-Return)

---

## 3. Installation & Start (Windows 10/11, macOS & Linux)

### Voraussetzungen
- **Node.js 20 LTS oder 22+** (Launcher nutzen `server.js` falls vorhanden, sonst lokales `tsx`, dann `node server.ts`)
- **Python 3.12+** + `pip install -e "./synapse_cls[api,mcp,dev]"` für den nativen Python-Backend-Daemon (`python -m synapse_cls --mode api` bzw. `--mode mcp`)

### Windows 10 / 11
1. PowerShell im Projektordner öffnen und Installer ausführen:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\installers\windows\install-windows.ps1
   ```
2. Danach über die Desktop-/Startmenü-Verknüpfung **„SYNAPSE-CLS Observatory“** (oder direkt `installers\windows\SYNAPSE-Observatory.bat`) starten.

### macOS & Linux
1. Installer einmalig ausführen:
   ```bash
   chmod +x installers/unix/install.sh
   ./installers/unix/install.sh
   ```
2. Starten mit:
   ```bash
   ./installers/unix/start.sh
   ```

### Optionaler nativer Electron-Desktop-Start
Falls `electron` global oder lokal installiert ist:
```bash
npx electron electron/main.cjs
```
Registriert den konfliktfreien Shortcut `Alt + N` zum Herauslösen eigener Fenster (ideal für Hermes Desktop) und beendet unter Windows den kompletten Prozessbaum sauber per `taskkill /T /F`.

---

## 4. Integration in Hermes, Claude Desktop & Antigravity

- **Hermes Desktop**: Im Kopfmenü Adapter `Hermes Desktop` wählen. Mit `Alt + N` oder „Herauslösen“ öffnen sich parallele Sitzungsfenster mit `BroadcastChannel`-Synchronisation.
- **Claude Desktop / Claude Code**: Im Fenster **Hilfe & Diagnose** den Setup-Generator nutzen und den erzeugten `claude_desktop_config.json`-Eintrag (`-m synapse_cls --mode mcp --db-path ...`) bzw. den CLI-Befehl übernehmen.
- **Antigravity MCP-Plugin (`plugins/synapse-cls/`)**:
  ```bash
  node plugins/synapse-cls/scripts/install_plugin.mjs
  # Optional mit expliziten Pfaden:
  node plugins/synapse-cls/scripts/install_plugin.mjs \
    --db-path ~/.local/share/synapse-cls/synapse.db \
    --python-bin /pfad/zu/.venv/bin/python
  ```
  Der portable Launcher `launch_mcp.mjs` lädt `~/.config/synapse-cls/.env`, expandiert `~`-Pfade, erkennt `.venv` plattformübergreifend und stellt **19 dokumentierte MCP-Tools** sowie **3 Resources** bereit (`synapse://context/briefing`, `synapse://context/health`, `ui://synapse-cls/inspector.html`).
  Standardmäßig setzt `mcp_config.json` **`SYNAPSE_MCP_AGENT_ID="claude"`** (Least-Privilege-Worker: darf `remember`, `trigger_sleep_consolidation` und `sync_obsidian_vault`, jedoch **kein** `unlearn_tag`, `reconsolidate`, `set_memory_preset` oder `set_quantum_config`; Override auf `"system_admin"` nur für vertrauenswürdige lokale Admin-Workflows). **`SYNAPSE_VAULT_DIR`** legt optional den erlaubten Obsidian-Vault-Pfad fest.

---

## 5. Tests & Packaging
- **Frontend & OS-Bridge:** `npm run lint` (`tsc --noEmit`), `npm test` (alle 7 `.test.ts`-Testsuiten) und `npm run build`.
- **Python-Quellpaket (`synapse_cls.zip`):** `npm run package:python` erstellt und verifiziert das reproduzierbare Archiv über `scripts/package_synapse_cls.py`.
- **Python-Testsuite (Python 3.12+):** `python -m compileall -q synapse_cls/synapse_cls synapse_cls/tests`, `ruff check --select E9,F63,F7,F82,F401 synapse_cls`, `pytest synapse_cls/tests -v -m "not benchmark"` und `python -m synapse_cls --mode selftest`.
