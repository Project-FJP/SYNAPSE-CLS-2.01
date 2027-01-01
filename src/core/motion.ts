/**
 * Bewegung an einer Stelle: Dauern, Kurven und die Regeln dazu.
 *
 * - Es bewegen sich nur transform und opacity (Farben beim Überfahren); Größe und Lage per FLIP.
 * - Verschwinden dauert etwa 70 % des Erscheinens; keine Federn, kein Überschwingen.
 * - Reduzierte Bewegung: nur Überblenden, höchstens 120 ms, keine Bewegung, keine Skalierung,
 *   kein FLIP, keine Daueranimationen.
 *
 * Die Werte stehen gleichlautend als CSS-Variablen in index.css (ein Test hält beide gleich).
 */

export const DURATION_MS = { instant: 80, fast: 140, base: 200, slow: 280 } as const;
export type DurationToken = keyof typeof DURATION_MS;

export type CubicBezier = [number, number, number, number];
export type EaseToken = 'out' | 'in' | 'inOut';

/** out: Erscheinen · in: Verschwinden · inOut: Verschieben und Größe ändern. */
export const EASE: Record<EaseToken, CubicBezier> = {
  out: [0.2, 0, 0, 1],
  in: [0.3, 0, 1, 1],
  inOut: [0.4, 0, 0.2, 1],
};

export function cssEase(token: EaseToken): string {
  return `cubic-bezier(${EASE[token].join(', ')})`;
}

/** Radien in px (gleich --radius-* in index.css): motion gleicht sie beim Skalieren aus. */
export const RADIUS_PX = { sm: 4, md: 6, lg: 10 } as const;

export const EXIT_FACTOR = 0.7;
export const REDUCED_MAX_MS = 120;

/** Sonderwerte aus der Bewegungstabelle. */
export const TIMING_MS = {
  /** Befehlspalette und Bestätigungsdialog: Feld erscheint / verschwindet. */
  overlayIn: 160,
  overlayOut: 100,
  /** Tab-Inhalt blendet über. */
  tabContent: 120,
  /** Geänderte Kennzahl: Hintergrund klingt ab. */
  flash: 600,
  /** Diagramm zeichnet sich beim ersten Anzeigen auf. */
  chartDraw: 400,
  /** Beschriftung der Seitenleiste erscheint nach der Breite. */
  sidebarLabelDelay: 60,
  /** Kacheln/Kaskade: Versatz pro Fenster. */
  stagger: 20,
  /** Ladeanzeigen: darunter nichts, bis dahin ein Kreisel, danach Text. */
  loaderQuiet: 100,
  loaderLong: 1000,
} as const;

/** Dauer fürs Verschwinden aus der Dauer fürs Erscheinen (≈ 70 %). */
export function exitMs(enterMs: number): number {
  return Math.round(enterMs * EXIT_FACTOR);
}

export interface Tween {
  type: 'tween';
  duration: number;
  ease: CubicBezier;
  delay: number;
}

/** Übergang für motion in Sekunden; reduziert höchstens 120 ms und ohne Verzögerung. */
export function tween(ms: number, ease: EaseToken = 'out', reduced = false, delayMs = 0): Tween {
  if (reduced) return { type: 'tween', duration: Math.min(ms, REDUCED_MAX_MS) / 1000, ease: EASE[ease], delay: 0 };
  return { type: 'tween', duration: ms / 1000, ease: EASE[ease], delay: delayMs / 1000 };
}

// Typ statt Interface: passt so zu motions Zielobjekten (implizite Index-Signatur).
export type Pose = {
  opacity: number;
  x?: number;
  y?: number;
  scale?: number;
};

/** Reduziert bleibt nur die Deckkraft: keine Bewegung, keine Skalierung. */
export function pose(target: Pose, reduced: boolean): Pose {
  return reduced ? { opacity: target.opacity } : target;
}

/** Nutzereinstellung „Animationen reduzieren“: null folgt dem System. */
export type MotionSetting = boolean | null;

export function resolveReducedMotion(systemPrefersReduced: boolean, setting: MotionSetting): boolean {
  return setting ?? systemPrefersReduced;
}

/** Wert für <MotionConfig reducedMotion>: ohne eigene Wahl entscheidet das System („user“). */
export function motionConfigMode(setting: MotionSetting): 'user' | 'always' | 'never' {
  if (setting === null) return 'user';
  return setting ? 'always' : 'never';
}

// -- Fenster -----------------------------------------------------------------------------------------------------

export interface Point {
  x: number;
  y: number;
}

export interface Box {
  left: number;
  top: number;
  width: number;
  height: number;
}

/** Nächster Punkt im Fenster zum Navigationseintrag: dorthin zeigt der Ursprung von Skalierung. */
export function originToward(box: Box, target: Point): Point {
  return {
    x: Math.round(Math.min(Math.max(target.x - box.left, 0), box.width)),
    y: Math.round(Math.min(Math.max(target.y - box.top, 0), box.height)),
  };
}

/** Minimieren: ein Stück des Wegs von der Fenstermitte zum Navigationseintrag, höchstens `maxPx`. */
export function slideToward(box: Box, target: Point, fraction = 0.35, maxPx = 160): Point {
  const dx = target.x - (box.left + box.width / 2);
  const dy = target.y - (box.top + box.height / 2);
  const dist = Math.hypot(dx, dy);
  if (dist < 1) return { x: 0, y: 0 };
  const len = Math.min(dist * fraction, maxPx);
  return { x: Math.round((dx / dist) * len), y: Math.round((dy / dist) * len) };
}

export interface FlipInvert {
  dx: number;
  dy: number;
  sx: number;
  sy: number;
}

/** FLIP: Umkehrung von der neuen Lage (last) zurück zur alten (first), Ursprung oben links. */
export function flipInvert(first: Box, last: Box): FlipInvert | null {
  if (last.width <= 0 || last.height <= 0 || first.width <= 0 || first.height <= 0) return null;
  const inv = {
    dx: first.left - last.left,
    dy: first.top - last.top,
    sx: first.width / last.width,
    sy: first.height / last.height,
  };
  const still = Math.abs(inv.dx) < 0.5 && Math.abs(inv.dy) < 0.5 && Math.abs(inv.sx - 1) < 0.002 && Math.abs(inv.sy - 1) < 0.002;
  return still ? null : inv;
}

export function flipTransform(inv: FlipInvert): string {
  const r = (n: number, d = 2) => Number(n.toFixed(d));
  return `translate(${r(inv.dx)}px, ${r(inv.dy)}px) scale(${r(inv.sx, 4)}, ${r(inv.sy, 4)})`;
}

export function staggerMs(index: number): number {
  return Math.max(0, index) * TIMING_MS.stagger;
}

// -- Ladeanzeigen ------------------------------------------------------------------------------------------------

export type BusyPhase = 'idle' | 'quiet' | 'spinner' | 'long';

/** Unter 100 ms nichts, bis 1 s ein Kreisel, danach Text oder Skelett. */
export function busyPhaseAt(elapsedMs: number): Exclude<BusyPhase, 'idle'> {
  if (elapsedMs < TIMING_MS.loaderQuiet) return 'quiet';
  return elapsedMs < TIMING_MS.loaderLong ? 'spinner' : 'long';
}
