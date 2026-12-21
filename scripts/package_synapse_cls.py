#!/usr/bin/env python3
"""Deterministically package the synapse_cls Python source tree into synapse_cls.zip."""

from __future__ import annotations

import argparse
import sys
import zipfile
from pathlib import Path

EXCLUDED_DIRS = {
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    ".venv",
    "dist",
    "build",
}
EXCLUDED_SUFFIXES = (".pyc", ".pyo", ".pyd", ".so")
FIXED_ZIP_DATE = (2026, 1, 1, 0, 0, 0)


def should_include(rel_path: Path) -> bool:
    for part in rel_path.parts:
        if part in EXCLUDED_DIRS or part.endswith(".egg-info") or part == ".DS_Store":
            return False
    if rel_path.name.endswith(EXCLUDED_SUFFIXES):
        return False
    return True


def collect_files(source_dir: Path) -> list[tuple[Path, str]]:
    files: list[tuple[Path, str]] = []
    for path in sorted(source_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(source_dir)
        if not should_include(rel):
            continue
        arcname = (Path(source_dir.name) / rel).as_posix()
        files.append((path, arcname))
    return files


def build_archive(source_dir: Path, output_path: Path) -> int:
    files = collect_files(source_dir)
    if not files:
        raise RuntimeError(f"No files found to package under {source_dir}")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_suffix(output_path.suffix + ".tmp")

    with zipfile.ZipFile(tmp_path, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for file_path, arcname in files:
            info = zipfile.ZipInfo(filename=arcname, date_time=FIXED_ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, file_path.read_bytes())

    tmp_path.replace(output_path)
    return len(files)


def verify_archive(source_dir: Path, output_path: Path) -> tuple[bool, str]:
    if not output_path.exists():
        return False, f"Archive does not exist: {output_path}"

    expected = collect_files(source_dir)
    expected_map = {arcname: file_path.read_bytes() for file_path, arcname in expected}

    with zipfile.ZipFile(output_path, mode="r") as zf:
        bad_file = zf.testzip()
        if bad_file is not None:
            return False, f"Corrupt ZIP entry: {bad_file}"
        actual_names = zf.namelist()
        if set(actual_names) != set(expected_map.keys()):
            missing = sorted(set(expected_map.keys()) - set(actual_names))
            extra = sorted(set(actual_names) - set(expected_map.keys()))
            return False, f"Archive mismatch (missing={missing[:5]}, extra={extra[:5]})"
        for arcname, expected_bytes in expected_map.items():
            if zf.read(arcname) != expected_bytes:
                return False, f"Content drift in {arcname}"

    return True, f"Verified {len(expected)} files in {output_path}"


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source",
        type=Path,
        default=repo_root / "synapse_cls",
        help="Path to the synapse_cls package root (default: <repo>/synapse_cls)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=repo_root / "synapse_cls.zip",
        help="Output ZIP archive path (default: <repo>/synapse_cls.zip)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Only verify that the existing archive matches the source tree without rewriting it",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Verify archive integrity and content match after writing",
    )
    args = parser.parse_args()

    source_dir = args.source.resolve()
    output_path = args.output.resolve()

    if args.check:
        ok, message = verify_archive(source_dir, output_path)
        print(message, file=sys.stdout if ok else sys.stderr)
        return 0 if ok else 1

    count = build_archive(source_dir, output_path)
    print(f"Packaged {count} files into {output_path}")

    if args.verify:
        ok, message = verify_archive(source_dir, output_path)
        print(message, file=sys.stdout if ok else sys.stderr)
        return 0 if ok else 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
