import React from 'react';
import {
  Activity,
  AppWindow,
  Bell,
  Cpu,
  Layers,
  LayoutGrid,
  LifeBuoy,
  Plug,
  Network,
  PanelTop,
  PlusSquare,
  Search,
  Settings,
  Terminal,
} from 'lucide-react';
import { HOST_ADAPTERS } from '../adapters/platformAdapter';
import type {
  AppNotificationItem,
  DesktopWindowState,
  HostAdapterMode,
  WindowKind,
} from '../core/types';

interface DesktopShellProps {
  windows: DesktopWindowState[];
  activeWindowId: string | null;
  layoutMode: 'focus' | 'desktop';
  adapterMode: HostAdapterMode;
  osHealthStatus: 'ok' | 'degraded' | 'offline';
  pythonConnected: boolean;
  activeProcessCount: number;
  notifications: AppNotificationItem[];
  showNotifications: boolean;
  onToggleNotifications: () => void;
  onClearNotifications: () => void;
  onChangeAdapter: (mode: HostAdapterMode) => void;
  onChangeLayoutMode: (mode: 'focus' | 'desktop') => void;
  onOpenCommandPalette: () => void;
  onOpenWindow: (windowId: string) => void;
  onTileWindows: () => void;
  onCascadeWindows: () => void;
  onNewHermesWindow: () => void;
  onDesktopContextMenu: (e: React.MouseEvent) => void;
  toastMessage: string | null;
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

const SHORT_LABELS: Record<string, string> = {
  main: 'Hauptfenster',
  dashboard: 'Dashboard',
  sessions: 'Sitzungen & Agenten',
  logs: 'Log & Terminal',
  settings: 'Einstellungen',
  integrations: 'Integrationen',
  diagnostics: 'Hilfe & Diagnose',
};

export function DesktopShell({
  windows,
  activeWindowId,
  layoutMode,
  adapterMode,
  osHealthStatus,
  pythonConnected,
  activeProcessCount,
  notifications,
  showNotifications,
  onToggleNotifications,
  onClearNotifications,
  onChangeAdapter,
  onChangeLayoutMode,
  onOpenCommandPalette,
  onOpenWindow,
  onTileWindows,
  onCascadeWindows,
  onNewHermesWindow,
  onDesktopContextMenu,
  toastMessage,
  notificationButtonRef,
  children,
}: DesktopShellProps) {
  const adapter = HOST_ADAPTERS[adapterMode];

  const healthBadgeText =
    osHealthStatus === 'ok'
      ? pythonConnected
        ? `System OK · OS-Bridge & Python aktiv · ${activeProcessCount} Prozesse`
        : `System OK · OS-Bridge aktiv · ${activeProcessCount} Prozesse`
      : osHealthStatus === 'degraded'
        ? 'System eingeschränkt · Rechte prüfen'
        : 'OS-Bridge offline · Browser-Modus';

  const healthTone =
    osHealthStatus === 'ok'
      ? 'bg-verified-container border-verified text-on-verified-container'
      : osHealthStatus === 'degraded'
        ? 'bg-probable-container border-probable text-on-probable-container'
        : 'bg-quarantined-container border-quarantined text-on-quarantined-container';

  return (
    <div className="h-screen w-screen flex flex-col bg-surface text-on-surface overflow-hidden">
      {/* Single-Row Top Bar Contract */}
      <header className="px-4 py-2 bg-surface-container-low border-b border-outline-variant flex flex-wrap lg:flex-nowrap items-center justify-between gap-3 shrink-0 z-40">
        {/* Zone 1: Brand + Live Connection & Health Status */}
        <div className="flex items-center gap-2.5 min-w-0 shrink-0">
          <div className="flex items-center gap-2 shrink-0">
            <div className="w-7 h-7 rounded-[6px] bg-primary-container border border-primary flex items-center justify-center shrink-0">
              <Cpu className="w-4 h-4 text-primary" aria-hidden="true" />
            </div>
            <span className="text-[13px] font-semibold tracking-tight text-on-surface whitespace-nowrap">
              SYNAPSE-CLS Observatory
            </span>
          </div>

          <span
            role="status"
            data-testid="data-mode-badge"
            className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-[6px] border font-mono text-[11px] font-semibold whitespace-nowrap ${
              pythonConnected
                ? 'bg-verified-container border-verified text-on-verified-container'
                : 'bg-probable-container border-probable text-on-probable-container'
            }`}
            title={
              pythonConnected
                ? 'Verbunden mit dem lokalen Python-Backend (persistente SQLite-WAL-Datenbank).'
                : 'Beispieldaten im Browser-Speicher. Verbinde eine Python-API für persistente Live-Daten.'
            }
          >
            <span
              className={`w-1.5 h-1.5 rounded-full shrink-0 ${pythonConnected ? 'bg-verified' : 'bg-probable'}`}
              aria-hidden="true"
            />
            {pythonConnected ? 'LIVE PYTHON-API (SQLite-WAL)' : 'Demo / Mock-Modus (Offline)'}
          </span>

          <span
            role="status"
            data-testid="system-health-badge"
            className={`hidden xl:inline-flex items-center gap-1.5 px-2 py-1 rounded-[6px] border font-mono text-[11px] tabular-nums whitespace-nowrap ${healthTone}`}
          >
            <span
              className={`w-1.5 h-1.5 rounded-full shrink-0 ${
                osHealthStatus === 'ok'
                  ? 'bg-verified'
                  : osHealthStatus === 'degraded'
                    ? 'bg-probable'
                    : 'bg-quarantined'
              }`}
              aria-hidden="true"
            />
            {osHealthStatus === 'ok'
              ? `OS-Bridge · ${activeProcessCount} Proz.`
              : healthBadgeText}
          </span>
        </div>

        {/* Zone 2: Host Adapter Selector */}
        <div className="flex items-center gap-1.5 shrink-0">
          <span className="hidden 2xl:inline text-[11px] text-on-surface-variant whitespace-nowrap">
            Adapter:
          </span>
          <div
            role="group"
            aria-label="Host-Adapter auswählen"
            className="flex items-center gap-1 p-0.5 rounded-[6px] bg-surface border border-outline-variant"
          >
            {(['standalone', 'hermes', 'claude'] as HostAdapterMode[]).map((mode) => {
              const selected = adapterMode === mode;
              const shortModeLabel =
                mode === 'standalone' ? 'Desktop' : mode === 'hermes' ? 'Hermes' : 'Claude';
              return (
                <button
                  key={mode}
                  type="button"
                  onClick={() => onChangeAdapter(mode)}
                  aria-pressed={selected}
                  title={HOST_ADAPTERS[mode].tagline}
                  className={`px-2.5 py-1 rounded-[4px] text-[12px] font-medium whitespace-nowrap transition-colors cursor-pointer ${
                    selected
                      ? 'bg-primary text-on-primary'
                      : 'text-on-surface-variant hover:text-on-surface hover:bg-surface-container'
                  }`}
                >
                  {shortModeLabel}
                </button>
              );
            })}
          </div>
        </div>

        {/* Zone 3: Workspace Actions & Notifications */}
        <div className="flex items-center gap-1.5 shrink-0">
          {toastMessage && (
            <span
              role="status"
              className="hidden 2xl:inline-block font-mono text-[11px] text-verified px-2 py-1 rounded-[6px] bg-verified-container border border-verified whitespace-nowrap max-w-[200px] truncate"
            >
              {toastMessage}
            </span>
          )}

          <button
            type="button"
            onClick={onOpenCommandPalette}
            aria-label="Befehlspalette öffnen (Strg oder Cmd + K)"
            title="Befehlspalette öffnen (Strg/Cmd+K)"
            className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-[6px] bg-surface border border-outline-variant text-[12px] text-on-surface hover:border-primary whitespace-nowrap cursor-pointer focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary"
          >
            <Search className="w-3.5 h-3.5 text-primary" aria-hidden="true" />
            <span className="hidden sm:inline">Befehle</span>
            <kbd className="hidden md:inline px-1 py-0.5 rounded-[3px] bg-surface-container border border-outline-variant font-mono text-[10px] text-on-surface-variant">
              ⌘K
            </kbd>
          </button>

          <div
            role="group"
            aria-label="Arbeitsbereich-Layout umschalten"
            className="flex items-center gap-0.5 p-0.5 rounded-[6px] bg-surface border border-outline-variant"
          >
            <button
              type="button"
              onClick={() => onChangeLayoutMode('focus')}
              aria-pressed={layoutMode === 'focus'}
              title="Fokus-Modus: Einzelansicht mit klaren Tabs"
              className={`inline-flex items-center gap-1 px-2 py-1 rounded-[4px] text-[11px] font-medium whitespace-nowrap transition-colors cursor-pointer ${
                layoutMode === 'focus'
                  ? 'bg-primary text-on-primary'
                  : 'text-on-surface-variant hover:text-on-surface hover:bg-surface-container'
              }`}
            >
              <PanelTop className="w-3.5 h-3.5" aria-hidden="true" />
              <span className="hidden sm:inline">Fokus</span>
            </button>
            <button
              type="button"
              onClick={() => onChangeLayoutMode('desktop')}
              aria-pressed={layoutMode === 'desktop'}
              title="Multi-Fenster-Desktop-Modus: Frei bewegliche Fenster"
              className={`inline-flex items-center gap-1 px-2 py-1 rounded-[4px] text-[11px] font-medium whitespace-nowrap transition-colors cursor-pointer ${
                layoutMode === 'desktop'
                  ? 'bg-primary text-on-primary'
                  : 'text-on-surface-variant hover:text-on-surface hover:bg-surface-container'
              }`}
            >
              <AppWindow className="w-3.5 h-3.5" aria-hidden="true" />
              <span className="hidden sm:inline">Fenster</span>
            </button>
          </div>

          {layoutMode === 'desktop' && (
            <>
              <button
                type="button"
                onClick={onTileWindows}
                title="Alle offenen Fenster kacheln"
                className="hidden md:inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-[6px] bg-surface border border-outline-variant text-[12px] text-on-surface hover:border-primary whitespace-nowrap cursor-pointer"
              >
                <LayoutGrid className="w-3.5 h-3.5 text-primary" aria-hidden="true" />
                <span>Kacheln</span>
              </button>

              <button
                type="button"
                onClick={onCascadeWindows}
                title="Fenster kaskadieren"
                className="hidden xl:inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-[6px] bg-surface border border-outline-variant text-[12px] text-on-surface hover:border-primary whitespace-nowrap cursor-pointer"
              >
                <Layers className="w-3.5 h-3.5 text-primary" aria-hidden="true" />
                <span>Kaskade</span>
              </button>
            </>
          )}

          <button
            type="button"
            onClick={onNewHermesWindow}
            title={`Neues Sitzungsfenster öffnen (${adapter.newWindowShortcut})`}
            aria-label="Neues Sitzungsfenster öffnen"
            className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-[6px] bg-primary text-on-primary text-[12px] font-medium hover:bg-on-primary-container whitespace-nowrap cursor-pointer focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary"
          >
            <PlusSquare className="w-3.5 h-3.5" aria-hidden="true" />
            <span className="hidden sm:inline">Neu</span>
          </button>

          <div className="relative">
            <button
              ref={notificationButtonRef}
              type="button"
              onClick={onToggleNotifications}
              aria-label="Systembenachrichtigungen öffnen"
              aria-expanded={showNotifications}
              className="relative p-1.5 rounded-[6px] bg-surface border border-outline-variant text-on-surface hover:border-primary cursor-pointer"
            >
              <Bell className="w-4 h-4" aria-hidden="true" />
              {notifications.length > 0 && (
                <span className="absolute -top-1 -right-1 min-w-[16px] h-4 px-1 rounded-full bg-primary text-on-primary font-mono text-[10px] font-semibold flex items-center justify-center tabular-nums">
                  {notifications.length > 9 ? '9+' : notifications.length}
                </span>
              )}
            </button>

            {showNotifications && (
              <div
                role="region"
                aria-label="Benachrichtigungscenter"
                className="absolute right-0 mt-2 w-80 max-h-80 overflow-y-auto rounded-[8px] bg-surface-container border border-outline shadow-[0_12px_32px_rgba(0,0,0,0.65)] p-3 flex flex-col gap-2 z-50"
              >
                <div className="flex items-center justify-between pb-2 border-b border-outline-variant">
                  <span className="text-[12px] font-semibold text-on-surface">
                    Systemmeldungen ({notifications.length})
                  </span>
                  {notifications.length > 0 && (
                    <button
                      type="button"
                      onClick={onClearNotifications}
                      className="text-[11px] text-primary hover:underline cursor-pointer"
                    >
                      Leeren
                    </button>
                  )}
                </div>
                {notifications.length === 0 ? (
                  <p className="text-[12px] text-on-surface-variant py-3 text-center">
                    Keine aktuellen Meldungen.
                  </p>
                ) : (
                  notifications.slice(0, 12).map((n) => (
                    <div
                      key={n.id}
                      className="p-2 rounded-[6px] bg-surface border border-outline-variant flex flex-col gap-0.5"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span
                          className={`font-mono text-[11px] font-medium ${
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
                        <span className="font-mono text-[10px] text-on-surface-variant tabular-nums">
                          {n.timestamp.slice(11, 19)}
                        </span>
                      </div>
                      {n.detail && <p className="text-[11px] text-on-surface-variant">{n.detail}</p>}
                    </div>
                  ))
                )}
              </div>
            )}
          </div>
        </div>
      </header>

      {/* Main Workspace Canvas (Focus Tabs or Multi-Window Desktop) */}
      <main
        onContextMenu={layoutMode === 'desktop' ? onDesktopContextMenu : undefined}
        className={`relative flex-1 min-h-0 bg-[radial-gradient(circle_at_top_left,rgba(6,182,212,0.06),transparent_42%)] ${
          layoutMode === 'focus' ? 'overflow-y-auto p-3 sm:p-4' : 'overflow-y-auto lg:overflow-hidden p-3 lg:p-0'
        }`}
      >
        {children}
      </main>

      {/* Bottom Desktop Taskbar / Focus Tab Switcher */}
      <footer className="px-3 py-1.5 bg-surface-container-low border-t border-outline-variant flex items-center gap-3 shrink-0 z-40">
        <nav
          aria-label={layoutMode === 'focus' ? 'Bereichs-Navigation' : 'Fensterleiste'}
          className="flex items-center gap-1.5 flex-1 min-w-0 overflow-x-auto"
        >
          {windows.map((win) => {
            const Icon = WINDOW_ICON[win.kind];
            const isCurrent =
              layoutMode === 'focus'
                ? win.id === activeWindowId
                : win.id === activeWindowId && win.isOpen && !win.isMinimized;
            const label = SHORT_LABELS[win.id] ?? win.title;
            return (
              <button
                key={win.id}
                type="button"
                onClick={() => onOpenWindow(win.id)}
                aria-pressed={isCurrent}
                className={`inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-[5px] border text-[12px] whitespace-nowrap shrink-0 transition-colors cursor-pointer focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary ${
                  isCurrent
                    ? 'bg-primary-container border-primary text-on-primary-container font-medium'
                    : layoutMode === 'desktop' && win.isOpen
                      ? 'bg-surface-container border-outline text-on-surface hover:border-primary'
                      : 'bg-surface border-outline-variant text-on-surface-variant hover:text-on-surface'
                }`}
              >
                <Icon className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
                <span>{label}</span>
                {layoutMode === 'desktop' && win.isOpen && (
                  <span
                    className={`font-mono text-[10px] ${
                      win.isMinimized ? 'text-probable' : 'text-verified'
                    }`}
                  >
                    {win.isMinimized ? 'min' : 'aktiv'}
                  </span>
                )}
              </button>
            );
          })}
        </nav>
      </footer>
    </div>
  );
}
