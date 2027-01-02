import { getBackendJson, putBackendJson } from './apiClient.ts';

/**
 * Was sich die Oberfläche merkt, liegt zusätzlich beim Python-Server (`ui-state.json` im Konfigordner).
 *
 * RATIONALE: localStorage gilt je Ursprung, also je Port. Weicht die Desktop-App auf einen anderen Port aus, fände die
 * Oberfläche dort sonst nur Standardwerte und das Standardlayout.
 */

/** Die Vorlieben der Oberfläche in localStorage; nicht der Zwischenstand der lokalen Engine. */
export const UI_STATE_KEYS = [
  'synapse_observatory_settings_v2',
  'synapse_observatory_windows_v2',
  'synapse_observatory_layout_mode_v1',
  'synapse_observatory_sidebar_collapsed_v1',
  'synapse_observatory_ui_scale_v1',
  'synapse.motion.reduce',
  'synapse_quickstart_hidden_v1',
] as const;

/** Was der Server zuletzt von diesem Ursprung angenommen hat. */
const SYNCED_KEY = 'synapse_ui_state_synced_v1';
const UI_STATE_PATH = '/api/ui-state';
const SYNC_INTERVAL_MS = 1_000;

export type UiValues = Record<string, string>;
type UiStorage = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>;

export interface UiStateServer {
  load: () => Promise<UiValues>;
  save: (values: UiValues) => Promise<void>;
}

export function uiStateServer(apiBase: string): UiStateServer {
  return {
    load: async () => (await getBackendJson<{ values?: UiValues }>(apiBase, UI_STATE_PATH)).values ?? {},
    save: async (values) => {
      await putBackendJson(apiBase, UI_STATE_PATH, { values });
    },
  };
}

/** Nur die eigenen Schlüssel, immer in derselben Reihenfolge: So lassen sich zwei Stände als Text vergleichen. */
function pick(read: (key: string) => unknown): UiValues {
  const values: UiValues = {};
  for (const key of UI_STATE_KEYS) {
    const value = read(key);
    if (typeof value === 'string') values[key] = value;
  }
  return values;
}

function lastSynced(storage: UiStorage): string | null {
  try {
    const raw = storage.getItem(SYNCED_KEY);
    return raw === null ? null : JSON.stringify(pick((key) => (JSON.parse(raw) as UiValues)[key]));
  } catch {
    return null;
  }
}

/**
 * Gleicht den Speicher dieses Ursprungs mit dem Server ab und schickt danach jede Änderung hin.
 *
 * - Der Server kennt nichts: Es gilt der Speicher (erster Start mit dieser Version).
 * - Nur der Speicher hat sich seit dem letzten Abgleich geändert: Es gilt der Speicher. Das Fenster ging zu, bevor der
 *   Server die letzte Änderung bekam.
 * - Sonst gilt der Server, etwa nach einem Portwechsel: Seine Werte kommen in den Speicher, und `reload` startet die
 *   Oberfläche damit neu.
 *
 * Gibt die Funktion zum Anhalten zurück. null heißt: Die Oberfläche lädt neu, oder der Server führt keine Werte (dann
 * bleibt es beim Speicher allein).
 *
 * shortcut: Abgeglichen wird der ganze Stand, nicht je Schlüssel. Eine Änderung aus der letzten Sekunde vor dem
 * Schließen fehlt darum nach einem Portwechsel, und sie geht verloren, sobald dort etwas anderes geändert wird. Auf
 * Abgleich je Schlüssel umstellen, wenn das vorkommt.
 */
export async function startUiStateSync(
  server: UiStateServer,
  storage: UiStorage,
  { reload, intervalMs = SYNC_INTERVAL_MS }: { reload: () => void; intervalMs?: number }
): Promise<(() => void) | null> {
  let remote: UiValues;
  try {
    const loaded = await server.load();
    remote = pick((key) => loaded[key]);
  } catch {
    return null;
  }
  const remoteText = JSON.stringify(remote);
  const localText = JSON.stringify(pick((key) => storage.getItem(key)));
  const synced = lastSynced(storage);
  const localWins = remoteText === '{}' || (synced !== null && synced === remoteText && localText !== synced);
  if (!localWins && localText !== remoteText) {
    for (const key of UI_STATE_KEYS) {
      if (key in remote) storage.setItem(key, remote[key]);
      else storage.removeItem(key);
    }
    storage.setItem(SYNCED_KEY, remoteText);
    reload();
    return null;
  }

  let confirmed = remoteText;
  let sending = false;
  const sendChanges = async () => {
    const values = pick((key) => storage.getItem(key));
    const text = JSON.stringify(values);
    if (sending || text === confirmed) return;
    sending = true;
    try {
      await server.save(values);
      confirmed = text;
      storage.setItem(SYNCED_KEY, text);
    } catch {
      // Der nächste Durchgang versucht es wieder; bis dahin hält der Speicher die Werte.
    } finally {
      sending = false;
    }
  };
  if (localText === remoteText) storage.setItem(SYNCED_KEY, remoteText);
  else void sendChanges();
  const timer = setInterval(() => void sendChanges(), intervalMs);
  return () => clearInterval(timer);
}
