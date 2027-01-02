# Phase E – Programmordner statt Einzeldatei: Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Das Windows-Release wird ein Programmordner (`synapse-cls.exe` plus `_internal-<Version>\`) mit Update per
Klick und einem Übergang für alte Einzeldatei-Installationen.

**Architecture:** PyInstaller `--onedir --contents-directory _internal-<Version>` legt jede Version in einen eigenen
inneren Ordner. Ein Update packt die Release-ZIP daneben aus und tauscht nur die EXE wie heute; laufende Prozesse
behalten ihren Ordner, unbenutzte verschwinden beim nächsten Start. Die Einzeldatei bleibt für den Übergang im
Release; ihr neuer Updater stellt über dieselbe ZIP um.

**Tech Stack:** Python 3.12/3.13 (Standardbibliothek: `zipfile`, `zlib`, `shutil`), PyInstaller ≥ 6.10, pytest,
TypeScript mit `node:test` (tsx), GitHub Actions (`windows-latest`).

**Spec:** `docs/superpowers/specs/2027-01-01-phase-e-onedir-design.md`

## Global Constraints

- Alle Befehle im Worktree-Wurzelordner. Python: `PY=../../../.venv/Scripts/python.exe` (das `.venv` des
  Hauptrepos), Tests immer mit `PYTHONPATH=synapse_cls`, sonst lädt Python das Paket des Hauptrepos.
- `--mode mcp` unverändert: stdout nur JSON-RPC, `initialize` und `tools/list` mit 23 Werkzeugen, derselbe Modulsatz
  wie Phase D. `update_archive` und `zipfile` nur innerhalb von Funktionen importieren, nie am Dateianfang von
  `__main__`, `api_server`, `desktop`, `frozen` oder `updates`.
- Konsolen-EXE, kein `--windowed`, kein `--splash`; `--mode api` bleibt.
- Die installierte EXE auf diesem PC und die gemeinsame Datenbank nie anfassen. Probeläufe nur mit
  `SYNAPSE_CONFIG_DIR`, `SYNAPSE_DATA_DIR`, `--db-path` in Temp-Ordnern. Hermes und seine MCP-Prozesse nicht
  beenden; eigene Testprozesse nur über ihre PID beenden; in Testfenstern nie „Integrationen → Verbinden“.
- Namen: Ordner `_internal-<Version>`, ZIP `synapse-cls-windows-x64.zip`, EXE in der ZIP `updates.EXE_ASSET`
  (`synapse-cls.exe` unter Windows).
- Grenzen: höchstens 20 000 Einträge und 2 GiB entpackt; freier Platz vor dem Laden ≥ 4 × ZIP, danach ≥ entpackte
  Größe + 64 MB; verwaist nach 24 h (`_ABANDONED_AFTER_S = 86_400`).
- Texte der Oberfläche wörtlich aus der Spec. Kommentare und Meldungen auf Deutsch, `RATIONALE:` wie im Code.
- Python-Tests laufen auch unter Linux (CI): Windows-Eigenheiten per `skipif` oder ersetzbarer Funktion.
- Commit je Task: `git add <Dateien>` und
  `git -c user.name=Tuan -c user.email="$(git log -1 --format=%ae)" commit -m "<Titel>" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`.
  Kein Push, kein PR.

## Review Focus

1. Virenscanner hält den frisch entpackten `.new-`-Ordner kurz offen → das Umbenennen wartet (`_replace`), das Update
   gelingt (Test in Task 4).
2. Platte voll mitten im Auspacken → kein Teilordner bleibt, die alte Installation ist unverändert, klare Meldung
   (Test in Task 4).
3. Installationsordner mit Leerzeichen und Umlauten → das Update gelingt (Test in Task 4).
4. Umbenannte EXE (`synapse.exe`) → das Update ersetzt genau diese Datei, der Ordnername hängt nur an der Version
   (Test in Task 4).
5. Abgebrochenes Update (Reste `…new-<hex>.zip`, `_internal-<V>.new-<hex>`) → der nächste Versuch gelingt sofort,
   die Reste verschwinden nach 24 h (Tests in Task 4 und Task 5).

---

### Task 1: Versionsordner erkennen, Modul-Archiv einmal pro Version schreiben

**Files:**
- Modify: `synapse_cls/synapse_cls/frozen.py`
- Create: `synapse_cls/tests/test_frozen.py`

**Interfaces:**
- Produces: `frozen.contents_dir() -> Path | None`: `sys._MEIPASS`, wenn das Programm gepackt ist und dieser Ordner
  direkt neben `sys.executable` liegt (aufgelöste Pfade vergleichen); sonst `None`.
- Produces: `frozen.keep_modules_loadable() -> None`, im Programmordner mit neuem Verhalten (Spec, Abschnitt
  Modul-Archiv).

- [ ] **Step 1: Write the failing tests** in `synapse_cls/tests/test_frozen.py`

