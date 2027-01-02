"""Integrationsmenü: trägt SYNAPSE als MCP-Server in andere Programme ein und wieder aus.

Fremde Konfigurationsdateien gehören dem Menschen. Deshalb wird jede Datei vor einer Änderung kopiert, nur der
Eintrag von SYNAPSE angefasst und nichts geschrieben, was sich nicht verlustfrei lesen lässt.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Mapping
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import TYPE_CHECKING, Any, NamedTuple

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError
from ruamel.yaml.util import load_yaml_guess_indent

from synapse_cls.backups import count_notes
from synapse_cls.hermes_memory import IMPORT_PREFIX
from synapse_cls.memory_rules import (
    BrokenRulesBlock,
    find_rules,
    has_current_rules,
    rules_text,
    with_rules,
    without_rules,
)
from synapse_cls.models import AgentPolicy, TrustBucket
from synapse_cls.ops import RuntimePaths, resolve_runtime_paths

if TYPE_CHECKING:
    from synapse_cls.core.engine import SynapseEngine

ENTRY_NAME = "synapse-cls"
# Nach "compact" ist der Auszug vom Anfang aus dem Verlauf verschwunden, bei "resume" steht er noch darin.
_CONTEXT_MATCHER = "startup|clear|compact"
_PROGRAM_NAMES = {"synapse-cls", "synapse-cls-mcp"}


class IntegrationError(RuntimeError):
    """Die Konfiguration eines Programms konnte nicht gelesen oder geändert werden."""


class SwitchNotConfirmed(IntegrationError):
    """Ein Eintrag würde auf eine andere Datenbank zeigen, und der Mensch hat das nicht bestätigt."""


class Places(NamedTuple):
    """Ordner des angemeldeten Benutzers, in denen Programme ihre Einstellungen ablegen."""

    home: Path
    roaming: Path
    local: Path
    platform: str

    @classmethod
    def current(cls) -> Places:
        home = Path.home()
        if sys.platform == "win32":
            roaming = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
            local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
        elif sys.platform == "darwin":
            roaming = local = home / "Library" / "Application Support"
        else:
            roaming = local = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
        return cls(home, roaming, local, sys.platform)


class Program(NamedTuple):
    id: str
    name: str
    agent_id: str
    section: str
    reload_hint: str
    # Liefert die Konfigurationsdatei und die Ordner, an denen eine Installation erkennbar ist.
    locate: Callable[[Places], tuple[Path, list[Path]]]
    needs_type: bool = False


def _claude_desktop(places: Places) -> tuple[Path, list[Path]]:
    name = "claude_desktop_config.json"
    folders = [places.roaming / "Claude"]
    if places.platform == "win32":
        # Paketierte Fassungen lesen einen eigenen Ordner, nicht %APPDATA%; der alte bleibt oft daneben liegen.
        packaged = ("Claude-Data/anthropicpbc.claude_*", "Packages/Claude_*/LocalCache/Roaming/Claude")
        folders = [f for pattern in packaged for f in sorted(places.local.glob(pattern))] + folders
    configs = [folder / name for folder in folders if (folder / name).is_file()]
    if configs:
        return max(configs, key=lambda path: path.stat().st_mtime), folders
    folder = next((folder for folder in folders if folder.is_dir()), folders[-1])
    return folder / name, [folder]


def _antigravity(places: Places) -> tuple[Path, list[Path]]:
    root = places.home / ".gemini"
    marks = [root / name for name in ("config", "antigravity", "antigravity-cli", "antigravity-ide")]
    return root / "config" / "mcp_config.json", marks


def _hermes(places: Places) -> tuple[Path, list[Path]]:
    custom = os.environ.get("HERMES_HOME", "").strip()
    default = places.local / "hermes" if places.platform == "win32" else places.home / ".hermes"
    folder = Path(custom).expanduser() if custom else default
    return folder / "config.yaml", [folder]


def _in_folder(folder: Callable[[Places], Path], file: str) -> Callable[[Places], tuple[Path, list[Path]]]:
    return lambda places: (folder(places) / file, [folder(places)])


def _gemini_cli(places: Places) -> tuple[Path, list[Path]]:
    file = places.home / ".gemini" / "settings.json"
    return file, [file]


def _own_folder(variable: str, default: Path) -> Path:
    custom = os.environ.get(variable, "").strip()
    return Path(custom).expanduser() if custom else default


def _claude_code_settings(places: Places) -> Path:
    return _own_folder("CLAUDE_CONFIG_DIR", places.home / ".claude") / "settings.json"


class RulesFile(NamedTuple):
    """Anweisungsdatei, die ein Programm in jeder Sitzung liest, unabhängig vom Ordner."""

    id: str
    name: str
    # Liefert die Datei und die Ordner, an denen eine Installation erkennbar ist.
    locate: Callable[[Places], tuple[Path, list[Path]]]
    # Hermes ersetzt mit SOUL.md seine eingebaute Rolle; eine Datei nur mit Regeln nähme sie ihm.
    must_exist: bool = False


def _in_claude_code(places: Places) -> tuple[Path, list[Path]]:
    folder = _claude_code_settings(places).parent
    return folder / "CLAUDE.md", [folder]


def _in_codex(places: Places) -> tuple[Path, list[Path]]:
    folder = _own_folder("CODEX_HOME", places.home / ".codex")
    return folder / "AGENTS.md", [folder]


def _in_gemini(places: Places) -> tuple[Path, list[Path]]:
    return places.home / ".gemini" / "GEMINI.md", [_gemini_cli(places)[0], *_antigravity(places)[1]]


# Claude Desktop, Cursor und LM Studio haben keine solche Datei; sie bekommen die Regeln nur über MCP.
RULES_FILES: tuple[RulesFile, ...] = (
    RulesFile("claude-code", "Claude Code", _in_claude_code),
    RulesFile("gemini", "Gemini CLI und Antigravity", _in_gemini),
    RulesFile(
        "vscode", "VS Code (Copilot)",
        lambda p: (p.home / ".copilot" / "copilot-instructions.md", [p.roaming / "Code" / "User"]),
    ),
    RulesFile("codex", "OpenAI Codex", _in_codex),
    RulesFile("hermes", "Hermes Agent", lambda p: (_hermes(p)[0].parent / "SOUL.md", _hermes(p)[1]), must_exist=True),
)


PROGRAMS: tuple[Program, ...] = (
    Program(
        "antigravity", "Google Antigravity", "antigravity", "mcpServers",
        "In Antigravity /mcp eingeben oder das Programm neu starten.", _antigravity,
    ),
    Program("hermes", "Hermes Agent", "hermes", "mcp_servers", "Hermes neu starten.", _hermes),
    Program(
        "claude-desktop", "Claude Desktop", "claude", "mcpServers",
        "Claude Desktop ganz beenden und neu starten.", _claude_desktop,
    ),
    Program(
        "cursor", "Cursor", "cursor", "mcpServers", "Cursor neu starten.",
        _in_folder(lambda p: p.home / ".cursor", "mcp.json"),
    ),
    Program(
        "vscode", "VS Code", "vscode", "servers", "VS Code neu starten und dem Server beim ersten Start vertrauen.",
        _in_folder(lambda p: p.roaming / "Code" / "User", "mcp.json"), needs_type=True,
    ),
    Program("gemini-cli", "Gemini CLI", "gemini_cli", "mcpServers", "Gemini CLI neu starten.", _gemini_cli),
    Program(
        "lm-studio", "LM Studio", "lm_studio", "mcpServers", "LM Studio neu starten.",
        _in_folder(lambda p: p.home / ".lmstudio", "mcp.json"),
    ),
)


class Template(NamedTuple):
    id: str
    name: str
    agent_id: str
    hint: str


TEMPLATES: tuple[Template, ...] = (
    Template("claude-code", "Claude Code", "claude", "Diesen Befehl einmal in einem Terminal ausführen."),
    Template("codex", "OpenAI Codex", "codex", "Am Ende von ~/.codex/config.toml einfügen und Codex neu starten."),
    Template(
        "json", "Anderes Programm (JSON)", "mcp_client",
        "In die MCP-Konfiguration des Programms einfügen, meist unter mcpServers.",
    ),
    Template("command", "Anderes Programm (Befehl)", "mcp_client", "Als lokalen MCP-Server (stdio) eintragen."),
)


def _args(entry: Mapping[str, Any]) -> list[str]:
    args = entry.get("args")
    return [str(arg) for arg in args] if isinstance(args, list) else []


def _env(entry: Mapping[str, Any]) -> Mapping[str, Any]:
    env = entry.get("env")
    return env if isinstance(env, Mapping) else {}


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("doppelter Schlüssel")
    return data


def _is_synapse(name: str, entry: Any) -> bool:
    if not isinstance(entry, Mapping):
        return False
    command = str(entry.get("command", ""))
    program = PureWindowsPath(command).name if "\\" in command else PurePosixPath(command).name
    args = _args(entry)
    return (
        name == ENTRY_NAME
        or program.lower().removesuffix(".exe") in _PROGRAM_NAMES
        or any(arg in {"synapse_cls", "synapse_cls.mcp.server"} or arg.endswith("launch_mcp.mjs") for arg in args)
    )


def _is_context_hook(hook: Any) -> bool:
    return _is_synapse("", hook) and "context" in _args(hook)


def _database(entry: Mapping[str, Any], default: Path) -> Path:
    args = _args(entry)
    if "--db-path" in args[:-1]:
        return Path(args[args.index("--db-path") + 1])
    named = _env(entry).get("SYNAPSE_DB_PATH")
    return Path(str(named)) if named else default


def _same_path(left: Path, right: Path) -> bool:
    return os.path.normcase(os.path.abspath(left.expanduser())) == os.path.normcase(os.path.abspath(right))


def _database_info(path: Path) -> dict[str, Any]:
    file = path.expanduser()
    exists = file.is_file()
    return {"path": str(path), "exists": exists, "notes": count_notes(file) if exists else 0}


def _notes_text(info: Mapping[str, Any]) -> str:
    if not info["exists"]:
        return "nicht vorhanden"
    notes = info["notes"]
    return "nicht lesbar" if notes is None else "leer" if notes == 0 else "1 Notiz" if notes == 1 else f"{notes} Notizen"


class _ConfigFile:
    """Liest und schreibt JSON oder YAML, ohne fremde Einträge und Kommentare zu verlieren."""

    def __init__(self, path: Path) -> None:
        # Verwaltete Dotfiles sind oft Verknüpfungen; ersetzt wird deren Ziel.
        self.path = path.resolve()
        self._is_yaml = path.suffix in {".yaml", ".yml"}
        self._raw = self.path.read_bytes() if self.path.is_file() else None
        self.data = self._parse(self._raw)

    def _yaml(self) -> YAML:
        yaml = YAML()
        yaml.preserve_quotes = True
        yaml.width = 1 << 20
        if self._raw is not None:
            # Die Einrückung der Datei übernehmen, damit sich nur der Eintrag von SYNAPSE ändert.
            text = self._raw.decode("utf-8-sig").replace("\r\n", "\n")
            _, sequence, offset = load_yaml_guess_indent(text)
            nested = re.search(r"^[^\s#-][^\n]*:[ \t]*\n( +)[^\s#-]", text, re.MULTILINE)
            yaml.indent(mapping=len(nested[1]) if nested else 2, sequence=sequence or 2, offset=offset or 0)
        return yaml

    def _parse(self, raw: bytes | None) -> Any:
        try:
            text = (raw or b"").decode("utf-8-sig").replace("\r\n", "\n")
            if not text.strip():
                return {}
            data = self._yaml().load(text) if self._is_yaml else json.loads(text, object_pairs_hook=_unique)
        except (ValueError, YAMLError) as exc:
            raise IntegrationError(
                f"{self.path} lässt sich nicht verlustfrei lesen, zum Beispiel wegen Kommentaren in JSON. "
                "Bitte trage SYNAPSE mit der Vorlage von Hand ein."
            ) from exc
        if data is None:
            return {}
        if not isinstance(data, dict):
            raise IntegrationError(f"{self.path} hat einen unerwarteten Aufbau und bleibt unverändert.")
        return data

    def _render(self) -> bytes:
        if not self._is_yaml:
            return (json.dumps(self.data, ensure_ascii=False, indent=2) + "\n").encode()
        buffer = io.StringIO()
        self._yaml().dump(self.data, buffer)
        return buffer.getvalue().encode()

    def _with_line_ends(self, content: bytes) -> bytes:
        return content.replace(b"\n", b"\r\n") if b"\r\n" in (self._raw or b"") else content

    def save(self) -> Path | None:
        """Schreibt die Datei vollständig oder gar nicht; liefert den Pfad der Sicherung."""
        content = self._with_line_ends(self._render())
        if self._parse(content) != self.data:
            raise IntegrationError(f"{self.path} ließe sich nicht verlustfrei schreiben und bleibt unverändert.")
        return _replace_file(self.path, self._raw, content)


def _replace_file(path: Path, before: bytes | None, content: bytes) -> Path | None:
    """Sichert die Datei und ersetzt sie in einem Schritt; ``before`` ist der Stand, auf dem ``content`` beruht."""
    path.parent.mkdir(parents=True, exist_ok=True)
    current = path.read_bytes() if path.is_file() else None
    if current != before:
        raise IntegrationError(f"{path} wurde gerade von einem anderen Programm geändert. Bitte erneut versuchen.")
    saved: Path | None = None
    if current is not None:
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        saved = path.with_name(f"{path.name}.vor-synapse-{stamp}")
        shutil.copy2(path, saved)
    # mkstemp legt die Datei nur für den Benutzer lesbar an; sie kann fremde Schlüssel enthalten.
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        if current is not None:
            shutil.copymode(path, name)
        os.replace(name, path)
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(name)
        raise
    return saved


class Integrations:
    def __init__(self, engine: SynapseEngine, paths: RuntimePaths | None = None, places: Places | None = None) -> None:
        self._engine = engine
        self._paths = paths or resolve_runtime_paths(db_path=engine.storage.db_path)
        self._places = places or Places.current()
        self._lock = threading.Lock()

    def overview(self) -> dict[str, Any]:
        return {
            "database": _database_info(self._paths.db_path),
            "programs": [self._describe(program) for program in PROGRAMS],
            "last_saved": self._last_saved(),
            "claude_context": self._describe_context(),
            "rules": {"text": rules_text(), "files": [self._describe_rules(file) for file in RULES_FILES]},
            "templates": [{"id": t.id, "name": t.name, "hint": t.hint} for t in TEMPLATES],
        }

    def connect(self, program_id: str, *, replace: str | None = None, accept_empty: bool = False) -> dict[str, Any]:
        """Trägt SYNAPSE ein oder stellt den vorhandenen Eintrag auf diese Datenbank um.

        Zeigt der Eintrag bisher auf eine andere Datenbank, muss ``replace`` genau diese nennen. Hat sie Notizen und
        ist die neue leer, braucht es zusätzlich ``accept_empty``: So hat ein Klick in einem Testfenster am 31.12.
        die echten Einträge aus dem Blick von fünf Programmen genommen.
        """
        with self._lock:
            program = self._program(program_id)
            path, marks = program.locate(self._places)
            if not any(mark.exists() for mark in marks):
                raise IntegrationError(f"{program.name} wurde auf diesem Rechner nicht gefunden.")
            config = _ConfigFile(path)
            servers = self._servers(config, program, create=True)
            wanted = self._entry(program.agent_id, needs_type=program.needs_type)
            names = [name for name, entry in servers.items() if _is_synapse(str(name), entry)]
            if names:
                # Vorhandene Angaben wie Zeitlimits, Werkzeugfilter und die Identität bleiben, nur der Start zeigt hierher.
                entry = servers[names[0]]
                self._confirm_switch(program.name, self._switch(entry), replace, accept_empty)
                entry["command"], entry["args"] = wanted["command"], wanted["args"]
                env = dict(_env(entry))
                entry["env"] = env
                env.update({key: value for key, value in wanted["env"].items() if key != "SYNAPSE_MCP_AGENT_ID"})
                env.pop("SYNAPSE_DB_PATH", None)
                entry.pop("disabled", None)
                entry.pop("enabled", None)
            else:
                servers[ENTRY_NAME] = wanted
            self._allow(program.agent_id)
            backup = self._save(config)
            return {**self._describe(program), "backup": str(backup) if backup else None}

    def disconnect(self, program_id: str) -> dict[str, Any]:
        with self._lock:
            program = self._program(program_id)
            config = _ConfigFile(program.locate(self._places)[0])
            servers = self._servers(config, program, create=False)
            names = [name for name, entry in servers.items() if _is_synapse(str(name), entry)]
            if not names:
                raise IntegrationError(f"SYNAPSE ist in {program.name} nicht eingetragen.")
            for name in names:
                del servers[name]
            backup = self._save(config)
            return {**self._describe(program), "backup": str(backup) if backup else None}

    def template(self, template_id: str) -> dict[str, Any]:
        """Liefert den fertigen Text zum Kopieren und erlaubt dem Agenten das Schreiben."""
        template = next((t for t in TEMPLATES if t.id == template_id), None)
        if template is None:
            raise KeyError(template_id)
        entry = self._entry(template.agent_id)
        self._allow(template.agent_id)
        command = [entry["command"], *entry["args"]]
        if template.id == "claude-code":
            env = [part for key, value in entry["env"].items() for part in ("-e", f"{key}={value}")]
            text = _shell_line(["claude", "mcp", "add", ENTRY_NAME, "-s", "user", *env, "--", *command])
        elif template.id == "codex":
            text = _toml(entry)
        elif template.id == "json":
            text = json.dumps({"mcpServers": {ENTRY_NAME: entry}}, ensure_ascii=False, indent=2)
        else:
            text = "\n".join([_shell_line(command), "", *(f"{key}={value}" for key, value in entry["env"].items())])
        return {"id": template.id, "name": template.name, "hint": template.hint, "text": text}

    def hermes_memory_folder(self) -> Path:
        return _hermes(self._places)[0].parent / "memories"

    def set_claude_context(
        self, enabled: bool, *, replace: str | None = None, accept_empty: bool = False
    ) -> dict[str, Any]:
        """Lässt Claude Code zu Beginn jeder Sitzung Wissen aus SYNAPSE lesen oder nimmt das zurück.

        Beim Einschalten gilt für einen Eintrag mit einer anderen Datenbank dieselbe Rückfrage wie bei ``connect``.
        """
        with self._lock:
            path = _claude_code_settings(self._places)
            if not path.parent.is_dir():
                raise IntegrationError("Claude Code wurde auf diesem Rechner nicht gefunden.")
            config = _ConfigFile(path)
            groups = self._session_hooks(config)
            if enabled:
                switch = next((s for s in map(self._switch, self._context_hooks(groups)) if s), None)
                self._confirm_switch("Wissen am Sitzungsbeginn (Claude Code)", switch, replace, accept_empty)
            for group in groups:
                if isinstance(group, dict) and isinstance(group.get("hooks"), list):
                    group["hooks"] = [hook for hook in group["hooks"] if not _is_context_hook(hook)]
            groups = [g for g in groups if not isinstance(g, dict) or g.get("hooks") != []]
            if enabled:
                groups.append({"matcher": _CONTEXT_MATCHER, "hooks": [self._context_hook()]})
            hooks = config.data.setdefault("hooks", {})
            if groups:
                hooks["SessionStart"] = groups
            else:
                hooks.pop("SessionStart", None)
                if not hooks:
                    del config.data["hooks"]
            backup = self._save(config)
            return {**self._describe_context(), "backup": str(backup) if backup else None}

    def set_rules(self, file_id: str, enabled: bool) -> dict[str, Any]:
        """Schreibt die Speicherregeln in die Anweisungsdatei eines Programms oder nimmt sie wieder heraus."""
        with self._lock:
            file = next((f for f in RULES_FILES if f.id == file_id), None)
            if file is None:
                raise KeyError(file_id)
            state = self._describe_rules(file)
            if state["state"] in {"missing", "unreadable"}:
                raise IntegrationError(state["detail"] or f"{file.name} wurde auf diesem Rechner nicht gefunden.")
            path = file.locate(self._places)[0].resolve()
            raw = path.read_bytes() if path.is_file() else None
            text = (raw or b"").decode()
            changed = with_rules(text) if enabled else without_rules(text)
            backup = None
            if changed != text:
                try:
                    backup = _replace_file(path, raw, changed.encode())
                except OSError as exc:
                    raise IntegrationError(f"{path} konnte nicht geschrieben werden: {exc}") from exc
            return {**self._describe_rules(file), "backup": str(backup) if backup else None}

    def _describe_rules(self, file: RulesFile) -> dict[str, Any]:
        path, marks = file.locate(self._places)
        state, detail = "missing", None
        if any(mark.exists() for mark in marks):
            try:
                text = path.read_bytes().decode() if path.is_file() else ""
                if file.must_exist and not text.strip():
                    detail = f"{path} fehlt noch. Bitte {file.name} einmal starten, dann legt es die Datei an."
                else:
                    state = "on" if has_current_rules(text) else "off" if find_rules(text) is None else "outdated"
            except (BrokenRulesBlock, UnicodeDecodeError, OSError) as exc:
                reason = "Die Datei ist kein UTF-8-Text." if isinstance(exc, UnicodeDecodeError) else str(exc)
                state, detail = "unreadable", f"{path}: {reason}"
        return {"id": file.id, "name": file.name, "state": state, "detail": detail, "path": str(path)}

    def _describe_context(self) -> dict[str, Any]:
        path = _claude_code_settings(self._places)
        state, detail, switch = "missing", None, None
        if path.parent.is_dir():
            try:
                found = self._context_hooks(self._session_hooks(_ConfigFile(path)))
                state = "off" if not found else "on" if found == [self._context_hook()] else "other"
                switch = next((s for s in map(self._switch, found) if s), None)
            except (IntegrationError, OSError) as exc:
                state, detail = "unreadable", str(exc)
        return {"state": state, "detail": detail, "config_path": str(path), "switch": switch}

    @staticmethod
    def _context_hooks(groups: list[Any]) -> list[Any]:
        return [
            hook
            for group in groups
            if isinstance(group, dict) and isinstance(group.get("hooks"), list)
            for hook in group["hooks"]
            if _is_context_hook(hook)
        ]

    def _context_hook(self) -> dict[str, Any]:
        entry = self._entry("")
        args = ["context" if arg == "mcp" else arg for arg in entry["args"]]
        return {"type": "command", "command": entry["command"], "args": args, "timeout": 30}

    @staticmethod
    def _session_hooks(config: _ConfigFile) -> list[Any]:
        hooks = config.data.get("hooks", {})
        groups = hooks.get("SessionStart", []) if isinstance(hooks, dict) else None
        if not isinstance(groups, list):
            raise IntegrationError(f"{config.path}: hooks hat einen unerwarteten Aufbau.")
        return list(groups)

    def _last_saved(self) -> dict[str, int | None]:
        """Je Programm der Zeitpunkt der letzten eigenen Notiz in dieser Datenbank, in Sekunden seit 1970."""
        with self._engine.storage.read_connection() as conn:
            # Übernommene Hermes-Dateien tragen seinen Namen, gespeichert hat sie aber SYNAPSE.
            rows = conn.execute(
                """
                SELECT agent_id, MAX(created_at) FROM episodic_traces
                WHERE substr(episode_id, 1, ?) <> ? GROUP BY agent_id
                """,
                (len(IMPORT_PREFIX), IMPORT_PREFIX),
            ).fetchall()
        saved = {str(row[0]): int(row[1]) for row in rows}
        return {program.id: saved.get(program.agent_id) for program in PROGRAMS}

    def _program(self, program_id: str) -> Program:
        program = next((p for p in PROGRAMS if p.id == program_id), None)
        if program is None:
            raise KeyError(program_id)
        return program

    def _describe(self, program: Program) -> dict[str, Any]:
        path, marks = program.locate(self._places)
        state, detail, switch = "available", None, None
        if not any(mark.exists() for mark in marks):
            state = "missing"
        else:
            try:
                servers = self._servers(_ConfigFile(path), program, create=False)
                entry = next((e for name, e in servers.items() if _is_synapse(str(name), e)), None)
                if entry is not None:
                    state, detail = self._compare(entry)
                    switch = self._switch(entry)
            except (IntegrationError, OSError) as exc:
                state, detail = "unreadable", str(exc)
        return {
            "id": program.id,
            "name": program.name,
            "state": state,
            "detail": detail,
            "config_path": str(path),
            "reload_hint": program.reload_hint,
            "switch": switch,
        }

    def _entry_database(self, entry: Mapping[str, Any]) -> Path:
        data_dir = _env(entry).get("SYNAPSE_DATA_DIR") or self._paths.data_dir
        return _database(entry, Path(str(data_dir)) / "synapse.db")

    def _switch(self, entry: Mapping[str, Any]) -> dict[str, Any] | None:
        """Was ein Umstellen des Eintrags an der Datenbank änderte; None, wenn er schon diese nutzt."""
        current = self._entry_database(entry)
        if _same_path(current, self._paths.db_path):
            return None
        before, after = _database_info(current), _database_info(self._paths.db_path)
        # Nicht lesbar zählt vorsichtshalber als gefüllt (vorher) und als leer (nachher).
        to_empty = before["notes"] != 0 and not after["notes"]
        return {"current": before, "target": after, "to_empty": to_empty}

    @staticmethod
    def _confirm_switch(name: str, switch: Mapping[str, Any] | None, replace: str | None, accept_empty: bool) -> None:
        if switch is None:
            return
        before, after = switch["current"], switch["target"]
        if replace is None or not _same_path(Path(replace), Path(before["path"])):
            raise SwitchNotConfirmed(
                f"{name} nutzt bisher die Datenbank {before['path']} ({_notes_text(before)}). Das Umstellen auf "
                f"{after['path']} ({_notes_text(after)}) bitte erst bestätigen."
            )
        if switch["to_empty"] and not accept_empty:
            raise SwitchNotConfirmed(
                f"Die Datenbank {after['path']} ist {_notes_text(after)}. {name} sähe danach keine der Notizen aus "
                f"{before['path']} ({_notes_text(before)}) mehr. Das bitte ein zweites Mal bestätigen."
            )

    def _compare(self, entry: Mapping[str, Any]) -> tuple[str, str | None]:
        wanted = self._entry("")
        command = str(entry.get("command", ""))
        same = (
            _same_path(Path(command), Path(wanted["command"]))
            and "mcp" in _args(entry)
            and _same_path(self._entry_database(entry), self._paths.db_path)
        )
        if not same:
            return "other", command or None
        if entry.get("disabled") is True or entry.get("enabled") is False:
            return "disabled", None
        return "connected", None

    @staticmethod
    def _servers(config: _ConfigFile, program: Program, *, create: bool) -> Any:
        servers = config.data.get(program.section)
        if servers is None:
            servers = {}
            if create:
                config.data[program.section] = servers
                servers = config.data[program.section]
        if not isinstance(servers, dict):
            raise IntegrationError(f"{config.path}: {program.section} hat einen unerwarteten Aufbau.")
        return servers

    @staticmethod
    def _save(config: _ConfigFile) -> Path | None:
        try:
            return config.save()
        except OSError as exc:
            raise IntegrationError(f"{config.path} konnte nicht geschrieben werden: {exc}") from exc

    def _entry(self, agent_id: str, *, needs_type: bool = False) -> dict[str, Any]:
        frozen = bool(getattr(sys, "frozen", False))
        start = [] if frozen else ["-m", "synapse_cls"]
        entry: dict[str, Any] = {"type": "stdio"} if needs_type else {}
        return entry | {
            "command": sys.executable,
            "args": [*start, "--mode", "mcp", "--db-path", str(self._paths.db_path)],
            "env": {
                **_system_env(),
                "SYNAPSE_DATA_DIR": str(self._paths.data_dir),
                "SYNAPSE_CONFIG_DIR": str(self._paths.config_dir),
                "SYNAPSE_MCP_AGENT_ID": agent_id,
            },
        }

    def _allow(self, agent_id: str) -> AgentPolicy:
        """Legt fehlende Rechte wie bei Claude an: merken ja, überschreiben und löschen nein."""
        existing = self._engine.get_agent_policy(agent_id)
        if existing is not None:
            return existing
        return self._engine.update_agent_policy(
            admin_agent_id="system_admin",
            target_agent_id=agent_id,
            max_trust_bucket=TrustBucket.VERIFIED_AGENT,
            can_write=True,
            can_reconsolidate=False,
            can_unlearn=False,
            rate_limit_per_min=300,
        )


def _system_env() -> dict[str, str]:
    """Was Windows-Programme zum Start brauchen; Hermes reicht Unterprozessen davon laut Anleitung nur PATH weiter."""
    if sys.platform != "win32":
        return {}
    return {key: os.environ[key] for key in ("SYSTEMROOT", "TEMP", "USERPROFILE") if os.environ.get(key)}


def _shell_line(parts: list[str]) -> str:
    return subprocess.list2cmdline(parts) if sys.platform == "win32" else shlex.join(parts)


def _toml(entry: Mapping[str, Any]) -> str:
    # JSON-Zeichenketten und -Listen sind gültiges TOML, solange nichts außerhalb der BMP maskiert wird.
    def value(item: Any) -> str:
        return json.dumps(item, ensure_ascii=False)

    return "\n".join(
        [
            f"[mcp_servers.{ENTRY_NAME}]",
            f"command = {value(entry['command'])}",
            f"args = {value(entry['args'])}",
            "",
            f"[mcp_servers.{ENTRY_NAME}.env]",
            *(f"{key} = {value(item)}" for key, item in entry["env"].items()),
        ]
    )
