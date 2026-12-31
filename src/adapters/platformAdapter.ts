import type { HostAdapterMode } from '../core/types';

export interface HostPlatformAdapter {
  id: HostAdapterMode;
  label: string;
  tagline: string;
  supportsMultiWindowPopout: boolean;
  supportsSessionDetach: boolean;
  newWindowShortcut: string;
  transportProtocol: string;
  detectHostEnvironment: () => string;
  buildPopoutUrl: (windowId: string, sessionId?: string) => string;
}

function getCurrentOriginSafe(): string {
  if (typeof window !== 'undefined' && window.location?.origin) {
    return window.location.origin;
  }
  return 'http://127.0.0.1:3000';
}

export const HOST_ADAPTERS: Record<HostAdapterMode, HostPlatformAdapter> = {
  standalone: {
    id: 'standalone',
    label: 'Standalone Desktop',
    tagline: 'Eigenständige Desktop-Konsole für Windows 10/11, macOS & Linux',
    supportsMultiWindowPopout: true,
    supportsSessionDetach: true,
    newWindowShortcut: 'Alt + N',
    transportProtocol: 'Local Express OS-Bridge + Web Window Manager',
    detectHostEnvironment: () =>
      typeof navigator !== 'undefined' ? navigator.platform || 'Desktop Browser' : 'Node Runtime',
    buildPopoutUrl: (windowId, sessionId) => {
      const url = new URL(getCurrentOriginSafe());
      url.searchParams.set('adapter', 'standalone');
      url.searchParams.set('window', windowId);
      if (sessionId) url.searchParams.set('session', sessionId);
      return url.toString();
    },
  },
  hermes: {
    id: 'hermes',
    label: 'Hermes Desktop',
    tagline: 'Mehrfenster-Workspace mit Sitzungs-Auslagerung & BroadcastChannel-Sync',
    supportsMultiWindowPopout: true,
    supportsSessionDetach: true,
    newWindowShortcut: 'Alt + N',
    transportProtocol: 'Hermes Multi-Window IPC / BroadcastChannel + HTTP MCP',
    detectHostEnvironment: () =>
      typeof window !== 'undefined' && 'BroadcastChannel' in window
        ? 'Hermes Multi-Window Ready (BroadcastChannel)'
        : 'Hermes Fallback',
    buildPopoutUrl: (windowId, sessionId) => {
      const url = new URL(getCurrentOriginSafe());
      url.searchParams.set('adapter', 'hermes');
      url.searchParams.set('window', windowId);
      url.searchParams.set('detached', '1');
      if (sessionId) url.searchParams.set('session', sessionId);
      return url.toString();
    },
  },
  claude: {
    id: 'claude',
    label: 'Claude Desktop / Code',
    tagline: 'MCP-stdio/HTTP-Adapter für Claude Desktop (Windows, macOS, Linux Beta)',
    supportsMultiWindowPopout: true,
    supportsSessionDetach: true,
    newWindowShortcut: 'Alt + N',
    transportProtocol: 'FastMCP (stdio) + claude_desktop_config.json',
    detectHostEnvironment: () => 'Claude MCP Host Adapter',
    buildPopoutUrl: (windowId, sessionId) => {
      const url = new URL(getCurrentOriginSafe());
      url.searchParams.set('adapter', 'claude');
      url.searchParams.set('window', windowId);
      if (sessionId) url.searchParams.set('session', sessionId);
      return url.toString();
    },
  },
};
