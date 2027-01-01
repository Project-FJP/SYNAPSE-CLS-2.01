import assert from 'node:assert/strict';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import {
  busyPhaseAt,
  cssEase,
  DURATION_MS,
  EASE,
  exitMs,
  flipInvert,
  flipTransform,
  motionConfigMode,
  originToward,
  pose,
  RADIUS_PX,
  REDUCED_MAX_MS,
  resolveReducedMotion,
  slideToward,
  staggerMs,
  TIMING_MS,
  tween,
} from './motion.ts';

const css = readFileSync(new URL('../index.css', import.meta.url), 'utf8');

function cssVar(name: string): string {
  const match = css.match(new RegExp(`--${name}:\\s*([^;]+);`));
  assert.ok(match, `--${name} fehlt in index.css`);
  return match[1].trim();
}

test('Dauern, Kurven und Radien stehen in CSS und TypeScript gleich', () => {
  for (const [token, ms] of Object.entries(DURATION_MS)) assert.equal(cssVar(`duration-${token}`), `${ms}ms`, token);
  assert.equal(cssVar('duration-chart'), `${TIMING_MS.chartDraw}ms`);
  assert.equal(cssVar('ease-out'), cssEase('out'));
  assert.equal(cssVar('ease-in'), cssEase('in'));
  assert.equal(cssVar('ease-in-out'), cssEase('inOut'));
  for (const [token, px] of Object.entries(RADIUS_PX)) assert.equal(cssVar(`radius-${token}`), `${px}px`, token);
});

test('Tabelle: 80/140/200/280 ms und die Kurven aus der Vorgabe', () => {
  assert.deepEqual(DURATION_MS, { instant: 80, fast: 140, base: 200, slow: 280 });
  assert.deepEqual(EASE.out, [0.2, 0, 0, 1]);
  assert.deepEqual(EASE.in, [0.3, 0, 1, 1]);
  assert.deepEqual(EASE.inOut, [0.4, 0, 0.2, 1]);
});

test('Verschwinden ist kürzer als Erscheinen (≈ 70 %)', () => {
  assert.equal(exitMs(DURATION_MS.base), DURATION_MS.fast); // Fenster, Meldungen: 200 → 140
  assert.ok(TIMING_MS.overlayOut < TIMING_MS.overlayIn); // Palette/Dialog: 160 → 100
  assert.ok(TIMING_MS.overlayOut <= exitMs(TIMING_MS.overlayIn));
});

test('Reduziert: nur Überblenden, höchstens 120 ms, ohne Verzögerung, ohne Bewegung und Skalierung', () => {
  for (const ms of [80, 140, 200, 280, 400, 600]) {
    const t = tween(ms, 'out', true, 60);
    assert.ok(t.duration * 1000 <= REDUCED_MAX_MS, `${ms} ms`);
    assert.equal(t.delay, 0);
    assert.equal(t.type, 'tween');
  }
  assert.deepEqual(pose({ opacity: 0, scale: 0.96, y: 8, x: 4 }, true), { opacity: 0 });
  assert.deepEqual(pose({ opacity: 0, scale: 0.96, y: 8 }, false), { opacity: 0, scale: 0.96, y: 8 });
});

test('Keine Federn: jeder Übergang ist ein Tween mit Dauer und Kurve', () => {
  const t = tween(DURATION_MS.slow, 'inOut', false, TIMING_MS.stagger);
  assert.deepEqual(t, { type: 'tween', duration: 0.28, ease: [0.4, 0, 0.2, 1], delay: 0.02 });
});

test('„Animationen reduzieren“: ohne eigene Wahl gilt das System, sonst die Wahl', () => {
  assert.equal(resolveReducedMotion(true, null), true);
  assert.equal(resolveReducedMotion(false, null), false);
  assert.equal(resolveReducedMotion(true, false), false);
  assert.equal(resolveReducedMotion(false, true), true);
  assert.equal(motionConfigMode(null), 'user');
  assert.equal(motionConfigMode(true), 'always');
  assert.equal(motionConfigMode(false), 'never');
});

test('Fenster: Ursprung am nächsten Punkt zum Navigationseintrag, Minimieren gleitet begrenzt dorthin', () => {
  const box = { left: 300, top: 100, width: 600, height: 400 };
  assert.deepEqual(originToward(box, { x: 28, y: 150 }), { x: 0, y: 50 });
  assert.deepEqual(originToward(box, { x: 500, y: 300 }), { x: 200, y: 200 });
  const slide = slideToward(box, { x: 28, y: 150 });
  assert.ok(slide.x < 0, 'nach links zur Seitenleiste');
  assert.ok(Math.hypot(slide.x, slide.y) <= 161, 'höchstens 160 px');
  assert.deepEqual(slideToward(box, { x: 600, y: 300 }), { x: 0, y: 0 });
});

test('FLIP: Umkehrung von neu nach alt, nichts zu tun bei gleicher Lage', () => {
  const first = { left: 100, top: 50, width: 400, height: 300 };
  const last = { left: 8, top: 8, width: 800, height: 600 };
  const inv = flipInvert(first, last);
  assert.deepEqual(inv, { dx: 92, dy: 42, sx: 0.5, sy: 0.5 });
  assert.equal(flipTransform(inv!), 'translate(92px, 42px) scale(0.5, 0.5)');
  assert.equal(flipInvert(first, { ...first }), null);
  assert.equal(flipInvert(first, { ...last, width: 0 }), null);
  assert.equal(staggerMs(0), 0);
  assert.equal(staggerMs(3), 60);
});

test('Ladeanzeigen: unter 100 ms nichts, bis 1 s Kreisel, danach Text', () => {
  assert.equal(busyPhaseAt(0), 'quiet');
  assert.equal(busyPhaseAt(99), 'quiet');
  assert.equal(busyPhaseAt(100), 'spinner');
  assert.equal(busyPhaseAt(999), 'spinner');
  assert.equal(busyPhaseAt(1000), 'long');
});

test('Keine Zahlen-Dauern in den Komponenten (duration-120, delay-60 …)', () => {
  const root = fileURLToPath(new URL('..', import.meta.url));
  const offenders: string[] = [];
  const walk = (dir: string) => {
    for (const name of readdirSync(dir)) {
      const path = join(dir, name);
      if (statSync(path).isDirectory()) walk(path);
      else if (path.endsWith('.tsx')) {
        const text = readFileSync(path, 'utf8');
        for (const m of text.matchAll(/\b(?:duration|delay)-\d+\b|\bduration-\[|\bdelay-\[|\bease-\[/g)) offenders.push(`${path}: ${m[0]}`);
      }
    }
  };
  walk(root);
  assert.deepEqual(offenders, []);
});
