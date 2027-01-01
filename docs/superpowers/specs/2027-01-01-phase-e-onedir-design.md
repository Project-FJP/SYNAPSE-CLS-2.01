# Phase E – Programmordner statt Einzeldatei (onedir)

Stand 01.01.2027 · Branch `desktop/phase-e-onedir` (auf Phase D, `57e9976`) · vom Nutzer freigegeben, Umstieg „mit Übergang“.

## Warum

Die gepackte EXE entpackt bei jedem Start ≈136 MB nach `%TEMP%\_MEI…` (≈1 s), und frisch entpackte DLLs lädt Windows
langsamer. Das trifft den Desktop-Start (nach Phase D: Fenster 2,47 s, Oberfläche 3,57 s) und jeden MCP-Start von
Hermes und Claude (2,9 s bis zur Antwort auf `tools/list`). Als Programmordner gemessen: Fenster 0,92 s, Oberfläche
1,73 s, MCP-Start 1,18 s. Das 1-s-Ziel für das Fenster ist nur so erreichbar.

## Ziele

- Windows-Release als Programmordner: `synapse-cls.exe` plus `_internal-<Version>\`, ausgeliefert als
  `synapse-cls-windows-x64.zip`.
- Update per Klick wie bisher, auch während MCP-Prozesse von Hermes und Claude laufen.
- Bestehende Einzeldatei-Installationen (bis v6.9.0) kommen ohne Handarbeit in die neue Form.
- Der Pfad `…\synapse-cls.exe` bleibt; die Einträge bei Hermes, Claude und Gemini bleiben gültig.

## Nicht-Ziele

- setuptools/PIL aus dem Paket nehmen (eigene Entscheidung des Nutzers).
- Installer, Startmenü, Signatur, Rückkehr zu einer älteren Version.
- Pakete für Linux und macOS; dort bleibt der Updater, wie er ist.
- Die Installation auf diesem PC umstellen: Das passiert erst, wenn der Nutzer nach einem Release klickt.

## Anti-Ziele (ein Fehlschlag, selbst wenn es technisch läuft)

- Ein Update bricht einen laufenden MCP-Prozess ab oder hinterlässt eine halb getauschte Installation.
- Das Aufräumen löscht Dateien, die ein laufender Prozess noch braucht.
- Alte Installationen zeigen dauerhaft „ihre EXE wird noch gebaut“.
- `--mode mcp` verhält sich anders (stdout nur JSON-RPC, 23 Werkzeuge, dieselben Module).

## Randbedingungen

- `--mode mcp` unverändert; Konsolen-EXE (kein `--windowed`), kein `--splash`; `--mode api` bleibt.
- MCP lädt beim Start `__main__`, `api_server`, `desktop`, `frozen` und `updates`. Neue Module (`update_archive`,
  `zipfile`) importiert `updates.py` darum nur innerhalb der Funktionen, die sie brauchen; der Modulsatz von MCP
  bleibt gleich.
- Die installierte EXE auf dem PC des Nutzers und die gemeinsame Datenbank nie anfassen; Tests und Probeläufe nur in
  Temp-Ordnern mit `SYNAPSE_CONFIG_DIR`, `SYNAPSE_DATA_DIR`, `--db-path`.
- Alte Updater (bis v6.9.0) suchen nur das Asset `synapse-cls.exe` und tauschen genau eine Datei.
- Windows (gemessen): Eine laufende EXE lässt sich umbenennen, nicht überschreiben. Offene Dateien sperren ihren
  Ordner gegen Umbenennen, geladene DLLs nicht; ohne offene Datei klappt es. Nachtrag nach dem Review: Den
  Versionsordner der echten EXE sperrte nur `base_library.zip`, das `importlib.metadata` nebenbei offen hält. Darum
  hält jeder Prozess im Programmordner ab dem Start ausdrücklich eine Datei seines Versionsordners offen.
- PyInstaller `--contents-directory` nimmt genau eine Ordnerebene; der Name steckt in der EXE. Geprüft mit
  `_internal-1.2.3`: Das Programm startet, `sys._MEIPASS` zeigt auf diesen Ordner.
- CI (`ci.yml`) läuft auf Linux, der Release-Build (`release-exe.yml`) auf Windows.

## Ansätze

1. **Versionierter innerer Ordner (gewählt).** Jede Version legt alles außer der EXE in `_internal-<Version>\`. Ein
   Update packt den neuen Ordner neben den alten und tauscht nur die EXE, mit demselben Tausch wie heute. Laufende
   Prozesse behalten ihren Ordner. Kein Zusatzprozess, der Pfad bleibt.
2. Fester Starter plus Versionsordner (aus der Entscheidungsvorlage von Phase D). Braucht ein eigenes kleines Programm
   (nicht Python, sonst wieder Entpacken), das stdio durchreicht und seinen Kindprozess mit beendet; ein Prozess mehr
   zwischen Hermes und SYNAPSE. Mehr Teile, derselbe Nutzen wie 1.
3. Update nur, wenn kein MCP-Prozess läuft. Einfach, aber Hermes und Claude müssten für jedes Update beendet werden
   (Hermes braucht 60–75 s für den Neustart), und die getestete Eigenschaft „Update bei laufendem MCP-Prozess“ fiele weg.
4. Gesperrte Dateien einzeln umbenennen und ersetzen. Über 300 Dateien, Teilzustände bei Fehlern. Verworfen.

Umstieg alter Installationen: **Übergang mit beiden Formen (gewählt)**. Der harte Schnitt (nur noch die ZIP) ließe
alte Installationen dauerhaft bei „wird noch gebaut“ hängen.

## Entwurf

### Installationsordner

```
<Installationsordner>\
  synapse-cls.exe          kleine EXE (≈14 MB), Pfad wie bisher
  _internal-6.10.0\        alles andere dieser Version, auch modules.pyz
  _internal-6.9.0\         alte Version, solange ein Prozess sie noch benutzt
