import { useRef, useState } from 'react';
import { Check, Copy, FolderGit2, Terminal } from 'lucide-react';
import {
  buildAntigravityPluginConfig,
  buildClaudeCodeCommand,
  buildClaudeDesktopConfig,
  buildGitHubPushCommands,
  buildGitHubReleaseNotes,
  buildVenvQuickstartCommands,
  CORE_MCP_TOOLS,
  getClaudePaths,
  getDefaultDbPath,
  getDefaultRepoPath,
  GITHUB_TOPICS,
  RELEASE_VERSION,
  REPO_CHECKLIST_ITEMS,
  type SetupTab,
  type TargetOS,
} from '../engine/setupGenerator';

interface ClaudeSetupPanelProps {
  onNotify: (msg: string) => void;
}

const OS_OPTIONS: { id: TargetOS; label: string }[] = [
  { id: 'macos', label: 'macOS' },
  { id: 'linux', label: 'Linux' },
  { id: 'windows', label: 'Windows' },
];

const TAB_OPTIONS: { id: SetupTab; label: string }[] = [
  { id: 'desktop', label: 'Claude Desktop' },
  { id: 'claude_code', label: 'Claude Code (CLI)' },
  { id: 'antigravity', label: 'Antigravity Plugin' },
  { id: 'github', label: `GitHub Release ${RELEASE_VERSION}` },
];

