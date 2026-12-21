import { useEffect, useId, useRef, useState } from 'react';
import { HelpCircle } from 'lucide-react';

export interface GlossaryEntry {
  term: string;
  short: string;
  detail: string;
}

export const SYNAPSE_GLOSSARY: GlossaryEntry[] = [
  {
    term: 'SDR',
    short: 'Sparse Distributed Representation',
    detail: 'Binäre, dünn besetzte Bit-Vektoren (z. B. 8.192 Bits, ~2 % aktiv). Ähnliche Begriffe teilen sich überlappende Bits, was fehlertolerante Suche und schnelle Vergleiche ermöglicht.',
  },
  {
    term: 'SDR-Sparsity',
    short: 'Bit-Dichte der Codierung',
    detail: 'Was bewirkt das? Der Anteil aktiver Bits (typisch ~2 %). Niedrige Dichte verhindert Verwechslungen und senkt den Speicherbedarf, zu niedrige Dichte verringert die Fehlertoleranz.',
  },
  {
    term: 'CA3',
    short: 'Hippocampus-Mustervervollständigung',
    detail: 'Assoziatives Gedächtnisnetzwerk, das aus unvollständigen Hinweisen (Partial Cues) die zugehörige gespeicherte Episode wiederherstellt.',
  },
  {
    term: 'CA3-Attraktor',
    short: 'Stabile Abruf-Konvergenz',
    detail: 'Was bewirkt das? Bei verrauschten oder unvollständigen Suchanfragen zieht das CA3-Netz den Zustand iterativ in die nächstgelegene gelernte Erinnerung statt Zufallstreffer zu liefern.',
  },
  {
    term: 'Dentate Gyrus',
    short: 'Musterseparation',
    detail: 'Trennt ähnliche Eingaben frühzeitig in unterschiedliche SDR-Codes, damit sich verwandte Fakten (z. B. Server A vs. Server B) nicht gegenseitig überschreiben.',
  },
  {
    term: 'ACh-Gate',
    short: 'Acetylcholin-Modus-Schalter',
    detail: 'Was bewirkt das? Steuert die Balance zwischen Neuaufnahme (Encoding, hoher ACh-Wert) und Abruf/Stabilisierung bestehenden Wissens (Retrieval, niedriger ACh-Wert).',
  },
  {
    term: 'MarginGuard',
    short: 'Abruf-Sicherheitsabstand',
    detail: 'Was bewirkt das? Prüft, ob der beste Treffer deutlich vor dem zweitbesten liegt. Bei zu kleinem Abstand wird die Antwort als unsicher markiert statt zu raten.',
  },
  {
    term: 'RPE',
    short: 'Reward Prediction Error',
    detail: 'Was bewirkt das? Differenz zwischen erwartetem und tatsächlichem Ergebnis. Hohe Abweichungen markieren wichtige Ereignisse für bevorzugtes Lernen und Schlaf-Replay.',
  },
  {
    term: 'Phasor',
    short: 'Komplexwertige Rollenbindung',
    detail: 'Verknüpft Subjekt, Prädikat und Objekt als Phasenvektoren, damit semantische Beziehungen präzise und speichereffizient abgefragt werden können.',
  },
  {
    term: 'QUBO',
    short: 'Optimierte Schlaf-Auswahl',
    detail: 'Wählt für den Offline-Replay-Zyklus eine vielfältige Mischung aus wichtigen und nicht-redundanten Episoden aus (Quadratic Unconstrained Binary Optimization).',
  },
  {
    term: 'Low-Rank',
    short: 'Matrix-Kompression',
    detail: 'Verdichtet hochdimensionale Projektionsmatrizen in zwei kleinere Faktoren, um RAM-Bedarf und Rechenzeit ohne spürbaren Qualitätsverlust zu senken.',
  },
  {
    term: '4-%-Circuit-Breaker',
    short: 'Pruning-Notbremse',
    detail: 'Was bewirkt das? Verwirft Bereinigungsläufe (Safe Pruning) automatisch und stellt den vorherigen Snapshot wieder her, sobald der Recall-Fehler um mehr als den eingestellten Grenzwert steigt.',
  },
  {
    term: 'TOON',
    short: 'Token-Optimized Output Notation',
    detail: 'Kompaktes Tabellen-Format für Wissens-Exporte an KI-Agenten, das deutlich weniger Tokens als klassisches JSON verbraucht.',
  },
];

export const CANONICAL_PREDICATE_NAMES = [
  'uses_port',
  'has_status',
  'has_version',
  'has_owner',
  'owns',
  'located_in',
  'has_value',
  'has_ip',
  'has_url',
  'uses_env',
  'uses_tech',
  'replaces',
  'depends_on',
  'has_path',
  'references_ticket',
  'causes',
  'resolved_by',
  'mitigates',
  'related_to',
  'no_longer_uses',
] as const;

export function getGlossaryEntry(term: string): GlossaryEntry | undefined {
  const lower = term.toLowerCase();
  return SYNAPSE_GLOSSARY.find((e) => e.term.toLowerCase() === lower);
}

interface TermHintProps {
  term: string;
  explanation?: string;
}

export function TermHint({ term, explanation }: TermHintProps) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const rootRef = useRef<HTMLSpanElement | null>(null);
  const entry = getGlossaryEntry(term);
  const text = explanation ?? entry?.detail ?? term;
  const heading = entry ? `${entry.term} — ${entry.short}` : term;

  useEffect(() => {
    if (!open) return;
    const onDocClick = (ev: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(ev.target as Node)) {
        setOpen(false);
      }
    };
    const onKeyDown = (ev: KeyboardEvent) => {
      if (ev.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', onDocClick);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', onDocClick);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [open]);

  return (
    <span
      ref={rootRef}
      className="relative inline-flex items-center align-middle ml-1"
      onMouseEnter={() => setOpen(true)}
      onMouseLeave={() => setOpen(false)}
    >
      <button
        type="button"
        aria-label={`Erklärung zu ${term}`}
        aria-describedby={open ? id : undefined}
        aria-expanded={open}
        onClick={(e) => {
          e.stopPropagation();
          setOpen((prev) => !prev);
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        className="inline-flex items-center justify-center rounded-full text-on-surface-variant hover:text-primary focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary cursor-pointer"
      >
        <HelpCircle className="w-3.5 h-3.5" aria-hidden="true" />
      </button>
      {open && (
        <span
          id={id}
          role="tooltip"
          className="absolute bottom-full left-1/2 -translate-x-1/2 mb-2 w-64 max-w-[80vw] rounded-[6px] bg-surface-container border border-primary p-2.5 shadow-[0_10px_28px_rgba(0,0,0,0.65)] z-50 text-left pointer-events-none"
        >
          <span className="block text-[11px] font-semibold text-primary mb-0.5 normal-case tracking-normal">
            {heading}
          </span>
          <span className="block text-[11px] font-normal leading-4 text-on-surface normal-case tracking-normal">
            {text}
          </span>
        </span>
      )}
    </span>
  );
}
