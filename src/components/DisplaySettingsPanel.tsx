import { useEffect, useId, useState } from 'react';
import { Monitor } from 'lucide-react';
import { applyUiScale, readUiScale, UI_SCALE_STEPS } from '../adapters/desktopHabits';
import { getDesktopBridge, isDesktopShell } from '../adapters/shell';
import { useMotionPrefs } from './MotionPrefs';

/** „Darstellung“ in den Einstellungen; wirkt sofort und gilt für alle Fenster der Desktop-App. */
export function DisplaySettingsPanel() {
  const [scale, setScale] = useState<number>(readUiScale);
  // Nur im eigenen Fenster: Im Browser (auch mit ?shell=desktop) regelt der Browser-Zoom die Größe.
  const [canZoom, setCanZoom] = useState(false);
  useEffect(() => {
    if (!isDesktopShell) return;
    let alive = true;
    void getDesktopBridge().then((bridge) => {
      if (alive) setCanZoom(typeof bridge?.set_zoom === 'function');
    });
    return () => {
      alive = false;
    };
  }, []);

  const choose = (value: number) => {
    setScale(value);
    void applyUiScale(value);
  };

  return (
    <section aria-labelledby="display-settings-title" className="flex flex-col gap-3 rounded-lg border border-outline-variant bg-surface-container-low p-4">
      <div className="flex items-center gap-2">
        <Monitor className="h-4 w-4 text-primary" aria-hidden="true" />
        <h3 id="display-settings-title" className="text-title text-on-surface">
          Darstellung
        </h3>
      </div>
      {canZoom && (
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0">
            <p id="ui-scale-label" className="text-body text-on-surface">
              Oberflächengröße
            </p>
            <p className="text-label text-on-surface-variant">Ersetzt den Browser-Zoom; gilt sofort für alle Fenster.</p>
          </div>
          <div
            role="radiogroup"
            aria-labelledby="ui-scale-label"
            className="flex items-center gap-1 rounded-md border border-outline-variant bg-surface p-1"
            onKeyDown={(e) => {
              if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
              e.preventDefault();
              const i = UI_SCALE_STEPS.indexOf(scale as (typeof UI_SCALE_STEPS)[number]);
              const next = UI_SCALE_STEPS[Math.min(UI_SCALE_STEPS.length - 1, Math.max(0, (i < 0 ? 1 : i) + (e.key === 'ArrowRight' ? 1 : -1)))];
              choose(next);
              (e.currentTarget.querySelector(`[data-value="${next}"]`) as HTMLButtonElement | null)?.focus();
            }}
          >
            {UI_SCALE_STEPS.map((step) => {
              const selected = scale === step;
              return (
                <button
                  key={step}
                  type="button"
                  role="radio"
                  aria-checked={selected}
                  tabIndex={selected ? 0 : -1}
                  data-value={step}
                  onClick={() => choose(step)}
                  className={`rounded-sm px-3 py-1 font-mono text-label tabular-nums ${
                    selected ? 'bg-primary text-on-primary' : 'text-on-surface-variant hover:bg-surface-container hover:text-on-surface'
                  }`}
                >
                  {step} %
                </button>
              );
            })}
          </div>
        </div>
      )}
      <ReduceMotionSetting />
    </section>
  );
}

/** Schalter „Animationen reduzieren“: Vorgabe ist die Windows-Einstellung „Animationseffekte“. */
function ReduceMotionSetting() {
  const { reduced, system, setting, setSetting } = useMotionPrefs();
  const labelId = useId();
  const hintId = useId();
  return (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div className="min-w-0">
        <p id={labelId} className="text-body text-on-surface">
          Animationen reduzieren
        </p>
        <p id={hintId} className="text-label text-on-surface-variant">
          {setting === null ? (
            `Folgt Windows („Animationseffekte“ ${system ? 'aus' : 'an'}). Reduziert: nur kurzes Überblenden, keine Bewegung.`
          ) : (
            <>
              Eigene Wahl statt Windows-Einstellung.{' '}
              <button type="button" onClick={() => setSetting(null)} className="text-primary underline-offset-2 hover:underline">
                Wieder der Windows-Einstellung folgen
              </button>
            </>
          )}
        </p>
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={reduced}
        aria-labelledby={labelId}
        aria-describedby={hintId}
        onClick={() => setSetting(!reduced)}
        className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full border transition-colors ${
          reduced ? 'border-primary bg-primary' : 'border-outline bg-surface'
        }`}
      >
        <span
          aria-hidden="true"
          className={`inline-block h-4 w-4 rounded-full shadow-1 ${reduced ? 'translate-x-6 bg-on-primary' : 'translate-x-1 bg-on-surface-variant'} ${
            reduced ? '' : 'transition-transform duration-fast ease-in-out'
          }`}
        />
      </button>
    </div>
  );
}
