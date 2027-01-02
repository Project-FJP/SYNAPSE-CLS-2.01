import React, { useEffect, useMemo, useRef, useState } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import { CornerDownLeft, Search, X } from 'lucide-react';
import { DURATION_MS, pose, TIMING_MS, tween } from '../core/motion';
import { useMotionPrefs } from './MotionPrefs';

export interface CommandPaletteAction {
  id: string;
  label: string;
  description: string;
  category: 'Navigation' | 'Aktionen' | 'Layout' | 'Backend & Diagnose';
  shortcut?: string;
  keywords?: string[];
  icon: React.ComponentType<{ className?: string }>;
  onSelect: () => void;
}

interface CommandPaletteProps {
  open: boolean;
  actions: CommandPaletteAction[];
  onClose: () => void;
}

export function CommandPalette({ open, actions, onClose }: CommandPaletteProps) {
  const { reduced } = useMotionPrefs();
  const [query, setQuery] = useState('');
  const [activeIndex, setActiveIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);
  const prevFocusRef = useRef<HTMLElement | null>(null);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return actions;
    return actions.filter((a) => {
      const hay = `${a.label} ${a.description} ${a.category} ${(a.keywords ?? []).join(' ')}`.toLowerCase();
      return hay.includes(q);
    });
  }, [actions, query]);

  useEffect(() => {
    if (open) {
      prevFocusRef.current = document.activeElement as HTMLElement | null;
      setQuery('');
      setActiveIndex(0);
      window.setTimeout(() => inputRef.current?.focus(), 0);
    } else if (prevFocusRef.current) {
      prevFocusRef.current.focus();
      prevFocusRef.current = null;
    }
  }, [open]);

  useEffect(() => {
    setActiveIndex(0);
  }, [query]);

  useEffect(() => {
    if (!open || !listRef.current) return;
    const item = listRef.current.querySelector<HTMLElement>(`[data-cmd-index="${activeIndex}"]`);
    item?.scrollIntoView({ block: 'nearest' });
  }, [activeIndex, open]);

  function runAction(action: CommandPaletteAction) {
    onClose();
    action.onSelect();
  }

  function handleKeyDown(e: React.KeyboardEvent) {
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      onClose();
      return;
    }
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setActiveIndex((prev) => (filtered.length > 0 ? (prev + 1) % filtered.length : 0));
      return;
    }
    if (e.key === 'ArrowUp') {
      e.preventDefault();
      setActiveIndex((prev) => (filtered.length > 0 ? (prev - 1 + filtered.length) % filtered.length : 0));
      return;
    }
    if (e.key === 'Home') {
      e.preventDefault();
      setActiveIndex(0);
      return;
    }
    if (e.key === 'End') {
      e.preventDefault();
      setActiveIndex(Math.max(0, filtered.length - 1));
      return;
    }
    if (e.key === 'Enter' && filtered[activeIndex]) {
      e.preventDefault();
      runAction(filtered[activeIndex]);
    }
  }

  const grouped = filtered.reduce<Record<string, { action: CommandPaletteAction; index: number }[]>>(
    (acc, action, index) => {
      if (!acc[action.category]) acc[action.category] = [];
      acc[action.category].push({ action, index });
      return acc;
    },
    {}
  );

  // Hintergrund blendet fast ein; das Feld erscheint mit Deckkraft, y −8 → 0 und Skalierung .98 → 1 in 160 ms.
  // Schließen: 100 ms. Statt „return null“ läuft das Verschwinden zu Ende.
  return (
    <AnimatePresence>
      {open && (
        <motion.div
          key="command-palette"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1, transition: tween(DURATION_MS.fast, 'out', reduced) }}
          exit={{ opacity: 0, transition: tween(TIMING_MS.overlayOut, 'in', reduced) }}
          className="fixed inset-0 z-[120] bg-black/65 backdrop-blur-[2px] flex items-start justify-center pt-[10vh] px-4"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) onClose();
          }}
          onKeyDown={handleKeyDown}
        >
          <motion.div
            role="dialog"
            aria-modal="true"
            aria-label="Befehlspalette"
            style={{ transformOrigin: 'top center' }}
            initial={pose({ opacity: 0, y: -8, scale: 0.98 }, reduced)}
            animate={{ ...pose({ opacity: 1, y: 0, scale: 1 }, reduced), transition: tween(TIMING_MS.overlayIn, 'out', reduced) }}
            exit={{ ...pose({ opacity: 0, scale: 0.98 }, reduced), transition: tween(TIMING_MS.overlayOut, 'in', reduced) }}
            className="w-full max-w-xl rounded-lg bg-surface-container border border-outline shadow-3 overflow-hidden flex flex-col max-h-[74vh]"
          >
            {/* Search Header */}
            <div className="flex items-center gap-3 px-4 py-2 border-b border-outline-variant bg-surface-container-low">
              <Search className="w-4 h-4 text-primary shrink-0" aria-hidden="true" />
              <input
                ref={inputRef}
                type="text"
                role="combobox"
                aria-expanded="true"
                aria-controls="command-palette-listbox"
                aria-activedescendant={filtered[activeIndex] ? `cmd-opt-${filtered[activeIndex].id}` : undefined}
                aria-label="Befehl suchen"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Befehl, Fenster oder Aktion suchen..."
                className="flex-1 bg-transparent text-label text-on-surface placeholder:text-on-surface-variant focus:outline-none"
              />
              {query && (
                <button
                  type="button"
                  onClick={() => setQuery('')}
                  aria-label="Suche leeren"
                  className="p-1 rounded-sm text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high"
                >
                  <X className="w-3.5 h-3.5" aria-hidden="true" />
                </button>
              )}
              <kbd className="hidden sm:inline-flex px-2 py-1 rounded-sm bg-surface border border-outline-variant font-mono text-caption text-on-surface-variant">
                ESC
              </kbd>
            </div>

            {/* Action List */}
            <div
              ref={listRef}
              id="command-palette-listbox"
              role="listbox"
              aria-label="Verfügbare Befehle"
              className="overflow-y-auto p-2 flex flex-col gap-2"
            >
              {filtered.length === 0 ? (
                <div className="py-8 px-4 text-center flex flex-col items-center gap-2">
                  <p className="text-label text-on-surface-variant">
                    Kein Befehl für „{query}“ gefunden.
                  </p>
                  <button
                    type="button"
                    onClick={() => setQuery('')}
                    className="px-3 py-1 rounded-md bg-surface border border-outline-variant text-label text-primary hover:border-primary"
                  >
                    Suche zurücksetzen
                  </button>
                </div>
              ) : (
                Object.entries(grouped).map(([category, items]) => (
                  <div key={category} className="flex flex-col gap-1">
                    <div className="px-3 py-1 text-caption font-mono uppercase tracking-wider text-on-surface-variant">
                      {category}
                    </div>
                    {items.map(({ action, index }) => {
                      const Icon = action.icon;
                      const isActive = index === activeIndex;
                      return (
                        <button
                          key={action.id}
                          id={`cmd-opt-${action.id}`}
                          data-cmd-index={index}
                          type="button"
                          role="option"
                          aria-selected={isActive}
                          onMouseEnter={() => setActiveIndex(index)}
                          onClick={() => runAction(action)}
                          className={`w-full text-left px-3 py-2 rounded-md flex items-center justify-between gap-3 ${
                            isActive
                              ? 'bg-primary-container border border-primary text-on-primary-container'
                              : 'border border-transparent text-on-surface hover:bg-surface-container-high'
                          }`}
                        >
                          <div className="flex items-center gap-3 min-w-0">
                            <Icon
                              className={`w-4 h-4 shrink-0 ${isActive ? 'text-primary' : 'text-on-surface-variant'}`}
                              aria-hidden="true"
                            />
                            <div className="flex flex-col min-w-0">
                              <span className="text-label font-medium truncate">{action.label}</span>
                              <span className="text-label text-on-surface-variant truncate">
                                {action.description}
                              </span>
                            </div>
                          </div>

                          <div className="flex items-center gap-2 shrink-0">
                            {action.shortcut && (
                              <kbd className="px-2 py-1 rounded-sm bg-surface border border-outline-variant font-mono text-caption text-on-surface-variant whitespace-nowrap">
                                {action.shortcut}
                              </kbd>
                            )}
                            {isActive && <CornerDownLeft className="w-3.5 h-3.5 text-primary" aria-hidden="true" />}
                          </div>
                        </button>
                      );
                    })}
                  </div>
                ))
              )}
            </div>

            {/* Footer Hint */}
            <div className="px-4 py-2 border-t border-outline-variant bg-surface-container-low flex items-center justify-between text-caption font-mono text-on-surface-variant">
              <span>↑↓ navigieren · Enter ausführen · Esc schließen</span>
              <span>{filtered.length} Befehle</span>
            </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
