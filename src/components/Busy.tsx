import { useEffect, useLayoutEffect, useRef, useState, type ButtonHTMLAttributes, type ReactNode } from 'react';
import { Loader2 } from 'lucide-react';
import { TIMING_MS, type BusyPhase } from '../core/motion';

/**
 * Ladeanzeige nach Dauer: unter 100 ms nichts (quiet), bis 1 s ein Kreisel (spinner), danach Text (long).
 * Schnelle Antworten flackern so nicht; lange bekommen eine Erklärung.
 */
export function useBusyPhase(busy: boolean): BusyPhase {
  const [phase, setPhase] = useState<BusyPhase>(busy ? 'quiet' : 'idle');
  useEffect(() => {
    if (!busy) {
      setPhase('idle');
      return;
    }
    setPhase('quiet');
    const toSpinner = window.setTimeout(() => setPhase('spinner'), TIMING_MS.loaderQuiet);
    const toLong = window.setTimeout(() => setPhase('long'), TIMING_MS.loaderLong);
    return () => {
      window.clearTimeout(toSpinner);
      window.clearTimeout(toLong);
    };
  }, [busy]);
  // Im ersten Rendern nach dem Umschalten hat der Effekt noch nicht gewirkt.
  if (!busy) return 'idle';
  return phase === 'idle' ? 'quiet' : phase;
}

export function Spinner({ className = 'h-3.5 w-3.5' }: { className?: string }) {
  // Reduziert hält CSS die Drehung an (kein Dauerlauf); das Symbol bleibt als Hinweis stehen.
  return <Loader2 className={`${className} shrink-0 animate-spin`} aria-hidden="true" />;
}

interface BusyButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  busy: boolean;
  icon?: ReactNode;
  /** Text ab 1 s, z. B. „Prüfe …“. */
  busyLabel: string;
}

/**
 * Knopf mit Ladeanzeige nach Dauer. Er behält seine Breite: Bis 1 s steht der Kreisel über dem
 * unsichtbaren Text, danach ersetzt der Fortschrittstext die Beschriftung (mindestens alte Breite).
 */
export function BusyButton({ busy, icon, busyLabel, children, className = '', disabled, style, ...rest }: BusyButtonProps) {
  const phase = useBusyPhase(busy);
  const ref = useRef<HTMLButtonElement>(null);
  const [lockedWidth, setLockedWidth] = useState<number | null>(null);

  useLayoutEffect(() => {
    if (busy && ref.current) setLockedWidth((w) => w ?? ref.current?.offsetWidth ?? null);
    if (!busy) setLockedWidth(null);
  }, [busy]);

  return (
    <button
      ref={ref}
      {...rest}
      disabled={disabled || busy}
      aria-busy={busy || undefined}
      style={lockedWidth ? { ...style, minWidth: lockedWidth } : style}
      className={`relative justify-center ${className}`}
    >
      {/* Während des Kreisels nur ausgeblendet, nicht entfernt: Breite und Name für Screenreader bleiben. */}
      <span className={`inline-flex items-center gap-2 ${phase === 'spinner' ? 'opacity-0' : ''}`}>
        {phase === 'long' ? <Spinner /> : icon}
        <span>{phase === 'long' ? busyLabel : children}</span>
      </span>
      {phase === 'spinner' && (
        <span className="absolute inset-0 flex items-center justify-center">
          <Spinner />
        </span>
      )}
    </button>
  );
}

/** Status, der gerade geladen wird: erst nichts, dann ein Kreisel, ab 1 s mit Text. */
export function BusyText({ text }: { text: string }) {
  const phase = useBusyPhase(true);
  if (phase === 'quiet') return <span className="sr-only">{text}</span>;
  return (
    <span className="inline-flex items-center gap-2">
      <Spinner />
      <span className={phase === 'long' ? '' : 'sr-only'}>{text}</span>
    </span>
  );
}
