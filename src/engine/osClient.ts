import type {
  DesktopWindowState,
  DiagnosticCheckResult,
  LogLevel,
  ManagedProcessInfo,
  ObservatorySettings,
  OsFileEntry,
  StructuredLogEntry,
  SystemInfoSnapshot,
} from '../core/types';

const DEFAULT_OS_TIMEOUT_MS = 4_500;
const HEALTH_TIMEOUT_MS = 2_500;
const PROCESS_ACTION_TIMEOUT_MS = 6_000;
const PROCESS_RESTART_TIMEOUT_MS = 8_000;
const DIAGNOSTICS_TIMEOUT_MS = 10_000;
const MAX_OS_TIMEOUT_MS = 60_000; // BOUND: caps local OS-bridge requests against hung child processes

let osBridgeTokenOverride: string | undefined;

export function setOsBridgeToken(token: string | undefined): void {
  osBridgeTokenOverride = token?.trim() || undefined;
}

export function getOsBridgeToken(): string | undefined {
  if (osBridgeTokenOverride) return osBridgeTokenOverride;
  if (typeof document !== 'undefined') {
    const meta = document.querySelector('meta[name="synapse-os-token"]');
    const content = meta?.getAttribute('content')?.trim();
    if (content) return content;
  }
  return undefined;
}

/** Nur server.ts setzt das Token ein; ohne Token kommt die Seite vom Python-Server (Desktop-App) oder statisch. */
export const hasOsBridge: boolean = Boolean(getOsBridgeToken());

async function requestJson<T>(
  url: string,
  init?: RequestInit,
  timeoutMs = DEFAULT_OS_TIMEOUT_MS
): Promise<T> {
  if (!Number.isFinite(timeoutMs) || timeoutMs <= 0 || timeoutMs > MAX_OS_TIMEOUT_MS) {
    throw new RangeError(
      `timeoutMs muss in (0, ${MAX_OS_TIMEOUT_MS}] liegen, erhalten: ${timeoutMs}`
    );
  }
  const osToken = getOsBridgeToken();
  // Ohne Bridge gäbe es nur 401/404 vom Python-Server, also gar nicht erst anfragen.
  if (!osToken) throw new Error('Keine OS-Bridge: nur mit dem Node-Server verfügbar (npm run dev / npm start).');
  const headers = new Headers(init?.headers ?? {});
  if (!headers.has('X-Synapse-OS-Token')) {
    headers.set('X-Synapse-OS-Token', osToken);
  }
  const res = await fetch(url, {
    ...init,
    headers,
    signal: AbortSignal.timeout(timeoutMs),
  });
  const text = await res.text();
  let data: (T & { error?: string }) | null = null;
  if (text.trim().length > 0) {
    try {
      data = JSON.parse(text) as T & { error?: string };
    } catch {
      if (!res.ok) {
        if (res.status === 405) {
          throw new Error(
            `HTTP 405: OS-Bridge (${url}) erlaubt ${init?.method || 'GET'} auf diesem Server nicht. Bitte über server.ts starten (npm run dev / npm start) statt über vite preview oder statisches Hosting.`
          );
        }
        throw new Error(`HTTP ${res.status}`);
      }
      throw new Error(`Ungültige JSON-Antwort von ${url}`);
    }
  }
  if (!res.ok) {
    if (res.status === 405 && !data?.error) {
      throw new Error(
        `HTTP 405: OS-Bridge (${url}) erlaubt ${init?.method || 'GET'} auf diesem Server nicht. Bitte über server.ts starten (npm run dev / npm start) statt über vite preview oder statisches Hosting.`
      );
    }
    throw new Error(data?.error || `HTTP ${res.status}`);
  }
  if (!data || typeof data !== 'object') {
    throw new Error(`Leere Antwort von ${url}`);
  }
  return data;
}

