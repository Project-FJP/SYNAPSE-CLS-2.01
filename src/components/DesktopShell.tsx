import React, { useEffect, useId, useRef, useState } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import {
  Activity,
  AppWindow,
  Bell,
  Check,
  ChevronDown,
  Cpu,
  Layers,
  LayoutGrid,
  LifeBuoy,
  PanelLeftClose,
  PanelLeftOpen,
  PanelTop,
  Plug,
  Network,
  PlusSquare,
  Search,
  Settings,
  Terminal,
} from 'lucide-react';
import { HOST_ADAPTERS } from '../adapters/platformAdapter';
import { isDesktopShell } from '../adapters/shell';
import { AREA_ORDER, WINDOW_SHORT_LABELS } from '../core/windowLabels';
import type { AppNotificationItem, DesktopWindowState, HostAdapterMode, WindowKind } from '../core/types';
import { Toaster } from './Toaster';
import { summarizeConnection, type ConnectionState, type ToastItem } from '../core/shellStatus';
import { DURATION_MS, exitMs, pose, RADIUS_PX, TIMING_MS, tween } from '../core/motion';
import { useMotionPrefs } from './MotionPrefs';

interface DesktopShellProps {
  windows: DesktopWindowState[];
  activeWindowId: string | null;
  layoutMode: 'focus' | 'desktop';
  adapterMode: HostAdapterMode;
  osHealthStatus: 'ok' | 'degraded' | 'offline';
  pythonConnected: boolean;
  /** Verbindung wird gerade hergestellt: einziger Fall, in dem der Statuspunkt pulsiert. */
  pythonConnecting?: boolean;
  activeProcessCount: number;
  notifications: AppNotificationItem[];
  showNotifications: boolean;
  sidebarCollapsed: boolean;
  /** Zu schmales Fenster: Die Seitenleiste bleibt eingeklappt, der Umschalter entfällt. */
  sidebarLocked?: boolean;
  onToggleSidebar: () => void;
  /** Fokus-Ansicht oder gestapelte Fenster auf schmaler Fläche: Der Arbeitsbereich scrollt. */
  scrollable: boolean;
  onToggleNotifications: () => void;
  onClearNotifications: () => void;
  onChangeLayoutMode: (mode: 'focus' | 'desktop') => void;
  onOpenCommandPalette: () => void;
  onOpenWindow: (windowId: string) => void;
  onTileWindows: () => void;
  onCascadeWindows: () => void;
  onNewHermesWindow: () => void;
  onDesktopContextMenu: (e: React.MouseEvent) => void;
  toasts: ToastItem[];
  onDismissToast: (id: string) => void;
  notificationButtonRef?: React.RefObject<HTMLButtonElement | null>;
  children: React.ReactNode;
}

const WINDOW_ICON: Record<WindowKind, React.ComponentType<{ className?: string }>> = {
  main: Cpu,
  dashboard: Activity,
  sessions: Network,
  logs: Terminal,
  settings: Settings,
  integrations: Plug,
  diagnostics: LifeBuoy,
  detached_session: Layers,
};

const DOT_TONE: Record<ConnectionState, string> = {
  connected: 'bg-verified',
  limited: 'bg-probable',
  // Pulsiert nur hier; reduziert hält CSS die Daueranimation an.
  connecting: 'bg-primary animate-pulse',
  disconnected: 'bg-quarantined',
};

function StatusDot({ state, label, detail }: { state: ConnectionState; label: string; detail: string }) {
  const tipId = useId();
  return (
    <span className="group relative inline-flex">
      <span
        role="status"
        tabIndex={0}
        aria-describedby={tipId}
        data-testid="connection-status"
        data-state={state}
        className="flex h-6 w-6 items-center justify-center rounded-full outline-none focus-visible:ring-2 focus-visible:ring-primary"
      >
        <span className={`h-2.5 w-2.5 rounded-full ${DOT_TONE[state]}`} aria-hidden="true" />
        <span className="sr-only">{label}</span>
      </span>
      <span
        id={tipId}
        role="tooltip"
        className="invisible absolute left-0 top-full z-50 mt-2 w-72 rounded-lg border border-outline bg-surface-container p-3 shadow-2 opacity-0 transition-[opacity,visibility] duration-fast group-hover:visible group-hover:opacity-100 group-focus-within:visible group-focus-within:opacity-100"
      >
        <span className="block text-label font-semibold text-on-surface">{label}</span>
        <span className="mt-1 block text-label text-on-surface-variant">{detail}</span>
      </span>
    </span>
  );
}

