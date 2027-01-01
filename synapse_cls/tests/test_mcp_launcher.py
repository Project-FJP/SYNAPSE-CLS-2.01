from __future__ import annotations

import importlib.metadata
import os
import shutil
import subprocess
import sys
import venv
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PLUGIN_DIR = REPO_ROOT / "plugins" / "synapse-cls"
LAUNCHER = Path("skills") / "synapse-ops-and-vault" / "scripts" / "launch_mcp.mjs"
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="Node.js is required to run launch_mcp.mjs")


@pytest.fixture
def copied_launcher(tmp_path: Path) -> Path:
    """Launcher of a plugin copy outside the checkout, as a plugin cache stores it."""
    plugin_copy = tmp_path / "cache" / "plugins" / "synapse-cls"
    shutil.copytree(PLUGIN_DIR, plugin_copy)
    return plugin_copy / LAUNCHER


def _launch(
    launcher: Path, *, cwd: Path, home: Path, python: Path, **extra_env: str
) -> subprocess.CompletedProcess[str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("SYNAPSE_", "XDG_", "PYTHON")) and key != "VIRTUAL_ENV"
    }
    # An empty PATH keeps interpreters of the host machine out of the candidate list.
    env |= {"PATH": "", "HOME": str(home), "USERPROFILE": str(home), "SYNAPSE_PYTHON_BIN": str(python)}
    env |= extra_env
    assert NODE is not None
    return subprocess.run(
        [NODE, str(launcher), "--help"],
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        encoding="utf-8",
        # On Windows, Python writes the umlauts of the help text in the ANSI code page.
        errors="replace",
        timeout=120,
        check=False,
    )


@pytest.fixture
def python_without_synapse(tmp_path: Path) -> Path:
    env_dir = tmp_path / "bare-venv"
    venv.create(env_dir, with_pip=False, symlinks=os.name != "nt")
    return env_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


@pytest.mark.parametrize("workdir", ["checkout", "package_parent"])
@pytest.mark.parametrize("repo_root", ["", "missing"])
def test_launcher_rejects_python_without_synapse(
    tmp_path: Path, copied_launcher: Path, python_without_synapse: Path, workdir: str, repo_root: str
) -> None:
    # Only `mcp` is importable. The folder names in the working directory must not
    # make the launcher believe that synapse_cls is installed.
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    (stubs / "mcp.py").write_text("", encoding="utf-8")
    checkout = tmp_path / "checkout"
    package = checkout / "synapse_cls" / "synapse_cls"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")

    result = _launch(
        copied_launcher,
        cwd=checkout if workdir == "checkout" else package.parent,
        home=tmp_path,
        python=python_without_synapse,
        PYTHONPATH=str(stubs),
        SYNAPSE_REPO_ROOT=str(tmp_path / "missing") if repo_root else "",
    )

    assert result.returncode == 1
    assert "Could not find a Python interpreter" in result.stderr
    assert "SYNAPSE_REPO_ROOT" in result.stderr
    assert result.stdout == ""


@pytest.mark.parametrize("cwd", [REPO_ROOT, REPO_ROOT / "synapse_cls", Path(sys.prefix)])
@pytest.mark.parametrize("repo_root", ["", "missing", "checkout"])
def test_copied_launcher_starts_installed_synapse(
    tmp_path: Path, copied_launcher: Path, cwd: Path, repo_root: str
) -> None:
    pytest.importorskip("mcp")
    try:
        importlib.metadata.version("synapse-cls")
    except importlib.metadata.PackageNotFoundError:
        pytest.skip("synapse-cls is not installed in this interpreter")

    roots = {"": "", "missing": str(tmp_path / "missing"), "checkout": str(REPO_ROOT)}
    result = _launch(
        copied_launcher, cwd=cwd, home=tmp_path, python=Path(sys.executable), SYNAPSE_REPO_ROOT=roots[repo_root]
    )

    assert result.returncode == 0, result.stderr
    assert "usage: synapse-cls" in result.stdout


def test_launcher_inside_checkout_starts_synapse(tmp_path: Path) -> None:
    pytest.importorskip("mcp")
    result = _launch(PLUGIN_DIR / LAUNCHER, cwd=tmp_path, home=tmp_path, python=Path(sys.executable))

    assert result.returncode == 0, result.stderr
    assert "usage: synapse-cls" in result.stdout
