import { downloadBlob } from '../utils/download';

/**
 * Schicht zwischen Oberfläche und eigenem Fenster der Desktop-App (pywebview, `synapse-cls --mode desktop`).
 * Im Browser gilt überall das bisherige Verhalten; `?shell=desktop` schaltet das Desktop-Layout auch dort ein,
 * damit es sich mit `npm run dev` prüfen lässt.
 */

export interface SaveFileAnswer {
  saved: boolean;
  path?: string;
  name?: string;
  error?: string;
}

export interface DesktopBridge {
  open_window: (query: string) => Promise<boolean>;
  save_file: (name: string, text: string) => Promise<SaveFileAnswer>;
  set_title: (text: string) => Promise<void>;
  toggle_maximize: () => Promise<void>;
  get_window_state: () => Promise<{ maximized: boolean; minimized: boolean; main: boolean }>;
  set_zoom?: (percent: number) => Promise<number>;
}

declare global {
  interface Window {
    pywebview?: { api?: Partial<DesktopBridge> };
  }
}

const BRIDGE_WAIT_MS = 3_000; // BOUND: pywebview meldet sich kurz nach dem Laden; danach gilt der Browser-Weg

export function detectDesktopShell(
  location: Pick<Location, 'search'>,
  host: { pywebview?: unknown } | undefined
): boolean {
  return new URLSearchParams(location.search).get('shell') === 'desktop' || Boolean(host?.pywebview);
}

const hasWindow = typeof window !== 'undefined';

/** True im eigenen Fenster der Desktop-App (oder mit `?shell=desktop` im Browser). */
export const isDesktopShell: boolean = hasWindow && detectDesktopShell(window.location, window);

const launchParams = hasWindow ? new URLSearchParams(window.location.search) : new URLSearchParams();

/** Ein Fenster, das „In eigenes Fenster lösen“ oder Alt+N geöffnet hat; es zeigt genau einen Bereich. */
export const isSecondaryShellWindow: boolean =
  isDesktopShell && (launchParams.has('window') || launchParams.has('session'));

function isComplete(api: Partial<DesktopBridge> | undefined): api is DesktopBridge {
  return Boolean(api && typeof api.open_window === 'function' && typeof api.save_file === 'function');
}

let bridgePromise: Promise<DesktopBridge | null> | null = null;

/** Wartet auf window.pywebview.api; null im Browser. */
export function getDesktopBridge(): Promise<DesktopBridge | null> {
  if (!hasWindow) return Promise.resolve(null);
  if (isComplete(window.pywebview?.api)) return Promise.resolve(window.pywebview!.api as DesktopBridge);
  if (!isDesktopShell) return Promise.resolve(null);
  bridgePromise ??= new Promise<DesktopBridge | null>((resolve) => {
    const done = () => {
      window.clearTimeout(timer);
      window.removeEventListener('pywebviewready', done);
      resolve(isComplete(window.pywebview?.api) ? (window.pywebview!.api as DesktopBridge) : null);
    };
    const timer = window.setTimeout(done, BRIDGE_WAIT_MS);
    window.addEventListener('pywebviewready', done);
  });
  return bridgePromise;
}

/** Öffnet ein echtes zweites OS-Fenster; false, wenn das nur im Browser geht (dann bleibt es beim App-Fenster). */
export async function openShellWindow(params: { window?: string; session?: string }): Promise<boolean> {
  const bridge = await getDesktopBridge();
  if (!bridge) return false;
  const query = new URLSearchParams();
  if (params.window) query.set('window', params.window);
  if (params.session) query.set('session', params.session);
  query.set('detached', '1');
  try {
    return Boolean(await bridge.open_window(query.toString()));
  } catch {
    return false;
  }
}

export type SaveResult =
  | { kind: 'saved'; name: string }
  | { kind: 'downloaded'; name: string }
  | { kind: 'cancelled' }
  | { kind: 'failed'; error: string };

/** Im Fenster der nativer Speichern-Dialog, im Browser der übliche Download. */
export async function saveTextFile(name: string, text: string, mimeType: string): Promise<SaveResult> {
  const bridge = await getDesktopBridge();
  if (!bridge) {
    downloadBlob(name, text, mimeType);
    return { kind: 'downloaded', name };
  }
  try {
    const answer = await bridge.save_file(name, text);
    if (answer.saved) return { kind: 'saved', name: answer.name ?? name };
    return answer.error ? { kind: 'failed', error: answer.error } : { kind: 'cancelled' };
  } catch (err) {
    return { kind: 'failed', error: err instanceof Error ? err.message : String(err) };
  }
}

/** Fenstertitel folgt dem aktiven Bereich, z. B. „Dashboard – SYNAPSE-CLS“. */
export function setShellTitle(area: string): void {
  const title = area ? `${area} – SYNAPSE-CLS` : 'SYNAPSE-CLS';
  if (hasWindow) document.title = title;
  void getDesktopBridge().then((bridge) => bridge?.set_title(area).catch(() => undefined));
}
