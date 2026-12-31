import { useEffect, useState } from 'react';
import { PlugZap, RefreshCw, RotateCcw, Save } from 'lucide-react';
import {
  classifyBackendError,
  getBackendApiToken,
  probeBackendHealth,
  setBackendApiToken,
} from '../../engine/apiClient';
import {
  DEFAULT_OBSERVATORY_SETTINGS,
  validateObservatorySettings,
} from '../../core/settingsValidator';
import type { HostAdapterMode, ObservatorySettings } from '../../core/types';
import { MeaningSearchPanel } from '../MeaningSearchPanel';
import { UpdatePanel } from '../UpdatePanel';
import { TermHint } from '../TermHint';

interface SettingsWindowProps {
  settings: ObservatorySettings;
  panelApiBase: string | null;
  saving: boolean;
  onSaveSettings: (next: ObservatorySettings) => Promise<void>;
  onReloadSettings: () => Promise<void>;
}

export function SettingsWindow({
  settings,
  panelApiBase,
  saving,
  onSaveSettings,
  onReloadSettings,
}: SettingsWindowProps) {
  const [draft, setDraft] = useState<ObservatorySettings>(settings);
  const [apiTokenInput, setApiTokenInput] = useState<string>(() => getBackendApiToken());
  const [errors, setErrors] = useState<Partial<Record<keyof ObservatorySettings, string>>>({});
  const [statusBanner, setStatusBanner] = useState<{ text: string; ok: boolean } | null>(null);
  const [testingConnection, setTestingConnection] = useState(false);

  useEffect(() => {
    setDraft(settings);
  }, [settings]);

  async function handleTestConnection() {
    const validation = validateObservatorySettings(draft);
    if (validation.errors.backendUrl) {
      setErrors((prev) => ({ ...prev, backendUrl: validation.errors.backendUrl }));
      setStatusBanner({ text: validation.errors.backendUrl, ok: false });
      return;
    }
    setTestingConnection(true);
    try {
      const probe = await probeBackendHealth(validation.normalized.backendUrl, apiTokenInput || undefined);
      const authNote = probe.authEnabled ? 'Bearer-Auth aktiv' : 'keine Auth erforderlich';
      setStatusBanner({
        text: `Verbunden (${probe.latencyMs} ms) · Backend: ${probe.semanticBackend ?? 'python'} · ${authNote}`,
        ok: true,
      });
    } catch (err) {
      const diag = classifyBackendError(err);
      const prefix =
        diag.errorKind === 'auth'
          ? 'Auth-Fehler (401/403)'
          : diag.errorKind === 'unreachable'
            ? 'Backend nicht erreichbar'
            : 'HTTP-Fehler';
      setStatusBanner({ text: `${prefix}: ${diag.errorMessage}`, ok: false });
    } finally {
      setTestingConnection(false);
    }
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    const validation = validateObservatorySettings(draft);
    setErrors(validation.errors);
    if (!validation.valid) {
      setStatusBanner({ text: 'Bitte korrigiere die markierten Eingabefehler.', ok: false });
      return;
    }
    try {
      setBackendApiToken(apiTokenInput);
      await onSaveSettings(validation.normalized);
      setStatusBanner({ text: 'Einstellungen validiert und dauerhaft gespeichert (Token nur im Arbeitsspeicher).', ok: true });
    } catch (err) {
      setStatusBanner({
        text: err instanceof Error ? err.message : 'Speichern fehlgeschlagen',
        ok: false,
      });
    }
  }

  async function handleReset() {
    setDraft(DEFAULT_OBSERVATORY_SETTINGS);
    setErrors({});
    await onSaveSettings(DEFAULT_OBSERVATORY_SETTINGS);
    setStatusBanner({ text: 'Standardkonfiguration wiederhergestellt und gespeichert.', ok: true });
  }

  return (
    <form onSubmit={handleSubmit} noValidate className="flex flex-col gap-4">
      {statusBanner && (
        <div
          role="status"
          className={`p-2.5 rounded-[6px] border text-[12px] ${
            statusBanner.ok
              ? 'bg-verified-container border-verified text-on-verified-container'
              : 'bg-quarantined-container border-quarantined text-on-quarantined-container'
          }`}
        >
          {statusBanner.text}
        </div>
      )}

      <MeaningSearchPanel apiBase={panelApiBase} />

      <UpdatePanel apiBase={panelApiBase} />

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        {/* Adapter Mode */}
        <div className="flex flex-col gap-1">
          <label htmlFor="setting-adapter" className="text-[12px] font-medium text-on-surface">
            Host-Adapter-Modus
          </label>
          <select
            id="setting-adapter"
            value={draft.adapterMode}
            onChange={(e) => setDraft({ ...draft, adapterMode: e.target.value as HostAdapterMode })}
            className="bg-surface-container-low border border-outline-variant rounded-[6px] px-3 py-2 text-[12px] text-on-surface"
          >
            <option value="standalone">Standalone Desktop</option>
            <option value="hermes">Hermes Desktop (Multi-Window)</option>
            <option value="claude">Claude Desktop / Claude Code (MCP)</option>
          </select>
        </div>

        {/* Claude Config OS */}
        <div className="flex flex-col gap-1">
          <label htmlFor="setting-claude-os" className="text-[12px] font-medium text-on-surface">
            Ziel-OS für Claude-Konfiguration
          </label>
          <select
            id="setting-claude-os"
            value={draft.claudeConfigTarget}
            onChange={(e) =>
              setDraft({
                ...draft,
                claudeConfigTarget: e.target.value as ObservatorySettings['claudeConfigTarget'],
              })
            }
            className="bg-surface-container-low border border-outline-variant rounded-[6px] px-3 py-2 text-[12px] text-on-surface"
          >
            <option value="auto">Automatisch erkennen</option>
            <option value="windows">Windows 10/11</option>
            <option value="macos">macOS</option>
            <option value="linux">Linux (Beta)</option>
          </select>
        </div>

        {/* Backend URL */}
        <div className="flex flex-col gap-1 md:col-span-2">
          <label htmlFor="setting-backend-url" className="text-[12px] font-medium text-on-surface">
            Python SYNAPSE-API URL
          </label>
          <input
            id="setting-backend-url"
            type="url"
            value={draft.backendUrl}
            onChange={(e) => setDraft({ ...draft, backendUrl: e.target.value })}
            className={`bg-surface-container-low border rounded-[6px] px-3 py-2 font-mono text-[12px] text-on-surface ${
              errors.backendUrl ? 'border-quarantined' : 'border-outline-variant'
            }`}
          />
          {errors.backendUrl && (
            <span className="text-[11px] text-quarantined" role="alert">
              {errors.backendUrl}
            </span>
          )}
        </div>

        {/* Session Bearer Token (Memory Only) */}
        <div className="flex flex-col gap-1 md:col-span-2">
          <label htmlFor="setting-api-token" className="text-[12px] font-medium text-on-surface">
            API Bearer Token (<code className="font-mono text-[11px]">SYNAPSE_API_TOKEN</code>, nur Arbeitsspeicher)
          </label>
          <input
            id="setting-api-token"
            type="password"
            autoComplete="off"
            value={apiTokenInput}
            onChange={(e) => setApiTokenInput(e.target.value)}
            placeholder="Steht in ~/.config/synapse-cls/.env, wird lokal meist automatisch übernommen"
            className="bg-surface-container-low border border-outline-variant rounded-[6px] px-3 py-2 font-mono text-[12px] text-on-surface focus:border-primary focus:outline-none"
          />
          <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5">
            <span className="text-[11px] text-on-surface-variant">
              Wird aus Sicherheitsgründen nicht in localStorage oder auf der Festplatte gespeichert.
            </span>
            <button
              type="button"
              onClick={() => void handleTestConnection()}
              disabled={testingConnection}
              className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-[5px] bg-surface-container-low border border-outline-variant text-[11px] font-medium text-on-surface hover:border-primary disabled:opacity-50 cursor-pointer"
            >
              <PlugZap className="w-3.5 h-3.5 text-primary" aria-hidden="true" />
              <span>{testingConnection ? 'Prüfe...' : 'Verbindung testen'}</span>
            </button>
          </div>
        </div>

        {/* Refresh Interval */}
        <div className="flex flex-col gap-1">
          <label htmlFor="setting-refresh-ms" className="text-[12px] font-medium text-on-surface">
            Dashboard-Aktualisierungsintervall (ms)
          </label>
          <input
            id="setting-refresh-ms"
            type="number"
            value={draft.refreshIntervalMs}
            onChange={(e) => setDraft({ ...draft, refreshIntervalMs: Number(e.target.value) })}
            className={`bg-surface-container-low border rounded-[6px] px-3 py-2 font-mono text-[12px] text-on-surface ${
              errors.refreshIntervalMs ? 'border-quarantined' : 'border-outline-variant'
            }`}
          />
          {errors.refreshIntervalMs && (
            <span className="text-[11px] text-quarantined" role="alert">
              {errors.refreshIntervalMs}
            </span>
          )}
        </div>

        {/* Export Subdir */}
        <div className="flex flex-col gap-1">
          <label htmlFor="setting-export-dir" className="text-[12px] font-medium text-on-surface">
            Export-Unterordner (im Datenverzeichnis)
          </label>
          <input
            id="setting-export-dir"
            type="text"
            value={draft.exportSubdir}
            onChange={(e) => setDraft({ ...draft, exportSubdir: e.target.value })}
            className={`bg-surface-container-low border rounded-[6px] px-3 py-2 font-mono text-[12px] text-on-surface ${
              errors.exportSubdir ? 'border-quarantined' : 'border-outline-variant'
            }`}
          />
          {errors.exportSubdir && (
            <span className="text-[11px] text-quarantined" role="alert">
              {errors.exportSubdir}
            </span>
          )}
        </div>

        {/* Pruning Threshold */}
        <div className="flex flex-col gap-1">
          <label htmlFor="setting-prune-threshold" className="text-[12px] font-medium text-on-surface flex items-center">
            Retention-Pruning-Schwelle (0.05 – 0.60)
            <TermHint
              term="Retention-Schwelle"
              explanation="Was bewirkt das? Niedrig bewertete Episoden unterhalb dieses Schwellenwerts werden bei 'Sicher bereinigen' als Löschkandidaten vorgeschlagen."
            />
          </label>
          <input
            id="setting-prune-threshold"
            type="number"
            step="0.01"
            value={draft.pruneRetentionThreshold}
            onChange={(e) => setDraft({ ...draft, pruneRetentionThreshold: Number(e.target.value) })}
            className={`bg-surface-container-low border rounded-[6px] px-3 py-2 font-mono text-[12px] text-on-surface ${
              errors.pruneRetentionThreshold ? 'border-quarantined' : 'border-outline-variant'
            }`}
          />
          {errors.pruneRetentionThreshold && (
            <span className="text-[11px] text-quarantined" role="alert">
              {errors.pruneRetentionThreshold}
            </span>
          )}
        </div>

        {/* Max Pruning Error */}
        <div className="flex flex-col gap-1">
          <label htmlFor="setting-max-error" className="text-[12px] font-medium text-on-surface flex items-center">
            Circuit-Breaker Fehlerlimit (0.01 – 0.15)
            <TermHint term="4-%-Circuit-Breaker" />
          </label>
          <input
            id="setting-max-error"
            type="number"
            step="0.01"
            value={draft.maxPruningErrorDelta}
            onChange={(e) => setDraft({ ...draft, maxPruningErrorDelta: Number(e.target.value) })}
            className={`bg-surface-container-low border rounded-[6px] px-3 py-2 font-mono text-[12px] text-on-surface ${
              errors.maxPruningErrorDelta ? 'border-quarantined' : 'border-outline-variant'
            }`}
          />
          {errors.maxPruningErrorDelta && (
            <span className="text-[11px] text-quarantined" role="alert">
              {errors.maxPruningErrorDelta}
            </span>
          )}
        </div>

        {/* WM Capacity */}
        <div className="flex flex-col gap-1">
          <label htmlFor="setting-wm-cap" className="text-[12px] font-medium text-on-surface flex items-center">
            Working-Memory-Kapazität (4 – 64 Slots)
            <TermHint
              term="Working Memory"
              explanation="Was bewirkt das? Begrenzt die Anzahl gleichzeitig aktiver Kurzzeit-Slots im Arbeitsgedächtnis, bevor ältere Inhalte verdrängt oder konsolidiert werden."
            />
          </label>
          <input
            id="setting-wm-cap"
            type="number"
            value={draft.wmCapacity}
            onChange={(e) => setDraft({ ...draft, wmCapacity: Number(e.target.value) })}
            className={`bg-surface-container-low border rounded-[6px] px-3 py-2 font-mono text-[12px] text-on-surface ${
              errors.wmCapacity ? 'border-quarantined' : 'border-outline-variant'
            }`}
          />
          {errors.wmCapacity && (
            <span className="text-[11px] text-quarantined" role="alert">
              {errors.wmCapacity}
            </span>
          )}
        </div>

        {/* Log Retention */}
        <div className="flex flex-col gap-1">
          <label htmlFor="setting-log-limit" className="text-[12px] font-medium text-on-surface">
            Max. gespeicherte Log-Einträge (50 – 2000)
          </label>
          <input
            id="setting-log-limit"
            type="number"
            value={draft.logRetentionLimit}
            onChange={(e) => setDraft({ ...draft, logRetentionLimit: Number(e.target.value) })}
            className={`bg-surface-container-low border rounded-[6px] px-3 py-2 font-mono text-[12px] text-on-surface ${
              errors.logRetentionLimit ? 'border-quarantined' : 'border-outline-variant'
            }`}
          />
          {errors.logRetentionLimit && (
            <span className="text-[11px] text-quarantined" role="alert">
              {errors.logRetentionLimit}
            </span>
          )}
        </div>
      </div>

      {/* Toggles */}
      <div className="bg-surface-container-low border border-outline-variant rounded-[8px] p-3 grid grid-cols-1 sm:grid-cols-2 gap-3">
        {[
          { key: 'persistWindowLayout' as const, label: 'Fensterpositionen & -größen speichern' },
          { key: 'desktopNotifications' as const, label: 'Desktop-Benachrichtigungen aktivieren' },
          { key: 'hermesMultiWindow' as const, label: 'Hermes Mehrfenster-Auslagerung erlauben' },
          { key: 'autoConnectBackend' as const, label: 'Python-Backend beim Start automatisch prüfen' },
        ].map((item) => (
          <label key={item.key} className="flex items-center gap-2 text-[12px] text-on-surface cursor-pointer">
            <input
              type="checkbox"
              checked={Boolean(draft[item.key])}
              onChange={(e) => setDraft({ ...draft, [item.key]: e.target.checked })}
              className="w-4 h-4 accent-primary"
            />
            <span>{item.label}</span>
          </label>
        ))}
      </div>

      {/* Action Buttons */}
      <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-outline-variant">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => void onReloadSettings()}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-[6px] bg-surface-container-low border border-outline-variant text-[12px] text-on-surface hover:border-primary cursor-pointer"
          >
            <RefreshCw className="w-3.5 h-3.5 text-primary" aria-hidden="true" />
            <span>Neu laden</span>
          </button>
          <button
            type="button"
            onClick={() => void handleReset()}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-[6px] bg-surface-container-low border border-outline-variant text-[12px] text-on-surface-variant hover:text-on-surface cursor-pointer"
          >
            <RotateCcw className="w-3.5 h-3.5" aria-hidden="true" />
            <span>Zurücksetzen</span>
          </button>
        </div>

        <button
          type="submit"
          disabled={saving}
          className="inline-flex items-center gap-1.5 px-4 py-1.5 rounded-[6px] bg-primary text-on-primary text-[12px] font-medium hover:bg-on-primary-container disabled:opacity-50 cursor-pointer"
        >
          <Save className="w-3.5 h-3.5" aria-hidden="true" />
          <span>{saving ? 'Speichere...' : 'Einstellungen speichern'}</span>
        </button>
      </div>
    </form>
  );
}
