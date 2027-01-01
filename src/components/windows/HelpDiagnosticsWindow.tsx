import { useState } from 'react';
import { CheckCircle2, FileText, FolderOpen, Play, Save, ShieldAlert } from 'lucide-react';
import type { DiagnosticCheckResult, OsFileEntry, SystemInfoSnapshot } from '../../core/types';
import { hasOsBridge, osClient } from '../../engine/osClient';
import { SYNAPSE_GLOSSARY } from '../TermHint';
import { BusyButton } from '../Busy';

interface HelpDiagnosticsWindowProps {
  systemInfo: SystemInfoSnapshot | null;
  diagnostics: DiagnosticCheckResult[];
  diagnosticsError?: string | null;
  runningDiagnostics: boolean;
  onRunDiagnostics: () => void;
  onRefreshSystemInfo: () => void;
  onNotify: (msg: string) => void;
}

export function HelpDiagnosticsWindow({
  systemInfo,
  diagnostics,
  diagnosticsError = null,
  runningDiagnostics,
  onRunDiagnostics,
  onRefreshSystemInfo,
  onNotify,
}: HelpDiagnosticsWindowProps) {
  const [files, setFiles] = useState<OsFileEntry[]>([]);
  const [fileScope, setFileScope] = useState<'data' | 'workspace'>('data');
  const [selectedFilePath, setSelectedFilePath] = useState<string>('');
  const [fileContent, setFileContent] = useState<string>('');
  const [fileStatus, setFileStatus] = useState<string | null>(null);
  const [errorTestResult, setErrorTestResult] = useState<string | null>(null);

  async function loadFiles(scope: 'data' | 'workspace') {
    setFileScope(scope);
    try {
      const res = await osClient.listFiles(scope, '');
      setFiles(res.entries);
      setFileStatus(`${res.entries.length} Einträge aus "${scope}" geladen.`);
    } catch (err) {
      setFileStatus(err instanceof Error ? err.message : 'Dateien konnten nicht geladen werden');
    }
  }

  async function handleOpenFile(entry: OsFileEntry) {
    if (entry.isDir) return;
    try {
      const res = await osClient.readFile(fileScope, entry.relativePath);
      setSelectedFilePath(res.path);
      setFileContent(res.content);
      setFileStatus(`Geladen: ${res.path} (${res.size} Bytes)`);
    } catch (err) {
      setFileStatus(err instanceof Error ? err.message : 'Datei nicht lesbar');
    }
  }

  async function handleSaveCustomFile() {
    const target = selectedFilePath && fileScope === 'data' ? selectedFilePath : 'notiz.txt';
    try {
      const res = await osClient.writeFile(target, fileContent || '# SYNAPSE-CLS Notiz\n');
      setSelectedFilePath(res.path);
      setFileStatus(`Gespeichert: ${res.path} (${res.bytes} Bytes)`);
      onNotify(`Datei ${res.path} gespeichert`);
      await loadFiles('data');
    } catch (err) {
      setFileStatus(err instanceof Error ? err.message : 'Speichern fehlgeschlagen');
    }
  }

  async function handleSimulateErrorBoundary() {
    try {
      await osClient.readFile('data', '../../etc/passwd');
      setErrorTestResult('Unerwartet: Pfad-Schutz hat nicht ausgelöst.');
    } catch (err) {
      setErrorTestResult(
        `Fehlerfall sauber abgefangen (kein Absturz): ${err instanceof Error ? err.message : String(err)}`
      );
      onNotify('Fehler-Schutztest bestanden');
    }
  }

  return (
    <div className="flex flex-col gap-4">
      {/* Selbsttests und Dateisystem-Inspektor laufen über die OS-Bridge des Node-Servers. */}
      {hasOsBridge && (
      <>
      {/* System Information & Diagnostic Tests */}
      <section className="bg-surface-container-low border border-outline-variant rounded-lg p-4 flex flex-col gap-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-label font-semibold text-on-surface">
              Systeminformationen &amp; Diagnose-Selbsttests
            </h3>
            <p className="text-label text-on-surface-variant">
              Prüft Dateirechte, Pfadschutz, Kindprozess-Start/Stopp und Laufzeitumgebung.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={onRefreshSystemInfo}
              className="px-3 py-1 rounded-md bg-surface border border-outline-variant text-label text-on-surface hover:border-primary"
            >
              Systemdaten laden
            </button>
            <BusyButton
              type="button"
              busy={runningDiagnostics}
              busyLabel="Prüfe …"
              icon={<Play className="w-3.5 h-3.5" aria-hidden="true" />}
              onClick={onRunDiagnostics}
              className="inline-flex items-center gap-2 px-3 py-1 rounded-md bg-primary text-on-primary text-label font-medium disabled:opacity-50"
            >
              Selbsttest starten
            </BusyButton>
          </div>
        </div>

        {systemInfo && (
          <div className="grid grid-cols-1 @sm:grid-cols-3 gap-2 font-mono text-caption bg-surface border border-outline-variant rounded-md p-3">
            <div>
              <div className="text-on-surface-variant">Betriebssystem</div>
              <div className="text-on-surface">
                {systemInfo.platform} ({systemInfo.arch})
              </div>
            </div>
            <div>
              <div className="text-on-surface-variant">Node.js / Python</div>
              <div className="text-on-surface">
                {systemInfo.nodeVersion} · {systemInfo.python.available ? systemInfo.python.version : 'Python n/a'}
              </div>
            </div>
            <div>
              <div className="text-on-surface-variant">Arbeitsspeicher</div>
              <div className="text-on-surface tabular-nums">
                {systemInfo.freeMemMb} / {systemInfo.totalMemMb} MB frei ({systemInfo.cpuCores} Kerne)
              </div>
            </div>
            <div className="@sm:col-span-3 text-on-surface-variant truncate" title={systemInfo.dataDir}>
              Datenordner: <span className="text-primary">{systemInfo.dataDir}</span> · Rechte (R/W):{' '}
              <span className="text-verified">
                {systemInfo.permissions.canReadDataDir ? 'Lesen OK' : 'Kein Lesen'} /{' '}
                {systemInfo.permissions.canWriteDataDir ? 'Schreiben OK' : 'Kein Schreiben'}
              </span>
            </div>
          </div>
        )}

        {diagnosticsError && (
          <div
            role="alert"
            className="p-3 rounded-md bg-quarantined/10 border border-quarantined/40 text-caption text-quarantined font-mono break-words"
          >
            Selbsttest fehlgeschlagen: {diagnosticsError}
          </div>
        )}

        {diagnostics.length > 0 && (
          <div className="grid grid-cols-1 gap-2">
            {diagnostics.map((chk) => (
              <div
                key={chk.id}
                className="p-3 rounded-md bg-surface border border-outline-variant flex items-center justify-between gap-2"
              >
                <div className="flex flex-col gap-1 min-w-0">
                  <div className="flex items-center gap-2">
                    <CheckCircle2
                      className={`w-3.5 h-3.5 shrink-0 ${
                        chk.status === 'PASS'
                          ? 'text-verified'
                          : chk.status === 'WARN'
                            ? 'text-probable'
                            : 'text-quarantined'
                      }`}
                      aria-hidden="true"
                    />
                    <span className="text-label font-medium text-on-surface">{chk.name}</span>
                  </div>
                  <p className="text-label text-on-surface-variant pl-5">{chk.detail}</p>
                </div>
                <span className="font-mono text-caption tabular-nums shrink-0 text-on-surface-variant">
                  {chk.status} · {chk.durationMs}ms
                </span>
              </div>
            ))}
          </div>
        )}

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => void handleSimulateErrorBoundary()}
            className="inline-flex items-center gap-2 px-3 py-1 rounded-md bg-surface border border-outline-variant text-label text-probable hover:border-probable"
          >
            <ShieldAlert className="w-3.5 h-3.5" aria-hidden="true" />
            <span>Fehler- &amp; Berechtigungstest ausführen</span>
          </button>
          {errorTestResult && (
            <span className="font-mono text-caption text-verified">{errorTestResult}</span>
          )}
        </div>
      </section>

      {/* Real Filesystem Browser & Editor */}
      <section className="bg-surface-container-low border border-outline-variant rounded-lg p-4 flex flex-col gap-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-label font-semibold text-on-surface">
            Dateisystem-Inspektor (Lesen &amp; Schreiben auf Datenträger)
          </h3>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => void loadFiles('data')}
              className="inline-flex items-center gap-1 px-3 py-1 rounded-md bg-surface border border-outline-variant text-label text-on-surface hover:border-primary"
            >
              <FolderOpen className="w-3 h-3 text-primary" aria-hidden="true" />
              <span>Datenordner</span>
            </button>
            <button
              type="button"
              onClick={() => void loadFiles('workspace')}
              className="inline-flex items-center gap-1 px-3 py-1 rounded-md bg-surface border border-outline-variant text-label text-on-surface hover:border-primary"
            >
              <FolderOpen className="w-3 h-3 text-primary" aria-hidden="true" />
              <span>Workspace</span>
            </button>
          </div>
        </div>

        {fileStatus && <p className="font-mono text-caption text-primary">{fileStatus}</p>}

        <div className="grid grid-cols-1 @lg:grid-cols-12 gap-3">
          <div className="@lg:col-span-5 bg-surface border border-outline-variant rounded-md p-2 max-h-44 overflow-y-auto flex flex-col gap-1">
            {files.length === 0 ? (
              <div className="p-3 flex flex-col items-center gap-2 text-center">
                <p className="text-label text-on-surface-variant">
                  Noch kein Ordner geladen. Wähle einen Bereich, um Dateien zu prüfen:
                </p>
                <div className="flex flex-wrap justify-center gap-2">
                  <button
                    type="button"
                    onClick={() => void loadFiles('data')}
                    className="px-3 py-1 rounded-md bg-primary text-on-primary text-label font-medium"
                  >
                    Datenordner laden
                  </button>
                  <button
                    type="button"
                    onClick={() => void loadFiles('workspace')}
                    className="px-3 py-1 rounded-md bg-surface-container border border-outline text-on-surface text-label hover:border-primary"
                  >
                    Workspace laden
                  </button>
                </div>
              </div>
            ) : (
              files.map((f) => (
                <button
                  key={f.relativePath}
                  type="button"
                  onClick={() => void handleOpenFile(f)}
                  className="text-left px-2 py-1 rounded-sm hover:bg-surface-container flex items-center justify-between gap-2 text-caption font-mono"
                >
                  <span className="truncate flex items-center gap-2 text-on-surface">
                    <FileText className="w-3 h-3 text-primary shrink-0" aria-hidden="true" />
                    {f.isDir ? `[DIR] ${f.name}` : f.name}
                  </span>
                  <span className="text-on-surface-variant tabular-nums shrink-0">{f.size} B</span>
                </button>
              ))
            )}
          </div>

          <div className="@lg:col-span-7 flex flex-col gap-2">
            <textarea
              aria-label="Dateiinhalt bearbeiten oder erstellen"
              value={fileContent}
              onChange={(e) => setFileContent(e.target.value)}
              rows={6}
              placeholder="Dateiinhalt auswählen oder neue Notiz eingeben..."
              className="w-full bg-surface border border-outline-variant rounded-md p-3 font-mono text-caption text-on-surface focus:border-primary focus:outline-none"
            />
            <div className="flex items-center justify-between">
              <span className="font-mono text-caption text-on-surface-variant">
                Ziel: {fileScope === 'data' && selectedFilePath ? selectedFilePath : 'notiz.txt (Datenordner)'}
              </span>
              <button
                type="button"
                onClick={() => void handleSaveCustomFile()}
                className="inline-flex items-center gap-1 px-3 py-1 rounded-md bg-surface border border-outline-variant text-label text-on-surface hover:border-primary"
              >
                <Save className="w-3 h-3 text-primary" aria-hidden="true" />
                <span>In Datenordner speichern</span>
              </button>
            </div>
          </div>
        </div>
      </section>
      </>
      )}

      {/* Keyboard Shortcuts */}
      <section className="bg-surface-container-low border border-outline-variant rounded-lg p-3 text-label flex flex-col gap-2">
        <h3 className="text-label font-semibold text-on-surface">Tastaturkürzel &amp; Bedienung (konfliktfrei)</h3>
        <div className="grid grid-cols-1 @sm:grid-cols-2 gap-2 font-mono text-caption text-on-surface-variant">
          <div>Strg / Cmd + K : Befehlspalette öffnen</div>
          <div>Alt + N : Neues Fenster / Sitzung lösen</div>
          <div>Alt + 1 .. 7 : Bereiche 1 bis 7 öffnen / fokussieren</div>
          <div>← / → / Pos1 / Ende : Tabs per Tastatur wechseln</div>
          <div>F1 : Hilfe &amp; Diagnose · Esc : Dialog/Menü schließen</div>
        </div>
      </section>

      {/* Compact Terminology Glossary */}
      <section aria-label="Fachbegriffe-Glossar" className="bg-surface-container-low border border-outline-variant rounded-lg p-4 flex flex-col gap-3">
        <div>
          <h3 className="text-label font-semibold text-on-surface">Glossar wichtiger Fachbegriffe</h3>
          <p className="text-label text-on-surface-variant">
            Kurze Erklärungen zu den neuro-inspirierten und mathematischen Kennzahlen im Observatory.
          </p>
        </div>
        <dl className="grid grid-cols-1 @lg:grid-cols-2 gap-3">
          {SYNAPSE_GLOSSARY.map((entry) => (
            <div key={entry.term} className="rounded-md bg-surface border border-outline-variant p-3">
              <dt className="text-label font-semibold text-primary">
                {entry.term} <span className="font-normal text-on-surface-variant">({entry.short})</span>
              </dt>
              <dd className="text-label text-on-surface-variant leading-4 mt-1">{entry.detail}</dd>
            </div>
          ))}
        </dl>
      </section>
    </div>
  );
}