interface ViewMenuProps {
  layoutMode: 'focus' | 'desktop';
  sidebarCollapsed: boolean;
  sidebarLocked: boolean;
  newWindowShortcut: string;
  onChangeLayoutMode: (mode: 'focus' | 'desktop') => void;
  onTileWindows: () => void;
  onCascadeWindows: () => void;
  onNewHermesWindow: () => void;
  onToggleSidebar: () => void;
}

/** Menü „Ansicht“: Fokus/Fenster, Kacheln, Kaskade, neues Sitzungsfenster, Seitenleiste. */
function ViewMenu(props: ViewMenuProps) {
  const { reduced } = useMotionPrefs();
  const [open, setOpen] = useState(false);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const menuId = useId();
  const windowsMode = props.layoutMode === 'desktop';

  const close = (returnFocus: boolean) => {
    setOpen(false);
    if (returnFocus) buttonRef.current?.focus();
  };

  useEffect(() => {
    if (!open) return;
    const first = menuRef.current?.querySelector<HTMLButtonElement>('[role^="menuitem"]:not(:disabled)');
    first?.focus();
    const onPointer = (e: PointerEvent) => {
      const target = e.target as Node;
      if (!menuRef.current?.contains(target) && !buttonRef.current?.contains(target)) setOpen(false);
    };
    window.addEventListener('pointerdown', onPointer);
    return () => window.removeEventListener('pointerdown', onPointer);
  }, [open]);

  const onMenuKeyDown = (e: React.KeyboardEvent) => {
    const items = Array.from(
      menuRef.current?.querySelectorAll<HTMLButtonElement>('[role^="menuitem"]:not(:disabled)') ?? []
    );
    const index = items.indexOf(document.activeElement as HTMLButtonElement);
    if (e.key === 'Escape') {
      e.preventDefault();
      close(true);
    } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const step = e.key === 'ArrowDown' ? 1 : -1;
      items[(index + step + items.length) % items.length]?.focus();
    } else if (e.key === 'Home' || e.key === 'End') {
      e.preventDefault();
      items[e.key === 'Home' ? 0 : items.length - 1]?.focus();
    } else if (e.key === 'Tab') {
      setOpen(false);
    }
  };

  const run = (action: () => void) => () => {
    close(true);
    action();
  };

  const itemClass =
    'flex w-full items-center gap-3 rounded-md px-3 py-2 text-left text-body text-on-surface hover:bg-surface-container-high focus:bg-surface-container-high focus:outline-none disabled:text-on-surface-variant disabled:opacity-60 disabled:hover:bg-transparent';

  return (
    <div className="relative">
      <button
        ref={buttonRef}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        onClick={() => setOpen((v) => !v)}
        onKeyDown={(e) => {
          if (e.key === 'ArrowDown' && !open) {
            e.preventDefault();
            setOpen(true);
          }
        }}
        className="inline-flex h-8 items-center gap-2 rounded-md px-3 text-label text-on-surface hover:bg-surface-container-high aria-expanded:bg-surface-container-high"
      >
        Ansicht
        <ChevronDown className="h-3.5 w-3.5 text-on-surface-variant" aria-hidden="true" />
      </button>
      <AnimatePresence>
      {open && (
        <motion.div
          ref={menuRef}
          id={menuId}
          role="menu"
          aria-label="Ansicht"
          onKeyDown={onMenuKeyDown}
          style={{ transformOrigin: 'top right' }}
          {...popoverMotion(reduced)}
          className="absolute right-0 top-full z-50 mt-2 w-72 rounded-lg border border-outline bg-surface-container p-1 shadow-2"
        >
          <button
            type="button"
            role="menuitemradio"
            aria-checked={!windowsMode}
            onClick={run(() => props.onChangeLayoutMode('focus'))}
            className={itemClass}
          >
            <PanelTop className="h-4 w-4 text-on-surface-variant" aria-hidden="true" />
            <span className="flex-1">Fokus</span>
            {!windowsMode && <Check className="h-4 w-4 text-primary" aria-hidden="true" />}
          </button>
          <button
            type="button"
            role="menuitemradio"
            aria-checked={windowsMode}
            onClick={run(() => props.onChangeLayoutMode('desktop'))}
            className={itemClass}
          >
            <AppWindow className="h-4 w-4 text-on-surface-variant" aria-hidden="true" />
            <span className="flex-1">Fenster</span>
            {windowsMode && <Check className="h-4 w-4 text-primary" aria-hidden="true" />}
          </button>
          <div role="separator" className="my-1 h-px bg-outline-variant" />
          <button type="button" role="menuitem" disabled={!windowsMode} onClick={run(props.onTileWindows)} className={itemClass}>
            <LayoutGrid className="h-4 w-4 text-on-surface-variant" aria-hidden="true" />
            <span className="flex-1">Kacheln</span>
          </button>
          <button
            type="button"
            role="menuitem"
            disabled={!windowsMode}
            onClick={run(props.onCascadeWindows)}
            className={itemClass}
          >
            <Layers className="h-4 w-4 text-on-surface-variant" aria-hidden="true" />
            <span className="flex-1">Kaskade</span>
          </button>
          <div role="separator" className="my-1 h-px bg-outline-variant" />
          <button type="button" role="menuitem" onClick={run(props.onNewHermesWindow)} className={itemClass}>
            <PlusSquare className="h-4 w-4 text-on-surface-variant" aria-hidden="true" />
            <span className="flex-1">Neues Sitzungsfenster</span>
            <kbd className="font-mono text-caption text-on-surface-variant">{props.newWindowShortcut.replace(/ /g, '')}</kbd>
          </button>
          <button
            type="button"
            role="menuitem"
            disabled={props.sidebarLocked}
            onClick={run(props.onToggleSidebar)}
            className={itemClass}
          >
            {props.sidebarCollapsed ? (
              <PanelLeftOpen className="h-4 w-4 text-on-surface-variant" aria-hidden="true" />
            ) : (
              <PanelLeftClose className="h-4 w-4 text-on-surface-variant" aria-hidden="true" />
            )}
            <span className="flex-1">{props.sidebarCollapsed ? 'Seitenleiste ausklappen' : 'Seitenleiste einklappen'}</span>
          </button>
        </motion.div>
      )}
      </AnimatePresence>
    </div>
  );
}