```python
def _packaged(monkeypatch, exe: Path, meipass: Path) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(meipass), raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))

class _Archive:  # wie pyimod02_importers.pyz_archive: toc-Werte (Art, Versatz, Länge)
    def __init__(self, path: Path, start: int, size: int) -> None:
        self._filename, self._start_offset, self.toc = str(path), start, {"late": (0, 0, size)}

def _fake_archive(monkeypatch, exe: Path, payload: bytes = b"modules") -> _Archive:
    exe.write_bytes(b"EXE!" + payload + b"rest")
    archive = _Archive(exe, 4, len(payload))
    monkeypatch.setitem(sys.modules, "pyimod02_importers", types.SimpleNamespace(pyz_archive=archive))
    return archive

def test_contents_dir_is_none_without_pyinstaller(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    assert frozen.contents_dir() is None

def test_contents_dir_is_the_version_folder_next_to_the_exe(tmp_path, monkeypatch):
    folder = tmp_path / "_internal-1.0.0"; folder.mkdir()
    _packaged(monkeypatch, tmp_path / "synapse-cls.exe", folder)
    assert frozen.contents_dir() == folder.resolve()

def test_single_file_has_no_contents_dir(tmp_path, monkeypatch):
    (tmp_path / "app").mkdir()
    _packaged(monkeypatch, tmp_path / "app" / "synapse-cls.exe", tmp_path / "_MEI1234")
    assert frozen.contents_dir() is None

def test_version_folder_gets_the_module_archive_once(tmp_path, monkeypatch):
    folder = tmp_path / "_internal-1.0.0"; folder.mkdir()
    exe = tmp_path / "synapse-cls.exe"
    _packaged(monkeypatch, exe, folder)
    first = _fake_archive(monkeypatch, exe)
    frozen.keep_modules_loadable()
    target = folder / "modules.pyz"
    assert target.read_bytes() == b"modules"
    assert (first._filename, first._start_offset) == (str(target), 0)
    os.utime(target, ns=(1_000_000_000, 1_000_000_000))
    second = _fake_archive(monkeypatch, exe)
    frozen.keep_modules_loadable()
    assert target.stat().st_mtime_ns == 1_000_000_000          # nicht neu geschrieben
    assert second._filename == str(target)
    assert list(folder.glob("*.tmp")) == []

def test_damaged_module_archive_in_the_version_folder_is_replaced(tmp_path, monkeypatch):
    folder = tmp_path / "_internal-1.0.0"; folder.mkdir()
    (folder / "modules.pyz").write_bytes(b"kaputt")
    exe = tmp_path / "synapse-cls.exe"
    _packaged(monkeypatch, exe, folder)
    _fake_archive(monkeypatch, exe)
    frozen.keep_modules_loadable()
    assert (folder / "modules.pyz").read_bytes() == b"modules"
    assert list(folder.glob("*.tmp")) == []

def test_busy_module_archive_leaves_the_process_its_own_copy(tmp_path, monkeypatch):
    folder = tmp_path / "_internal-1.0.0"; folder.mkdir()
    exe = tmp_path / "synapse-cls.exe"
    _packaged(monkeypatch, exe, folder)
    archive = _fake_archive(monkeypatch, exe)
    def busy(*_args): raise PermissionError("liest gerade")
    monkeypatch.setattr(frozen.os, "replace", busy)
    frozen.keep_modules_loadable()
    own = Path(archive._filename)
    assert own.parent == folder and own.name.endswith(".tmp") and own.read_bytes() == b"modules"

def test_single_file_copies_into_its_private_folder(tmp_path, monkeypatch):
    private = tmp_path / "_MEI1"; private.mkdir(); (tmp_path / "app").mkdir()
    exe = tmp_path / "app" / "synapse-cls.exe"
    _packaged(monkeypatch, exe, private)
    archive = _fake_archive(monkeypatch, exe)
    frozen.keep_modules_loadable()
    assert (private / "modules.pyz").read_bytes() == b"modules"
    assert archive._filename == str(private / "modules.pyz")

def test_program_folder_survives_the_replacement_of_its_exe(tmp_path):
    """Wie test_running_program_survives_the_replacement_of_its_file, aber als Programmordner."""
    pytest.importorskip("PyInstaller")
    # app.py, late.py und frozen.py genau wie im Test der Einzeldatei in test_updates.py
    build = [sys.executable, "-m", "PyInstaller", "--onedir", "--contents-directory", "_internal-1.0.0",
             "--name", "probe", "app.py"]
    subprocess.run(build, cwd=tmp_path, check=True, capture_output=True, timeout=300)
    name = "probe.exe" if sys.platform == "win32" else "probe"
    def run(argument: str) -> tuple[subprocess.CompletedProcess[str], Path]:
        folder = shutil.copytree(tmp_path / "dist" / "probe", tmp_path / argument)
        done = subprocess.run([folder / name, argument], capture_output=True, text=True, timeout=120, check=False)
        return done, folder
    kept, folder = run("keep")
    assert kept.stdout.strip() == "42"
    assert (folder / "_internal-1.0.0" / "modules.pyz").is_file()
    assert run("without")[0].returncode != 0
```

- [ ] **Step 2: Run, expect FAIL**

Run: `PYTHONPATH=synapse_cls $PY -m pytest synapse_cls/tests/test_frozen.py -v`
Expected: FAIL, `AttributeError: module 'synapse_cls.frozen' has no attribute 'contents_dir'`.

- [ ] **Step 3: Implement in `synapse_cls/synapse_cls/frozen.py`**

`contents_dir()` wie oben. `keep_modules_loadable()`: die heutige Kopierschleife wird
`_copy_archive(archive: Any, target: Path, end: int) -> None`; Einzeldatei wie bisher; im Programmordner: richtige
Größe → nur umlenken; sonst Kopie nach `modules.pyz.<pid>.tmp`, `os.replace` auf `modules.pyz`, bei `OSError` die
eigene Kopie benutzen. Weiterhin nur Standardbibliothek; Fehler wie heute nur als Warnung. RATIONALE im Docstring:
Im Programmordner teilen sich alle Prozesse einer Version die Datei.

- [ ] **Step 4: Run, expect PASS**

Run: `PYTHONPATH=synapse_cls $PY -m pytest synapse_cls/tests/test_frozen.py "synapse_cls/tests/test_updates.py::test_running_program_survives_the_replacement_of_its_file" -v`
Expected: alle PASS (die beiden PyInstaller-Tests brauchen je etwa eine Minute).

- [ ] **Step 5: Commit** `feat(desktop): Programmordner erkennen, Modul-Archiv einmal pro Version schreiben`

---

### Task 2: Konsole im Programmordner richtig zuordnen

**Files:**
- Modify: `synapse_cls/synapse_cls/desktop.py`
- Test: `synapse_cls/tests/test_desktop_start.py`

**Interfaces:**
- Consumes: `frozen.contents_dir()` (Task 1), am Dateianfang von `desktop.py` importiert (nur Standardbibliothek, lädt
  `__main__` ohnehin).
- Produces: `desktop.console_is_ours(console_pids: Sequence[int], *, unpacker: bool) -> bool`: wahr, wenn jede PID
  diesem Prozess gehört oder, mit `unpacker`, seinem Elternprozess. `owns_console(*, frozen)` behält seine Signatur
  und übergibt `unpacker=frozen and contents_dir() is None`.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize(
    ("console", "unpacker", "expected"),
    [([10], False, True), ([20, 10], False, False), ([20, 10], True, True), ([30, 20, 10], True, False)],
)
def test_console_belongs_to_us_only_after_a_double_click(monkeypatch, console, unpacker, expected) -> None:
    # 10 = dieser Prozess, 20 = Elternprozess (Entpacker der Einzeldatei oder cmd.exe), 30 = fremde Konsole
    monkeypatch.setattr(desktop.os, "getpid", lambda: 10)
    monkeypatch.setattr(desktop.os, "getppid", lambda: 20)
    assert desktop.console_is_ours(console, unpacker=unpacker) is expected

