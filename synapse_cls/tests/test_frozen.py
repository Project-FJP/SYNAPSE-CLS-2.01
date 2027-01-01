from __future__ import annotations

import os
import shutil
import subprocess
import sys
import types
from collections.abc import Iterator
from pathlib import Path

import pytest

from synapse_cls import frozen

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Nur Windows verweigert das Umbenennen")


@pytest.fixture
def released_hold() -> Iterator[None]:
    """Gibt den Griff von hold_contents_dir nach dem Test frei, damit pytest den Ordner wieder löschen kann."""
    yield
    if frozen._held is not None:
        frozen._held.close()
        frozen._held = None


def _packaged(monkeypatch: pytest.MonkeyPatch, exe: Path, meipass: Path) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(meipass), raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))


class _Archive:
    """Wie `pyimod02_importers.pyz_archive`: Datei, Beginn des Archivs darin, toc-Werte (Art, Versatz, Länge)."""

    def __init__(self, path: Path, start: int, size: int) -> None:
        self._filename = str(path)
        self._start_offset = start
        self.toc = {"late": (0, 0, size)}


def _fake_archive(monkeypatch: pytest.MonkeyPatch, exe: Path, payload: bytes = b"modules") -> _Archive:
    exe.write_bytes(b"EXE!" + payload + b"rest")
    archive = _Archive(exe, 4, len(payload))
    monkeypatch.setitem(sys.modules, "pyimod02_importers", types.SimpleNamespace(pyz_archive=archive))
    return archive


def _version_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    folder = tmp_path / "_internal-1.0.0"
    folder.mkdir()
    exe = tmp_path / "synapse-cls.exe"
    _packaged(monkeypatch, exe, folder)
    return folder, exe


def test_contents_dir_is_none_without_pyinstaller(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    assert frozen.contents_dir() is None


def test_contents_dir_is_the_version_folder_next_to_the_exe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder, _exe = _version_folder(tmp_path, monkeypatch)
    assert frozen.contents_dir() == folder.resolve()


def test_single_file_has_no_contents_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "app").mkdir()
    _packaged(monkeypatch, tmp_path / "app" / "synapse-cls.exe", tmp_path / "_MEI1234")
    assert frozen.contents_dir() is None


def test_version_folder_gets_the_module_archive_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder, exe = _version_folder(tmp_path, monkeypatch)
    first = _fake_archive(monkeypatch, exe)
    frozen.keep_modules_loadable()
    target = folder / "modules.pyz"
    assert target.read_bytes() == b"modules"
    assert (first._filename, first._start_offset) == (str(target), 0)

    os.utime(target, ns=(1_000_000_000, 1_000_000_000))
    second = _fake_archive(monkeypatch, exe)
    frozen.keep_modules_loadable()
    assert target.stat().st_mtime_ns == 1_000_000_000  # nicht neu geschrieben
    assert (second._filename, second._start_offset) == (str(target), 0)
    assert list(folder.glob("*.tmp")) == []


def test_damaged_module_archive_in_the_version_folder_is_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder, exe = _version_folder(tmp_path, monkeypatch)
    (folder / "modules.pyz").write_bytes(b"kaputt")
    _fake_archive(monkeypatch, exe)
    frozen.keep_modules_loadable()
    assert (folder / "modules.pyz").read_bytes() == b"modules"
    assert list(folder.glob("*.tmp")) == []


def test_busy_module_archive_leaves_the_process_its_own_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder, exe = _version_folder(tmp_path, monkeypatch)
    archive = _fake_archive(monkeypatch, exe)

    def busy(*_args: object) -> None:
        raise PermissionError("Ein anderer Prozess liest gerade.")

    monkeypatch.setattr(frozen.os, "replace", busy)
    frozen.keep_modules_loadable()
    own = Path(archive._filename)
    assert own.parent == folder and own.name.endswith(".tmp")
    assert own.read_bytes() == b"modules" and archive._start_offset == 0
    assert not (folder / "modules.pyz").exists()


def test_incomplete_copy_leaves_no_half_file_and_keeps_reading_from_the_exe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder, exe = _version_folder(tmp_path, monkeypatch)
    archive = _fake_archive(monkeypatch, exe)
    archive.toc = {"late": (0, 0, 1000)}  # länger als die Datei, etwa nach einem abgebrochenen Schreiben
    frozen.keep_modules_loadable()
    assert (archive._filename, archive._start_offset) == (str(exe), 4)
    assert list(folder.iterdir()) == []


def test_single_file_copies_into_its_private_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    private = tmp_path / "_MEI1"
    private.mkdir()
    (tmp_path / "app").mkdir()
    exe = tmp_path / "app" / "synapse-cls.exe"
    _packaged(monkeypatch, exe, private)
    archive = _fake_archive(monkeypatch, exe)
    frozen.keep_modules_loadable()
    assert (private / "modules.pyz").read_bytes() == b"modules"
    assert (archive._filename, archive._start_offset) == (str(private / "modules.pyz"), 0)


