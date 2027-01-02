import { resolveReducedMotion, type MotionSetting } from '../core/motion';

/** Einstellung „Animationen reduzieren“: fehlt der Eintrag, gilt die Systemeinstellung. */
export const MOTION_SETTING_KEY = 'synapse.motion.reduce';
/** Gleiches Fenster: localStorage meldet eigene Änderungen nicht, darum ein eigenes Ereignis. */
export const MOTION_SETTING_EVENT = 'synapse:motion-setting';
export const REDUCED_MOTION_QUERY = '(prefers-reduced-motion: reduce)';

type ReadableStorage = Pick<Storage, 'getItem'>;
type WritableStorage = Pick<Storage, 'setItem' | 'removeItem'>;

export function readMotionSetting(storage: ReadableStorage | null | undefined): MotionSetting {
  try {
    const value = storage?.getItem(MOTION_SETTING_KEY);
    if (value === 'true') return true;
    if (value === 'false') return false;
  } catch {
    // Speicher gesperrt: Systemeinstellung
  }
  return null;
}

export function writeMotionSetting(storage: WritableStorage | null | undefined, value: MotionSetting): void {
  try {
    if (value === null) storage?.removeItem(MOTION_SETTING_KEY);
    else storage?.setItem(MOTION_SETTING_KEY, String(value));
  } catch {
    // Speicher gesperrt: gilt nur bis zum Neuladen
  }
}

/** Windows „Animationseffekte“ aus → prefers-reduced-motion: reduce. */
export function systemPrefersReducedMotion(): boolean {
  return typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    ? window.matchMedia(REDUCED_MOTION_QUERY).matches
    : false;
}

export function localStorageOrNull(): Storage | null {
  try {
    return typeof window !== 'undefined' ? window.localStorage : null;
  } catch {
    return null;
  }
}

/** data-motion am Wurzelelement: CSS kürzt damit Dauern und hält Daueranimationen an. */
export function applyMotionAttribute(root: HTMLElement, reduced: boolean): void {
  root.dataset.motion = reduced ? 'reduced' : 'full';
}

/** Vor dem ersten Bild, damit schon das Einblenden der App stimmt. */
export function installMotionAttribute(): void {
  if (typeof document === 'undefined') return;
  applyMotionAttribute(
    document.documentElement,
    resolveReducedMotion(systemPrefersReducedMotion(), readMotionSetting(localStorageOrNull()))
  );
}
