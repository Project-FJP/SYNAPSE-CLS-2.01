import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useState, type ReactNode } from 'react';
import { MotionConfig } from 'motion/react';
import {
  DURATION_MS,
  motionConfigMode,
  resolveReducedMotion,
  tween,
  type MotionSetting,
} from '../core/motion';
import {
  applyMotionAttribute,
  localStorageOrNull,
  MOTION_SETTING_EVENT,
  MOTION_SETTING_KEY,
  readMotionSetting,
  REDUCED_MOTION_QUERY,
  systemPrefersReducedMotion,
  writeMotionSetting,
} from '../adapters/motionPreference';

export interface MotionPrefs {
  /** Bewegung reduziert: nur Überblenden, höchstens 120 ms. */
  reduced: boolean;
  /** Systemeinstellung (Windows „Animationseffekte“ aus → true). */
  system: boolean;
  /** Eigene Wahl; null folgt dem System. */
  setting: MotionSetting;
  setSetting: (value: MotionSetting) => void;
}

const MotionPrefsContext = createContext<MotionPrefs>({
  reduced: false,
  system: false,
  setting: null,
  setSetting: () => undefined,
});

export function useMotionPrefs(): MotionPrefs {
  return useContext(MotionPrefsContext);
}

/**
 * Ganze App in <MotionConfig>: ohne eigene Wahl „user“ (Systemeinstellung), sonst erzwungen.
 * Vorgabe für jede Bewegung ist ein Tween (base, ease-out): nirgends Federn.
 */
export function MotionPrefsProvider({ children }: { children: ReactNode }) {
  const [system, setSystem] = useState<boolean>(systemPrefersReducedMotion);
  const [setting, setSettingState] = useState<MotionSetting>(() => readMotionSetting(localStorageOrNull()));

  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return;
    const query = window.matchMedia(REDUCED_MOTION_QUERY);
    const onChange = () => setSystem(query.matches);
    onChange();
    query.addEventListener('change', onChange);
    return () => query.removeEventListener('change', onChange);
  }, []);

  // Andere Fenster der Desktop-App (storage) und dieses Fenster (eigenes Ereignis).
  useEffect(() => {
    const reload = () => setSettingState(readMotionSetting(localStorageOrNull()));
    const onStorage = (e: StorageEvent) => {
      if (e.key === null || e.key === MOTION_SETTING_KEY) reload();
    };
    window.addEventListener('storage', onStorage);
    window.addEventListener(MOTION_SETTING_EVENT, reload);
    return () => {
      window.removeEventListener('storage', onStorage);
      window.removeEventListener(MOTION_SETTING_EVENT, reload);
    };
  }, []);

  const reduced = resolveReducedMotion(system, setting);

  useLayoutEffect(() => {
    applyMotionAttribute(document.documentElement, reduced);
  }, [reduced]);

  const setSetting = useCallback((value: MotionSetting) => {
    writeMotionSetting(localStorageOrNull(), value);
    setSettingState(value);
    window.dispatchEvent(new Event(MOTION_SETTING_EVENT));
  }, []);

  const value = useMemo<MotionPrefs>(() => ({ reduced, system, setting, setSetting }), [reduced, system, setting, setSetting]);
  const defaultTransition = useMemo(() => tween(DURATION_MS.base, 'out', reduced), [reduced]);

  return (
    <MotionConfig reducedMotion={motionConfigMode(setting)} transition={defaultTransition}>
      <MotionPrefsContext.Provider value={value}>{children}</MotionPrefsContext.Provider>
    </MotionConfig>
  );
}