def test_program_folder_survives_the_replacement_of_its_exe(tmp_path: Path) -> None:
    """Wie test_running_program_survives_the_replacement_of_its_file in test_updates.py, aber als Programmordner."""
    pytest.importorskip("PyInstaller")
    shutil.copy2(frozen.__file__, tmp_path / "frozen.py")
    (tmp_path / "late.py").write_text("ANSWER = 42\n", encoding="utf-8")
    (tmp_path / "app.py").write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "from frozen import keep_modules_loadable\n"
        "if 'keep' in sys.argv:\n"
        "    keep_modules_loadable()\n"
        "exe = Path(sys.executable)\n"
        "exe.rename(exe.with_name('old'))\n"
        "exe.write_bytes(bytes(1024))\n"
        "from late import ANSWER\n"
        "print(ANSWER)\n",
        encoding="utf-8",
    )
    build = [
        sys.executable, "-m", "PyInstaller", "--onedir", "--contents-directory", "_internal-1.0.0",
        "--name", "probe", "app.py",
    ]  # fmt: skip
    subprocess.run(build, cwd=tmp_path, check=True, capture_output=True, timeout=300)
    name = "probe.exe" if sys.platform == "win32" else "probe"

    def run(argument: str) -> tuple[subprocess.CompletedProcess[str], Path]:
        folder = Path(shutil.copytree(tmp_path / "dist" / "probe", tmp_path / argument))
        done = subprocess.run([folder / name, argument], capture_output=True, text=True, timeout=120, check=False)
        return done, folder

    kept, folder = run("keep")
    assert kept.stdout.strip() == "42", kept.stderr
    assert (folder / "_internal-1.0.0" / "modules.pyz").is_file()
    # Gegenprobe: Ohne die Trennung scheitert das Nachladen wirklich.
    assert run("without")[0].returncode != 0


@windows_only
def test_program_folder_holds_its_version_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, released_hold: None
) -> None:
    folder, _exe = _version_folder(tmp_path, monkeypatch)
    (folder / "base_library.zip").write_bytes(b"zip")
    frozen.hold_contents_dir()
    with pytest.raises(OSError):
        folder.rename(tmp_path / "weg")


def test_missing_library_archive_is_no_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, released_hold: None
) -> None:
    folder, _exe = _version_folder(tmp_path, monkeypatch)
    frozen.hold_contents_dir()
    assert folder.is_dir()


def test_main_holds_the_version_folder_first(monkeypatch: pytest.MonkeyPatch) -> None:
    from synapse_cls import __main__ as entry

    calls: list[str] = []
    monkeypatch.setattr(entry, "hold_contents_dir", lambda: calls.append("hold"))
    monkeypatch.setattr(entry, "_run", lambda argv: calls.append(f"run {' '.join(argv)}") or 0)
    assert entry.main(["--mode", "mcp"]) == 0
    assert calls == ["hold", "run --mode mcp"]


@windows_only
def test_cleanup_leaves_the_version_folder_of_a_running_program(tmp_path: Path) -> None:
    """Geladene DLLs sperren den Versionsordner nicht gegen Umbenennen. Erst der offene Griff zeigt dem Aufräumen eines
    anderen Prozesses, dass ein laufendes Programm, etwa der MCP-Server von Hermes, den Ordner noch braucht."""
    pytest.importorskip("PyInstaller")
    from synapse_cls import update_archive

    shutil.copy2(frozen.__file__, tmp_path / "frozen.py")
    (tmp_path / "app.py").write_text(
        "import sys\n"
        "if 'hold' in sys.argv:\n"
        "    from frozen import hold_contents_dir\n"
        "    hold_contents_dir()\n"
        "print('bereit', flush=True)\n"
        "sys.stdin.readline()\n",
        encoding="utf-8",
    )
    build = [
        sys.executable, "-m", "PyInstaller", "--onedir", "--contents-directory", "_internal-1.0.0",
        "--name", "probe", "app.py",
    ]  # fmt: skip
    subprocess.run(build, cwd=tmp_path, check=True, capture_output=True, timeout=300)

    def survives_cleanup(argument: str) -> bool:
        install = Path(shutil.copytree(tmp_path / "dist" / "probe", tmp_path / argument))
        running = subprocess.Popen(
            [install / "probe.exe", argument], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
        )
        try:
            assert running.stdout is not None and running.stdout.readline().strip() == "bereit"
            update_archive.remove_unused_folders(install, None, "2.0.0", abandoned_after_s=86_400)
            return (install / "_internal-1.0.0").is_dir()
        finally:
            assert running.stdin is not None
            running.stdin.close()
            running.wait(timeout=60)

    # Gegenprobe: Ohne den Griff räumt ein anderer Prozess den Ordner unter dem laufenden Programm weg.
    assert not survives_cleanup("ohne")
    assert survives_cleanup("hold")