@pytest.mark.skipif(sys.platform != "win32", reason="GetConsoleProcessList gibt es nur unter Windows")
def test_program_folder_leaves_the_console_of_its_parent_alone(monkeypatch) -> None:
    def fill(buffer, _size):
        buffer[0], buffer[1] = 20, 10
        return 2
    monkeypatch.setattr(desktop.ctypes, "windll", SimpleNamespace(kernel32=SimpleNamespace(GetConsoleProcessList=fill)))
    monkeypatch.setattr(desktop.os, "getpid", lambda: 10)
    monkeypatch.setattr(desktop.os, "getppid", lambda: 20)
    monkeypatch.setattr(desktop, "contents_dir", lambda: Path("C:/SYNAPSE/_internal-1.0.0"))
    assert desktop.owns_console(frozen=True) is False
    monkeypatch.setattr(desktop, "contents_dir", lambda: None)
    assert desktop.owns_console(frozen=True) is True
```

- [ ] **Step 2: Run, expect FAIL**

Run: `PYTHONPATH=synapse_cls $PY -m pytest synapse_cls/tests/test_desktop_start.py -v -k console`
Expected: FAIL, `AttributeError: … no attribute 'console_is_ours'`.

- [ ] **Step 3: Implement** `console_is_ours` und den Aufruf in `owns_console`; Kommentar: Nur die Einzeldatei läuft als
  Entpacker plus Programm.

- [ ] **Step 4: Run, expect PASS** (derselbe Befehl, dazu die ganze Datei `test_desktop_start.py`).

- [ ] **Step 5: Commit** `fix(desktop): Im Programmordner gehört die Konsole des Elternprozesses nicht zu SYNAPSE`

---

### Task 3: ZIP des Programmordners prüfen, auspacken, aufräumen

**Files:**
- Create: `synapse_cls/synapse_cls/update_archive.py` (nur Standardbibliothek; importiert nichts aus `updates`)
- Modify: `synapse_cls/tests/conftest.py` (Fixture `program_zip`)
- Create: `synapse_cls/tests/test_update_archive.py`

**Interfaces:**
- Produces:
  - `FOLDER_PREFIX = "_internal-"`, `MAX_ENTRIES = 20_000`, `MAX_UNPACKED_BYTES = 2 << 30` (zur Laufzeit gelesen,
    damit Tests sie ersetzen können)
  - `class ArchiveError(RuntimeError)`
  - `class Layout(NamedTuple): exe: zipfile.ZipInfo; files: tuple[zipfile.ZipInfo, ...]; prefix: str; unpacked_bytes: int`
    (`prefix` = `"_internal-<V>/"`, `unpacked_bytes` = Summe aller Dateien einschließlich EXE)
  - `folder_name(version: str) -> str` → `"_internal-<version>"`
  - `read_layout(archive: zipfile.ZipFile, version: str, exe_name: str) -> Layout`
  - `unpack_files(archive: zipfile.ZipFile, layout: Layout, target: Path) -> None` (Dateien unter `prefix` nach `target/<Rest>`)
  - `unpack_exe(archive: zipfile.ZipFile, layout: Layout, target: Path) -> None` (die EXE nach `target`)
  - `matches(folder: Path, layout: Layout) -> bool` (jede Datei da, gleiche Größe, gleiche CRC32)
  - `discard(folder: Path) -> bool` (umbenennen nach `<Name>.trash-<8 hex>`, dann löschen; `False`, wenn das
    Umbenennen scheitert)
  - `remove_unused_folders(install_dir: Path, current: Path | None, running_version: str, *, abandoned_after_s: float) -> None`
- Produces (Test-Fixture in `conftest.py`): `program_zip(version="99.0.0", *, exe_name="synapse-cls.exe",
  exe=b"neue Version", files=None, extra=None, name="release.zip") -> Path`. `files` Standard
  `{"base_library.zip": b"stdlib", "dist/index.html": b'<div id="root"></div>'}` unter `_internal-<version>/`;
  `exe=None` lässt die EXE weg; `extra` schreibt Einträge mit rohem Namen (`ZipInfo("x")`, dann `.filename = name`,
  damit `zipfile` keine Backslashes umwandelt).

Regeln für `read_layout` (Meldungen wörtlich):
- mehr als `MAX_ENTRIES` Einträge → „Die ZIP hat zu viele Einträge.“
- Name mit `\`, führendem `/`, `:` oder einem Teil `""`, `"."`, `".."` (ein abschließendes `/` bei Ordnern
  zählt nicht), ein Link (`(external_attr >> 16) & 0o170000 == 0o120000`), ein doppelter Name oder ein Eintrag, der
  weder `exe_name` ist noch unter `prefix` liegt → „Unerlaubter Eintrag in der ZIP: <Name>“
- Ordner-Einträge unter `prefix` werden übersprungen.
- keine EXE oder keine Datei unter `prefix` → „Die ZIP passt nicht zu Version <version>.“
- Summe > `MAX_UNPACKED_BYTES` → „Die ZIP ist entpackt zu groß.“

`unpack_*` öffnen Ziele mit `"xb"`, legen Elternordner an, kopieren per `archive.open` und `shutil.copyfileobj` und
prüfen zusätzlich `dest.resolve().is_relative_to(target.resolve())`.

`remove_unused_folders` (Reihenfolge der Prüfungen):
1. nur Ordner `install_dir/_internal-*`, nie `current`;
2. Name mit `.trash-` → `shutil.rmtree(..., ignore_errors=True)`;
3. Name mit `.new-` → `discard`, wenn älter als `abandoned_after_s` (mtime des Ordners);
4. Rest muss `X.Y.Z` sein (eigene kleine Versionsfunktion), sonst unberührt lassen;
5. ältere Version als `running_version` → `discard`; gleiche oder neuere → `discard` nur, wenn älter als
   `abandoned_after_s`.

- [ ] **Step 1: Write the failing tests** in `synapse_cls/tests/test_update_archive.py`

```python
def test_release_layout_is_read(program_zip):
    with zipfile.ZipFile(program_zip()) as archive:
        layout = update_archive.read_layout(archive, "99.0.0", "synapse-cls.exe")
    assert layout.exe.filename == "synapse-cls.exe"
    assert sorted(i.filename for i in layout.files) == ["_internal-99.0.0/base_library.zip", "_internal-99.0.0/dist/index.html"]
    assert layout.prefix == "_internal-99.0.0/"
    assert layout.unpacked_bytes == len(b"stdlib") + len(b'<div id="root"></div>') + len(b"neue Version")

@pytest.mark.parametrize("name", ["../evil.txt", "/abs.txt", "C:/win.txt", "_internal-99.0.0/../../evil.txt",
                                  "_internal-99.0.0\\x.txt", "_internal-98.0.0/alt.txt", "README.txt"])
def test_foreign_or_escaping_entries_are_refused(program_zip, name):
    with zipfile.ZipFile(program_zip(extra={name: b"x"})) as archive, pytest.raises(update_archive.ArchiveError, match="Unerlaubter Eintrag"):
        update_archive.read_layout(archive, "99.0.0", "synapse-cls.exe")

