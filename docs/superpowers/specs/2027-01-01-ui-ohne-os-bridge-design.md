# Oberfläche ohne OS-Bridge (Seite vom Python-Server)

Stand 01.01.2027 · Branch `fix/ui-ohne-os-bridge` (auf `desktop/phase-d-startzeit`, `f6e557b`) · vom Nutzer
freigegeben: Weg A.

## Warum

Die Oberfläche fragt `/api/os/*` ab. Diese Routen gibt es nur in der Node-Bridge (`server.ts`). Wenn die Seite vom
Python-Server kommt (Desktop-App, `--mode api --browser`), antwortet er mit 401, mit Bearer-Token mit 404 oder 405.

Abgefragt wird beim Start 6-mal, danach je `refreshIntervalMs` 3-mal, dazu bei jeder Layoutänderung ein PUT. Sichtbar
wird das so:

- „Log & Terminal“ bleibt leer, und jeder Terminal-Befehl endet mit „HTTP 401“.
- Der Prozessbereich zeigt „Prüfe die Verbindung zur OS-Bridge“.
- Der Selbsttest endet mit „HTTP 401“.
- Der Fehlertest meldet fälschlich „bestanden“.
- „Neu laden“ lässt einen Fehler-Toast stehen.

Die Belege stehen in der Notiz `os-bridge-abfragen.md` im Notizordner der Sitzungsgruppe.

## Ziele

- Ohne Bridge keine Anfrage an `/api/os/*`.
- Was ohne Bridge nicht gehen kann, ist nicht zu sehen.
- Mit Bridge ändert sich nichts. Das gilt für den Node-Server und auch für `installers/windows/SYNAPSE-Observatory.bat`.

## Nicht-Ziele

- Gegenstücke im Python-Server (Weg B).
- Einstellungen und Layout unabhängig vom Port speichern. Das ist ein Nebenbefund und eine eigene Aufgabe.
- Python-Code, `--mode mcp` und das hängende Beenden.

## Anti-Ziele

- Der Node-Weg verliert eine Funktion.
- Ein Knopf bleibt sichtbar und tut nichts oder meldet einen Fehler.

## Ansätze

- **A (gewählt):** Abfragen abschalten und Teile ausblenden, wenn es keine Bridge gibt. Das betrifft nur die
  Oberfläche.
- **B (verworfen):** Gegenstücke im Python-Server.
  - Prozesse, Terminal und Dateiinspektor gehören nicht in die EXE. Sie wären neue Angriffsfläche auf dem Server mit
    der Gedächtnis-Datenbank und müssten auch bei B ausgeblendet werden.
  - Dazu kämen der Umbau auf den Bearer-Token und zwei Umsetzungen derselben Schnittstelle.
- **Erkennung über `isDesktopShell` (verworfen):**
  - Sie verfehlt `--mode api --browser`.
  - Sie würde `npm run dev` mit `?shell=desktop` beschneiden, also die Layout-Prüfung mit Bridge.

## Entwurf

### Erkennung (`src/engine/osClient.ts`)

- Das OS-Token steht nur in `<meta name="synapse-os-token">`.
  - Diesen Tag setzt allein `server.ts` ein, in dev und in prod.
  - `setOsBridgeToken` hat keine Aufrufer.
- `export const hasOsBridge = Boolean(getOsBridgeToken())` ist das Signal für die Oberfläche.
- `requestJson` wirft ohne Token sofort einen `Error` mit Hinweis auf den Node-Server und ruft `fetch` nicht auf.
  - Das deckt jeden Aufrufer ab.
  - Alle Aufrufer fangen Fehler schon ab.

### App (`src/App.tsx`)

- `osHealthStatus` startet ohne Bridge mit `'offline'`. Sonst zeigte der Status für einen Moment „OS-Bridge aktiv“.
- Ohne Bridge:
  - `refreshOsData` kehrt sofort zurück.
  - Das erste Laden schreibt keine Warnung in die Konsole.
  - Das Layout geht nur nach localStorage.
- Den Bereich „Log & Terminal“ gibt es ohne Bridge nicht. `updateWindows` und der Anfangszustand nehmen das Fenster
  `logs` heraus. Damit greifen Seitenleiste, Alt+4, „Layout zurücksetzen“, Kacheln und Kaskade von selbst.
- `handleOpenDiagnosticsAndRun` öffnet ohne Bridge nur den Bereich und startet keinen Selbsttest.
- Befehlspalette ohne Bridge:
  - ohne `nav-logs`, `ops-start-api` und `ops-selftest`;
  - die Beschreibung von „Hilfe & Diagnose“ nennt nur, was bleibt.

### Bereiche

- **Seitenleiste (`DesktopShell`):**
  - Die Kürzel-Nummer kommt aus `AREA_ORDER`, nicht aus der Position.
  - Alt+5 bleibt „Einstellungen“; Alt+4 tut ohne Bridge nichts.
- **Sitzungen & Agenten:** Den Abschnitt „Hintergrundprozesse & System-Dienste“ gibt es nur mit Bridge.
- **Hilfe & Diagnose:**
  - „Systeminformationen & Diagnose-Selbsttests“ (samt Fehlertest) und „Dateisystem-Inspektor“ gibt es nur mit
    Bridge.
  - Tastaturkürzel und Glossar bleiben.
- **Einstellungen:** „Neu laden“, „Export-Unterordner“ und „Max. gespeicherte Log-Einträge“ gibt es nur mit Bridge.
- **Übersicht, Fehlerfeld der Verbindung:** „Selftest starten“ und „Logs öffnen“ bzw. „Diagnose öffnen“ gibt es nur
  mit Bridge.

### Tests

- Neuer Test `src/engine/osClient.test.ts`, eingetragen in die Liste von `npm test`:
  - Ohne Token ruft der Client `fetch` nicht auf und lehnt ab.
  - Mit Token geht die Anfrage mit `X-Synapse-OS-Token` hinaus.
- Für die Oberfläche gibt es keine Komponententests; sie wird im Probelauf geprüft.

## Abnahme

- `npm test`, `npm run lint` und `npm run build` sind grün.
- Probelauf mit dem Python-Server: Sandbox, eingebauter Browser, Einstieg wie das Fenster (`/?shell=desktop#code=…`).
  - In 20 s keine Anfrage an `/api/os/*`.
  - „Log & Terminal“ fehlt in Seitenleiste und Befehlspalette.
  - Alt+4 tut nichts.
  - Die übrigen ausgeblendeten Teile fehlen.
- Probelauf mit dem Node-Server (`npm run dev` mit eigenem Port und Datenordner):
  - Alles wie vorher.
  - `/api/os/*` antwortet mit 200.

## Festlegungen, die ich getroffen habe

- **Alt-Nummern bleiben fest:** Ohne Bridge ist Alt+4 leer, die anderen Nummern rücken nicht nach.
  - Beide Wege haben dieselben Kürzel.
  - Befehlspalette und Hilfe bleiben richtig.
- **„Diagnose öffnen“ fällt im Fehlerfeld ohne Bridge weg:** Der Bereich zeigte dort nur Hilfe und Glossar.
- **Das Fenster `logs` verschwindet aus dem Zustand, statt nur versteckt zu werden:** Sonst könnte es über Alt+4
  oder ein altes gespeichertes Layout offen, aber unsichtbar sein und beim Kacheln Platz belegen.
