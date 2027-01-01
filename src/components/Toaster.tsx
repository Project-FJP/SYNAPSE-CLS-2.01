import { AnimatePresence, motion } from 'motion/react';
import { AlertTriangle, CheckCircle2, Info, X, XCircle } from 'lucide-react';
import type { ToastItem } from '../core/shellStatus';
import { DURATION_MS, pose, tween } from '../core/motion';
import { useMotionPrefs } from './MotionPrefs';

const TONE: Record<ToastItem['level'], { icon: typeof Info; box: string; icon_: string }> = {
  info: { icon: Info, box: 'border-outline', icon_: 'text-primary' },
  success: { icon: CheckCircle2, box: 'border-verified', icon_: 'text-verified' },
  warn: { icon: AlertTriangle, box: 'border-probable', icon_: 'text-probable' },
  error: { icon: XCircle, box: 'border-quarantined', icon_: 'text-quarantined' },
};

interface ToasterProps {
  toasts: ToastItem[];
  onDismiss: (id: string) => void;
}

/**
 * Meldungen unten rechts, auf jeder Fenstergröße sichtbar.
 * Erscheinen: y 12 → 0 und einblenden (base). Verschwinden: ausblenden (fast); die übrigen rücken per FLIP nach.
 */
export function Toaster({ toasts, onDismiss }: ToasterProps) {
  const { reduced } = useMotionPrefs();
  return (
    <div
      aria-live="polite"
      aria-relevant="additions"
      className="fixed bottom-4 right-4 z-50 flex w-80 max-w-[calc(100vw-2rem)] flex-col gap-2 pointer-events-none"
    >
      <AnimatePresence initial={false} mode="popLayout">
        {toasts.map((t) => {
          const tone = TONE[t.level];
          const Icon = tone.icon;
          return (
            <motion.div
              key={t.id}
              layout={!reduced}
              layoutDependency={toasts}
              initial={pose({ opacity: 0, y: 12 }, reduced)}
              animate={{ ...pose({ opacity: 1, y: 0 }, reduced), transition: tween(DURATION_MS.base, 'out', reduced) }}
              exit={{ opacity: 0, transition: tween(DURATION_MS.fast, 'in', reduced) }}
              transition={{ layout: tween(DURATION_MS.base, 'inOut', reduced) }}
              role={t.level === 'error' ? 'alert' : 'status'}
              className={`pointer-events-auto flex items-start gap-3 rounded-lg border bg-surface-container px-3 py-2 shadow-2 ${tone.box}`}
            >
              <Icon className={`mt-px h-4 w-4 shrink-0 ${tone.icon_}`} aria-hidden="true" />
              <p className="min-w-0 flex-1 text-label text-on-surface select-text break-words">{t.message}</p>
              <button
                type="button"
                onClick={() => onDismiss(t.id)}
                aria-label="Meldung schließen"
                className="-mr-1 shrink-0 rounded-sm p-1 text-on-surface-variant hover:bg-surface-container-high hover:text-on-surface"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </motion.div>
          );
        })}
      </AnimatePresence>
    </div>
  );
}