def test_links_and_duplicates_are_refused(tmp_path):
    # eigene ZIPs: ein Link unter _internal-99.0.0/, dann ein doppelter Name (Warnung von zipfile unterdrücken)
    ...  # beide Male ArchiveError mit „Unerlaubter Eintrag“

@pytest.mark.parametrize("kwargs", [{"exe": None}, {"files": {}}, {"version": "98.0.0"}])
def test_archive_of_another_shape_does_not_fit_the_version(program_zip, kwargs):
    # version=98.0.0 bringt _internal-98.0.0/ → „Unerlaubter Eintrag“; die anderen → „passt nicht zu Version 99.0.0“
    with zipfile.ZipFile(program_zip(**kwargs)) as archive, pytest.raises(update_archive.ArchiveError):
        update_archive.read_layout(archive, "99.0.0", "synapse-cls.exe")

def test_too_many_or_too_large_entries_are_refused(program_zip, monkeypatch):
    monkeypatch.setattr(update_archive, "MAX_ENTRIES", 2)   # dann MAX_UNPACKED_BYTES = 5, jeweils ArchiveError

def test_files_unpack_below_the_target_and_match_afterwards(program_zip, tmp_path):
    target = tmp_path / "install" / "_internal-99.0.0"
    with zipfile.ZipFile(program_zip()) as archive:
        layout = update_archive.read_layout(archive, "99.0.0", "synapse-cls.exe")
        update_archive.unpack_files(archive, layout, target)
        update_archive.unpack_exe(archive, layout, tmp_path / "install" / "synapse-cls.new-1.exe")
    assert (target / "dist" / "index.html").read_bytes() == b'<div id="root"></div>'
    assert (tmp_path / "install" / "synapse-cls.new-1.exe").read_bytes() == b"neue Version"
    assert update_archive.matches(target, layout)
    (target / "base_library.zip").write_bytes(b"stdliX")        # gleiche Größe, anderer Inhalt
    assert not update_archive.matches(target, layout)
    (target / "base_library.zip").unlink()
    assert not update_archive.matches(target, layout)

def test_unused_folder_is_discarded_but_a_used_one_stays(tmp_path):
    free = tmp_path / "_internal-1.0.0"; (free / "lib").mkdir(parents=True); (free / "lib" / "a.pyd").write_bytes(b"x")
    busy = tmp_path / "_internal-2.0.0"; busy.mkdir()
    with open(busy / "python.dll", "wb"):
        assert update_archive.discard(free) is True
        assert not free.exists() and list(tmp_path.glob("*.trash-*")) == []
        if sys.platform == "win32":                           # nur Windows sperrt benutzte Ordner
            assert update_archive.discard(busy) is False
            assert (busy / "python.dll").exists()

def test_cleanup_keeps_the_own_newer_fresh_and_foreign_folders(tmp_path):
    old = time.time() - 2 * 86_400
    def folder(name, mtime=None):
        path = tmp_path / name; path.mkdir(); (path / "f").write_bytes(b"x")
        if mtime: os.utime(path, (mtime, mtime))
        return path
    own = folder("_internal-6.10.0")
    for name, mtime in [("_internal-6.9.0", None), ("_internal-6.11.0", None), ("_internal-6.12.0", old),
                        ("_internal-6.11.0.new-ab12cd34", None), ("_internal-6.11.0.new-00000000", old),
                        ("_internal-6.8.0.trash-11111111", None), ("_internal-eigenes", None)]:
        folder(name, mtime)
    update_archive.remove_unused_folders(tmp_path, own, "6.10.0", abandoned_after_s=86_400)
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(
        ["_internal-6.10.0", "_internal-6.11.0", "_internal-6.11.0.new-ab12cd34", "_internal-eigenes"])

def test_single_file_keeps_a_fresh_folder_of_its_own_version(tmp_path):
    (tmp_path / "_internal-6.10.0").mkdir()
    update_archive.remove_unused_folders(tmp_path, None, "6.10.0", abandoned_after_s=86_400)
    assert (tmp_path / "_internal-6.10.0").is_dir()
```

- [ ] **Step 2: Run, expect FAIL**

Run: `PYTHONPATH=synapse_cls $PY -m pytest synapse_cls/tests/test_update_archive.py -v`
Expected: FAIL, `ModuleNotFoundError: No module named 'synapse_cls.update_archive'`.

- [ ] **Step 3: Implement** `update_archive.py` nach den Interfaces und Regeln oben (Modul-Docstring: „Programmordner
  aus der Update-ZIP einsetzen und alte Versionsordner aufräumen. Nur Standardbibliothek.“) und die Fixture.

- [ ] **Step 4: Run, expect PASS** (derselbe Befehl).

- [ ] **Step 5: Commit** `feat(update): Programmordner aus der Update-ZIP prüfen, auspacken und aufräumen`

---

### Task 4: Updater wählt ZIP oder EXE, setzt den Programmordner ein und bietet die Umstellung an

**Files:**
- Modify: `synapse_cls/synapse_cls/updates.py`
- Modify: `synapse_cls/tests/test_updates.py`

**Interfaces:**
- Consumes: `update_archive` (Task 3), nur innerhalb von `Updater._install_archive` importiert.
- Produces:
  - `ZIP_ASSET = "synapse-cls-windows-x64.zip"`; `EXE_ASSET` (`"synapse-cls.exe"` unter Windows, sonst
    `"synapse-cls"`, ersetzt den Namen in `_look_up`); `_uses_zip() -> bool` (`sys.platform == "win32"`, Tests
    ersetzen die Funktion)
  - `Release.archive: bool = False`, von `parse_release` gesetzt, wenn der Asset-Name auf `.zip` endet
  - `Updater(executable, *, contents: Path | None = None, on_restart=None, before_swap=None)`
  - `status()["migrates"]: bool`; neuer Zustand `"unpacking"` zwischen `"downloading"` und `"verifying"`
  - `Updater._download(release, target, *, reserve: int = 2)` (ZIP: `reserve=4`)

Auswahl in `_look_up` (Spec, Abschnitt Updater): mit `_uses_zip()` zuerst `ZIP_ASSET`; `migrates` = ZIP gefunden und
`contents is None`; ohne ZIP und ohne `contents` `EXE_ASSET`; ohne `_uses_zip()` nur `EXE_ASSET`, `migrates` falsch.
`"current"`, außer die Version ist neuer oder gleich mit `migrates`; ältere Versionen nie. `check()` setzt `migrates`
zurück wie `_release`.

Einsetzen (`_run` ruft `_install_archive` oder das heutige Verfahren als `_install_file`; Zustand `"ready"` und
`_fail` bleiben in `_run`): Schritte 1–5 der Spec mit `token = secrets.token_hex(4)`, ZIP
`<stem>.new-<token>.zip`, neuer Ordner `_internal-<V>.new-<token>`, Umbenennen in den endgültigen Namen über
`_replace`, EXE `<stem>.new-<token><suffix>`, danach `chmod(0o755)`. Fehlermeldungen: „Zu wenig freier
Speicherplatz.“ und „Der Ordner <Name> wird noch von einem laufenden SYNAPSE benutzt. Bitte Claude und Hermes neu
starten und erneut versuchen.“

Testgerüst: `ReleaseServer` bekommt `files: dict[str, bytes]` (anfangs `{ASSET: b"neue Version"}`, `payload` liest
`files[ASSET]`); `publish(version, **asset)` veröffentlicht je Datei ein Asset mit URL `{base}/file/{Name}` und wendet
`asset` auf jedes an; der Handler liefert `/file/<Name>`, die Umleitung gilt für alle `/file/…`. Fixture:

```python
@pytest.fixture
def with_zip(server, program_zip, monkeypatch) -> Path:
    monkeypatch.setattr(updates, "_uses_zip", lambda: True)
    archive = program_zip(exe_name=updates.EXE_ASSET)
    server.files[updates.ZIP_ASSET] = archive.read_bytes()
    server.publish("99.0.0")
    return archive
