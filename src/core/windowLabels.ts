/** Kurze Namen der Bereiche für Navigation, Fenstertitel und Befehle. */
export const WINDOW_SHORT_LABELS: Record<string, string> = {
  main: 'Übersicht',
  dashboard: 'Dashboard',
  sessions: 'Sitzungen & Agenten',
  logs: 'Log & Terminal',
  settings: 'Einstellungen',
  integrations: 'Integrationen',
  diagnostics: 'Hilfe & Diagnose',
};

/** Reihenfolge der Bereiche; Alt+1 … Alt+7 folgen ihr. */
export const AREA_ORDER = ['main', 'dashboard', 'sessions', 'logs', 'settings', 'integrations', 'diagnostics'] as const;
