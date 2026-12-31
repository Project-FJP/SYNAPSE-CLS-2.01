export type BackendErrorKind = 'auth' | 'unreachable' | 'http';

export interface BackendConnectionStatus {
  mode: 'local' | 'connected' | 'error';
  apiBase: string;
  latencyMs: number | null;
  semanticBackend?: string;
  authEnabled?: boolean;
  sleepSchedulerRunning?: boolean;
  nextSleepInSec?: number | null;
  errorKind?: BackendErrorKind;
  errorMessage?: string;
}

export class ApiHttpError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    const message =
      status === 401
        ? 'Nicht autorisiert (HTTP 401). Bitte gültiges SYNAPSE_API_TOKEN eingeben.'
        : status === 403
          ? 'Zugriff verweigert (HTTP 403). Bitte Berechtigungen oder SYNAPSE_API_TOKEN prüfen.'
          : detail || `HTTP ${status}`;
    super(message);
    this.name = 'ApiHttpError';
    this.status = status;
    this.detail = detail;
  }
}

export function classifyBackendError(err: unknown): {
  errorKind: BackendErrorKind;
  errorMessage: string;
} {
  if (err instanceof ApiHttpError) {
    if (err.status === 401 || err.status === 403) {
      return { errorKind: 'auth', errorMessage: err.message };
    }
    return { errorKind: 'http', errorMessage: err.message };
  }
  const raw = err instanceof Error ? err.message : String(err || '');
  const lower = raw.toLowerCase();
  if (
    err instanceof TypeError ||
    (err instanceof DOMException && (err.name === 'TimeoutError' || err.name === 'AbortError')) ||
    lower.includes('fetch') ||
    lower.includes('network') ||
    lower.includes('timeout') ||
    lower.includes('aborted') ||
    lower.includes('econnrefused')
  ) {
    return {
      errorKind: 'unreachable',
      errorMessage: 'Backend nicht erreichbar oder Zeitüberschreitung. Prüfe URL & Serverstatus.',
    };
  }
  return {
    errorKind: 'http',
    errorMessage: raw || 'Verbindung fehlgeschlagen',
  };
}

const DEFAULT_HEALTH_TIMEOUT_MS = 3_000;
const DEFAULT_GET_JSON_TIMEOUT_MS = 4_000;
const DEFAULT_GET_TEXT_TIMEOUT_MS = 4_500;
const DEFAULT_MUTATION_TIMEOUT_MS = 5_500;
export const MAX_REQUEST_TIMEOUT_MS = 60_000; // BOUND: caps browser fetch hangs on unresponsive backends
const MAX_ERROR_DETAIL_CHARS = 200;

let sessionApiToken = '';

/** Validate per-request timeout bounds before starting network I/O. */
function assertValidTimeoutMs(timeoutMs: number): void {
  if (!Number.isFinite(timeoutMs) || timeoutMs <= 0 || timeoutMs > MAX_REQUEST_TIMEOUT_MS) {
    throw new RangeError(
      `timeoutMs muss in (0, ${MAX_REQUEST_TIMEOUT_MS}] liegen, erhalten: ${timeoutMs}`
    );
  }
}

function normalizeApiBase(apiBase: string): string {
  return apiBase.replace(/\/+$/, '');
}

/** Nur an den eigenen Rechner darf das Token automatisch gehen. */
export function isLoopbackUrl(url: string): boolean {
  try {
    return ['127.0.0.1', 'localhost', '[::1]'].includes(new URL(url).hostname);
  } catch {
    return false;
  }
}

export function setBackendApiToken(token: string): void {
  sessionApiToken = token.trim();
}

export function getBackendApiToken(): string {
  return sessionApiToken;
}

function buildAuthHeaders(extra?: Record<string, string>, tokenOverride?: string): Record<string, string> {
  const headers: Record<string, string> = { ...(extra ?? {}) };
  // WARNING: Never log headers or effectiveToken values; they carry secret Bearer credentials.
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
  return text.trim().slice(0, MAX_ERROR_DETAIL_CHARS) || `HTTP ${res.status}`;
}

async function requestBackend(
  apiBase: string,
  path: string,
  init: RequestInit,
  timeoutMs: number
): Promise<Response> {
  assertValidTimeoutMs(timeoutMs);
  const res = await fetch(`${normalizeApiBase(apiBase)}${path}`, {
    ...init,
    signal: AbortSignal.timeout(timeoutMs),
  });
  if (!res.ok) {
    throw new ApiHttpError(res.status, await parseErrorDetail(res));
  }
  return res;
}

export async function probeBackendHealth(
  apiBase: string,
  tokenOverride?: string,
  timeoutMs = DEFAULT_HEALTH_TIMEOUT_MS
): Promise<{
  ok: boolean;
  latencyMs: number;
  semanticBackend?: string;
  authEnabled?: boolean;
  authRequired?: boolean;
  sleepSchedulerRunning?: boolean;
}> {
  const t0 = performance.now();
  const res = await requestBackend(
    apiBase,
    '/health',
    { headers: buildAuthHeaders(undefined, tokenOverride) },
    timeoutMs
  );
  const data = (await res.json().catch(() => ({}))) as {
    semantic_backend?: string;
    auth_enabled?: boolean;
    auth_required?: boolean;
    sleep_scheduler_running?: boolean;
  };
  if (data.auth_required === true) {
    await requestBackend(
      apiBase,
      '/api/auth/check',
      { headers: buildAuthHeaders(undefined, tokenOverride) },
      timeoutMs
    );
  }
  const latencyMs = Math.max(1, Math.round(performance.now() - t0));
  return {
    ok: true,
    latencyMs,
    semanticBackend: data.semantic_backend,
    authEnabled: data.auth_enabled,
    authRequired: data.auth_required,
    sleepSchedulerRunning: data.sleep_scheduler_running,
  };
}

export async function getBackendJson<T = Record<string, unknown>>(
  apiBase: string,
  path: string,
  timeoutMs = DEFAULT_GET_JSON_TIMEOUT_MS
): Promise<T> {
  const res = await requestBackend(apiBase, path, { headers: buildAuthHeaders() }, timeoutMs);
  return (await res.json()) as T;
}

export async function getBackendText(
  apiBase: string,
  path: string,
  timeoutMs = DEFAULT_GET_TEXT_TIMEOUT_MS
): Promise<string> {
  const res = await requestBackend(apiBase, path, { headers: buildAuthHeaders() }, timeoutMs);
  return await res.text();
}

export async function postBackendJson<T = Record<string, unknown>>(
  apiBase: string,
  path: string,
  payload: unknown,
  timeoutMs = DEFAULT_MUTATION_TIMEOUT_MS
): Promise<T> {
  const res = await requestBackend(
    apiBase,
    path,
    {
      method: 'POST',
      headers: buildAuthHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify(payload),
    },
    timeoutMs
  );
  return (await res.json()) as T;
}

export async function putBackendJson<T = Record<string, unknown>>(
  apiBase: string,
  path: string,
  payload: unknown,
  timeoutMs = DEFAULT_MUTATION_TIMEOUT_MS
): Promise<T> {
  const res = await requestBackend(
    apiBase,
    path,
    {
      method: 'PUT',
      headers: buildAuthHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify(payload),
    },
    timeoutMs
  );
  return (await res.json()) as T;
}