```

- [ ] **Step 1: Write the failing tests** (alle in `test_updates.py`; `_install` wie heute)

```python
def test_program_folder_loads_the_zip(server, with_zip, exe):
    updater = Updater(exe, contents=exe.parent / "_internal-6.9.0", on_restart=lambda: None)
    updater.check()
    status = updater.status()
    assert (status["state"], status["migrates"], status["total_bytes"]) == ("available", False, with_zip.stat().st_size)

def test_single_file_switches_with_the_zip(server, with_zip, exe):
    updater = _updater(exe); updater.check()
    assert (updater.status()["state"], updater.status()["migrates"]) == ("available", True)

def test_single_file_without_zip_updates_as_before(server, exe, monkeypatch):
    monkeypatch.setattr(updates, "_uses_zip", lambda: True)
    updater = _updater(exe); updater.check()
    status = updater.status()
    assert (status["state"], status["migrates"], status["total_bytes"]) == ("available", False, len(b"neue Version"))

def test_program_folder_waits_for_its_zip(server, exe, monkeypatch):
    monkeypatch.setattr(updates, "_uses_zip", lambda: True)
    updater = Updater(exe, contents=exe.parent / "_internal-6.9.0", on_restart=lambda: None); updater.check()
    assert updater.status()["state"] == "pending"

@pytest.mark.parametrize(("version", "folder", "expected"), [
    (__version__, False, ("available", True)), (__version__, True, ("current", False)), ("0.0.1", False, ("current", False))])
def test_same_version_offers_only_the_switch(server, with_zip, exe, monkeypatch, version, folder, expected):
    # wie test_same_or_older_version_is_no_update: echte Versionsprüfung statt Testquelle
    ...
    assert (updater.status()["state"], updater.status()["migrates"]) == expected

def test_zip_update_unpacks_the_folder_and_swaps_the_exe(server, with_zip, exe, monkeypatch):
    seen: list[str] = []
    updater = _updater(exe)
    def probe(path, version):
        seen.append(updater.status()["state"])
        assert (path.read_bytes(), version) == (b"neue Version", "99.0.0")
        assert (path.parent / "_internal-99.0.0" / "base_library.zip").read_bytes() == b"stdlib"
    original = update_archive.unpack_files
    monkeypatch.setattr(update_archive, "unpack_files", lambda *a: (seen.append(updater.status()["state"]), original(*a))[1])
    monkeypatch.setattr(updates, "_probe", probe)
    assert _install(updater)["state"] == "ready"
    assert seen == ["unpacking", "verifying"]
    assert exe.read_bytes() == b"neue Version"
    assert [p.read_bytes() for p in exe.parent.glob("*.old-*")] == [b"alte Version"]
    assert list(exe.parent.glob("*.new-*")) == []

def test_failed_probe_removes_the_new_folder_and_keeps_the_old_exe(server, with_zip, exe, monkeypatch): ...
    # _probe wirft UpdateError → state "error", exe == b"alte Version", kein _internal-99.0.0*, kein *.new-*

def test_existing_identical_folder_is_reused(server, with_zip, exe, monkeypatch, program_zip): ...
    # Ordner vorher mit update_archive.unpack_files anlegen, eine Datei darin offen halten → "ready"

@pytest.mark.skipif(sys.platform != "win32", reason="Nur Windows sperrt benutzte Ordner")
def test_different_folder_in_use_stops_the_update(server, with_zip, exe, monkeypatch): ...
    # _internal-99.0.0/base_library.zip = b"anders", offen halten → "error" mit „wird noch“, exe unverändert

def test_different_unused_folder_is_replaced(server, with_zip, exe, monkeypatch): ...
    # _internal-99.0.0/base_library.zip = b"anders" → "ready", Inhalt danach b"stdlib"

def test_zip_for_another_version_never_touches_the_installation(server, exe, program_zip, monkeypatch): ...
    # ZIP mit _internal-98.0.0/, Release v99.0.0 → "error", exe unverändert, kein _internal-*

def test_too_little_space_for_the_unpacked_folder_is_refused(server, with_zip, exe, monkeypatch): ...
    # shutil.disk_usage → SimpleNamespace(free=4 * ZIP-Größe) → "error" mit „Zu wenig freier Speicherplatz“

# Review Focus
def test_virus_scanner_lock_on_the_new_folder_is_waited_out(server, with_zip, exe, monkeypatch): ...
    # os.replace wirft zweimal PermissionError, wenn die Quelle ein .new-Ordner ist; time.sleep ersetzt → "ready"
def test_full_disk_while_unpacking_leaves_nothing_behind(server, with_zip, exe, monkeypatch): ...
    # unpack_files schreibt eine Datei und wirft OSError(28, "No space left on device") → "error",
    # kein _internal-99.0.0*, exe unverändert, keine ZIP übrig
@pytest.mark.parametrize("folder", ["Prögramme mit Leerzeichen"])
def test_update_in_a_folder_with_spaces_and_umlauts(server, with_zip, tmp_path, monkeypatch, folder): ...
def test_renamed_exe_is_updated_in_place(server, with_zip, tmp_path, monkeypatch): ...
    # EXE heißt synapse.exe (Linux: synapse) → "ready", Inhalt b"neue Version", _internal-99.0.0 daneben
