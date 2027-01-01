import { useEffect, useState } from 'react';
import { Monitor } from 'lucide-react';
import { applyUiScale, readUiScale, UI_SCALE_STEPS } from '../adapters/desktopHabits';
import { getDesktopBridge, isDesktopShell } from '../adapters/shell';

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
  if (!canZoom) return null;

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
    </section>
  );
}
