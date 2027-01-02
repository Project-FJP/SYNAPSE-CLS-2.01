"""Eigenes Fenster: Fensterzustand, erlaubte Anfragen der Oberfläche, Fokus-Ping und Startmodus."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from synapse_cls import SynapseEngine
from synapse_cls.__main__ import _parse_args
from synapse_cls.api.app import create_app
from synapse_cls.desktop import LAUNCH_FOCUS_PATH, LaunchCodes
from synapse_cls.desktop_window import (
    MIN_SIZE,
    WindowState,
    file_types,
    load_window_state,
    loading_html,
    save_window_state,
    window_query,
    window_title,
)

SCREEN = [(0, 0, 1920, 1080)]


def test_window_state_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "w.json"
    save_window_state(path, WindowState(width=1500, height=900, x=40, y=30, maximized=True))
    assert load_window_state(path, SCREEN) == WindowState(width=1500, height=900, x=40, y=30, maximized=True)


def test_window_off_screen_is_centered_and_size_clamped(tmp_path: Path) -> None:
    path = tmp_path / "w.json"
    path.write_text(json.dumps({"width": 300, "height": 99999, "x": 5000, "y": 40, "maximized": False}))
    state = load_window_state(path, SCREEN)
    assert (state.x, state.y) == (None, None)
    assert state.width == MIN_SIZE[0] and state.height == 1080


def test_window_hanging_over_the_edge_is_pulled_onto_its_screen(tmp_path: Path) -> None:
    """Erreichbar, aber teils außerhalb: Das Fenster rückt ganz auf seinen Bildschirm, soweit es dort passt."""
    path = tmp_path / "w.json"
    path.write_text(json.dumps({"width": 1920, "height": 1040, "x": 40, "y": 60, "maximized": False}))
    state = load_window_state(path, SCREEN)
    assert (state.x, state.y, state.width, state.height) == (0, 40, 1920, 1040)

    two = [(0, 0, 1920, 1080), (1920, 0, 2560, 1440)]
    path.write_text(json.dumps({"width": 1366, "height": 820, "x": 3900, "y": 20, "maximized": False}))
    state = load_window_state(path, two)
    assert (state.x, state.y) == (1920 + 2560 - 1366, 20)

    path.write_text(json.dumps({"width": 1366, "height": 820, "x": 100, "y": 50, "maximized": False}))
    assert load_window_state(path, two).x == 100  # passt schon: bleibt, wo es war


@pytest.mark.parametrize("content", ["kaputt", "{}", json.dumps({"width": "x", "height": 1})])
def test_broken_window_state_gives_defaults(tmp_path: Path, content: str) -> None:
    path = tmp_path / "w.json"
    path.write_text(content)
    assert load_window_state(path, SCREEN) == WindowState()


def test_window_query_keeps_only_known_harmless_values() -> None:
    query = "window=dashboard&session=hermes_win_1a2b&evil=1&adapter=<script>&detached=1&window=logs"
    assert window_query(query) == {"window": "dashboard", "session": "hermes_win_1a2b", "detached": "1"}
    assert window_query("?session=a%2F..%2Fb") == {}


def test_file_types_and_title() -> None:
    assert file_types("metrics.csv") == ("CSV Tabelle (*.csv)", "Alle Dateien (*.*)")
    assert file_types("ohne-endung") == ("Alle Dateien (*.*)",)
    assert window_title("Dashboard") == "Dashboard – SYNAPSE-CLS"
    assert window_title("  ") == "SYNAPSE-CLS"


@pytest.mark.parametrize("name", ["a.csv", "a.json", "a.log", "a.md", "a.xyz", "ohne"])
def test_file_types_are_accepted_by_pywebview(name: str) -> None:
    util = pytest.importorskip("webview.util")
    for entry in file_types(name):
        util.parse_file_type(entry)


def test_loading_screen_escapes_errors() -> None:
    page = loading_html("", error="<img src=x onerror=alert(1)>")
    assert "<img" not in page and "&lt;img" in page


def test_focus_route_needs_secret_and_exists_only_with_a_window(tmp_path: Path) -> None:
    eng = SynapseEngine(tmp_path / "s.db")
    codes = LaunchCodes()
    focused: list[bool] = []
    try:
        app = create_app(eng, api_token="t", require_auth=True, launch_codes=codes, focus_callback=lambda: focused.append(True))
        client = TestClient(app)
        assert client.post(LAUNCH_FOCUS_PATH, json={"secret": "falsch"}).status_code == 403
        assert client.post(LAUNCH_FOCUS_PATH, json={"secret": codes.secret}).json() == {"focused": True}
        assert focused == [True]
        without_window = TestClient(create_app(eng, api_token="t", require_auth=True, launch_codes=codes))
        assert without_window.post(LAUNCH_FOCUS_PATH, json={"secret": codes.secret}).status_code == 404
    finally:
        eng.close()


def test_default_mode_is_desktop_and_old_flag_means_browser() -> None:
    assert _parse_args([]).mode == "desktop"
    legacy = _parse_args(["--desktop"])
    assert legacy.mode == "desktop" and legacy.browser is True
    assert _parse_args(["--mode", "mcp"]).browser is False


def test_mcp_mode_does_not_load_the_window_library() -> None:
    """Hermes startet dieselbe EXE mit --mode mcp; pywebview darf dabei nicht geladen werden."""
    import subprocess

    code = (
        "import sys, synapse_cls.__main__ as m; "
        "m._parse_args(['--mode', 'mcp']); "
        "print('webview' in sys.modules, 'synapse_cls.desktop_window' in sys.modules)"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=120)
    assert out.stdout.strip() == "False False"


def test_window_runtime_is_preloaded_only_for_desktop_starts() -> None:
    """Die .NET-Vorabladung läuft vor argparse; MCP-, API- und Browser-Starts dürfen sie nie auslösen."""
    from synapse_cls.__main__ import _starts_desktop

    assert _starts_desktop([]) is True
    assert _starts_desktop(["--db-path", "x.db"]) is True
    assert _starts_desktop(["--mode", "desktop"]) is True
    assert _starts_desktop(["--mode=desktop", "--port", "8001"]) is True
    assert _starts_desktop(["--mode", "mcp"]) is False
    assert _starts_desktop(["--mode=mcp", "--db-path", "x.db"]) is False
    assert _starts_desktop(["--mode", "api"]) is False
    assert _starts_desktop(["--mode", "selftest"]) is False
    assert _starts_desktop(["--desktop"]) is False
    assert _starts_desktop(["--mode", "desktop", "--browser"]) is False


def test_window_waits_until_dotnet_is_preloaded(monkeypatch: pytest.MonkeyPatch) -> None:
    """pythonnet verträgt keine zwei Threads, die zugleich .NET laden: Vor dem Fenster wartet der Start das Vorladen ab."""
    import inspect
    import threading
    import time

    import synapse_cls.__main__ as entry

    done = threading.Event()
    preload = threading.Thread(target=lambda: (time.sleep(0.2), done.set()))
    preload.start()
    monkeypatch.setattr(entry, "_window_runtime", preload)
    entry._wait_for_window_runtime()
    assert done.is_set()

    source = inspect.getsource(entry._run_desktop)
    assert source.index("_wait_for_window_runtime()") < source.index("app.run(boot)")


def test_entry_point_leaves_engine_and_server_for_later() -> None:
    """Startzeit: Einstieg und Argumente laden weder Engine (numpy, pydantic) noch Server noch pywebview.

    Die Desktop-App zeigt ihr Fenster, während diese Module laden; MCP lädt sie in _run, bevor es antwortet.
    """
    import subprocess

    heavy = ("numpy", "pydantic", "fastapi", "uvicorn", "synapse_cls.core.engine", "synapse_cls.api.app", "webview")
    code = f"import sys, synapse_cls.__main__ as m; m._parse_args([]); print([n for n in {heavy!r} if n in sys.modules])"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=120)
    assert out.stdout.strip() == "[]"


def test_package_names_load_on_first_use() -> None:
    """`import synapse_cls` lädt seine öffentlichen Namen erst beim Zugriff (PEP 562); erreichbar bleiben alle."""
    import synapse_cls
    from synapse_cls.core.engine import SynapseEngine as engine_class

    assert synapse_cls.SynapseEngine is engine_class
    assert all(getattr(synapse_cls, name) is not None for name in synapse_cls.__all__)
    assert set(synapse_cls.__all__) <= set(dir(synapse_cls))
    with pytest.raises(AttributeError):
        _ = synapse_cls.GibtEsNicht


class _Handlers:
    """Wie ein pywebview-Ereignis: `+=` hängt an; fire() ruft hier gleich im Test-Thread auf."""

    def __init__(self) -> None:
        self.funcs: list[Callable[[], None]] = []

    def __iadd__(self, func: Callable[[], None]) -> _Handlers:
        self.funcs.append(func)
        return self

    def fire(self) -> None:
        for func in self.funcs:
            func()


class _FakeWindow:
    uid = "master"

    def __init__(self) -> None:
        names = ("shown", "loaded", "minimized", "maximized", "restored", "moved", "resized", "closing", "closed")
        self.events = SimpleNamespace(**{name: _Handlers() for name in names})
        self.scripts: list[str] = []
        self.pages: list[str] = []

    def run_js(self, script: str) -> None:
        self.scripts.append(script)

    def load_html(self, html: str) -> None:
        self.pages.append(html)


def test_loading_hint_does_not_hold_up_the_start(tmp_path: Path) -> None:
    """Der Server-Start wartet nicht auf den Ladebildschirm: Den letzten Hinweis zeigt das Fenster, sobald es geladen ist."""
    from synapse_cls.desktop_window import DesktopApp

    app = DesktopApp(tmp_path, tmp_path / "webview")
    window = _FakeWindow()
    app._main = window
    app._watch(window, track_state=True)

    app.status("Oberfläche wird geladen …")
    assert window.scripts == []
    window.events.loaded.fire()
    assert window.scripts == [f"window.__synapseStatus && window.__synapseStatus({json.dumps('Oberfläche wird geladen …')})"]
    app.status("Gleich da")
    assert window.scripts[-1].endswith(f"({json.dumps('Gleich da')})")

    app.fail("kaputt")
    window.events.loaded.fire()  # Fehlerseite geladen: Kein alter Hinweis überschreibt die Meldung.
    assert len(window.scripts) == 2 and "kaputt" in window.pages[-1]


def test_ui_scale_is_clamped_for_the_webview_zoom() -> None:
    """Einstellung „Oberflächengröße“: 90–125 %, Unsinn fällt auf 100 % zurück."""
    from synapse_cls.desktop_window import clamp_zoom

    assert clamp_zoom(100) == 100
    assert clamp_zoom(80) == 90
    assert clamp_zoom(200) == 125
    assert clamp_zoom("110") == 110
    assert clamp_zoom("abc") == 100
    assert clamp_zoom(float("nan")) == 100


def test_minimized_window_tells_the_page_to_pause() -> None:
    """Minimiert hält die Oberfläche Daueranimationen an: Ereignisname und Wert wie in windowVisibility.ts."""
    from synapse_cls.desktop_window import hidden_script

    assert hidden_script(True) == "window.dispatchEvent(new CustomEvent('synapse:window-hidden',{detail:true}))"
    assert hidden_script(False).endswith("{detail:false}))")
    source = (Path(__file__).resolve().parents[2] / "src" / "adapters" / "windowVisibility.ts").read_text(encoding="utf-8")
    assert "'synapse:window-hidden'" in source
