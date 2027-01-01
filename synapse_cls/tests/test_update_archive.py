from __future__ import annotations

import os
import re
import sys
import time
import warnings
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest

from synapse_cls import update_archive
from synapse_cls.update_archive import ArchiveError

EXE = "synapse-cls.exe"
DAY = 86_400
# Inhalt der Standard-ZIP aus der Fixture program_zip: EXE plus zwei Dateien im Versionsordner
TOTAL = len(b"stdlib") + len(b'<div id="root"></div>') + len(b"neue Version")


def _layout(path: Path, version: str = "99.0.0") -> update_archive.Layout:
    with zipfile.ZipFile(path) as archive:
        return update_archive.read_layout(archive, version, EXE)


def _write(path: Path, *entries: tuple[zipfile.ZipInfo | str, bytes]) -> Path:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # zipfile warnt bei doppelten Namen
        with zipfile.ZipFile(path, "w") as archive:
            for info, data in entries:
                archive.writestr(info, data)
    return path


def test_release_layout_is_read(program_zip: Callable[..., Path]) -> None:
    layout = _layout(program_zip())
    assert layout.exe.filename == EXE
    assert sorted(info.filename for info in layout.files) == [
        "_internal-99.0.0/base_library.zip",
        "_internal-99.0.0/dist/index.html",
    ]
    assert layout.prefix == "_internal-99.0.0/"
    assert layout.unpacked_bytes == TOTAL


def test_folder_entries_of_the_version_are_skipped(program_zip: Callable[..., Path]) -> None:
    layout = _layout(program_zip(extra={"_internal-99.0.0/": b"", "_internal-99.0.0/dist/": b""}))
    assert len(layout.files) == 2 and layout.unpacked_bytes == TOTAL


@pytest.mark.parametrize(
    "name",
    [
        "../evil.txt",
        "/abs.txt",
        "C:/win.txt",
        "_internal-99.0.0/../../evil.txt",
        "_internal-99.0.0\\x.txt",
        "_internal-99.0.0/a\\..\\..\\evil.txt",
        "_internal-99.0.0/x.txt:evil",  # NTFS-Datenstrom
        "_internal-99.0.0/./x.txt",
        "_internal-99.0.0//x.txt",
        "_internal-99.0.0/x\x00.exe",
        "_internal-98.0.0/alt.txt",
        "README.txt",
    ],
)
def test_foreign_or_escaping_entries_are_refused(program_zip: Callable[..., Path], name: str) -> None:
    with pytest.raises(ArchiveError, match="Unerlaubter Eintrag in der ZIP"):
        _layout(program_zip(extra={name: b"x"}))


def test_links_are_refused(tmp_path: Path) -> None:
    link = zipfile.ZipInfo("_internal-99.0.0/link")
    link.external_attr = 0o120777 << 16
    path = _write(tmp_path / "link.zip", (EXE, b"exe"), ("_internal-99.0.0/a.txt", b"a"), (link, b"../../evil"))
    with pytest.raises(ArchiveError, match="Unerlaubter Eintrag in der ZIP: _internal-99.0.0/link"):
        _layout(path)


@pytest.mark.parametrize("second", ["_internal-99.0.0/a.txt", "_internal-99.0.0/A.TXT"])
def test_duplicate_names_are_refused(tmp_path: Path, second: str) -> None:
    # Windows unterscheidet Groß- und Kleinschreibung nicht: A.TXT überschriebe a.txt.
    path = _write(tmp_path / "twice.zip", (EXE, b"exe"), ("_internal-99.0.0/a.txt", b"a"), (second, b"b"))
    with pytest.raises(ArchiveError, match="Unerlaubter Eintrag in der ZIP"):
        _layout(path)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"exe": None}, "Die ZIP passt nicht zu Version 99.0.0."),
        ({"files": {}}, "Die ZIP passt nicht zu Version 99.0.0."),
        ({"exe_name": "synapse.exe"}, "Unerlaubter Eintrag in der ZIP: synapse.exe"),
        ({"version": "98.0.0"}, "Unerlaubter Eintrag in der ZIP: _internal-98.0.0/"),
    ],
)
def test_archive_of_another_shape_does_not_fit_the_version(
    program_zip: Callable[..., Path], kwargs: dict[str, object], message: str
) -> None:
    with pytest.raises(ArchiveError, match=re.escape(message)):
        _layout(program_zip(**kwargs))


