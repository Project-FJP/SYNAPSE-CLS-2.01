import { useCallback, useLayoutEffect, useRef } from 'react';
import { cssEase, DURATION_MS, flipInvert, flipTransform, staggerMs, type Box } from '../core/motion';

function windowElements(): HTMLElement[] {
  return Array.from(document.querySelectorAll<HTMLElement>('[data-window-id]'));
}

function boxOf(el: HTMLElement): Box {
  const r = el.getBoundingClientRect();
  return { left: r.left, top: r.top, width: r.width, height: r.height };
}

/**
 * FLIP für Maximieren/Wiederherstellen, Kacheln, Kaskade und Zurücksetzen: vorher die Lage aller Fenster
 * merken (`capture`), nach dem Rendern jedes Fenster per transform von der alten zur neuen Lage führen.
 * slow, ease-in-out, 20 ms Versatz pro Fenster (von oben links nach unten rechts). Reduziert: springt.
 */
export function useWindowFlip(reduced: boolean): () => void {
  const pending = useRef<Map<string, Box> | null>(null);

  const capture = useCallback(() => {
    if (reduced) {
      pending.current = null;
      return;
    }
    const first = new Map<string, Box>();
    // Mitten in einem FLIP zählt die gerade sichtbare Lage (getBoundingClientRect enthält den transform).
    for (const el of windowElements()) first.set(el.dataset.windowId ?? '', boxOf(el));
    pending.current = first;
  }, [reduced]);

  // Ohne Abhängigkeiten: läuft nach jedem Rendern, tut aber nur nach `capture` etwas.
  useLayoutEffect(() => {
    const first = pending.current;
    if (!first) return;
    pending.current = null;
    const moves: { el: HTMLElement; last: Box; transform: string }[] = [];
    for (const el of windowElements()) {
      const before = first.get(el.dataset.windowId ?? '');
      if (!before) continue; // neu erschienen: blendet selbst ein
      el.getAnimations().forEach((a) => a.cancel());
      const last = boxOf(el);
      const inv = flipInvert(before, last);
      if (inv) moves.push({ el, last, transform: flipTransform(inv) });
    }
    moves.sort((a, b) => a.last.top - b.last.top || a.last.left - b.last.left);
    moves.forEach(({ el, transform }, index) => {
      el.animate(
        [
          { transform, transformOrigin: '0 0' },
          { transform: 'none', transformOrigin: '0 0' },
        ],
        {
          duration: DURATION_MS.slow,
          easing: cssEase('inOut'),
          delay: staggerMs(index),
          fill: 'backwards',
        }
      );
    });
  });

  return capture;
}
