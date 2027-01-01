#!/usr/bin/env python3
"""Baut die Windows-Release von SYNAPSE in beiden Formen aus denselben PyInstaller-Angaben.

- `dist/synapse-cls.exe`: die Einzeldatei, für Updater bis v6.9.0, die nur diese Datei kennen (Übergang).
- `dist/synapse-cls-windows-x64.zip`: der Programmordner, `synapse-cls.exe` plus `_internal-<Version>/`.

Beide bleiben Konsolen-Programme (kein --windowed, kein --splash): Hermes und Claude sprechen im MCP-Modus über
stdio mit ihnen; im Desktop-Modus blendet SYNAPSE die Konsole selbst aus.

Aufruf nach `npm run build`: `python scripts/build_exe.py [--only onefile|onedir]`; in der Release prüft
`--check-tag vX.Y.Z` vorher, dass der Tag zu `__version__` passt, denn der Versionsordner heißt danach.
Importiert nichts aus synapse_cls.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "synapse-cls"
EXE_NAME = f"{NAME}.exe"
ZIP_NAME = "synapse-cls-windows-x64.zip"
WORK = ROOT / "build" / "exe"
MODES = ("onefile", "onedir")
CONTENTS_PREFIX = "_internal-"


def read_version(root: Path = ROOT) -> str:
    text = (root / "synapse_cls" / "synapse_cls" / "version.py").read_text(encoding="utf-8")
    match = re.search(r'__version__ = "(\d+\.\d+\.\d+)"', text)
    if match is None:
        raise SystemExit("__version__ fehlt in synapse_cls/synapse_cls/version.py.")
    return match.group(1)


def common_args() -> list[str]:
    """Angaben beider Formen; absolute Pfade, weil PyInstaller sie relativ zur .spec-Datei unter WORK liest."""
    icon = ROOT / "installers" / "windows" / "synapse-cls.ico"
    return [
        "--noconfirm",
        "--name", NAME,
        "--icon", str(icon),
        "--paths", str(ROOT / "synapse_cls"),
        "--add-data", f"{ROOT / 'dist'}{os.pathsep}dist",
        "--add-data", f"{icon}{os.pathsep}.",
        "--hidden-import", "clr",
        "--collect-all", "synapse_cls",
        "--copy-metadata", "mcp",
        "--hidden-import", "uvicorn.logging",
        "--hidden-import", "uvicorn.loops.auto",
        "--hidden-import", "uvicorn.protocols.http.auto",
        "--hidden-import", "uvicorn.lifespan.on",
        "--hidden-import", "anyio._backends._asyncio",
        "--specpath", str(WORK),
        str(ROOT / "synapse_cls" / "synapse_cls" / "__main__.py"),
    ]  # fmt: skip


def pyinstaller_args(mode: str, version: str) -> list[str]:
    if mode == "onefile":
        form = ["--onefile", "--distpath", str(WORK / "onefile"), "--workpath", str(WORK / "onefile-work")]
    elif mode == "onedir":
        form = [
            "--onedir",
            "--contents-directory", f"{CONTENTS_PREFIX}{version}",
            "--distpath", str(WORK / "onedir"),
            "--workpath", str(WORK / "onedir-work"),
        ]  # fmt: skip
    else:
        raise ValueError(f"Unbekannte Form: {mode}")
    return [*form, *common_args()]


def _written_at_runtime(relative: Path) -> bool:
    """Das Modul-Archiv legt SYNAPSE beim ersten Start selbst in seinen Versionsordner; es gehört nicht in die ZIP."""
    parts = relative.parts
    if len(parts) != 2 or not parts[0].startswith(CONTENTS_PREFIX):
        return False
    return parts[1] == "modules.pyz" or (parts[1].startswith("modules.pyz.") and parts[1].endswith(".tmp"))


def zip_program_folder(folder: Path, target: Path) -> None:
    """Packt den Programmordner so, wie ihn der Updater erwartet: `synapse-cls.exe` und `_internal-<Version>/…`."""
    files = sorted(
        (path.relative_to(folder).as_posix(), path)
        for path in folder.rglob("*")
        if path.is_file() and not _written_at_runtime(path.relative_to(folder))
    )
    part = target.with_name(f"{target.name}.part")
    try:
        with zipfile.ZipFile(
            part, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6, strict_timestamps=False
        ) as archive:
            for name, path in files:
                archive.write(path, name)
        os.replace(part, target)
    except BaseException:
        part.unlink(missing_ok=True)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Baut synapse-cls.exe und synapse-cls-windows-x64.zip.")
    parser.add_argument("--only", choices=MODES, help="nur eine der beiden Formen bauen")
    parser.add_argument("--check-tag", metavar="TAG", help="nur prüfen, ob der Tag (vX.Y.Z) zu __version__ passt")
    args = parser.parse_args(argv)
    version = read_version(ROOT)

    if args.check_tag is not None:
        if args.check_tag.removeprefix("v") != version:
            print(
                f"Tag {args.check_tag} passt nicht zu __version__ = {version} (synapse_cls/synapse_cls/version.py).",
                file=sys.stderr,
            )
            return 1
        print(f"Tag {args.check_tag} passt zu Version {version}.")
        return 0

    dist = ROOT / "dist"
    if not (dist / "index.html").is_file():
        print("Erst npm run build ausführen.", file=sys.stderr)
        return 1
    # RATIONALE: PyInstaller packt ganz dist/ als Oberfläche ein (--add-data). Alte Ergebnisse müssen darum vorher
    # weg, und neue kommen erst nach beiden Builds hinein; sonst steckte die Einzeldatei im Programmordner.
    results = {"onefile": dist / EXE_NAME, "onedir": dist / ZIP_NAME}
    for path in results.values():
        path.unlink(missing_ok=True)

    modes = [args.only] if args.only else list(MODES)
    for mode in modes:
        subprocess.run([sys.executable, "-m", "PyInstaller", *pyinstaller_args(mode, version)], check=True, cwd=ROOT)

    built: dict[str, Path] = {}
    if "onefile" in modes:
        built["onefile"] = WORK / "onefile" / EXE_NAME
    if "onedir" in modes:
        built["onedir"] = WORK / ZIP_NAME
        zip_program_folder(WORK / "onedir" / NAME, built["onedir"])
    for mode, source in built.items():
        shutil.copy2(source, results[mode])
        print(f"{results[mode]}: {results[mode].stat().st_size / 1_000_000:.0f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