/** Popover und Menüs: Deckkraft, y −4 → 0, fast, aus der Ecke oben rechts; verschwinden fast. */
function popoverMotion(reduced: boolean) {
  return {
    initial: pose({ opacity: 0, y: -4, scale: 0.98 }, reduced),
    animate: { ...pose({ opacity: 1, y: 0, scale: 1 }, reduced), transition: tween(DURATION_MS.fast, 'out', reduced) },
    exit: { opacity: 0, transition: tween(DURATION_MS.fast, 'in', reduced) },
  };
}

export function DesktopShell({
  windows,
  activeWindowId,
  layoutMode,
  adapterMode,
  osHealthStatus,
  pythonConnected,
  pythonConnecting = false,
  activeProcessCount,
  notifications,
  showNotifications,
  sidebarCollapsed,
  sidebarLocked = false,
  onToggleSidebar,
  scrollable,
  onToggleNotifications,
  onClearNotifications,
  onChangeLayoutMode,
  onOpenCommandPalette,
  onOpenWindow,
  onTileWindows,
  onCascadeWindows,
  onNewHermesWindow,
  onDesktopContextMenu,
  toasts,
  onDismissToast,
  notificationButtonRef,
  children,
}: DesktopShellProps) {
  const adapter = HOST_ADAPTERS[adapterMode];
  const { reduced } = useMotionPrefs();
  const connection = summarizeConnection(pythonConnected, osHealthStatus, activeProcessCount, isDesktopShell, pythonConnecting);
  const areas = AREA_ORDER.map((id) => windows.find((w) => w.id === id)).filter(
    (w): w is DesktopWindowState => Boolean(w)
  );
  const sessionWindows = windows.filter((w) => w.kind === 'detached_session');

  // Seitenleiste: Breite per FLIP (motion layout, nur transform), slow. Symbole stehen in beiden Zuständen
  // an derselben Stelle (px-3), Beschriftungen bleiben im DOM (Namen für Screenreader) und blenden nur.
  // Reduziert: gar keine Layout-Animation. Sonst zeigt motion ein Bild lang die alte Breite, bevor sie springt.
  const lay = !reduced;
  const layPos = reduced ? false : ('position' as const);
  const sideLayout = { layout: tween(DURATION_MS.slow, 'inOut', reduced) };
  const sideLabel = {
    ...sideLayout,
    opacity: sidebarCollapsed
      ? tween(exitMs(DURATION_MS.slow), 'in', reduced)
      : tween(DURATION_MS.slow, 'out', reduced, TIMING_MS.sidebarLabelDelay),
  };
  const labelMotion = {
    layout: layPos,
    layoutDependency: sidebarCollapsed,
    initial: false as const,
    animate: { opacity: sidebarCollapsed ? 0 : 1 },
    transition: sideLabel,
  };

  const navItem = (win: DesktopWindowState, shortcut: number | null) => {
    const Icon = WINDOW_ICON[win.kind];
    const label = WINDOW_SHORT_LABELS[win.id] ?? win.title;
    const isCurrent =
      layoutMode === 'focus' ? win.id === activeWindowId : win.id === activeWindowId && win.isOpen && !win.isMinimized;
    const openInDesktop = layoutMode === 'desktop' && win.isOpen;
    const hint = shortcut ? `${label} (Alt+${shortcut})` : label;
    return (
      <li key={win.id}>
        <motion.button
          layout={lay}
          layoutDependency={sidebarCollapsed}
          transition={sideLayout}
          style={{ borderRadius: RADIUS_PX.md }}
          type="button"
          data-nav-window={win.id}
          onClick={() => onOpenWindow(win.id)}
          aria-current={isCurrent ? 'page' : undefined}
          title={hint}
          aria-keyshortcuts={shortcut ? `Alt+${shortcut}` : undefined}
          className={`relative flex h-9 w-full items-center gap-3 overflow-hidden px-3 text-body transition-colors ${
            isCurrent
              ? 'bg-primary-container text-on-primary-container font-medium'
              : 'text-on-surface-variant hover:bg-surface-container-high hover:text-on-surface'
          }`}
        >
          {isCurrent && (
            <motion.span
              layout={lay}
              layoutDependency={sidebarCollapsed}
              transition={sideLayout}
              className="absolute left-0 top-2 bottom-2 w-1 rounded-sm bg-primary"
              aria-hidden="true"
            />
          )}
          {/* Offen/minimiert als Abzeichen an der Symbolecke: kostet keine Breite, die Beschriftung bleibt ganz. */}
          <motion.span layout={layPos} layoutDependency={sidebarCollapsed} transition={sideLayout} className="relative shrink-0">
            <Icon className="h-4 w-4" aria-hidden="true" />
            {openInDesktop && (
              <span
                className={`absolute -right-1 -top-1 h-1.5 w-1.5 rounded-full ring-2 ${
                  win.isMinimized ? 'bg-on-surface-variant' : 'bg-primary'
                } ${isCurrent ? 'ring-primary-container' : 'ring-surface-container-low'}`}
                aria-hidden="true"
              />
            )}
          </motion.span>
          {/* Der Name kommt in beiden Zuständen aus dem Inhalt, damit "offen"/"minimiert" mit vorgelesen wird. */}
          <motion.span {...labelMotion} className="min-w-0 flex-1 truncate text-left">
            {label}
          </motion.span>
          {openInDesktop && <span className="sr-only">{win.isMinimized ? ', minimiert' : ', offen'}</span>}
        </motion.button>
      </li>
    );
  };

  return (
    <div className="h-screen w-screen flex flex-col bg-surface text-on-surface overflow-hidden">
      <header className="h-12 shrink-0 px-3 bg-surface-container-low border-b border-outline-variant flex items-center justify-between gap-3 z-40 select-none">
        <div className="flex min-w-0 items-center gap-2">
          <div className="w-7 h-7 shrink-0 rounded-md bg-primary-container border border-primary flex items-center justify-center">
            <Cpu className="w-4 h-4 text-primary" aria-hidden="true" />
          </div>
          <span className="text-body font-semibold tracking-tight text-on-surface whitespace-nowrap">SYNAPSE-CLS</span>
          <StatusDot {...connection} />
        </div>

        <div className="flex shrink-0 items-center gap-1">
          <ViewMenu
            layoutMode={layoutMode}
            sidebarCollapsed={sidebarCollapsed}
            sidebarLocked={sidebarLocked}
            newWindowShortcut={adapter.newWindowShortcut}
            onChangeLayoutMode={onChangeLayoutMode}
            onTileWindows={onTileWindows}
            onCascadeWindows={onCascadeWindows}
            onNewHermesWindow={onNewHermesWindow}
            onToggleSidebar={onToggleSidebar}
          />

          <button
            type="button"
            onClick={onOpenCommandPalette}
            aria-label="Befehle suchen (Strg+K)"
            title="Befehle suchen (Strg+K)"
            className="ml-1 inline-flex h-8 w-60 items-center gap-2 rounded-md border border-outline-variant bg-surface px-3 text-label text-on-surface-variant hover:border-outline hover:text-on-surface"
          >
            <Search className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
            <span className="min-w-0 flex-1 truncate whitespace-nowrap text-left">Befehle suchen …</span>
            <kbd className="rounded-sm border border-outline-variant bg-surface-container px-1 font-mono text-caption text-on-surface-variant">
              Strg K
            </kbd>
          </button>

          <div className="relative">
            <button
              ref={notificationButtonRef}
              type="button"
              onClick={onToggleNotifications}
              aria-label={`Benachrichtigungen (${notifications.length})`}
              aria-expanded={showNotifications}
              className="relative flex h-8 w-8 items-center justify-center rounded-md text-on-surface-variant hover:bg-surface-container-high hover:text-on-surface"
            >
              <Bell className="w-4 h-4" aria-hidden="true" />
              {notifications.length > 0 && (
                <span className="absolute right-1 top-1 h-2 w-2 rounded-full bg-primary" aria-hidden="true" />
              )}
            </button>

            <AnimatePresence>
            {showNotifications && (
              <motion.div
                role="region"
                aria-label="Benachrichtigungen"
                style={{ transformOrigin: 'top right' }}
                {...popoverMotion(reduced)}
                className="absolute right-0 mt-2 w-80 max-h-96 overflow-y-auto rounded-lg bg-surface-container border border-outline shadow-2 p-3 flex flex-col gap-2 z-50 select-text"
              >
                <div className="flex items-center justify-between pb-2 border-b border-outline-variant">
                  <span className="text-label font-semibold text-on-surface">Benachrichtigungen ({notifications.length})</span>
                  {notifications.length > 0 && (
                    <button type="button" onClick={onClearNotifications} className="text-label text-primary hover:underline">
                      Leeren
                    </button>
                  )}
                </div>
                {notifications.length === 0 ? (
                  <p className="text-label text-on-surface-variant py-3 text-center">Keine aktuellen Meldungen.</p>
                ) : (
                  notifications.slice(0, 12).map((n) => (
                    <div key={n.id} className="p-2 rounded-md bg-surface border border-outline-variant flex flex-col gap-1">
                      <div className="flex items-center justify-between gap-2">
                        <span
                          className={`text-label font-medium ${
                            n.level === 'error'
                              ? 'text-quarantined'
                              : n.level === 'warn'
                                ? 'text-probable'
                                : n.level === 'success'
                                  ? 'text-verified'
                                  : 'text-primary'
                          }`}
                        >
                          {n.title}
                        </span>
                        <span className="font-mono text-caption text-on-surface-variant tabular-nums">
                          {n.timestamp.slice(11, 19)}
                        </span>
                      </div>
                      {n.detail && <p className="text-label text-on-surface-variant">{n.detail}</p>}
                    </div>
                  ))
                )}
              </motion.div>
            )}
            </AnimatePresence>
          </div>
        </div>
      </header>

      <div className="flex min-h-0 flex-1">
        <motion.nav
          layout={lay}
          layoutDependency={sidebarCollapsed}
          transition={sideLayout}
          aria-label={layoutMode === 'focus' ? 'Bereiche' : 'Fenster'}
          className={`relative flex shrink-0 flex-col overflow-hidden bg-surface-container-low select-none ${
            sidebarCollapsed ? 'w-14' : 'w-55'
          }`}
        >
          {/* Rand als eigene Linie: Sie wandert mit der Kante und bleibt beim Skalieren 1 px breit. */}
          <motion.div
            layout={lay}
            layoutDependency={sidebarCollapsed}
            transition={sideLayout}
            aria-hidden="true"
            className="pointer-events-none absolute inset-y-0 right-0 w-px bg-outline-variant"
          />
          {/* Nummer aus AREA_ORDER wie bei Alt+1 … Alt+7, auch wenn ohne OS-Bridge „Log & Terminal“ fehlt. */}
          <ul className="flex flex-col gap-1 p-2">
            {areas.map((win) => navItem(win, (AREA_ORDER as readonly string[]).indexOf(win.id) + 1))}
          </ul>
          {sessionWindows.length > 0 && (
            <>
              {/* Überschrift und Trennlinie teilen sich den Platz: Die Liste darunter springt beim Umschalten nicht. */}
              <div className="relative px-4 pt-3 pb-1">
                <motion.p {...labelMotion} className="whitespace-nowrap text-caption font-medium uppercase tracking-wide text-on-surface-variant">
                  Sitzungsfenster
                </motion.p>
                <motion.div
                  layout={lay}
                  layoutDependency={sidebarCollapsed}
                  initial={false}
                  animate={{ opacity: sidebarCollapsed ? 1 : 0 }}
                  transition={sideLabel}
                  aria-hidden="true"
                  className="absolute inset-x-3 top-1/2 h-px bg-outline-variant"
                />
              </div>
              <motion.ul layoutScroll className="flex min-h-0 flex-col gap-1 overflow-y-auto px-2 pb-2">
                {sessionWindows.map((win) => navItem(win, null))}
              </motion.ul>
            </>
          )}
          <div className={`mt-auto border-t border-outline-variant p-2 ${sidebarLocked ? 'hidden' : ''}`}>
            <motion.button
              layout={lay}
              layoutDependency={sidebarCollapsed}
              transition={sideLayout}
              style={{ borderRadius: RADIUS_PX.md }}
              type="button"
              onClick={onToggleSidebar}
              aria-label={sidebarCollapsed ? 'Seitenleiste ausklappen' : 'Seitenleiste einklappen'}
              title={sidebarCollapsed ? 'Seitenleiste ausklappen' : 'Seitenleiste einklappen'}
              aria-expanded={!sidebarCollapsed}
              className="flex h-9 w-full items-center gap-3 overflow-hidden px-3 text-label text-on-surface-variant transition-colors hover:bg-surface-container-high hover:text-on-surface"
            >
              <motion.span layout={layPos} layoutDependency={sidebarCollapsed} transition={sideLayout} className="shrink-0">
                {sidebarCollapsed ? (
                  <PanelLeftOpen className="h-4 w-4" aria-hidden="true" />
                ) : (
                  <PanelLeftClose className="h-4 w-4" aria-hidden="true" />
                )}
              </motion.span>
              <motion.span {...labelMotion} aria-hidden="true" className="whitespace-nowrap">
                Einklappen
              </motion.span>
            </motion.button>
          </div>
        </motion.nav>

        {/* Arbeitsfläche gleitet mit der Kante der Seitenleiste (nur Lage, Größe sofort).
            isolate: Die Stapelhöhe der Fenster wächst mit jedem Fokus (gespeichert, schnell über 100) und bleibt
            so in der Fläche – Menüs, Meldungen und die Befehlspalette liegen immer darüber, auch während der Bewegung. */}
        <motion.main
          layout={layPos}
          layoutDependency={sidebarCollapsed}
          transition={sideLayout}
          onContextMenu={layoutMode === 'desktop' ? onDesktopContextMenu : undefined}
          className={`relative isolate min-w-0 flex-1 min-h-0 select-text ${
            scrollable ? 'overflow-y-auto p-4' : 'overflow-hidden'
          }`}
        >
          {children}
        </motion.main>
      </div>

      <Toaster toasts={toasts} onDismiss={onDismissToast} />
    </div>
  );
}
