import { getDesktopBridge, isDesktopShell } from './shell';

/**
 * Gewohnheiten einer Desktop-App im eigenen Fenster: Browser-Tasten, Browser-Menü, Browser-Zoom und Ziehen von
 * Bildern/Links haben keine Wirkung. Die Größe der Oberfläche regelt die Einstellung „Oberflächengröße“.
 * Im Browser (ohne `?shell=desktop`) bleibt alles wie gewohnt.
 */

export const UI_SCALE_KEY = 'synapse_observatory_ui_scale_v1';
export const UI_SCALE_MIN = 90;
export const UI_SCALE_MAX = 125;
export const UI_SCALE_STEPS = [90, 100, 110, 125] as const;

type KeyLike = Pick<KeyboardEvent, 'key' | 'ctrlKey' | 'metaKey' | 'shiftKey' | 'altKey'>;

/** Neu laden, Drucken, Quelltext, Seite speichern und Verlauf zurück/vor: alles Browser, nicht App. */
export function isBrowserShortcut(e: KeyLike): boolean {
  const key = e.key.toLowerCase();
  if (key === 'f5' || key === 'browserback' || key === 'browserforward' || key === 'browserrefresh') return true;
  if (e.altKey && (key === 'arrowleft' || key === 'arrowright')) return true;
  const mod = e.ctrlKey || e.metaKey;
  if (!mod || e.altKey) return false;
  return ['r', 'p', 'u', 's'].includes(key);
}

/** Browser-Zoom per Tastatur; im eigenen Fenster ersetzt ihn die Einstellung „Oberflächengröße“. */
export function isZoomShortcut(e: KeyLike): boolean {
  if (!(e.ctrlKey || e.metaKey) || e.altKey) return false;
  return ['+', '=', '-', '0'].includes(e.key);
}

/** Textfelder behalten Ausschneiden/Kopieren/Einfügen im Kontextmenü. */
export function isEditableTarget(target: EventTarget | null): boolean {
  if (!target || typeof (target as Element).closest !== 'function') return false;
  const el = target as HTMLElement;
  if (el.closest('textarea, [contenteditable=""], [contenteditable="true"]')) return true;
  const input = el.closest('input');
  if (!input) return false;
  return !['button', 'checkbox', 'radio', 'range', 'color', 'file', 'submit', 'reset', 'image'].includes(
    (input as HTMLInputElement).type
  );
}

export function clampUiScale(value: unknown): number {
  const n = typeof value === 'number' ? value : Number(value);
  if (!Number.isFinite(n)) return 100;
  return Math.min(UI_SCALE_MAX, Math.max(UI_SCALE_MIN, Math.round(n)));
}

export function readUiScale(storage: Pick<Storage, 'getItem'> | undefined = globalThis.localStorage): number {
  try {
    const raw = storage?.getItem(UI_SCALE_KEY);
    return raw == null ? 100 : clampUiScale(raw);
  } catch {
    return 100;
  }
}

/** Setzt die Oberflächengröße dieses Fensters (WebView2-Zoom) und merkt sie für alle Fenster. */
export async function applyUiScale(percent: number, persist = true): Promise<number> {
  const value = clampUiScale(percent);
  if (persist) {
    try {
      localStorage.setItem(UI_SCALE_KEY, String(value));
    } catch {
      // Speicher voll oder gesperrt: gilt dann nur bis zum Neustart.
    }
  }
  const bridge = await getDesktopBridge();
  if (bridge && typeof bridge.set_zoom === 'function') {
    await bridge.set_zoom(value);
  }
  return value;
}

let installed = false;
// Erst wenn das Fenster den Zoom selbst kann, verliert der Browser-Zoom seine Tasten (im Browser bleibt er).
let appOwnsZoom = false;

/** Einmal beim Start im eigenen Fenster aufrufen. */
export function installDesktopHabits(): void {
  if (installed || !isDesktopShell || typeof window === 'undefined') return;
  installed = true;
  document.documentElement.dataset.shell = 'desktop';

  window.addEventListener(
    'keydown',
    (e) => {
      if (isBrowserShortcut(e) || (appOwnsZoom && isZoomShortcut(e))) e.preventDefault();
    },
    { capture: true }
  );
  // Ctrl+Mausrad zoomt sonst die Seite statt der Einstellung „Oberflächengröße“.
  window.addEventListener(
    'wheel',
    (e) => {
      if (e.ctrlKey && appOwnsZoom) e.preventDefault();
    },
    { passive: false }
  );
  // Eigene Kontextmenüs rufen selbst preventDefault auf; das Browser-Menü gibt es nur in Textfeldern.
  document.addEventListener('contextmenu', (e) => {
    if (!isEditableTarget(e.target)) e.preventDefault();
  });
  document.addEventListener('dragstart', (e) => {
    const el = e.target as HTMLElement | null;
    if (el && typeof el.closest === 'function' && el.closest('img, a')) e.preventDefault();
  });
  // Maustasten „Zurück“/„Vor“ verließen sonst die App.
  window.addEventListener('mouseup', (e) => {
    if (e.button === 3 || e.button === 4) e.preventDefault();
  });

  void getDesktopBridge().then((bridge) => {
    appOwnsZoom = typeof bridge?.set_zoom === 'function';
  });
  void applyUiScale(readUiScale(), false);
  // Ein anderes Fenster hat die Oberflächengröße geändert (gemeinsamer Speicher).
  window.addEventListener('storage', (e) => {
    if (e.key === UI_SCALE_KEY) void applyUiScale(readUiScale(), false);
  });
}
