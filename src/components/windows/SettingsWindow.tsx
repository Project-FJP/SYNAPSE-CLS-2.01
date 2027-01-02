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
import { BackupPanel } from '../BackupPanel';
import { VaultPanel } from '../VaultPanel';
import { MeaningSearchPanel } from '../MeaningSearchPanel';
import { UpdatePanel } from '../UpdatePanel';
import { TermHint } from '../TermHint';
import { DisplaySettingsPanel } from '../DisplaySettingsPanel';
import { isDesktopShell } from '../../adapters/shell';
import { hasOsBridge } from '../../engine/osClient';
import { BusyButton } from '../Busy';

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
          className={`p-3 rounded-md border text-label ${
            statusBanner.ok
              ? 'bg-verified-container border-verified text-on-verified-container'
              : 'bg-quarantined-container border-quarantined text-on-quarantined-container'
          }`}
        >
          {statusBanner.text}
        </div>
      )}

      <DisplaySettingsPanel />

      <MeaningSearchPanel apiBase={panelApiBase} />

      <VaultPanel apiBase={panelApiBase} />
      <BackupPanel apiBase={panelApiBase} />

      <UpdatePanel apiBase={panelApiBase} />

      <div className="grid grid-cols-1 @lg:grid-cols-2 gap-4">
        {/* Adapter Mode */}
        <div className="flex flex-col gap-1">
          <label htmlFor="setting-adapter" className="text-label font-medium text-on-surface">
            Host-Adapter-Modus
          </label>
          <select
            id="setting-adapter"
            value={draft.adapterMode}
            onChange={(e) => setDraft({ ...draft, adapterMode: e.target.value as HostAdapterMode })}
            className="bg-surface-container-low border border-outline-variant rounded-md px-3 py-2 text-label text-on-surface"
          >
            <option value="standalone">Standalone Desktop</option>
            <option value="hermes">Hermes Desktop (Multi-Window)</option>
            <option value="claude">Claude Desktop / Claude Code (MCP)</option>
          </select>
        </div>

        {/* Verbindung: Im eigenen Fenster verbindet sich die App selbst; URL und Token gehören zum Browser-Weg. */}
        {!isDesktopShell && (
        <>
        {/* Backend URL */}
        <div className="flex flex-col gap-1 @lg:col-span-2">
          <label htmlFor="setting-backend-url" className="text-label font-medium text-on-surface">
            Python SYNAPSE-API URL
          </label>
          <input
            id="setting-backend-url"
            type="url"
            value={draft.backendUrl}
            onChange={(e) => setDraft({ ...draft, backendUrl: e.target.value })}
            className={`bg-surface-container-low border rounded-md px-3 py-2 font-mono text-caption text-on-surface ${
              errors.backendUrl ? 'border-quarantined' : 'border-outline-variant'
            }`}
          />
          {errors.backendUrl && (
            <span className="text-label text-quarantined" role="alert">
              {errors.backendUrl}
            </span>
          )}
        </div>

        {/* Session Bearer Token (Memory Only) */}
        <div className="flex flex-col gap-1 @lg:col-span-2">
          <label htmlFor="setting-api-token" className="text-label font-medium text-on-surface">
            API Bearer Token (<code className="font-mono text-caption">SYNAPSE_API_TOKEN</code>, nur Arbeitsspeicher)
          </label>
          <input
            id="setting-api-token"
            type="password"
            autoComplete="off"
            value={apiTokenInput}
            onChange={(e) => setApiTokenInput(e.target.value)}
            placeholder="Steht in ~/.config/synapse-cls/.env, wird lokal meist automatisch übernommen"
            className="bg-surface-container-low border border-outline-variant rounded-md px-3 py-2 font-mono text-caption text-on-surface focus:border-primary focus:outline-none"
          />
          <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
            <span className="text-label text-on-surface-variant">
              Wird aus Sicherheitsgründen nicht in localStorage oder auf der Festplatte gespeichert.
            </span>
            <BusyButton
              type="button"
              onClick={() => void handleTestConnection()}
              busy={testingConnection}
              busyLabel="Prüfe …"
              icon={<PlugZap className="w-3.5 h-3.5 text-primary" aria-hidden="true" />}
              className="inline-flex items-center gap-2 px-3 py-1 rounded-md bg-surface-container-low border border-outline-variant text-label font-medium text-on-surface hover:border-primary disabled:opacity-50"
            >
              Verbindung testen
            </BusyButton>
          </div>
        </div>

        </>
        )}

        {/* Refresh Interval */}
        <div className="flex flex-col gap-1">
          <label htmlFor="setting-refresh-ms" className="text-label font-medium text-on-surface">
            Dashboard-Aktualisierungsintervall (ms)
          </label>
          <input
            id="setting-refresh-ms"
            type="number"
            value={draft.refreshIntervalMs}
            onChange={(e) => setDraft({ ...draft, refreshIntervalMs: Number(e.target.value) })}
            className={`bg-surface-container-low border rounded-md px-3 py-2 font-mono text-caption text-on-surface ${
              errors.refreshIntervalMs ? 'border-quarantined' : 'border-outline-variant'
            }`}
          />
          {errors.refreshIntervalMs && (
            <span className="text-label text-quarantined" role="alert">
              {errors.refreshIntervalMs}
            </span>
          )}
        </div>

        {/* Export Subdir: Kopien legt nur die OS-Bridge im Datenverzeichnis ab. */}
        {hasOsBridge && (
        <div className="flex flex-col gap-1">
          <label htmlFor="setting-export-dir" className="text-label font-medium text-on-surface">
            Export-Unterordner (im Datenverzeichnis)
          </label>
          <input
            id="setting-export-dir"
            type="text"
            value={draft.exportSubdir}
            onChange={(e) => setDraft({ ...draft, exportSubdir: e.target.value })}
            className={`bg-surface-container-low border rounded-md px-3 py-2 font-mono text-caption text-on-surface ${
              errors.exportSubdir ? 'border-quarantined' : 'border-outline-variant'
            }`}
          />
          {errors.exportSubdir && (
            <span className="text-label text-quarantined" role="alert">
              {errors.exportSubdir}
            </span>
          )}
        </div>
        )}

        {/* Pruning Threshold */}
        <div className="flex flex-col gap-1">
          <label htmlFor="setting-prune-threshold" className="text-label font-medium text-on-surface flex items-center">
            Retention-Pruning-Schwelle (0.05 – 0.60)
            <TermHint
              term="Retention-Schwelle"
              explanation="Was bewirkt das? 'Sicher bereinigen' entfernt Suchspuren und Verknüpfungen, die unter diesem Wert liegen. Die Texte deiner Notizen bleiben erhalten."
            />
          </label>
          <input
            id="setting-prune-threshold"
            type="number"
            step="0.01"
            value={draft.pruneRetentionThreshold}
            onChange={(e) => setDraft({ ...draft, pruneRetentionThreshold: Number(e.target.value) })}
            className={`bg-surface-container-low border rounded-md px-3 py-2 font-mono text-caption text-on-surface ${
              errors.pruneRetentionThreshold ? 'border-quarantined' : 'border-outline-variant'
            }`}
          />
          {errors.pruneRetentionThreshold && (
            <span className="text-label text-quarantined" role="alert">
              {errors.pruneRetentionThreshold}
            </span>
          )}
        </div>

        {/* Max Pruning Error */}
        <div className="flex flex-col gap-1">
          <label htmlFor="setting-max-error" className="text-label font-medium text-on-surface flex items-center">
            Circuit-Breaker Fehlerlimit (0.01 – 0.15)
            <TermHint term="4-%-Circuit-Breaker" />
          </label>
          <input
            id="setting-max-error"
            type="number"
            step="0.01"
            value={draft.maxPruningErrorDelta}
            onChange={(e) => setDraft({ ...draft, maxPruningErrorDelta: Number(e.target.value) })}
            className={`bg-surface-container-low border rounded-md px-3 py-2 font-mono text-caption text-on-surface ${
              errors.maxPruningErrorDelta ? 'border-quarantined' : 'border-outline-variant'
            }`}
          />
          {errors.maxPruningErrorDelta && (
            <span className="text-label text-quarantined" role="alert">
              {errors.maxPruningErrorDelta}
            </span>
          )}
        </div>

        {/* WM Capacity */}
        <div className="flex flex-col gap-1">
          <label htmlFor="setting-wm-cap" className="text-label font-medium text-on-surface flex items-center">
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
            className={`bg-surface-container-low border rounded-md px-3 py-2 font-mono text-caption text-on-surface ${
              errors.wmCapacity ? 'border-quarantined' : 'border-outline-variant'
            }`}
          />
          {errors.wmCapacity && (
            <span className="text-label text-quarantined" role="alert">
              {errors.wmCapacity}
            </span>
          )}
        </div>

        {/* Log Retention: gilt für das Protokoll der OS-Bridge. */}
        {hasOsBridge && (
        <div className="flex flex-col gap-1">
          <label htmlFor="setting-log-limit" className="text-label font-medium text-on-surface">
            Max. gespeicherte Log-Einträge (50 – 2000)
          </label>
          <input
            id="setting-log-limit"
            type="number"
            value={draft.logRetentionLimit}
            onChange={(e) => setDraft({ ...draft, logRetentionLimit: Number(e.target.value) })}
            className={`bg-surface-container-low border rounded-md px-3 py-2 font-mono text-caption text-on-surface ${
              errors.logRetentionLimit ? 'border-quarantined' : 'border-outline-variant'
            }`}
          />
          {errors.logRetentionLimit && (
            <span className="text-label text-quarantined" role="alert">
              {errors.logRetentionLimit}
            </span>
          )}
        </div>
        )}
      </div>

      {/* Toggles */}
      <div className="bg-surface-container-low border border-outline-variant rounded-lg p-3 grid grid-cols-1 @sm:grid-cols-2 gap-3">
        {[
          { key: 'persistWindowLayout' as const, label: 'Fensterpositionen & -größen speichern' },
          { key: 'desktopNotifications' as const, label: 'Desktop-Benachrichtigungen aktivieren' },
          { key: 'hermesMultiWindow' as const, label: 'Hermes Mehrfenster-Auslagerung erlauben' },
          { key: 'autoConnectBackend' as const, label: 'Python-Backend beim Start automatisch prüfen' },
        ].map((item) => (
          <label key={item.key} className="flex items-center gap-2 text-label text-on-surface">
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
          {/* Vom Datenträger lädt nur die OS-Bridge; ohne sie gelten die Werte aus dem Speicher des Fensters. */}
          {hasOsBridge && (
          <button
            type="button"
            onClick={() => void onReloadSettings()}
            className="inline-flex items-center gap-2 px-3 py-1 rounded-md bg-surface-container-low border border-outline-variant text-label text-on-surface hover:border-primary"
          >
            <RefreshCw className="w-3.5 h-3.5 text-primary" aria-hidden="true" />
            <span>Neu laden</span>
          </button>
          )}
          <button
            type="button"
            onClick={() => void handleReset()}
            className="inline-flex items-center gap-2 px-3 py-1 rounded-md bg-surface-container-low border border-outline-variant text-label text-on-surface-variant hover:text-on-surface"
          >
            <RotateCcw className="w-3.5 h-3.5" aria-hidden="true" />
            <span>Zurücksetzen</span>
          </button>
        </div>

        <BusyButton
          type="submit"
          busy={saving}
          busyLabel="Speichere …"
          icon={<Save className="w-3.5 h-3.5" aria-hidden="true" />}
          className="inline-flex items-center gap-2 px-4 py-1 rounded-md bg-primary text-on-primary text-label font-medium hover:bg-on-primary-container disabled:opacity-50"
        >
          Einstellungen speichern
        </BusyButton>
      </div>
    </form>
  );
}