export function ClaudeSetupPanel({ onNotify }: ClaudeSetupPanelProps) {
  const [selectedOs, setSelectedOs] = useState<TargetOS>('macos');
  const [repoPathByOs, setRepoPathByOs] = useState<Record<TargetOS, string>>({
    macos: getDefaultRepoPath('macos'),
    linux: getDefaultRepoPath('linux'),
    windows: getDefaultRepoPath('windows'),
  });
  const [dbPath, setDbPath] = useState<string>('');
  const [includeMcpMode, setIncludeMcpMode] = useState(true);
  const [activeTab, setActiveTab] = useState<SetupTab>('desktop');
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const setupTabRefs = useRef<(HTMLButtonElement | null)[]>([]);

  const currentRepoPath = repoPathByOs[selectedOs];
  const claudePaths = getClaudePaths(selectedOs);
  const effectiveDbPlaceholder = getDefaultDbPath(selectedOs);
  const desktopConfigJson = buildClaudeDesktopConfig(selectedOs, currentRepoPath, includeMcpMode, dbPath);
  const claudeCodeCmd = buildClaudeCodeCommand(selectedOs, currentRepoPath, includeMcpMode, dbPath);
  const antigravityJson = buildAntigravityPluginConfig(selectedOs, currentRepoPath, dbPath);
  const venvCommands = buildVenvQuickstartCommands(selectedOs);
  const gitPushCommands = buildGitHubPushCommands();
  const releaseNotes = buildGitHubReleaseNotes(RELEASE_VERSION);
  const topicsLine = GITHUB_TOPICS.join(', ');

  function copyText(id: string, text: string, label: string) {
    if (!navigator.clipboard || typeof navigator.clipboard.writeText !== 'function') {
      onNotify(`Zwischenablage nicht verfügbar – ${label} bitte manuell kopieren`);
      return;
    }
    navigator.clipboard
      .writeText(text)
      .then(() => {
        setCopiedId(id);
        onNotify(`${label} in Zwischenablage kopiert`);
        window.setTimeout(() => {
          setCopiedId((prev) => (prev === id ? null : prev));
        }, 1800);
      })
      .catch((err: unknown) => {
        const detail = err instanceof Error ? err.message : 'Zugriff verweigert';
        onNotify(`Kopieren fehlgeschlagen (${label}): ${detail}`);
      });
  }

  return (
    <section
      aria-label="Claude MCP und GitHub Setup-Generator"
      className="bg-surface-container-low border border-outline-variant rounded-[8px] p-5 flex flex-col gap-5"
    >
      {/* Header + Segmented View Tabs */}
      <header className="flex flex-wrap items-center justify-between gap-4 pb-4 border-b border-outline-variant">
        <div className="flex flex-col gap-1 min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-[14px] font-semibold text-on-surface">
              Claude MCP &amp; GitHub Setup-Generator
            </h2>
            <span className="font-mono text-[11px] text-primary tabular-nums">
              {RELEASE_VERSION} · FastMCP + Vite
            </span>
          </div>
          <p className="text-[12px] text-on-surface-variant">
            Erzeugt betriebssystemspezifische .venv-Pfade für Claude Desktop, Claude Code und das GitHub-Release.
          </p>
        </div>

        {/* Segmented Setup Mode Tabs */}
        <div
          role="tablist"
          aria-label="Setup-Ziel auswählen"
          className="flex flex-wrap items-center gap-1 p-1 rounded-[6px] bg-surface border border-outline-variant"
        >
          {TAB_OPTIONS.map((tab, idx) => {
            const isActive = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                ref={(el) => {
                  setupTabRefs.current[idx] = el;
                }}
                id={`setup-tab-${tab.id}`}
                type="button"
                role="tab"
                tabIndex={isActive ? 0 : -1}
                aria-selected={isActive}
                aria-controls={`setup-panel-${tab.id}`}
                onClick={() => setActiveTab(tab.id)}
                onKeyDown={(e) => {
                  let nextIdx = -1;
                  if (e.key === 'ArrowRight') nextIdx = (idx + 1) % TAB_OPTIONS.length;
                  else if (e.key === 'ArrowLeft') nextIdx = (idx - 1 + TAB_OPTIONS.length) % TAB_OPTIONS.length;
                  else if (e.key === 'Home') nextIdx = 0;
                  else if (e.key === 'End') nextIdx = TAB_OPTIONS.length - 1;
                  if (nextIdx >= 0) {
                    e.preventDefault();
                    setActiveTab(TAB_OPTIONS[nextIdx].id);
                    setupTabRefs.current[nextIdx]?.focus();
                  }
                }}
                className={`px-3 py-1.5 rounded-[4px] text-[12px] font-medium whitespace-nowrap transition-colors duration-120 cursor-pointer focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary ${
                  isActive
                    ? 'bg-primary text-on-primary'
                    : 'text-on-surface-variant hover:text-on-surface hover:bg-surface-container'
                }`}
              >
                {tab.label}
              </button>
            );
          })}
        </div>
      </header>

      {/* Controls Bar (Visible for Claude Desktop & Claude Code) */}
      {activeTab !== 'github' && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-end">
          {/* OS Switcher */}
          <div className="lg:col-span-3 flex flex-col gap-1.5">
            <span className="text-[11px] font-medium text-on-surface-variant">Betriebssystem</span>
            <div className="grid grid-cols-3 gap-1 p-1 rounded-[6px] bg-surface border border-outline-variant">
              {OS_OPTIONS.map((osOpt) => {
                const active = selectedOs === osOpt.id;
                return (
                  <button
                    key={osOpt.id}
                    type="button"
                    onClick={() => setSelectedOs(osOpt.id)}
                    aria-pressed={active}
                    className={`py-1.5 px-2 rounded-[4px] font-mono text-[11px] whitespace-nowrap transition-colors duration-120 cursor-pointer focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary ${
                      active
                        ? 'bg-surface-container border border-primary text-primary'
                        : 'border border-transparent text-on-surface-variant hover:text-on-surface'
                    }`}
                  >
                    {osOpt.label}
                  </button>
                );
              })}
            </div>
          </div>

          {/* Local Repository Path Input */}
          <div className="lg:col-span-6 flex flex-col gap-1.5">
            <label htmlFor="claude-repo-path" className="text-[11px] font-medium text-on-surface-variant">
              Lokaler Pfad zu SYNAPSE-CLS-2.01
            </label>
            <input
              id="claude-repo-path"
              type="text"
              value={currentRepoPath}
              onChange={(e) =>
                setRepoPathByOs((prev) => ({
                  ...prev,
                  [selectedOs]: e.target.value,
                }))
              }
              placeholder={getDefaultRepoPath(selectedOs)}
              className="w-full bg-surface border border-outline-variant rounded-[6px] px-3 py-2 font-mono text-[12px] text-on-surface focus:border-primary focus:outline-none"
            />
          </div>

          {/* --mode mcp Flag Toggle */}
          <div className="lg:col-span-3 flex items-center justify-between gap-3 bg-surface border border-outline-variant rounded-[6px] px-3 py-2">
            <div className="flex flex-col min-w-0">
              <span className="font-mono text-[11px] text-on-surface">--mode mcp</span>
              <span className="text-[11px] text-on-surface-variant truncate">CLI-Modus-Flag</span>
            </div>
            <button
              type="button"
              role="switch"
              aria-checked={includeMcpMode}
              aria-label="Flag --mode mcp einschließen"
              onClick={() => setIncludeMcpMode((prev) => !prev)}
              className={`w-9 h-5 rounded-full p-0.5 flex items-center transition-colors duration-120 shrink-0 cursor-pointer ${
                includeMcpMode ? 'bg-primary justify-end' : 'bg-surface-container-high justify-start'
              }`}
            >
              <span
                className={`w-3.5 h-3.5 rounded-full ${
                  includeMcpMode ? 'bg-on-primary' : 'bg-on-surface-variant'
                }`}
              />
            </button>
          </div>

          {/* Unified SYNAPSE_DB_PATH Input */}
          <div className="lg:col-span-12 flex flex-col gap-1.5">
            <label htmlFor="claude-db-path" className="text-[11px] font-medium text-on-surface-variant">
              Einheitlicher SYNAPSE_DB_PATH (geteilt mit FastAPI-API, synapse-ctl &amp; OS-Worker)
            </label>
            <input
              id="claude-db-path"
              type="text"
              value={dbPath}
              onChange={(e) => setDbPath(e.target.value)}
              placeholder={effectiveDbPlaceholder}
              className="w-full bg-surface border border-outline-variant rounded-[6px] px-3 py-2 font-mono text-[12px] text-on-surface focus:border-primary focus:outline-none"
            />
          </div>
        </div>
      )}

      {/* Tab 1: Claude Desktop */}
      {activeTab === 'desktop' && (
        <div
          id="setup-panel-desktop"
          role="tabpanel"
          aria-labelledby="setup-tab-desktop"
          className="grid grid-cols-1 xl:grid-cols-12 gap-5 items-start"
        >
          <div className="xl:col-span-7 flex flex-col gap-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-col gap-0.5 min-w-0">
                <span className="text-[12px] font-medium text-on-surface">
                  claude_desktop_config.json
                </span>
                <span className="font-mono text-[11px] text-on-surface-variant break-all">
                  {claudePaths.configPath}
                </span>
              </div>

              <button
                type="button"
                onClick={() => copyText('desktop-json', desktopConfigJson, 'Claude Desktop JSON')}
                className="shrink-0 inline-flex items-center gap-1.5 px-3 py-1.5 rounded-[6px] bg-primary text-on-primary text-[12px] font-medium whitespace-nowrap hover:bg-on-primary-container transition-colors cursor-pointer"
              >
                {copiedId === 'desktop-json' ? (
                  <Check className="w-3.5 h-3.5" aria-hidden="true" />
                ) : (
                  <Copy className="w-3.5 h-3.5" aria-hidden="true" />
                )}
                <span>{copiedId === 'desktop-json' ? 'Kopiert' : 'JSON kopieren'}</span>
              </button>
            </div>

            <pre className="bg-surface border border-outline-variant rounded-[6px] p-4 font-mono text-[12px] leading-5 text-primary overflow-x-auto">
              {desktopConfigJson}
            </pre>

            <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-on-surface-variant">
              <span>Fehlerdiagnose-Log ({OS_OPTIONS.find((o) => o.id === selectedOs)?.label}):</span>
              <code className="font-mono text-on-surface break-all">{claudePaths.logPath}</code>
            </div>
          </div>

          <div className="xl:col-span-5 flex flex-col gap-4 bg-surface border border-outline-variant rounded-[6px] p-4">
            <div className="flex flex-col gap-1">
              <h3 className="text-[13px] font-semibold text-on-surface">
                Verifikation in Claude Desktop
              </h3>
              <p className="text-[12px] text-on-surface-variant leading-relaxed">
                Verweist direkt auf das Python innerhalb von <code className="font-mono text-on-surface">.venv</code>, damit <code className="font-mono text-on-surface">mcp</code> und <code className="font-mono text-on-surface">fastapi</code> sicher gefunden werden. Danach Claude Desktop vollständig beenden und neu starten.
              </p>
            </div>

            <div className="pt-3 border-t border-outline-variant flex flex-col gap-2">
              <span className="text-[11px] font-medium text-on-surface-variant">
                Bereitgestellte MCP-Tools ({CORE_MCP_TOOLS.length})
              </span>
              <ul className="grid grid-cols-1 sm:grid-cols-2 gap-x-3 gap-y-1.5">
                {CORE_MCP_TOOLS.map((tool) => (
                  <li key={tool.name} className="flex flex-col min-w-0">
                    <code className="font-mono text-[11px] text-verified truncate">{tool.name}</code>
                    <span className="text-[11px] text-on-surface-variant truncate">{tool.descDe}</span>
                  </li>
                ))}
              </ul>
            </div>
          </div>
        </div>
      )}

      {/* Tab 2: Claude Code (CLI) */}
      {activeTab === 'claude_code' && (
        <div
          id="setup-panel-claude_code"
          role="tabpanel"
          aria-labelledby="setup-tab-claude_code"
          className="grid grid-cols-1 xl:grid-cols-12 gap-5 items-start"
        >
          <div className="xl:col-span-7 flex flex-col gap-4">
            <div className="flex flex-col gap-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Terminal className="w-4 h-4 text-primary" aria-hidden="true" />
                  <span className="text-[12px] font-medium text-on-surface">
                    Claude Code Registrierungsbefehl
                  </span>
                </div>
                <button
                  type="button"
                  onClick={() => copyText('claude-cli', claudeCodeCmd, 'Claude Code Befehl')}
                  className="shrink-0 inline-flex items-center gap-1.5 px-3 py-1.5 rounded-[6px] bg-primary text-on-primary text-[12px] font-medium whitespace-nowrap hover:bg-on-primary-container transition-colors cursor-pointer"
                >
                  {copiedId === 'claude-cli' ? (
                    <Check className="w-3.5 h-3.5" aria-hidden="true" />
                  ) : (
                    <Copy className="w-3.5 h-3.5" aria-hidden="true" />
                  )}
                  <span>{copiedId === 'claude-cli' ? 'Kopiert' : 'Befehl kopieren'}</span>
                </button>
              </div>
              <pre className="bg-surface border border-outline-variant rounded-[6px] p-4 font-mono text-[12px] leading-5 text-primary whitespace-pre-wrap break-all">
                {claudeCodeCmd}
              </pre>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3 pt-2 border-t border-outline-variant text-[12px] text-on-surface-variant">
              <span>Verbindung anschließend im Terminal oder Chat prüfen:</span>
              <div className="flex items-center gap-2 font-mono text-[11px] text-on-surface">
                <code className="px-2 py-1 rounded-[4px] bg-surface border border-outline-variant">
                  claude mcp list
                </code>
                <span aria-hidden="true">·</span>
                <code className="px-2 py-1 rounded-[4px] bg-surface border border-outline-variant">
                  /mcp
                </code>
              </div>
            </div>
          </div>

          <div className="xl:col-span-5 flex flex-col gap-3 bg-surface border border-outline-variant rounded-[6px] p-4">
            <div className="flex items-center justify-between gap-2">
              <span className="text-[12px] font-medium text-on-surface">
                Lokale Python-Umgebung (.venv)
              </span>
              <button
                type="button"
                onClick={() => copyText('venv-cmds', venvCommands, 'Setup-Befehle')}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-[4px] bg-surface-container border border-outline-variant text-[11px] text-on-surface hover:border-primary transition-colors cursor-pointer"
              >
                {copiedId === 'venv-cmds' ? (
                  <Check className="w-3 h-3 text-verified" aria-hidden="true" />
                ) : (
                  <Copy className="w-3 h-3" aria-hidden="true" />
                )}
                <span>{copiedId === 'venv-cmds' ? 'Kopiert' : 'Kopieren'}</span>
              </button>
            </div>
            <pre className="font-mono text-[11px] leading-5 text-on-surface-variant whitespace-pre-wrap break-all">
              {venvCommands}
            </pre>
          </div>
        </div>
      )}

      {/* Tab 3: Antigravity Plugin */}
      {activeTab === 'antigravity' && (
        <div
          id="setup-panel-antigravity"
          role="tabpanel"
          aria-labelledby="setup-tab-antigravity"
          className="grid grid-cols-1 xl:grid-cols-12 gap-5 items-start"
        >
          <div className="xl:col-span-7 flex flex-col gap-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-col gap-0.5 min-w-0">
                <span className="text-[12px] font-medium text-on-surface">
                  plugins/synapse-cls/mcp_config.json (portabler Launcher)
                </span>
                <span className="font-mono text-[11px] text-on-surface-variant break-all">
                  Erkennt .venv, ~/.config/synapse-cls/.env &amp; expandiert ~ automatisch auf allen OS.
                </span>
              </div>
              <button
                type="button"
                onClick={() => copyText('ag-json', antigravityJson, 'Antigravity MCP JSON')}
                className="shrink-0 inline-flex items-center gap-1.5 px-3 py-1.5 rounded-[6px] bg-primary text-on-primary text-[12px] font-medium whitespace-nowrap hover:bg-on-primary-container transition-colors cursor-pointer"
              >
                {copiedId === 'ag-json' ? (
                  <Check className="w-3.5 h-3.5" aria-hidden="true" />
                ) : (
                  <Copy className="w-3.5 h-3.5" aria-hidden="true" />
                )}
                <span>{copiedId === 'ag-json' ? 'Kopiert' : 'JSON kopieren'}</span>
              </button>
            </div>
            <pre className="bg-surface border border-outline-variant rounded-[6px] p-4 font-mono text-[12px] leading-5 text-primary overflow-x-auto">
              {antigravityJson}
            </pre>
          </div>

          <div className="xl:col-span-5 flex flex-col gap-3 bg-surface border border-outline-variant rounded-[6px] p-4">
            <h3 className="text-[13px] font-semibold text-on-surface">
              Enthaltenes Plugin-Bundle
            </h3>
            <ul className="space-y-2 text-[12px] text-on-surface-variant">
              <li><code className="font-mono text-verified">plugin.json</code> — Manifest mit 3 Suggested Prompts &amp; SVG-Logo</li>
              <li><code className="font-mono text-verified">rules/AGENTS.md</code> — Verbindliche Recall-first- &amp; Governance-Regeln</li>
              <li><code className="font-mono text-verified">skills/synapse-memory</code> — Kompletter Praxis-Leitfaden &amp; Governance</li>
              <li><code className="font-mono text-verified">skills/synapse-memory-workflow</code> — Briefing, Recall &amp; Remember</li>
              <li><code className="font-mono text-verified">skills/synapse-conflict-and-hypothesis-review</code> — Triage-Workflows</li>
              <li><code className="font-mono text-verified">skills/synapse-ops-and-vault</code> — Sleep, Audit, Vault &amp; <code className="font-mono text-on-surface">launch_mcp.mjs</code></li>
            </ul>
            <p className="text-[11px] text-on-surface-variant pt-2 border-t border-outline-variant">
              {CORE_MCP_TOOLS.length} MCP-Tools &amp; 3 Resources (<code className="font-mono text-on-surface">briefing</code>, <code className="font-mono text-on-surface">health</code>, <code className="font-mono text-on-surface">inspector.html</code>) bereit.
            </p>
          </div>
        </div>
      )}

      {/* Tab 4: GitHub Release v6.1.0 */}
      {activeTab === 'github' && (
        <div
          id="setup-panel-github"
          role="tabpanel"
          aria-labelledby="setup-tab-github"
          className="grid grid-cols-1 xl:grid-cols-12 gap-5 items-start"
        >
          {/* Left: Repo Files & Git Push */}
          <div className="xl:col-span-6 flex flex-col gap-4">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <FolderGit2 className="w-4 h-4 text-primary" aria-hidden="true" />
                <h3 className="text-[13px] font-semibold text-on-surface">
                  Repository-Checkliste (SYNAPSE-CLS-2.01)
                </h3>
              </div>
              <span className="font-mono text-[11px] text-verified">
                {REPO_CHECKLIST_ITEMS.filter((i) => i.ready).length} / {REPO_CHECKLIST_ITEMS.length} BEREIT
              </span>
            </div>

            <ul className="divide-y divide-outline-variant bg-surface border border-outline-variant rounded-[6px]">
              {REPO_CHECKLIST_ITEMS.map((item) => (
                <li key={item.id} className="px-4 py-2.5 flex items-center justify-between gap-3">
                  <div className="flex flex-col min-w-0">
                    <code className="font-mono text-[12px] text-on-surface">{item.fileName}</code>
                    <span className="text-[11px] text-on-surface-variant truncate">{item.summaryDe}</span>
                  </div>
                  <span className="font-mono text-[11px] text-verified shrink-0">VERIFIZIERT</span>
                </li>
              ))}
            </ul>

            <div className="flex flex-col gap-2">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[12px] font-medium text-on-surface">Git Commit &amp; Push</span>
                <button
                  type="button"
                  onClick={() => copyText('git-push', gitPushCommands, 'Git-Push-Befehle')}
                  className="inline-flex items-center gap-1 px-2.5 py-1 rounded-[4px] bg-surface border border-outline-variant text-[11px] text-on-surface hover:border-primary transition-colors cursor-pointer"
                >
                  {copiedId === 'git-push' ? (
                    <Check className="w-3 h-3 text-verified" aria-hidden="true" />
                  ) : (
                    <Copy className="w-3 h-3" aria-hidden="true" />
                  )}
                  <span>{copiedId === 'git-push' ? 'Kopiert' : 'Kopieren'}</span>
                </button>
              </div>
              <pre className="bg-surface border border-outline-variant rounded-[6px] p-3 font-mono text-[11px] leading-5 text-primary whitespace-pre-wrap break-all">
                {gitPushCommands}
              </pre>
            </div>
          </div>

          {/* Right: Topics & Release Notes v6.1.0 */}
          <div className="xl:col-span-6 flex flex-col gap-4">
            <div className="flex flex-col gap-2">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[12px] font-medium text-on-surface">
                  Empfohlene GitHub Topics
                </span>
                <button
                  type="button"
                  onClick={() => copyText('gh-topics', topicsLine, 'GitHub Topics')}
                  className="inline-flex items-center gap-1 px-2.5 py-1 rounded-[4px] bg-surface border border-outline-variant text-[11px] text-on-surface hover:border-primary transition-colors cursor-pointer"
                >
                  {copiedId === 'gh-topics' ? (
                    <Check className="w-3 h-3 text-verified" aria-hidden="true" />
                  ) : (
                    <Copy className="w-3 h-3" aria-hidden="true" />
                  )}
                  <span>{copiedId === 'gh-topics' ? 'Kopiert' : 'Topics kopieren'}</span>
                </button>
              </div>
              <p className="bg-surface border border-outline-variant rounded-[6px] p-3 font-mono text-[11px] leading-5 text-on-surface-variant">
                {topicsLine}
              </p>
            </div>

            <div className="flex flex-col gap-2">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[12px] font-medium text-on-surface">
                  Release-Text für Tag {RELEASE_VERSION}
                </span>
                <button
                  type="button"
                  onClick={() => copyText('gh-release', releaseNotes, `Release Notes ${RELEASE_VERSION}`)}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-[6px] bg-primary text-on-primary text-[12px] font-medium whitespace-nowrap hover:bg-on-primary-container transition-colors cursor-pointer"
                >
                  {copiedId === 'gh-release' ? (
                    <Check className="w-3.5 h-3.5" aria-hidden="true" />
                  ) : (
                    <Copy className="w-3.5 h-3.5" aria-hidden="true" />
                  )}
                  <span>{copiedId === 'gh-release' ? 'Kopiert' : 'Release-Notes kopieren'}</span>
                </button>
              </div>
              <pre className="bg-surface border border-outline-variant rounded-[6px] p-3 font-mono text-[11px] leading-5 text-on-surface-variant overflow-x-auto whitespace-pre-wrap">
                {releaseNotes}
              </pre>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
