import { useEffect, useRef, type ReactNode } from 'react';
import { cssEase, REDUCED_MAX_MS, TIMING_MS } from '../core/motion';
import { useMotionPrefs } from './MotionPrefs';

/**
 * Geänderte Kennzahl: Die Fläche hinter der Zahl blitzt in primary-container auf und klingt in 600 ms ab
 * (nur Deckkraft, ::before in index.css); die Zahl selbst springt direkt um. Nicht beim ersten Anzeigen.
 * Reduziert: dasselbe Abklingen in höchstens 120 ms.
 */
export function FlashOnChange({ value, className, children }: { value: string | number; className?: string; children: ReactNode }) {
  const { reduced } = useMotionPrefs();
  const ref = useRef<HTMLSpanElement>(null);
  const previous = useRef(value);

  useEffect(() => {
    if (Object.is(previous.current, value)) return;
    previous.current = value;
    const el = ref.current;
    if (!el || typeof el.animate !== 'function') return;
    el.animate([{ opacity: 1 }, { opacity: 0 }], {
      duration: reduced ? REDUCED_MAX_MS : TIMING_MS.flash,
      easing: cssEase('out'),
      pseudoElement: '::before',
    });
  }, [value, reduced]);

  return (
    <span ref={ref} className={`metric-flash ${className ?? ''}`}>
      {children}
    </span>
  );
}
