"""Eigenes Fenster für die Oberfläche (pywebview mit WebView2).

Nur der Desktop-Modus lädt dieses Modul. pywebview wird erst innerhalb der Funktionen importiert, damit selbst ein
versehentlicher Import im MCP-Modus nichts nachlädt und stdout unberührt bleibt.
"""

from __future__ import annotations

import contextlib
import ctypes
import html
import json
import logging
import re
import sys
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode

from synapse_cls.desktop import LaunchCodes

logger = logging.getLogger(__name__)

TITLE = "SYNAPSE-CLS"
BACKGROUND = "#0B0F17"
STATE_FILE = "desktop-window.json"
MIN_SIZE = (1024, 680)
DEFAULT_SIZE = (1366, 820)
CHILD_SIZE = (1100, 760)
CHILD_MIN_SIZE = (720, 520)
ZOOM_RANGE = (90.0, 125.0)
# Ein Fenster gilt als erreichbar, wenn so viel von seiner Titelleiste auf einem Bildschirm liegt.
_VISIBLE_PART = (160, 40)
_MAX_SIZE = 16_384
_MAX_EXPORT_CHARS = 64 * 1024 * 1024
_QUERY_KEYS = ("window", "session", "adapter", "detached")
_QUERY_VALUE = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")
# pywebview erlaubt in der Beschreibung nur Buchstaben, Ziffern und Leerzeichen.
_FILE_TYPES = {"csv": "CSV Tabelle", "json": "JSON Datei", "log": "Log Datei", "txt": "Textdatei", "md": "Markdown Datei"}
_WEBVIEW2_CLIENT = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
_DWMWA_USE_IMMERSIVE_DARK_MODE = 20
_DWMWA_CAPTION_COLOR = 35
# #101622 (surface-container-low) als COLORREF 0x00BBGGRR: Die Titelleiste geht in die Kopfzeile über.
_CAPTION_COLOR = 0x00221610
_SW_RESTORE = 9
_APP_ID = "SYNAPSE-CLS.Desktop"
_ICON_NAME = "synapse-cls.ico"


# ---------------------------------------------------------------------------------------------------------------------
# Reine Hilfen (ohne pywebview testbar)
# ---------------------------------------------------------------------------------------------------------------------


@dataclass
class WindowState:
    width: int = DEFAULT_SIZE[0]
    height: int = DEFAULT_SIZE[1]
    x: int | None = None
    y: int | None = None
    maximized: bool = False