def test_interrupted_update_does_not_block_the_next_one(server, with_zip, exe, monkeypatch): ...
    # vorher _internal-99.0.0.new-deadbeef/teil und synapse-cls.new-deadbeef.zip anlegen → "ready"
```

- [ ] **Step 2: Run, expect FAIL**

Run: `PYTHONPATH=synapse_cls $PY -m pytest synapse_cls/tests/test_updates.py -v`
Expected: die neuen Tests FAIL (`AttributeError: … ZIP_ASSET` bzw. `TypeError: … 'contents'`); die alten PASS.

- [ ] **Step 3: Implement** Auswahl, `migrates`, `unpacking`, `_install_archive` und `_install_file` nach den
  Interfaces. `update_archive` und `zipfile` nur in `_install_archive` importieren.

- [ ] **Step 4: Run, expect PASS**

Run: `PYTHONPATH=synapse_cls $PY -m pytest synapse_cls/tests/test_updates.py synapse_cls/tests/test_update_archive.py -v`
Expected: alle PASS.

- [ ] **Step 5: Commit** `feat(update): Programmordner aus der ZIP einsetzen und die Umstellung anbieten`

---

### Task 5: Aufräumen beim Start und Verdrahtung im Server

**Files:**
- Modify: `synapse_cls/synapse_cls/updates.py` (`remove_leftovers`)
- Modify: `synapse_cls/synapse_cls/api_server.py`
- Test: `synapse_cls/tests/test_updates.py`

**Interfaces:**
- Consumes: `update_archive.remove_unused_folders` (Task 3, in der Funktion importiert), `frozen.contents_dir`
  (Task 1).
- Produces: `remove_leftovers(executable: Path, contents: Path | None = None) -> None`: wie heute, dazu
  `<stem>.new-*.zip` älter als `_ABANDONED_AFTER_S` und `remove_unused_folders(executable.parent, contents,
  __version__, abandoned_after_s=_ABANDONED_AFTER_S)`.
- `run_api_server`: `contents = contents_dir() if executable is not None else None`; `remove_leftovers(executable,
  contents)`; `Updater(executable, contents=contents, on_restart=…, before_swap=…)`.

- [ ] **Step 1: Write the failing tests**

```python
def test_leftovers_are_removed_but_a_running_download_stays(exe: Path) -> None:
    # wie heute, dazu "abandoned_zip": ".new-3.zip" (alt) und "running_zip": ".new-4.zip" (frisch)
    ...
    assert sorted(exe.parent.iterdir()) == sorted([exe, paths["running"], paths["running_zip"]])

def test_leftovers_include_unused_version_folders(exe: Path) -> None:
    own = exe.parent / f"_internal-{__version__}"; own.mkdir()
    (exe.parent / "_internal-0.0.1").mkdir()
    remove_leftovers(exe, own)
    assert sorted(p.name for p in exe.parent.iterdir()) == sorted([exe.name, own.name])
```

- [ ] **Step 2: Run, expect FAIL** (`TypeError: remove_leftovers() takes 1 positional argument`).

Run: `PYTHONPATH=synapse_cls $PY -m pytest synapse_cls/tests/test_updates.py -v -k leftovers`

- [ ] **Step 3: Implement** `remove_leftovers` und die drei Zeilen in `run_api_server`.

- [ ] **Step 4: Run, expect PASS**; danach die ganze Suite:
  `PYTHONPATH=synapse_cls $PY -m pytest synapse_cls/tests -m "not benchmark" -q` → 0 failed;
  `$PY -m ruff check synapse_cls` → „All checks passed!“.

- [ ] **Step 5: Commit** `feat(update): Unbenutzte Versionsordner beim Start entfernen`

---

### Task 6: Oberfläche des Programm-Updates

**Files:**
- Modify: `src/engine/appUpdate.ts`
- Test: `src/engine/appUpdate.test.ts`

**Interfaces:**
- Consumes: `status()` aus Task 4 (`migrates`, `unpacking`).
- Produces: `UpdateState` mit `'unpacking'`; `UpdateStatus.migrates?: boolean` (fehlt bei älteren Servern).
  `describeUpdate` mit den Texten der Spec:
  - `available`, `migrates`, `latest_version === current_version`: „Version X gibt es jetzt als Programmordner
    (N MB). SYNAPSE startet damit deutlich schneller, auch für Hermes und Claude.“, Knopf „Auf schnellen Start
    umstellen“ (`install`)
  - `available`, `migrates`, neuere Version: heutiger Text + „ Das Update stellt zugleich auf den schnelleren
    Programmordner um.“
  - `unpacking`: „Packe die neue Version aus ...“, `busy: true`

- [ ] **Step 1: Write the failing tests** (`view` bekommt einen zweiten Parameter `extra: Partial<UpdateStatus> = {}`)

```ts
test('describeUpdate offers nothing while work is running', () => {
  for (const state of ['checking', 'downloading', 'unpacking', 'verifying', 'restarting'] as const) { ... }
});