def test_too_many_entries_are_refused(program_zip: Callable[..., Path], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(update_archive, "MAX_ENTRIES", 3)
    assert len(_layout(program_zip()).files) == 2
    monkeypatch.setattr(update_archive, "MAX_ENTRIES", 2)
    with pytest.raises(ArchiveError, match="Die ZIP hat zu viele Einträge."):
        _layout(program_zip())


def test_too_large_contents_are_refused(program_zip: Callable[..., Path], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(update_archive, "MAX_UNPACKED_BYTES", TOTAL)
    assert _layout(program_zip()).unpacked_bytes == TOTAL
    monkeypatch.setattr(update_archive, "MAX_UNPACKED_BYTES", TOTAL - 1)
    with pytest.raises(ArchiveError, match="Die ZIP ist entpackt zu groß."):
        _layout(program_zip())


def test_files_unpack_below_the_target_and_match_afterwards(program_zip: Callable[..., Path], tmp_path: Path) -> None:
    install = tmp_path / "install"
    target = install / "_internal-99.0.0"
    with zipfile.ZipFile(program_zip()) as archive:
        layout = update_archive.read_layout(archive, "99.0.0", EXE)
        update_archive.unpack_files(archive, layout, target)
        update_archive.unpack_exe(archive, layout, install / "synapse-cls.new-1.exe")
    assert sorted(p.relative_to(install).as_posix() for p in install.rglob("*") if p.is_file()) == [
        "_internal-99.0.0/base_library.zip",
        "_internal-99.0.0/dist/index.html",
        "synapse-cls.new-1.exe",
    ]
    assert (target / "dist" / "index.html").read_bytes() == b'<div id="root"></div>'
    assert (install / "synapse-cls.new-1.exe").read_bytes() == b"neue Version"
    assert update_archive.matches(target, layout)
    (target / "base_library.zip").write_bytes(b"stdliX")  # gleiche Größe, anderer Inhalt
    assert not update_archive.matches(target, layout)
    (target / "base_library.zip").unlink()
    assert not update_archive.matches(target, layout)


def test_unpacking_never_writes_outside_the_target(program_zip: Callable[..., Path], tmp_path: Path) -> None:
    # Zweite Verteidigungslinie hinter read_layout: ein Aufbau, den read_layout nie liefern würde.
    with zipfile.ZipFile(program_zip(extra={"_internal-99.0.0/../../evil.txt": b"x"})) as archive:
        evil = archive.getinfo("_internal-99.0.0/../../evil.txt")
        layout = update_archive.Layout(archive.getinfo(EXE), (evil,), "_internal-99.0.0/", 1)
        with pytest.raises(ArchiveError, match="Unerlaubter Eintrag"):
            update_archive.unpack_files(archive, layout, tmp_path / "install" / "_internal-99.0.0")
    assert not (tmp_path / "evil.txt").exists()


def test_unused_folder_is_discarded_but_a_used_one_stays(tmp_path: Path) -> None:
    free = tmp_path / "_internal-1.0.0"
    (free / "lib").mkdir(parents=True)
    (free / "lib" / "a.pyd").write_bytes(b"x")
    busy = tmp_path / "_internal-2.0.0"
    (busy / "lib").mkdir(parents=True)
    (busy / "lib" / "b.pyd").write_bytes(b"x")
    with open(busy / "python.dll", "wb"):
        assert update_archive.discard(free) is True
        assert not free.exists() and list(tmp_path.glob("*.trash-*")) == []
        if sys.platform == "win32":  # nur Windows sperrt einen Ordner mit offener Datei gegen Umbenennen
            assert update_archive.discard(busy) is False
            # nichts davon gelöscht, auch nicht die Dateien, die gerade niemand offen hat
            assert (busy / "python.dll").exists() and (busy / "lib" / "b.pyd").exists()


def _folder(root: Path, name: str, mtime: float | None = None) -> Path:
    path = root / name
    path.mkdir()
    (path / "f").write_bytes(b"x")
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def test_cleanup_keeps_the_own_newer_fresh_and_foreign_folders(tmp_path: Path) -> None:
    old = time.time() - 2 * DAY
    own = _folder(tmp_path, "_internal-6.10.0", old)  # seit Tagen installiert
    for name, mtime in [
        ("_internal-6.9.0", None),  # ältere Version: sofort weg
        ("_internal-6.11.0", None),  # neuere Version, frisch: vielleicht ein laufendes Update
        ("_internal-6.12.0", old),  # neuere Version, verwaist
        ("_internal-6.11.0.new-ab12cd34", None),  # wird vielleicht gerade ausgepackt
        ("_internal-6.11.0.new-00000000", old),  # abgebrochenes Auspacken
        ("_internal-6.8.0.trash-11111111", None),  # Rest eines früheren Löschens
        ("_internal-eigenes", None),  # kein Versionsordner
    ]:
        _folder(tmp_path, name, mtime)
    (tmp_path / "synapse-cls.exe").write_bytes(b"exe")
    update_archive.remove_unused_folders(tmp_path, own, "6.10.0", abandoned_after_s=DAY)
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "_internal-6.10.0",
        "_internal-6.11.0",
        "_internal-6.11.0.new-ab12cd34",
        "_internal-eigenes",
        "synapse-cls.exe",
    ]


@pytest.mark.parametrize(("age", "kept"), [(0, True), (2 * DAY, False)])
def test_single_file_keeps_a_fresh_folder_of_its_own_version(tmp_path: Path, age: int, kept: bool) -> None:
    # Die Einzeldatei hat keinen eigenen Ordner; ein frischer ihrer Version stammt von einer laufenden Umstellung.
    _folder(tmp_path, "_internal-6.10.0", time.time() - age)
    update_archive.remove_unused_folders(tmp_path, None, "6.10.0", abandoned_after_s=DAY)
    assert (tmp_path / "_internal-6.10.0").is_dir() is kept