```

Ein gepacktes Programm erkennt seine Form an `Path(sys._MEIPASS).parent == Path(sys.executable).parent`: dann
Programmordner, sonst Einzeldatei. `frozen.contents_dir()` liefert den eigenen Versionsordner oder `None`.

### Build

- Neues Skript `scripts/build_exe.py` baut beide Formen mit denselben PyInstaller-Angaben wie heute; die Liste wandert
  aus `release-exe.yml` in das Skript. Einzeldatei: `--onefile`. Programmordner: `--onedir --contents-directory
  _internal-<Version>`. Die Version liest das Skript aus `synapse_cls/synapse_cls/version.py`.
- Beide Builds schreiben nach `build/exe/…`; erst wenn beide fertig sind, kopiert das Skript `synapse-cls.exe` und die
  ZIP nach `dist/`. Grund: `--add-data "dist;dist"` packt den ganzen Ordner `dist/` ein, ein erstes Ergebnis dort
  landete sonst im zweiten Build. Eigene Ausgaben früherer Läufe in `dist/` löscht das Skript vorher. Was in der EXE
  steckt, bleibt wie heute.
- `synapse-cls-windows-x64.zip`: an der Wurzel `synapse-cls.exe` und `_internal-<Version>/…`, sonst nichts; feste
  Reihenfolge, Deflate. Die ZIP entsteht direkt nach dem Build und vor jedem Start, sonst läge `modules.pyz` darin.
- `--only onefile|onedir` für schnelle lokale Builds.

### Modul-Archiv (`frozen.keep_modules_loadable`)

- Einzeldatei: wie heute, private Kopie im eigenen `_MEI`-Ordner.
- Programmordner: `modules.pyz` im Versionsordner wird höchstens einmal geschrieben. Liegt sie mit der richtigen Größe
  vor, lenkt der Prozess nur um. Sonst schreibt er `modules.pyz.<pid>.tmp` und ersetzt damit `modules.pyz`
  (`os.replace`). Alle Schreiber schreiben denselben Inhalt; scheitert das Ersetzen, weil gerade ein anderer Prozess
  liest, benutzt der Prozess seine eigene Kopie. Kein Leser sieht je eine halbe Datei.

### Updater (`updates.py`)

Welche Datei geladen wird:

- **Programmordner:** die ZIP. Neuere Version → Update; gleiche Version → aktuell; ZIP fehlt → „wird noch gebaut“.
- **Einzeldatei mit neuem Code (Windows):** Hat das Release die ZIP, lädt der Updater sie und meldet `migrates`: bei
  neuerer Version Update samt Umstellung, bei gleicher Version das Angebot „Auf schnellen Start umstellen“. Fehlt die
  ZIP, lädt er `synapse-cls.exe` wie heute.
- **Alter Code bis v6.9.0:** sieht nur `synapse-cls.exe` und bekommt ein normales Update auf die Einzeldatei mit neuem
  Code; danach wie oben.
- **Andere Systeme:** unverändert (Datei `synapse-cls`).

`status()` bekommt `migrates: bool`. Neuer Zustand `unpacking` zwischen `downloading` und `verifying`, weil das
Auspacken mit Virenscanner einige Sekunden dauert.

Eine ZIP einsetzen (derselbe Ablauf für Update und Umstellung):

1. Laden nach `synapse-cls.new-<hex>.zip` im Installationsordner; Größe und SHA-256 prüfen wie heute. Freier Platz
   vorab mindestens das Vierfache der ZIP.
2. Aufbau prüfen: nur `synapse-cls.exe` und Einträge unter `_internal-<Version des Releases>/`; keine absoluten Pfade,
   Laufwerke, `..`, Links; höchstens 20 000 Einträge und 2 GiB entpackt; danach freier Platz ≥ entpackte Größe + 64 MB.
   Sonst Fehler, nichts geändert.
3. Ordner: Gibt es `_internal-<Version>` noch nicht, nach `_internal-<Version>.new-<hex>` entpacken und dann
   umbenennen. Gibt es ihn schon: Stimmen Namen, Größen und CRC32 aller ZIP-Einträge, wird er benutzt (so beim
   Rauchtest mit gleicher Version); sonst, wenn unbenutzt, ersetzen; sonst Fehler „wird noch benutzt“.
4. EXE als `synapse-cls.new-<hex>.exe` daneben entpacken, Probestart mit `--mode selftest` (die Version muss stimmen),
   Sicherung (`before_swap`), Tausch mit `swap()` wie heute.
5. Bei jedem Fehler vor dem Tausch: ZIP, neue EXE und – nur wenn dieser Lauf ihn angelegt hat – den neuen Ordner
   entfernen. Die alte Installation bleibt unverändert.

Damit die Tests auch unter Linux laufen, ist die Entscheidung „ZIP benutzen“ eine eigene Funktion, die Tests ersetzen
können; der Name der EXE in der ZIP folgt dem heutigen `ASSET`-Namen der Plattform.

### Konsole (`desktop.owns_console`)

Eine Einzeldatei läuft als zwei Prozesse; darum zählt heute der Elternprozess (der Entpacker) als eigener, wenn
SYNAPSE prüft, ob die Konsole nur ihm gehört. Im Programmordner gibt es nur einen Prozess: Der Elternprozess wäre etwa
das `cmd.exe`, aus dem jemand SYNAPSE ohne Argumente startet, und SYNAPSE blendete dessen Konsole aus. Künftig zählt
der Elternprozess nur bei der Einzeldatei (`contents_dir() is None`).

### Aufräumen (`remove_leftovers`, beim Start von Desktop und API wie heute)

- Wie heute: `synapse-cls.old-*.exe`, verwaiste `synapse-cls.new-*.exe` (älter als 24 h); neu auch
  `synapse-cls.new-*.zip` (älter als 24 h).
- Versionsordner `_internal-*` außer dem eigenen: zuerst umbenennen nach `….trash-<hex>`, dann löschen. Scheitert das
  Umbenennen, benutzt ihn noch ein Prozess; er bleibt bis zum nächsten Start. So wird nie ein Ordner halb gelöscht,
  den jemand braucht.
- Ordner einer älteren Version: sofort, wenn unbenutzt. Ordner einer neueren Version und `.new-`-Ordner: erst nach
  24 h, es könnte ein laufendes Update eines anderen Prozesses sein. `.trash-`-Reste: erneut löschen.
- `--mode mcp` räumt nicht auf.

### Oberfläche (`src/engine/appUpdate.ts`)

- `available`, `migrates`, gleiche Version: „Version X gibt es jetzt als Programmordner (65 MB). SYNAPSE startet
  damit deutlich schneller, auch für Hermes und Claude.“ Knopf „Auf schnellen Start umstellen“.
- `available`, `migrates`, neuere Version: Text wie heute, dazu „Das Update stellt zugleich auf den schnelleren
  Programmordner um.“
- `unpacking`: „Packe die neue Version aus ...“
- Sonst unverändert.

### Release (`release-exe.yml`)

- Build über `scripts/build_exe.py` (beide Formen). Bei einem Tag prüft ein Schritt vorher, dass Tag und
  `__version__` übereinstimmen, weil der Ordnername daraus entsteht.
- Rauchtest zweimal: die Einzeldatei mit `--zip` (das Update ist die Umstellung) und die ZIP selbst (entpackt in einen
  Temp-Ordner; das Update ist dieselbe Version).
- `SHA256SUMS.txt`, Artefakt und Release mit `synapse-cls.exe`, `synapse-cls-windows-x64.zip` und `synapse_cls.zip`.
- Den Übergang beendet der Nutzer, wenn er will: Dann fallen der Build der Einzeldatei und ihr Asset weg.

### Rauchtest (`scripts/smoke_test_exe.py`)

- Aufruf `smoke_test_exe.py <EXE oder ZIP> [--zip <ZIP>]`. Eine ZIP wird in einen Temp-Ordner entpackt und das
  Programm darin geprüft; das Update bietet dieselbe ZIP an. Ohne ZIP wie heute.
- Die Update-Prüfung arbeitet auf einer Kopie des ganzen Installationsordners. Zusätzlich geprüft: Nach dem Tausch
  liegt `_internal-<Version>` neben der EXE, der alte MCP-Prozess arbeitet weiter, nach dem Neustart läuft der
  Programmordner.

### Tests

- Auswahl der Datei nach den Regeln oben, `migrates`, gleiche Version mit und ohne ZIP.
- Prüfung der ZIP: Zip-Slip, falscher Ordnername, fehlende EXE, fremde Einträge, Größen.
- Einsetzen in einen Temp-Installationsordner mit ersetztem Probestart: neuer Ordner da, EXE getauscht, alte EXE
  umbenannt; Fehler räumen auf; vorhandener Ordner gleich, verschieden oder benutzt.
- Aufräumen: unbenutzte alte Ordner verschwinden, der eigene und ein benutzter (offene Datei) bleiben, neuere erst
  nach 24 h.
- `keep_modules_loadable` im Programmordner: einmal schreiben, vorhandene richtige Datei unberührt, falsche ersetzt.
- Echter PyInstaller-Test wie `test_running_program_survives_the_replacement_of_its_file`, aber mit `--onedir
  --contents-directory` (läuft auch unter Linux in CI).
- Oberfläche: Texte für `migrates` und `unpacking`.
- Konsole: Doppelklick (nur eigene Prozesse) gegen Start aus einer fremden Konsole, für beide Formen.

### Doku

README: Abschnitt „Updates with one click“ und der Release-Abschnitt (Programmordner, beide Assets, Übergang).

## Abnahme

- `pytest synapse_cls/tests -m "not benchmark"`, `ruff check synapse_cls`, `npm run lint`, `npm test`, `npm run build`
  grün.
- Beide Formen aus `scripts/build_exe.py`; der Rauchtest besteht für beide.
- MCP-Prüfung für beide: stdout nur JSON-RPC, `initialize` und `tools/list` mit 23 Werkzeugen.
- Messung am selben PC, Median aus 5 Läufen nach einem Aufwärmlauf: Fenster, Oberfläche, MCP-Start; Vergleich mit
  Phase D. Erwartet ≈ 0,9 s / 1,7 s / 1,2 s.
- Im Desktop-Modus des Programmordners ist die Konsole nach einem Doppelklick ausgeblendet; startet man ihn aus
  einer anderen Konsole, bleibt diese sichtbar.
- Commits auf `desktop/phase-e-onedir`, kein Push, kein PR ohne Rückfrage.

## Festlegungen, die ich getroffen habe

- Ordnername `_internal-<Version>`, ZIP-Name `synapse-cls-windows-x64.zip`, ZIP ohne äußeren Ordner.
- Ein Build-Skript statt zweier PyInstaller-Befehle im Workflow.
- Die Einzeldatei mit neuem Code nutzt die ZIP, sobald sie im Release liegt (Update und Umstellung in einem Schritt),
  sonst die EXE wie heute.
- Einen vorhandenen Ordner derselben Version nur übernehmen, wenn CRC32 aller Einträge stimmt.
- Grenzen beim Aufräumen (ältere Versionen sofort, neuere nach 24 h) und für die Größe der ZIP.
- Zustand `unpacking` und die Texte der Oberfläche.