test('describeUpdate offers the switch to the program folder', () => {
  const same = view('available', { migrates: true, latest_version: '6.5.0' });
  assert.equal(same.action?.label, 'Auf schnellen Start umstellen');
  assert.equal(same.action?.name, 'install');
  assert.match(same.text, /6\.5\.0 gibt es jetzt als Programmordner \(57 MB\)/);
  assert.match(view('available', { migrates: true }).text, /6\.6\.0.*57 MB.*6\.5\.0.*zugleich auf den schnelleren Programmordner/);
  assert.equal(view('available').action?.label, 'Update installieren');
  assert.match(view('unpacking').text, /Packe die neue Version aus/);
});
```

- [ ] **Step 2: Run, expect FAIL**: `npm test` → der neue Test schlägt fehl.
- [ ] **Step 3: Implement** in `appUpdate.ts`.
- [ ] **Step 4: Run, expect PASS**: `npm run lint` (exit 0), `npm test` (alle pass).
- [ ] **Step 5: Commit** `feat(ui): Umstellung auf den Programmordner im Programm-Update anbieten`

---

### Task 7: Build-Skript, Release-Workflow, README

**Files:**
- Create: `scripts/build_exe.py`
- Create: `synapse_cls/tests/test_build_exe.py`
- Modify: `.github/workflows/release-exe.yml`
- Modify: `README.md`

**Interfaces:**
- Consumes: `updates.ZIP_ASSET` (nur im Test verglichen), `update_archive.read_layout` (nur im Test).
- Produces (`scripts/build_exe.py`, importiert nichts aus `synapse_cls`):
  - `ROOT = Path(__file__).resolve().parents[1]`, `NAME = "synapse-cls"`, `ZIP_NAME = "synapse-cls-windows-x64.zip"`,
    `WORK = ROOT / "build" / "exe"`
  - `read_version(root: Path = ROOT) -> str` (Regex `__version__ = "(\d+\.\d+\.\d+)"` in
    `synapse_cls/synapse_cls/version.py`)
  - `common_args() -> list[str]`: die heutigen Angaben aus `release-exe.yml` mit absoluten Pfaden: `--noconfirm
    --name synapse-cls --icon <ROOT>/installers/windows/synapse-cls.ico --paths <ROOT>/synapse_cls --add-data
    <ROOT>/dist{os.pathsep}dist --add-data <ROOT>/installers/windows/synapse-cls.ico{os.pathsep}. --hidden-import clr
    --collect-all synapse_cls --copy-metadata mcp --hidden-import uvicorn.logging --hidden-import uvicorn.loops.auto
    --hidden-import uvicorn.protocols.http.auto --hidden-import uvicorn.lifespan.on --hidden-import
    anyio._backends._asyncio --specpath <WORK> <ROOT>/synapse_cls/synapse_cls/__main__.py`
  - `pyinstaller_args(mode: str, version: str) -> list[str]` = Modus-Angaben + `common_args()`; `onefile`:
    `--onefile --distpath <WORK>/onefile --workpath <WORK>/onefile-work`; `onedir`: `--onedir --contents-directory
    _internal-<version> --distpath <WORK>/onedir --workpath <WORK>/onedir-work`
  - `zip_program_folder(folder: Path, target: Path) -> None`: alle Dateien unter `folder` mit relativen
    POSIX-Namen, sortiert, Deflate Stufe 6, ohne `modules.pyz` und `*.tmp`; erst `<target>.part`, dann `os.replace`
  - `main(argv: list[str] | None = None) -> int`: `--only {onefile,onedir}`; `--check-tag TAG` vergleicht nur
    (0 oder 1, baut nicht); sonst: ohne `dist/index.html` Meldung „Erst npm run build ausführen.“ und 1; alte
    `dist/synapse-cls.exe` und `dist/<ZIP_NAME>` löschen; je Modus `[sys.executable, "-m", "PyInstaller",
    *pyinstaller_args(...)]` mit `check=True, cwd=ROOT`; ZIP aus `<WORK>/onedir/synapse-cls` nach
    `<WORK>/<ZIP_NAME>`; erst dann `synapse-cls.exe` und die ZIP nach `dist/` kopieren.

- [ ] **Step 1: Write the failing tests** in `synapse_cls/tests/test_build_exe.py` (Skript über
  `importlib.util.spec_from_file_location("build_exe", ROOT / "scripts" / "build_exe.py")` laden)

```python
def test_version_comes_from_the_package():
    assert _script().read_version() == __version__

def test_onedir_build_names_its_version_folder_and_stays_a_console_program():
    args = _script().pyinstaller_args("onedir", "6.10.0")
    assert args[args.index("--contents-directory") + 1] == "_internal-6.10.0"
    assert "--onedir" in args and "--onefile" not in args
    assert "--windowed" not in args and "--noconsole" not in args and not any(a.startswith("--splash") for a in args)

def test_both_builds_share_all_other_options():
    s = _script()
    for mode in ("onefile", "onedir"):
        assert s.pyinstaller_args(mode, "6.10.0")[-len(s.common_args()):] == s.common_args()

def test_zip_has_exactly_the_layout_the_updater_accepts(tmp_path):
    s = _script()
    folder = tmp_path / "synapse-cls"; (folder / "_internal-6.10.0" / "dist").mkdir(parents=True)
    (folder / "synapse-cls.exe").write_bytes(b"exe")
    (folder / "_internal-6.10.0" / "dist" / "index.html").write_bytes(b"ui")
    (folder / "_internal-6.10.0" / "modules.pyz").write_bytes(b"laufzeit")
    s.zip_program_folder(folder, tmp_path / s.ZIP_NAME)
    with zipfile.ZipFile(tmp_path / s.ZIP_NAME) as archive:
        names = archive.namelist()
        layout = update_archive.read_layout(archive, "6.10.0", "synapse-cls.exe")
    assert names == sorted(names) and "_internal-6.10.0/modules.pyz" not in names
    assert [i.filename for i in layout.files] == ["_internal-6.10.0/dist/index.html"]

def test_names_agree_with_the_updater_and_the_workflow():
    s = _script()
    workflow = (ROOT / ".github" / "workflows" / "release-exe.yml").read_text(encoding="utf-8")
    assert s.ZIP_NAME == updates.ZIP_ASSET
    assert f"dist/{s.ZIP_NAME}" in workflow and "scripts/build_exe.py" in workflow
    assert "--onefile" not in workflow        # alle PyInstaller-Angaben stehen im Skript

def test_tag_must_match_the_version():
    s = _script()
    assert s.main(["--check-tag", f"v{__version__}"]) == 0
    assert s.main(["--check-tag", "v0.0.1"]) == 1