def load_window_state(path: Path, screens: list[tuple[int, int, int, int]]) -> WindowState:
    """Liest Größe, Lage und Maximiert-Zustand; eine Lage außerhalb aller Bildschirme wird verworfen."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        state = WindowState(
            width=int(raw["width"]),
            height=int(raw["height"]),
            x=None if raw.get("x") is None else int(raw["x"]),
            y=None if raw.get("y") is None else int(raw["y"]),
            maximized=bool(raw.get("maximized", False)),
        )
    except (OSError, ValueError, KeyError, TypeError):
        state = WindowState()
    largest_w = max((w for _x, _y, w, _h in screens), default=_MAX_SIZE)
    largest_h = max((h for _x, _y, _w, h in screens), default=_MAX_SIZE)
    state.width = min(max(state.width, MIN_SIZE[0]), max(MIN_SIZE[0], largest_w))
    state.height = min(max(state.height, MIN_SIZE[1]), max(MIN_SIZE[1], largest_h))
    if state.x is None or state.y is None or not _reachable(state, screens):
        state.x = state.y = None
    else:
        _pull_onto_screen(state, screens)
    return state


def _reachable(state: WindowState, screens: list[tuple[int, int, int, int]]) -> bool:
    assert state.x is not None and state.y is not None
    for sx, sy, sw, sh in screens:
        overlap_w = min(state.x + state.width, sx + sw) - max(state.x, sx)
        title_inside = sy <= state.y <= sy + sh - _VISIBLE_PART[1]
        if overlap_w >= _VISIBLE_PART[0] and title_inside:
            return True
    return False


def _pull_onto_screen(state: WindowState, screens: list[tuple[int, int, int, int]]) -> None:
    """Rückt ein Fenster, das über den Rand ragt, ganz auf den Bildschirm, den es am meisten bedeckt."""
    assert state.x is not None and state.y is not None
    x, y = state.x, state.y

    def covered(screen: tuple[int, int, int, int]) -> int:
        sx, sy, sw, sh = screen
        w = min(x + state.width, sx + sw) - max(x, sx)
        h = min(y + state.height, sy + sh) - max(y, sy)
        return max(0, w) * max(0, h)

    sx, sy, sw, sh = max(screens, key=covered)
    # Breiter oder höher als dieser Bildschirm: links bzw. oben bündig, damit die Titelleiste sichtbar bleibt.
    state.x = max(sx, min(x, sx + sw - state.width))
    state.y = max(sy, min(y, sy + sh - state.height))


def save_window_state(path: Path, state: WindowState) -> None:
    try:
        path.write_text(json.dumps(asdict(state)), encoding="utf-8")
    except OSError as exc:
        logger.warning("Fensterzustand konnte nicht gespeichert werden: %s", exc)


def window_query(query: str) -> dict[str, str]:
    """Lässt aus der Anfrage der Oberfläche nur bekannte Schlüssel mit harmlosen Werten durch."""
    allowed: dict[str, str] = {}
    for key, value in parse_qsl(query.lstrip("?"), keep_blank_values=False):
        if key in _QUERY_KEYS and key not in allowed and _QUERY_VALUE.match(value):
            allowed[key] = value
    return allowed


def file_types(name: str) -> tuple[str, ...]:
    suffix = Path(name).suffix.lower().lstrip(".")
    if not suffix or not suffix.isalnum():
        return ("Alle Dateien (*.*)",)
    label = _FILE_TYPES.get(suffix, f"{suffix.upper()} Datei")
    return (f"{label} (*.{suffix})", "Alle Dateien (*.*)")


def window_title(area: str) -> str:
    area = " ".join(area.split())[:80]
    return f"{area} – {TITLE}" if area else TITLE


def has_webview2() -> bool:
    """Prüft wie von Microsoft beschrieben, ob die WebView2-Laufzeit installiert ist."""
    if sys.platform != "win32":
        return True
    import winreg

    places = [
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\{_WEBVIEW2_CLIENT}"),
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\{_WEBVIEW2_CLIENT}"),
        (winreg.HKEY_CURRENT_USER, rf"Software\{_WEBVIEW2_CLIENT}"),
    ]
    for root, key in places:
        try:
            with winreg.OpenKey(root, key) as handle:
                version, _kind = winreg.QueryValueEx(handle, "pv")
        except OSError:
            continue
        if str(version) not in {"", "0.0.0.0"}:
            return True
    return False


def unavailable_reason() -> str | None:
    """Warum kein eigenes Fenster möglich ist; None, wenn es geht."""
    try:
        import webview  # noqa: F401
    except Exception as exc:  # pythonnet meldet fehlende .NET-Teile mit beliebigen Ausnahmen
        return f"Die Fensterbibliothek ließ sich nicht laden ({exc})."
    if not has_webview2():
        return (
            "Die Microsoft-Edge-WebView2-Laufzeit fehlt. Sie ist kostenlos bei Microsoft erhältlich "
            "(„WebView2 Runtime“, Evergreen-Installer)."
        )
    return None


def find_icon() -> Path | None:
    """Das App-Symbol: in der EXE neben den entpackten Dateien, im Quelltext unter installers/windows."""
    candidates = [Path(str(getattr(sys, "_MEIPASS", ""))) / _ICON_NAME] if getattr(sys, "_MEIPASS", None) else []
    candidates.append(Path(__file__).resolve().parents[2] / "installers" / "windows" / _ICON_NAME)
    return next((path for path in candidates if path.is_file()), None)


def loading_html(status: str, *, error: str | None = None) -> str:
    """Ladebildschirm in der Hintergrundfarbe der App; erscheint, bevor die Datenbank offen ist."""
    message = html.escape(error or status)
    tone = "#FB7185" if error else "#94A3B8"
    hint = (
        '<p class="hint">Das Fenster lässt sich schließen. Hilfe: SYNAPSE aus einem Terminal starten, '
        "dann stehen die Einzelheiten dort.</p>"
        if error
        else ""
    )
    return f"""<!doctype html>
