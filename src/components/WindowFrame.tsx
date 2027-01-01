import React, { useEffect, useLayoutEffect, useRef } from 'react';
import { motion, type Variants } from 'motion/react';
import { ExternalLink, Maximize2, Minimize2, Minus, X } from 'lucide-react';
import type { DesktopWindowState } from '../core/types';
import { clampWindowPosition, clampWindowSize, type ViewportBounds } from '../core/windowManager';
import { DURATION_MS, originToward, pose, slideToward, tween, type Box, type Point } from '../core/motion';
import { useMotionPrefs } from './MotionPrefs';

interface WindowFrameProps {
  win: DesktopWindowState;
  isActive: boolean;
  isCompactViewport: boolean;
  /** Dieselbe Fläche, mit der App den Zustand begrenzt: Die Vorschau beim Ziehen endet genau dort. */
  viewport: ViewportBounds;
  onFocus: (id: string) => void;
  onClose: (id: string) => void;
  onMinimize: (id: string) => void;
  onToggleMaximize: (id: string) => void;
  onMove: (id: string, x: number, y: number) => void;
  onResize: (id: string, width: number, height: number) => void;
  onPopoutWindow?: (win: DesktopWindowState) => void;
  onContextMenu?: (e: React.MouseEvent, win: DesktopWindowState) => void;
  children: React.ReactNode;
}

interface Gesture {
  pointerId: number;
  startX: number;
  startY: number;
  /** Ziehen: Lage beim Start · Aufziehen: Größe beim Start. */
  a: number;
  b: number;
  /** Aktueller, schon begrenzter Wert (Verschiebung bzw. Größe). */
  curA: number;
  curB: number;
  raf: number;
}

/** Mitte des Navigationseintrags dieses Fensters: dorthin zeigt der Ursprung, dorthin gleitet es beim Minimieren. */
function navTarget(id: string): Point | null {
  const nav = document.querySelector<HTMLElement>(`[data-nav-window="${CSS.escape(id)}"]`);
  if (!nav) return null;
  const r = nav.getBoundingClientRect();
  return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
}

function boxOf(el: HTMLElement | null): Box | null {
  if (!el) return null;
  const r = el.getBoundingClientRect();
  return { left: r.left, top: r.top, width: r.width, height: r.height };
}

function capture(el: Element, pointerId: number) {
  try {
    el.setPointerCapture(pointerId);
  } catch {
    // Zeiger schon weg (oder künstliches Ereignis): Ziehen geht trotzdem, solange er über dem Griff bleibt.
  }
}

/**
 * Fenster im Fenster-Modus. Außen die Lage (left/top bzw. Größe; hier greifen Ziehen und FLIP per
 * transform), innen die sichtbare Fläche (Erscheinen/Verschwinden per motion).
 *
 * Ziehen und Aufziehen rendern nicht bei jeder Mausbewegung: Die Vorschau läuft über Refs in
 * requestAnimationFrame (translate3d bzw. width/height), der Zustand wird erst beim Loslassen gesetzt.
 */
