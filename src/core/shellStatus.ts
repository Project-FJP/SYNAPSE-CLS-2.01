import type { AppNotificationItem } from './types';

export type ConnectionState = 'connected' | 'limited' | 'disconnected';

export interface ConnectionSummary {
  state: ConnectionState;
  label: string;
  detail: string;
}

/** Ein Punkt für alles: Datenquelle (Python-API) und, wo es sie gibt, die OS-Bridge des Node-Servers. */
export function summarizeConnection(
  pythonConnected: boolean,
  osHealthStatus: 'ok' | 'degraded' | 'offline',
  activeProcessCount: number,
  desktop: boolean
): ConnectionSummary {
  const bridge =
    osHealthStatus === 'ok'
      ? `OS-Bridge aktiv · ${activeProcessCount} Prozesse`
      : osHealthStatus === 'degraded'
        ? 'OS-Bridge ohne volle Rechte'
        : null;
  if (pythonConnected) {
    const limited = osHealthStatus === 'degraded';
    return {
      state: limited ? 'limited' : 'connected',
      label: limited ? 'Eingeschränkt' : 'Verbunden',
      detail: ['Lokale Datenbank (Python-API, SQLite-WAL)', bridge].filter(Boolean).join(' · '),
    };
  }
  if (osHealthStatus === 'ok') {
    return { state: 'limited', label: 'Eingeschränkt', detail: `Beispieldaten im Browser-Speicher · ${bridge}` };
  }
  return {
    state: 'disconnected',
    label: 'Getrennt',
    detail: desktop
      ? 'Die lokale Datenbank antwortet nicht.'
      : 'Beispieldaten im Browser-Speicher. Die Python-API lässt sich in den Einstellungen verbinden.',
  };
}

export interface ToastItem {
  id: string;
  message: string;
  level: AppNotificationItem['level'];
}

export const MAX_TOASTS = 4; // BOUND: mehr übereinander verdeckt den Inhalt; die Benachrichtigungen behalten alles

/** Erfolg und Hinweise verschwinden nach 4 s, Warnungen nach 6 s; Fehler bleiben, bis man sie schließt. */
export function toastLifetimeMs(level: ToastItem['level']): number | null {
  if (level === 'error') return null;
  return level === 'warn' ? 6_000 : 4_000;
}