<html lang="de"><head><meta charset="utf-8"><title>{TITLE}</title>
<style>
  html, body {{ margin: 0; height: 100%; background: {BACKGROUND}; color: #F1F5F9; overflow: hidden;
    font: 14px/20px "Segoe UI Variable Text", "Segoe UI", system-ui, sans-serif; user-select: none; cursor: default; }}
  main {{ height: 100%; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 16px;
    animation: in 200ms cubic-bezier(0.2, 0, 0, 1) both; }}
  .mark {{ width: 56px; height: 56px; border-radius: 10px; background: #003640; border: 1px solid #06B6D4;
    display: flex; align-items: center; justify-content: center; }}
  h1 {{ margin: 0; font-size: 20px; line-height: 28px; font-weight: 600; letter-spacing: -0.01em; }}
  #status {{ margin: 0; color: {tone}; min-height: 20px; max-width: 560px; text-align: center; }}
  .hint {{ margin: 0; color: #94A3B8; font-size: 12px; line-height: 16px; max-width: 480px; text-align: center; }}
  .bar {{ width: 160px; height: 2px; border-radius: 2px; background: #1E293B; overflow: hidden;
    visibility: {"hidden" if error else "visible"}; }}
  .bar::after {{ content: ""; display: block; width: 40%; height: 100%; background: #06B6D4;
    animation: slide 1.2s cubic-bezier(0.4, 0, 0.2, 1) infinite; }}
  @keyframes slide {{ from {{ transform: translateX(-100%); }} to {{ transform: translateX(250%); }} }}
  @keyframes in {{ from {{ opacity: 0; }} to {{ opacity: 1; }} }}
  @media (prefers-reduced-motion: reduce) {{ main, .bar::after {{ animation: none; }} }}
</style></head>
<body><main>
  <div class="mark" aria-hidden="true">
    <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="#06B6D4" stroke-width="1.75"
      stroke-linecap="round" stroke-linejoin="round"><rect x="5" y="5" width="14" height="14" rx="2"/>
      <rect x="9" y="9" width="6" height="6" rx="1"/><path d="M9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3"/>
    </svg>
  </div>
  <h1>{TITLE}</h1>
  <div class="bar" aria-hidden="true"></div>
  <p id="status" role="status">{message}</p>
  {hint}
</main>
<script>window.__synapseStatus = function (text) {{ document.getElementById('status').textContent = text; }};</script>
</body></html>"""


# ---------------------------------------------------------------------------------------------------------------------
# Fenster
# ---------------------------------------------------------------------------------------------------------------------


class _Bridge:
    """Die wenigen Methoden, die die Oberfläche als window.pywebview.api aufrufen darf.

    RATIONALE: pywebview veröffentlicht jede öffentliche Methode und jedes öffentliche Attribut. Alles andere liegt
    deshalb hinter Namen mit Unterstrich.
    """

    def __init__(self, app: DesktopApp) -> None:
        self._app = app
        self._window: Any = None

    def open_window(self, query: str = "") -> bool:
        return self._app.open_window(str(query))

    def save_file(self, name: str, text: str) -> dict[str, Any]:
        return self._app.save_file(self._window, str(name), str(text))

    def set_title(self, text: str = "") -> None:
        self._app.set_title(self._window, str(text))

    def toggle_maximize(self) -> None:
        self._app.toggle_maximize(self._window)

    def get_window_state(self) -> dict[str, Any]:
        return self._app.window_state(self._window)

    def set_zoom(self, percent: float = 100) -> float:
        return self._app.set_zoom(self._window, percent)


class DesktopApp:
    """Hauptfenster mit Ladebildschirm, weitere Fenster für die Oberfläche und der gespeicherte Fensterzustand."""

    def __init__(self, config_dir: Path, storage_dir: Path, *, debug: bool = False) -> None:
        self._state_path = config_dir / STATE_FILE
        self._storage_dir = storage_dir
        self._debug = debug
        self._lock = threading.Lock()
        self._state = WindowState()
        self._main: Any = None
        self._children: list[Any] = []
        self._hwnds: dict[str, int] = {}
        self._minimized: set[str] = set()
        self._maximized: set[str] = set()
        self._base_url: str | None = None
        self._codes: LaunchCodes | None = None
        self._boot_thread: threading.Thread | None = None
        self._pending_status: str | None = None
        self._main_loaded = False
        self._closing = False
        self._menus_enabled: set[str] = set()

    # -- Lebenszyklus -------------------------------------------------------------------------------------------------

    def run(self, boot: Callable[[], None]) -> None:
        """Zeigt sofort das Fenster, startet `boot` in einem Hintergrund-Thread und blockiert bis zum Schließen."""
        import webview

        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
        if sys.platform == "win32":
            # Eigene Gruppe in der Taskleiste, auch wenn SYNAPSE aus dem Quelltext mit python.exe läuft.
            with contextlib.suppress(Exception):
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(_APP_ID)  # type: ignore[attr-defined]
        try:
            screens = [(int(s.x), int(s.y), int(s.width), int(s.height)) for s in webview.screens]
        except Exception as exc:
            logger.warning("Bildschirme nicht lesbar: %s", exc)
            screens = []
        self._state = load_window_state(self._state_path, screens)
        bridge = _Bridge(self)
        window = webview.create_window(
            TITLE,
            html=loading_html("Datenbank wird geöffnet …"),
            js_api=bridge,
            width=self._state.width,
            height=self._state.height,
            x=self._state.x,
            y=self._state.y,
            min_size=MIN_SIZE,
            maximized=self._state.maximized,
            background_color=BACKGROUND,
            text_select=False,
            zoomable=False,
            draggable=False,
        )
        bridge._window = window
        self._main = window
        self._watch(window, track_state=True)
        self._storage_dir.mkdir(parents=True, exist_ok=True)
        # Ohne private_mode=False wären localStorage (Einstellungen, Fensterlayout) nach jedem Start leer.
        icon = find_icon()
        webview.start(
            self._start_boot,
            (boot,),
            private_mode=False,
            storage_path=str(self._storage_dir),
            debug=self._debug,
            icon=str(icon) if icon is not None else None,
        )

    def _start_boot(self, boot: Callable[[], None]) -> None:
        self._boot_thread = threading.current_thread()
        boot()

    def join_boot(self, timeout: float) -> None:
        thread = self._boot_thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)

    def status(self, text: str) -> None:
        """Neuer Text im Ladebildschirm. Wartet nicht auf die Seite: Der Server-Start darf dafür nicht stehen bleiben.

        Ist der Ladebildschirm noch nicht geladen, zeigt `_watch` den Text, sobald er es ist.
        """
        window = self._main
        if window is None or self._base_url is not None:
            return
        # Eigenes Merkmal statt events.loaded: pywebview setzt das erst nach dem Start der Ereignis-Threads. Unter der
        # Sperre zeigt den Text so sicher einer von beiden, dieser Aufruf oder _watch.
        with self._lock:
            self._pending_status = text
            loaded = self._main_loaded
        if loaded:
            self._show_status(window)

    def _show_status(self, window: Any) -> None:
        text = self._pending_status
        if text is None or self._base_url is not None:
            return
        # run_js statt evaluate_js: braucht pywebviews Brücke nicht, das Skript stammt vom Ladebildschirm selbst.
        with contextlib.suppress(Exception):
            window.run_js(f"window.__synapseStatus && window.__synapseStatus({json.dumps(text)})")

    def fail(self, message: str) -> None:
        # Sonst schriebe _watch den letzten Ladehinweis über die Fehlermeldung, sobald die Fehlerseite geladen ist.
        self._pending_status = None
        window = self._main
        if window is not None:
            with contextlib.suppress(Exception):
                window.load_html(loading_html("", error=f"SYNAPSE konnte nicht starten: {message}"))

    def show_ui(self, url: str, codes: LaunchCodes) -> None:
        """Der Server antwortet: Das Hauptfenster lädt die Oberfläche, schon angemeldet."""
        self._base_url, self._codes = url, codes
        if self._main is not None:
            self._main.load_url(f"{url}/?shell=desktop#code={codes.issue()}")

    def close_all(self) -> None:
        """Schließt alle Fenster; danach kehrt run() zurück."""
        with self._lock:
            windows = [*self._children, self._main]
            self._children.clear()
        for window in windows:
            if window is not None:
                with contextlib.suppress(Exception):
                    window.destroy()

    # -- Ereignisse ---------------------------------------------------------------------------------------------------

    def _watch(self, window: Any, *, track_state: bool) -> None:
        uid = str(window.uid)

        def on_shown() -> None:
            hwnd = _native_handle(window)
            if hwnd:
                self._hwnds[uid] = hwnd
                _dark_title_bar(hwnd)

        def on_minimized() -> None:
            self._minimized.add(uid)
            _notify_hidden(window, hidden=True)

        def on_maximized() -> None:
            self._maximized.add(uid)
            if uid in self._minimized:
                self._minimized.discard(uid)
                _notify_hidden(window, hidden=False)

        def on_restored() -> None:
            self._maximized.discard(uid)
            if uid in self._minimized:
                self._minimized.discard(uid)
                _notify_hidden(window, hidden=False)

        def on_loaded() -> None:
            # Browser-Menüs nur in Textfeldern (Ausschneiden/Kopieren/Einfügen); den Rest unterdrückt die
            # Oberfläche selbst. Ohne debug schaltet pywebview die Menüs sonst überall ab.
            if not self._debug and uid not in self._menus_enabled:
                self._menus_enabled.add(uid)
                _with_webview(window, _enable_default_menus)
            if track_state:
                with self._lock:
                    self._main_loaded = True
                self._show_status(window)

        window.events.shown += on_shown
        window.events.loaded += on_loaded
        window.events.minimized += on_minimized
        window.events.maximized += on_maximized
        window.events.restored += on_restored
        if track_state:
            window.events.moved += self._on_moved
            window.events.resized += self._on_resized
            window.events.closing += self._on_main_closing
        else:
            window.events.closed += lambda: self._forget(window)

    def _on_moved(self, x: int, y: int) -> None:
        if self._main is not None and str(self._main.uid) not in self._maximized | self._minimized:
            self._state.x, self._state.y = int(x), int(y)

    def _on_resized(self, width: int, height: int) -> None:
        if self._main is not None and str(self._main.uid) not in self._maximized | self._minimized:
            self._state.width, self._state.height = int(width), int(height)

    def _on_main_closing(self) -> None:
        if self._closing:
            return
        self._closing = True
        main = self._main
        if main is not None:
            self._state.maximized = str(main.uid) in self._maximized
            if not self._state.maximized and str(main.uid) not in self._minimized:
                with contextlib.suppress(Exception):
                    self._state.x, self._state.y = int(main.x), int(main.y)
                    self._state.width, self._state.height = int(main.width), int(main.height)
        save_window_state(self._state_path, self._state)
        # Weitere Fenster gehören zu dieser Instanz: Mit dem Hauptfenster endet SYNAPSE.
        with self._lock:
            children = list(self._children)
            self._children.clear()
        for child in children:
            with contextlib.suppress(Exception):
                child.destroy()

    def _forget(self, window: Any) -> None:
        with self._lock:
            if window in self._children:
                self._children.remove(window)
        self._hwnds.pop(str(window.uid), None)

    # -- Aufrufe aus der Oberfläche ------------------------------------------------------------------------------------

    def open_window(self, query: str) -> bool:
        import webview

        if self._base_url is None or self._codes is None or self._closing:
            return False
        params = {"shell": "desktop", **window_query(query)}
        url = f"{self._base_url}/?{urlencode(params)}#code={self._codes.issue()}"
        bridge = _Bridge(self)
        x = y = None
        main = self._main
        if main is not None and str(main.uid) not in self._maximized:
            with contextlib.suppress(Exception):
                x, y = int(main.x) + 32, int(main.y) + 32
        child = webview.create_window(
            TITLE,
            url,
            js_api=bridge,
            width=CHILD_SIZE[0],
            height=CHILD_SIZE[1],
            x=x,
            y=y,
            min_size=CHILD_MIN_SIZE,
            background_color=BACKGROUND,
            text_select=False,
            zoomable=False,
            draggable=False,
        )
        if child is None:
            return False
        bridge._window = child
        with self._lock:
            self._children.append(child)
        self._watch(child, track_state=False)
        return True

    def save_file(self, window: Any, name: str, text: str) -> dict[str, Any]:
        import webview

        if window is None or len(text) > _MAX_EXPORT_CHARS:
            return {"saved": False}
        safe_name = Path(name.replace("\\", "/")).name.strip() or "export.txt"
        downloads = Path.home() / "Downloads"
        result = window.create_file_dialog(
            webview.FileDialog.SAVE,
            directory=str(downloads if downloads.is_dir() else Path.home()),
            save_filename=safe_name,
            file_types=file_types(safe_name),
        )
        if not result:
            return {"saved": False}
        target = Path(result if isinstance(result, str) else result[0])
        try:
            target.write_text(text, encoding="utf-8", newline="")
        except OSError as exc:
            return {"saved": False, "error": str(exc)}
        return {"saved": True, "path": str(target), "name": target.name}

    def set_title(self, window: Any, area: str) -> None:
        if window is not None:
            with contextlib.suppress(Exception):
                window.title = window_title(area)

    def toggle_maximize(self, window: Any) -> None:
        if window is None:
            return
        with contextlib.suppress(Exception):
            if str(window.uid) in self._maximized:
                window.restore()
            else:
                window.maximize()

    def set_zoom(self, window: Any, percent: float) -> float:
        """Einstellung „Oberflächengröße“: WebView2-Zoom statt Browser-Zoom, auf 90–125 % begrenzt."""
        factor = clamp_zoom(percent) / 100
        if window is not None:
            _with_webview(window, lambda control: setattr(control, "ZoomFactor", factor))
        return round(factor * 100)

    def window_state(self, window: Any) -> dict[str, Any]:
        uid = str(window.uid) if window is not None else ""
        return {
            "maximized": uid in self._maximized,
            "minimized": uid in self._minimized,
            "main": window is self._main,
        }

    def focus(self) -> None:
        """Zweiter Doppelklick: Hauptfenster wiederherstellen und nach vorne holen."""
        main = self._main
        if main is None:
            return
        hwnd = self._hwnds.get(str(main.uid))
        if sys.platform == "win32" and hwnd:
            user32 = ctypes.windll.user32  # type: ignore[attr-defined]
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, _SW_RESTORE)
            user32.SetForegroundWindow(hwnd)
            return
        with contextlib.suppress(Exception):
            if str(main.uid) in self._minimized:
                main.restore()
            main.show()


def clamp_zoom(percent: float) -> float:
    try:
        value = float(percent)
    except (TypeError, ValueError):
        return 100.0
    if value != value:  # NaN
        return 100.0
    return min(ZOOM_RANGE[1], max(ZOOM_RANGE[0], value))


def _with_webview(window: Any, action: Callable[[Any], None]) -> bool:
    """Führt `action` mit dem WebView2-Steuerelement im UI-Thread des Fensters aus (nur WinForms/EdgeChromium)."""
    form = getattr(window, "native", None)
    control = getattr(getattr(form, "browser", None), "webview", None)
    if form is None or control is None:
        return False
    try:
        from System import Func, Type  # type: ignore[import-not-found]  # pythonnet, nur im Desktop-Modus

        form.Invoke(Func[Type](lambda: action(control)))
    except Exception:  # kosmetisch, das Fenster funktioniert auch ohne
        logger.debug("WebView2-Einstellung nicht übernommen", exc_info=True)
        return False
    return True


def hidden_script(hidden: bool) -> str:
    """Skript für die Oberfläche: minimiert halten Daueranimationen an (siehe src/adapters/windowVisibility.ts)."""
    return f"window.dispatchEvent(new CustomEvent('synapse:window-hidden',{{detail:{'true' if hidden else 'false'}}}))"


def _notify_hidden(window: Any, *, hidden: bool) -> None:
    """WebView2 meldet der Seite ein minimiertes Fenster nicht zuverlässig; ohne Warten auf das Ergebnis."""
    script = hidden_script(hidden)
    _with_webview(window, lambda control: control.ExecuteScriptAsync(script))


def _enable_default_menus(control: Any) -> None:
    core = control.CoreWebView2
    if core is not None:
        core.Settings.AreDefaultContextMenusEnabled = True


def _native_handle(window: Any) -> int:
    with contextlib.suppress(Exception):
        return int(window.native.Handle.ToInt64())
    return 0


def _dark_title_bar(hwnd: int) -> None:
    """Native Titelleiste behalten (Snap-Layouts, Doppelklick), aber dunkel und in der Farbe der Kopfzeile."""
    if sys.platform != "win32":
        return
    dwmapi = ctypes.windll.dwmapi  # type: ignore[attr-defined]
    dwmapi.DwmSetWindowAttribute.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
    dark = ctypes.c_int(1)
    dwmapi.DwmSetWindowAttribute(hwnd, _DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(dark), ctypes.sizeof(dark))
    # Windows 10 kennt die Titelfarbe nicht und lehnt still ab.
    color = ctypes.c_uint(_CAPTION_COLOR)
    dwmapi.DwmSetWindowAttribute(hwnd, _DWMWA_CAPTION_COLOR, ctypes.byref(color), ctypes.sizeof(color))