export function WindowFrame({
  win,
  isActive,
  isCompactViewport,
  viewport,
  onFocus,
  onClose,
  onMinimize,
  onToggleMaximize,
  onMove,
  onResize,
  onPopoutWindow,
  onContextMenu,
  children,
}: WindowFrameProps) {
  const { reduced } = useMotionPrefs();
  const outerRef = useRef<HTMLDivElement>(null);
  const sectionRef = useRef<HTMLElement>(null);
  const dragRef = useRef<Gesture | null>(null);
  const resizeRef = useRef<Gesture | null>(null);

  // Erscheinen wächst aus der Richtung des Navigationseintrags.
  useLayoutEffect(() => {
    const section = sectionRef.current;
    const target = navTarget(win.id);
    const box = boxOf(outerRef.current);
    if (!section || !target || !box) return;
    const origin = originToward(box, target);
    section.style.transformOrigin = `${origin.x}px ${origin.y}px`;
    // Nur beim Erscheinen; beim Minimieren wird der Ursprung neu bestimmt.
  }, []);

  // Nach dem Loslassen steht die neue Lage im Zustand: Vorschau-Transform abbauen, bevor gemalt wird.
  useLayoutEffect(() => {
    const outer = outerRef.current;
    if (!outer || dragRef.current) return;
    outer.style.transform = '';
    outer.style.willChange = '';
  }, [win.x, win.y, win.isMaximized]);

  useEffect(
    () => () => {
      if (dragRef.current?.raf) cancelAnimationFrame(dragRef.current.raf);
      if (resizeRef.current?.raf) cancelAnimationFrame(resizeRef.current.raf);
    },
    []
  );

  const draggable = !isCompactViewport && !win.isMaximized;

  function handleTitlePointerDown(e: React.PointerEvent<HTMLDivElement>) {
    if (e.button !== 0 || !draggable) return;
    if ((e.target as HTMLElement).closest('button, a, input, select, textarea')) return;
    e.preventDefault();
    onFocus(win.id);
    const outer = outerRef.current;
    if (!outer) return;
    // Läuft noch ein FLIP (Kacheln, Maximieren), springt das Fenster an sein Ziel und folgt dann der Maus.
    outer.getAnimations().forEach((a) => a.cancel());
    capture(e.currentTarget, e.pointerId);
    outer.style.willChange = 'transform';
    dragRef.current = { pointerId: e.pointerId, startX: e.clientX, startY: e.clientY, a: win.x, b: win.y, curA: 0, curB: 0, raf: 0 };
  }

  function handleTitlePointerMove(e: React.PointerEvent<HTMLDivElement>) {
    const d = dragRef.current;
    if (!d || e.pointerId !== d.pointerId) return;
    const target = clampWindowPosition(win, d.a + e.clientX - d.startX, d.b + e.clientY - d.startY, viewport);
    d.curA = target.x - d.a;
    d.curB = target.y - d.b;
    if (d.raf) return;
    d.raf = requestAnimationFrame(() => {
      const cur = dragRef.current;
      if (!cur) return;
      cur.raf = 0;
      if (outerRef.current) outerRef.current.style.transform = `translate3d(${cur.curA}px, ${cur.curB}px, 0)`;
    });
  }

  function endDrag(e: React.PointerEvent<HTMLDivElement>) {
    const d = dragRef.current;
    if (!d || e.pointerId !== d.pointerId) return;
    dragRef.current = null;
    if (d.raf) cancelAnimationFrame(d.raf);
    const outer = outerRef.current;
    if (!outer) return;
    if (d.curA === 0 && d.curB === 0) {
      outer.style.transform = '';
      outer.style.willChange = '';
      return;
    }
    // Die Vorschau bleibt stehen, bis der Zustand gerendert ist (useLayoutEffect oben räumt ab).
    outer.style.transform = `translate3d(${d.curA}px, ${d.curB}px, 0)`;
    onMove(win.id, d.a + d.curA, d.b + d.curB);
  }

  function handleResizePointerDown(e: React.PointerEvent<HTMLDivElement>) {
    if (e.button !== 0 || !draggable) return;
    e.preventDefault();
    e.stopPropagation();
    onFocus(win.id);
    outerRef.current?.getAnimations().forEach((a) => a.cancel());
    capture(e.currentTarget, e.pointerId);
    resizeRef.current = {
      pointerId: e.pointerId,
      startX: e.clientX,
      startY: e.clientY,
      a: win.width,
      b: win.height,
      curA: win.width,
      curB: win.height,
      raf: 0,
    };
  }

  function handleResizePointerMove(e: React.PointerEvent<HTMLDivElement>) {
    const r = resizeRef.current;
    if (!r || e.pointerId !== r.pointerId) return;
    const size = clampWindowSize(win, r.a + e.clientX - r.startX, r.b + e.clientY - r.startY, viewport);
    r.curA = size.width;
    r.curB = size.height;
    if (r.raf) return;
    r.raf = requestAnimationFrame(() => {
      const cur = resizeRef.current;
      if (!cur) return;
      cur.raf = 0;
      const outer = outerRef.current;
      if (!outer) return;
      outer.style.width = `${cur.curA}px`;
      outer.style.height = `${cur.curB}px`;
    });
  }

  function endResize(e: React.PointerEvent<HTMLDivElement>) {
    const r = resizeRef.current;
    if (!r || e.pointerId !== r.pointerId) return;
    resizeRef.current = null;
    if (r.raf) cancelAnimationFrame(r.raf);
    const outer = outerRef.current;
    if (outer) {
      // Genau der Wert, den der Zustand gleich bekommt: React setzt dann denselben oder gar nichts.
      outer.style.width = `${r.curA}px`;
      outer.style.height = `${r.curB}px`;
    }
    if (r.curA !== r.a || r.curB !== r.b) onResize(win.id, r.curA, r.curB);
  }

  const variants: Variants = {
    hidden: pose({ opacity: 0, scale: 0.96, y: 8 }, reduced),
    shown: { ...pose({ opacity: 1, scale: 1, x: 0, y: 0 }, reduced), transition: tween(DURATION_MS.base, 'out', reduced) },
    // AnimatePresence reicht die aktuellen Fenster herein: minimiert → zum Navigationseintrag, sonst schließen.
    exit: (current: DesktopWindowState[] | undefined) => {
      const now = current?.find((w) => w.id === win.id);
      const minimized = Boolean(now?.isOpen && now.isMinimized);
      if (reduced) return { opacity: 0, transition: tween(minimized ? DURATION_MS.base : DURATION_MS.fast, 'in', true) };
      if (!minimized) return { opacity: 0, scale: 0.97, transition: tween(DURATION_MS.fast, 'in') };
      const target = navTarget(win.id);
      const box = boxOf(outerRef.current);
      let slide: Point = { x: 0, y: 0 };
      if (target && box && sectionRef.current) {
        const origin = originToward(box, target);
        sectionRef.current.style.transformOrigin = `${origin.x}px ${origin.y}px`;
        slide = slideToward(box, target);
      }
      return { opacity: 0, scale: 0.9, x: slide.x, y: slide.y, transition: tween(DURATION_MS.base, 'in') };
    },
  };

  const outerStyle: React.CSSProperties | undefined = isCompactViewport
    ? undefined
    : win.isMaximized
      ? { position: 'absolute', left: 8, top: 8, right: 8, bottom: 8, zIndex: win.zIndex }
      : { position: 'absolute', left: win.x, top: win.y, width: win.width, height: win.height, zIndex: win.zIndex };

  return (
    <div ref={outerRef} data-window-id={win.id} style={outerStyle}>
      <motion.section
        ref={sectionRef}
        aria-label={win.title}
        data-testid={`window-${win.id}`}
        data-window-active={isActive ? 'true' : 'false'}
        variants={variants}
        initial="hidden"
        animate="shown"
        exit="exit"
        onMouseDown={() => onFocus(win.id)}
        className={`@container relative flex flex-col rounded-lg bg-surface-container-low border overflow-hidden transition-[border-color,box-shadow] duration-fast ${
          isActive ? 'border-primary shadow-3' : 'border-outline shadow-2'
        } ${isCompactViewport ? 'w-full min-h-[420px]' : 'h-full w-full'}`}
      >
        {/* Titelleiste: Griff zum Ziehen, Doppelklick maximiert */}
        <div
          onPointerDown={handleTitlePointerDown}
          onPointerMove={handleTitlePointerMove}
          onPointerUp={endDrag}
          onPointerCancel={endDrag}
          onLostPointerCapture={endDrag}
          onDoubleClick={(e) => {
            if (isCompactViewport || (e.target as HTMLElement).closest('button, a')) return;
            onToggleMaximize(win.id);
          }}
          onContextMenu={(e) => {
            if (onContextMenu) onContextMenu(e, win);
          }}
          className={`flex items-center justify-between gap-2 px-3 py-2 border-b select-none shrink-0 transition-colors duration-fast ${
            isActive
              ? 'bg-surface-container border-outline text-on-surface'
              : 'bg-surface border-outline-variant text-on-surface-variant'
          } ${draggable ? 'cursor-move touch-none' : ''}`}
        >
          <div className="flex items-center gap-3 flex-1 min-w-0 overflow-hidden">
            <span
              className={`w-2 h-2 rounded-sm shrink-0 transition-colors duration-fast ${isActive ? 'bg-primary' : 'bg-outline'}`}
              aria-hidden="true"
            />
            {/* Der Titel bleibt ganz, solange er passt; gekürzt wird zuerst der Untertitel. */}
            <div className="flex items-baseline gap-2 flex-1 min-w-0 overflow-hidden">
              <h2 className="text-caption font-semibold tracking-tight truncate shrink-0 max-w-full" title={win.title}>
                {win.title}
              </h2>
              {win.subtitle && (
                <span className="hidden @xl:inline text-label text-on-surface-variant truncate min-w-0" title={win.subtitle}>
                  {win.subtitle}
                </span>
              )}
            </div>
          </div>

          <div className="flex items-center gap-1 shrink-0">
            {onPopoutWindow && (
              <button
                type="button"
                onClick={() => onPopoutWindow(win)}
                aria-label={`${win.title} in eigenes Fenster lösen`}
                title="In eigenes Fenster lösen"
                className="p-1 rounded-sm text-on-surface-variant hover:text-primary hover:bg-surface-container-high transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary"
              >
                <ExternalLink className="w-3.5 h-3.5" aria-hidden="true" />
              </button>
            )}
            <button
              type="button"
              onClick={() => onMinimize(win.id)}
              aria-label={`${win.title} minimieren`}
              title="Minimieren"
              className="p-1 rounded-sm text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary"
            >
              <Minus className="w-3.5 h-3.5" aria-hidden="true" />
            </button>
            {!isCompactViewport && (
              <button
                type="button"
                onClick={() => onToggleMaximize(win.id)}
                aria-label={win.isMaximized ? `${win.title} wiederherstellen` : `${win.title} maximieren`}
                title={win.isMaximized ? 'Wiederherstellen' : 'Maximieren'}
                className="p-1 rounded-sm text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary"
              >
                {win.isMaximized ? (
                  <Minimize2 className="w-3.5 h-3.5" aria-hidden="true" />
                ) : (
                  <Maximize2 className="w-3.5 h-3.5" aria-hidden="true" />
                )}
              </button>
            )}
            <button
              type="button"
              onClick={() => onClose(win.id)}
              aria-label={`${win.title} schließen`}
              title="Schließen"
              className="p-1 rounded-sm text-on-surface-variant hover:text-quarantined hover:bg-quarantined-container transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary"
            >
              <X className="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          </div>
        </div>

        {/* Inhalt */}
        <div className="@container flex-1 min-h-0 overflow-y-auto p-4 bg-surface">{children}</div>

        {/* Griff zum Aufziehen */}
        {draggable && (
          <div
            role="separator"
            aria-label={`${win.title} skalieren`}
            onPointerDown={handleResizePointerDown}
            onPointerMove={handleResizePointerMove}
            onPointerUp={endResize}
            onPointerCancel={endResize}
            onLostPointerCapture={endResize}
            title="Größe ändern"
            className="absolute bottom-0 right-0 w-4 h-4 cursor-nwse-resize touch-none flex items-end justify-end p-1 text-on-surface-variant hover:text-primary"
          >
            <svg viewBox="0 0 12 12" className="w-3 h-3" aria-hidden="true">
              <path d="M11 3L3 11M11 7L7 11" stroke="currentColor" strokeWidth="1.5" />
            </svg>
          </div>
        )}
      </motion.section>
    </div>
  );
}
