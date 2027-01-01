"""Build-Skript der Windows-Release: Einzeldatei und Programmordner aus denselben PyInstaller-Angaben."""

from __future__ import annotations

import importlib.util
import subprocess
import zipfile
from pathlib import Path
from types import ModuleType

import pytest

from synapse_cls import update_archive, updates
from synapse_cls.version import __version__

ROOT = Path(__file__).resolve().parents[2]


def _script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_exe", ROOT / "scripts" / "build_exe.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_version_comes_from_the_package() -> None:
    assert _script().read_version() == __version__


def test_onedir_build_names_its_version_folder_and_stays_a_console_program() -> None:
    args = _script().pyinstaller_args("onedir", "6.10.0")
    assert args[args.index("--contents-directory") + 1] == "_internal-6.10.0" == update_archive.folder_name("6.10.0")
    assert "--onedir" in args and "--onefile" not in args
    assert "--windowed" not in args and "--noconsole" not in args
    assert not any(arg.startswith("--splash") for arg in args)


def test_both_builds_share_all_other_options() -> None:
    script = _script()
    common = script.common_args()
    assert common[-1].endswith("__main__.py")
    for mode in ("onefile", "onedir"):
        assert script.pyinstaller_args(mode, "6.10.0")[-len(common):] == common


def test_zip_has_exactly_the_layout_the_updater_accepts(tmp_path: Path) -> None:
    script = _script()
    folder = tmp_path / "synapse-cls"
    (folder / "_internal-6.10.0" / "dist").mkdir(parents=True)
    (folder / "synapse-cls.exe").write_bytes(b"exe")
    (folder / "_internal-6.10.0" / "dist" / "index.html").write_bytes(b"ui")
    (folder / "_internal-6.10.0" / "modules.pyz").write_bytes(b"laufzeit")
    (folder / "_internal-6.10.0" / "modules.pyz.4711.tmp").write_bytes(b"halb")
    script.zip_program_folder(folder, tmp_path / script.ZIP_NAME)
    with zipfile.ZipFile(tmp_path / script.ZIP_NAME) as archive:
        names = archive.namelist()
        layout = update_archive.read_layout(archive, "6.10.0", "synapse-cls.exe")
    assert names == sorted(names)
    assert "_internal-6.10.0/modules.pyz" not in names
    assert [info.filename for info in layout.files] == ["_internal-6.10.0/dist/index.html"]
    assert not (tmp_path / f"{script.ZIP_NAME}.part").exists()


def test_names_agree_with_the_updater_and_the_workflow() -> None:
    script = _script()
    workflow = (ROOT / ".github" / "workflows" / "release-exe.yml").read_text(encoding="utf-8")
    assert script.ZIP_NAME == updates.ZIP_ASSET
    assert f"dist/{script.ZIP_NAME}" in workflow and "scripts/build_exe.py" in workflow
    assert "--onefile" not in workflow  # alle PyInstaller-Angaben stehen im Skript


def test_tag_must_match_the_version() -> None:
    script = _script()
    assert script.main(["--check-tag", f"v{__version__}"]) == 0
    assert script.main(["--check-tag", "v0.0.1"]) == 1


def _fake_root(script: ModuleType, root: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Ein Projekt im Temp-Ordner mit derselben Versionsdatei; gibt dessen dist/ zurück."""
    version_file = root / "synapse_cls" / "synapse_cls" / "version.py"
    version_file.parent.mkdir(parents=True)
    version_file.write_text(f'__version__ = "{__version__}"\n', encoding="utf-8")
    monkeypatch.setattr(script, "ROOT", root)
    monkeypatch.setattr(script, "WORK", root / "build" / "exe")
    return root / "dist"


def _fake_pyinstaller(dist: Path, seen: list[list[str]]):
    """Ersetzt den PyInstaller-Lauf: merkt sich, was in dist/ liegt, und legt die Ausgabe der Form an."""

    def run(command: list[str], *, check: bool, cwd: Path) -> subprocess.CompletedProcess[str]:
        assert check and command[1:3] == ["-m", "PyInstaller"]
        seen.append(sorted(path.name for path in dist.iterdir()))
        out = Path(command[command.index("--distpath") + 1])
        if "--onefile" in command:
            out.mkdir(parents=True)
            (out / "synapse-cls.exe").write_bytes(b"einzeldatei")
        else:
            contents = out / "synapse-cls" / command[command.index("--contents-directory") + 1]
            contents.mkdir(parents=True)
            (out / "synapse-cls" / "synapse-cls.exe").write_bytes(b"programmordner")
            (contents / "base_library.zip").write_bytes(b"stdlib")
        return subprocess.CompletedProcess(command, 0)

    return run


def test_results_reach_dist_only_after_both_builds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Alles in dist/ packt PyInstaller als Oberfläche mit ein; ein Ergebnis darf darum erst nach beiden Builds dorthin.
    script = _script()
    dist = _fake_root(script, tmp_path, monkeypatch)
    dist.mkdir()
    (dist / "index.html").write_text("ui", encoding="utf-8")
    (dist / "synapse-cls.exe").write_bytes(b"alt")
    (dist / script.ZIP_NAME).write_bytes(b"alt")
    seen: list[list[str]] = []
    monkeypatch.setattr(script.subprocess, "run", _fake_pyinstaller(dist, seen))
    assert script.main([]) == 0
    assert seen == [["index.html"], ["index.html"]]
    assert (dist / "synapse-cls.exe").read_bytes() == b"einzeldatei"
    with zipfile.ZipFile(dist / script.ZIP_NAME) as archive:
        layout = update_archive.read_layout(archive, __version__, "synapse-cls.exe")
        assert archive.read(layout.exe) == b"programmordner"


def test_build_needs_the_interface_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    script = _script()
    _fake_root(script, tmp_path, monkeypatch)
    monkeypatch.setattr(script.subprocess, "run", lambda *a, **k: pytest.fail("PyInstaller ohne Oberfläche gestartet"))
    assert script.main([]) == 1
    assert "Erst npm run build ausführen." in capsys.readouterr().err
