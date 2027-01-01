import { useCallback, useEffect, useLayoutEffect, useRef, type ReactNode, type RefObject } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import { TIMING_MS, tween } from '../core/motion';
import { useMotionPrefs } from './MotionPrefs';

const NAV_KEYS = new Set(['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End']);

/**
 * Unterstrich unter dem gewählten Tab: gleitet per transform (fast, ease-out).
 * Per Tastatur und bei reduzierter Bewegung springt er: Die Tastatur zeigt die Auswahl sofort.
 * Die Tab-Liste braucht `position: relative` (Bezug für offsetLeft/offsetTop).
 */
export function TabUnderline({ listRef, activeKey }: { listRef: RefObject<HTMLElement | null>; activeKey: string }) {
  const { reduced } = useMotionPrefs();
  const barRef = useRef<HTMLSpanElement>(null);
  const placedRef = useRef(false);
  const keyboardRef = useRef(false);

  const place = useCallback(
    (glide: boolean) => {
      const list = listRef.current;
      const bar = barRef.current;
      if (!list || !bar) return;
      const tab = list.querySelector<HTMLElement>('[role="tab"][aria-selected="true"]');
      if (!tab) {
        bar.style.opacity = '0';
        return;
      }
      bar.style.transition = glide ? 'transform var(--duration-fast) var(--ease-out)' : 'none';
      bar.style.opacity = '1';
      bar.style.transform = `translate(${tab.offsetLeft}px, ${tab.offsetTop + tab.offsetHeight - 2}px) scaleX(${tab.offsetWidth})`;
    },
    [listRef]
  );

  useEffect(() => {
    const list = listRef.current;
    if (!list) return;
    const onKey = (e: KeyboardEvent) => {
      if (NAV_KEYS.has(e.key)) keyboardRef.current = true;
    };
    const onPointer = () => {
      keyboardRef.current = false;
    };
    list.addEventListener('keydown', onKey, true);
    list.addEventListener('pointerdown', onPointer, true);
    return () => {
      list.removeEventListener('keydown', onKey, true);
      list.removeEventListener('pointerdown', onPointer, true);
    };
  }, [listRef]);

  useLayoutEffect(() => {
    place(placedRef.current && !reduced && !keyboardRef.current);
    placedRef.current = true;
    keyboardRef.current = false; // gilt nur für den Wechsel, den die Taste ausgelöst hat
  }, [activeKey, reduced, place]);

  // Umbruch, Fenstergröße, Schrift geladen, Zähler im Tab ändert die Breite: ohne Gleiten nachführen.
  useEffect(() => {
    const list = listRef.current;
    if (!list || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(() => place(false));
    observer.observe(list);
    list.querySelectorAll('[role="tab"]').forEach((tab) => observer.observe(tab));
    return () => observer.disconnect();
  }, [listRef, place]);

  return (
    <span
      ref={barRef}
      aria-hidden="true"
      className="pointer-events-none absolute left-0 top-0 h-0.5 w-px origin-left bg-primary opacity-0"
    />
  );
}

/**
 * Inhalt eines Tabs: blendet beim Wechsel in 120 ms über, ohne zu schieben. Der alte Inhalt liegt dabei
 * kurz absolut darüber (popLayout); der umgebende Container braucht `position: relative`.
 */
export function TabFade({ activeKey, className, children }: { activeKey: string; className?: string; children: ReactNode }) {
  const { reduced } = useMotionPrefs();
  return (
    <AnimatePresence mode="popLayout" initial={false}>
      <motion.div
        key={activeKey}
        className={className}
        initial={{ opacity: 0 }}
        animate={{ opacity: 1, transition: tween(TIMING_MS.tabContent, 'out', reduced) }}
        exit={{ opacity: 0, transition: tween(TIMING_MS.tabContent, 'in', reduced) }}
      >
        {children}
      </motion.div>
    </AnimatePresence>
  );
}

/** Gemeinsames Aussehen: Text-Tab, gewählt hell mit Unterstrich, sonst gedämpft. */
export function tabClass(active: boolean): string {
  return `relative inline-flex items-center gap-2 rounded-md px-3 py-1.5 text-label font-medium whitespace-nowrap transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary ${
    active ? 'text-on-surface' : 'text-on-surface-variant hover:bg-surface-container-high hover:text-on-surface'
  }`;
}
