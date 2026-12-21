export interface BackendConnectionStatus {
  mode: 'local' | 'connected' | 'error';
  apiBase: string;
  latencyMs: number | null;
  semanticBackend?: string;
  authEnabled?: boolean;
  sleepSchedulerRunning?: boolean;
  nextSleepInSec?: number | null;
  errorMessage?: string;
}

export class ApiHttpError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    const message =
      status === 401
        ? 'Nicht autorisiert (401). Bitte gültiges SYNAPSE_API_TOKEN eingeben.'
        : detail || `HTTP ${status}`;
    super(message);
    this.name = 'ApiHttpError';
    this.status = status;
    this.detail = detail;
  }
}

let sessionApiToken = '';

export function setBackendApiToken(token: string): void {
  sessionApiToken = token.trim();
}

export function getBackendApiToken(): string {
  return sessionApiToken;
}

function buildAuthHeaders(extra?: Record<string, string>, tokenOverride?: string): Record<string, string> {
  const headers: Record<string, string> = { ...(extra ?? {}) };
  const effectiveToken = (tokenOverride ?? sessionApiToken).trim();
  if (effectiveToken) {
    headers.Authorization = `Bearer ${effectiveToken}`;
  }
  return headers;
}

async function parseErrorDetail(res: Response): Promise<string> {
  const contentType = res.headers.get('content-type') || '';
  if (contentType.includes('application/json')) {
    const data = (await res.json().catch(() => ({}))) as { detail?: string; error?: string };
    return data.detail || data.error || `HTTP ${res.status}`;
  }
  const text = await res.text().catch(() => '');
  return text.trim().slice(0, 200) || `HTTP ${res.status}`;
}

export async function probeBackendHealth(
  apiBase: string,
  tokenOverride?: string
): Promise<{
  ok: boolean;
  latencyMs: number;
  semanticBackend?: string;
  authEnabled?: boolean;
  sleepSchedulerRunning?: boolean;
}> {
  const cleanBase = apiBase.replace(/\/+$/, '');
  const t0 = performance.now();
  const res = await fetch(`${cleanBase}/health`, {
    headers: buildAuthHeaders(undefined, tokenOverride),
    signal: AbortSignal.timeout(3000),
  });
  if (!res.ok) {
    throw new ApiHttpError(res.status, await parseErrorDetail(res));
  }
  const data = (await res.json().catch(() => ({}))) as {
    semantic_backend?: string;
    auth_enabled?: boolean;
    sleep_scheduler_running?: boolean;
  };
  const latencyMs = Math.max(1, Math.round(performance.now() - t0));
  return {
    ok: true,
    latencyMs,
    semanticBackend: data.semantic_backend,
    authEnabled: data.auth_enabled,
    sleepSchedulerRunning: data.sleep_scheduler_running,
  };
}

export async function getBackendJson<T = Record<string, unknown>>(
  apiBase: string,
  path: string,
  timeoutMs = 4000
): Promise<T> {
  const cleanBase = apiBase.replace(/\/+$/, '');
  const res = await fetch(`${cleanBase}${path}`, {
    headers: buildAuthHeaders(),
    signal: AbortSignal.timeout(timeoutMs),
  });
  if (!res.ok) {
    throw new ApiHttpError(res.status, await parseErrorDetail(res));
  }
  return (await res.json()) as T;
}

export async function getBackendText(
  apiBase: string,
  path: string,
  timeoutMs = 4500
): Promise<string> {
  const cleanBase = apiBase.replace(/\/+$/, '');
  const res = await fetch(`${cleanBase}${path}`, {
    headers: buildAuthHeaders(),
    signal: AbortSignal.timeout(timeoutMs),
  });
  if (!res.ok) {
    throw new ApiHttpError(res.status, await parseErrorDetail(res));
  }
  return await res.text();
}

export async function postBackendJson<T = Record<string, unknown>>(
  apiBase: string,
  path: string,
  payload: unknown,
  timeoutMs = 5500
): Promise<T> {
  const cleanBase = apiBase.replace(/\/+$/, '');
  const res = await fetch(`${cleanBase}${path}`, {
    method: 'POST',
    headers: buildAuthHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify(payload),
    signal: AbortSignal.timeout(timeoutMs),
  });
  if (!res.ok) {
    throw new ApiHttpError(res.status, await parseErrorDetail(res));
  }
  return (await res.json()) as T;
}

export async function putBackendJson<T = Record<string, unknown>>(
  apiBase: string,
  path: string,
  payload: unknown,
  timeoutMs = 5500
): Promise<T> {
  const cleanBase = apiBase.replace(/\/+$/, '');
  const res = await fetch(`${cleanBase}${path}`, {
    method: 'PUT',
    headers: buildAuthHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify(payload),
    signal: AbortSignal.timeout(timeoutMs),
  });
  if (!res.ok) {
    throw new ApiHttpError(res.status, await parseErrorDetail(res));
  }
  return (await res.json()) as T;
}