```

- [ ] **Step 2: Run, expect FAIL** (`FileNotFoundError` für `scripts/build_exe.py`).

Run: `PYTHONPATH=synapse_cls $PY -m pytest synapse_cls/tests/test_build_exe.py -v`

- [ ] **Step 3: Implement** `scripts/build_exe.py`.

- [ ] **Step 4: Workflow** `release-exe.yml`: vor dem Build bei Tags
  `python scripts/build_exe.py --check-tag "${{ github.ref_name }}"` (`if: startsWith(github.ref, 'refs/tags/v')`);
  der PyInstaller-Schritt wird `python scripts/build_exe.py` (Kommentar zur Konsolen-EXE bleibt, ergänzt um den
  Programmordner); Rauchtest zweimal: `python scripts/smoke_test_exe.py dist/synapse-cls.exe --zip
  dist/synapse-cls-windows-x64.zip` und `python scripts/smoke_test_exe.py dist/synapse-cls-windows-x64.zip`;
  `SHA256SUMS.txt` mit einer dritten Zeile `<hash>  synapse-cls-windows-x64.zip`; Artefakt und Release mit
  `dist/synapse-cls-windows-x64.zip` zusätzlich.

- [ ] **Step 5: README** (Englisch wie die Umgebung):
  - unter „Desktop app (not released yet)“ zwei Punkte:
    - „**Program folder instead of a single file:** The Windows release now comes as `synapse-cls-windows-x64.zip`:
      `synapse-cls.exe` plus the folder `_internal-<version>` next to it. SYNAPSE no longer unpacks about 136 MB to
      `%TEMP%` at every start, so the window and every MCP start of Claude and Hermes come much sooner. Keep both in
      the same folder; Claude and Hermes keep using the path of `synapse-cls.exe`.“
    - „**Updates of the program folder:** *Einstellungen → Programm-Update* unpacks the folder of the new version
      next to the old one, starts it once as a test and then replaces only `synapse-cls.exe`. Running MCP processes
      of Claude and Hermes keep their folder until their next start; SYNAPSE deletes folders nobody uses at its next
      start. An installation that is still a single `synapse-cls.exe` updates as before (the release keeps a
      single-file `synapse-cls.exe` for the transition) and then offers *Auf schnellen Start umstellen*.“
  - unter „Windows Executable Release“: „Builds `dist/` via Vite, tests `synapse_cls/tests`, and runs
    `scripts/build_exe.py`, which packages `synapse-cls.exe` (single file, kept for the transition) and
    `synapse-cls-windows-x64.zip` (program folder) from `synapse_cls/synapse_cls/__main__.py` with the same
    PyInstaller options; `scripts/smoke_test_exe.py` tests both, including an update while an MCP process runs.“

- [ ] **Step 6: Run, expect PASS**: derselbe Test; `$PY -m ruff check synapse_cls scripts/build_exe.py`.

- [ ] **Step 7: Commit** `build(release): Einzeldatei und Programmordner aus einem Skript bauen und veröffentlichen`

---

### Task 8: Rauchtest für Programmordner und Umstellung

**Files:**
- Modify: `scripts/smoke_test_exe.py`

**Interfaces:**
- Consumes: Release-Layout (Task 7), Zustände und `migrates` (Task 4).
- Produces: Aufruf `smoke_test_exe.py <EXE oder ZIP> [--zip <ZIP>]`; Docstring mit beiden Formen.
  - `_unpack(archive: Path, into: Path) -> Path`: ZIP in `into` entpacken, Pfad der EXE zurück.
  - `_serve_release(exe: Path, archive: Path | None) -> tuple[ThreadingHTTPServer, str]`: Server und Version (aus
    `--mode selftest`); Assets `synapse-cls.exe` und, wenn gegeben, `synapse-cls-windows-x64.zip`, ausgeliefert
    unter `/file/<Name>`.
  - `test_update(exe: str, env: dict[str, str], db_path: Path, archive: Path | None) -> None`.

- [ ] **Step 1: Implement**
  - `main()`: `argparse` mit `target` und `--zip`; eine ZIP als `target` wird nach `<tmp>/Programmordner` entpackt,
    `exe` ist die EXE darin und das Update bietet dieselbe ZIP an; am Ende zurück ins Startverzeichnis
    (`start = Path.cwd()`), nicht in den Ordner der EXE.
  - `test_update`: Programmordner (EXE mit `_internal-*` daneben) → `shutil.copytree(exe.parent, folder)`, sonst
    wie heute `copy2`. Warteschleife auch über `"unpacking"`. Neue Prüfungen:
    `check("Umstellung angekündigt", before["migrates"] is (archive is not None and not onedir), before)`;
    mit ZIP `check("Programmordner neben der EXE", (folder / f"_internal-{version}").is_dir())` und nach dem
    Neustart `check("Neustart läuft als Programmordner", program.stat().st_size < 40_000_000, program.stat().st_size)`.
- [ ] **Step 2: Check** `$PY -m ruff check scripts/smoke_test_exe.py` und `$PY -m py_compile scripts/smoke_test_exe.py`;
  der echte Lauf folgt in Task 9.
- [ ] **Step 3: Commit** `test(release): Rauchtest für Programmordner und Umstellung`

---

### Task 9: Abnahme

**Files:** keine neuen im Repository; Mess- und Prüfskripte im Scratchpad (Messaufbau und Skripte aus Phase D,
Übergabenotiz `phase-d-startzeit.md` im Notizordner).

- [ ] **Step 1: Suiten**: `PYTHONPATH=synapse_cls $PY -m pytest synapse_cls/tests -m "not benchmark" -q` → 0 failed;
  `$PY -m ruff check synapse_cls scripts/build_exe.py scripts/smoke_test_exe.py`; `npm run lint`, `npm test`,
  `npm run build` → alle grün.
- [ ] **Step 2: Build** (im Hintergrund, etwa 8 min): `npm run build`;
  `$PY scripts/package_synapse_cls.py --output dist/synapse_cls.zip --verify`; `$PY scripts/build_exe.py` → es
  entstehen `dist/synapse-cls.exe` und `dist/synapse-cls-windows-x64.zip` (≈ 65 MB).
- [ ] **Step 3: Rauchtests**: `$PY scripts/smoke_test_exe.py dist/synapse-cls.exe --zip dist/synapse-cls-windows-x64.zip`
  und `$PY scripts/smoke_test_exe.py dist/synapse-cls-windows-x64.zip` → jede Zeile `ok`, Exit 0.
- [ ] **Step 4: MCP-Prüfung** beider Formen (Einzeldatei und EXE aus der entpackten ZIP): stdout nur JSON-RPC,
  `initialize` und `tools/list` mit 23 Werkzeugen, Exit 0, stderr leer; Modulsatz nach `tools/list` aus dem Quelltext
  gleich Phase D (`57e9976`).
- [ ] **Step 5: Messung** am selben PC, Sandbox, `SYNAPSE_MEANING_SEARCH=off`, Median aus 5 nach Aufwärmlauf:
  Phase-D-Einzeldatei gegen den Programmordner aus der ZIP, abwechselnd; Fenster sichtbar, Oberfläche geladen,
  MCP-Start bis zur Antwort auf `tools/list`. Erwartet ≈ 0,9 s / 1,7 s / 1,2 s.
- [ ] **Step 6: Konsole** beider Formen mit einer klassischen Konsole (`conhost.exe`): (a) `conhost.exe <EXE>` ohne
  Argumente → die Konsole verschwindet (`IsWindowVisible` falsch für das Konsolenfenster dieses Prozesses); (b) ein
  Hilfsprozess in `conhost.exe` startet die EXE ohne Argumente als Kind → dessen Konsole bleibt sichtbar. Alle
  gestarteten Prozesse über ihre PID beenden.
- [ ] **Step 7: Übergabenotiz** `phase-e-onedir.md` im Notizordner: Stand, Commits, Messung, Prüfungen, offene Punkte.
- [ ] **Step 8: Bericht** an den Nutzer (Deutsch): Branch und Commits zuerst, Messung vorher/nachher, Prüfungen, was
  der Nutzer beim nächsten Release tun muss (Übergang, Umstellung per Klick). Kein Push, kein PR ohne Rückfrage.