export const osClient = {
  getHealth: () =>
    requestJson<{
      status: 'ok' | 'degraded';
      platform: string;
      arch: string;
      nodeVersion: string;
      uptimeSec: number;
      dataDir: string;
      workspaceDir: string;
      activeProcesses: number;
      permissions: { canReadDataDir: boolean; canWriteDataDir: boolean; canReadWorkspace: boolean };
      timestamp: string;
    }>('/api/os/health', undefined, HEALTH_TIMEOUT_MS),

  getSystemInfo: () => requestJson<SystemInfoSnapshot>('/api/os/system-info'),

  getBackendToken: () => requestJson<{ token: string | null }>('/api/os/backend-token'),

  getSettings: () => requestJson<ObservatorySettings>('/api/os/settings'),
  saveSettings: (settings: ObservatorySettings) =>
    requestJson<ObservatorySettings>('/api/os/settings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(settings),
    }),

  getWindows: () =>
    requestJson<{ layout: DesktopWindowState[] | null }>('/api/os/windows'),
  saveWindows: (layout: DesktopWindowState[]) =>
    requestJson<{ ok: boolean; savedAt: string }>('/api/os/windows', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ layout }),
    }),

  getLogs: (params?: { level?: string; q?: string; limit?: number }) => {
    const qs = new URLSearchParams();
    if (params?.level) qs.set('level', params.level);
    if (params?.q) qs.set('q', params.q);
    if (params?.limit) qs.set('limit', String(params.limit));
    return requestJson<{ logs: StructuredLogEntry[]; total: number }>(`/api/os/logs?${qs.toString()}`);
  },

  appendLog: (level: LogLevel, source: string, message: string, details?: string) =>
    requestJson<StructuredLogEntry>('/api/os/logs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ level, source, message, details }),
    }),

  clearLogs: () =>
    requestJson<{ ok: boolean; logs: StructuredLogEntry[] }>('/api/os/logs', { method: 'DELETE' }),

  exportLogs: (format: 'log' | 'json') =>
    requestJson<{ ok: boolean; fileName: string; relativePath: string; bytes: number }>('/api/os/logs/export', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ format }),
    }),

  listFiles: (scope: 'data' | 'workspace', relPath = '') => {
    const qs = new URLSearchParams({ scope, path: relPath });
    return requestJson<{ scope: string; baseDir: string; currentPath: string; entries: OsFileEntry[] }>(
      `/api/os/files?${qs.toString()}`
    );
  },

  readFile: (scope: 'data' | 'workspace', relPath: string) => {
    const qs = new URLSearchParams({ scope, path: relPath });
    return requestJson<{ scope: string; path: string; size: number; content: string }>(
      `/api/os/file?${qs.toString()}`
    );
  },

  writeFile: (relPath: string, content: string) =>
    requestJson<{ ok: boolean; path: string; bytes: number }>('/api/os/file', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path: relPath, content }),
    }),

  getProcesses: () => requestJson<{ processes: ManagedProcessInfo[] }>('/api/os/processes'),
  startProcess: (id: string) =>
    requestJson<ManagedProcessInfo>(
      `/api/os/processes/${encodeURIComponent(id)}/start`,
      { method: 'POST' },
      PROCESS_ACTION_TIMEOUT_MS
    ),
  stopProcess: (id: string) =>
    requestJson<ManagedProcessInfo>(
      `/api/os/processes/${encodeURIComponent(id)}/stop`,
      { method: 'POST' },
      PROCESS_ACTION_TIMEOUT_MS
    ),
  restartProcess: (id: string) =>
    requestJson<ManagedProcessInfo>(
      `/api/os/processes/${encodeURIComponent(id)}/restart`,
      { method: 'POST' },
      PROCESS_RESTART_TIMEOUT_MS
    ),
  sendProcessCommand: (id: string, command: string) =>
    requestJson<{ ok: boolean; sent: string }>(`/api/os/processes/${encodeURIComponent(id)}/command`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ command }),
    }),

  runTerminalCommand: (command: string) =>
    requestJson<{ ok: boolean; command: string; output: string; level: LogLevel }>('/api/os/terminal', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ command }),
    }),

  runDiagnostics: () =>
    requestJson<{ ranAt: string; checks: DiagnosticCheckResult[] }>(
      '/api/os/diagnostics/run',
      { method: 'POST' },
      DIAGNOSTICS_TIMEOUT_MS
    ),
};
