"""Draft P13.U4 (FOLLOWUPS line 24): CI has one supported way to install the change's own package, and
every other installer entry in the base policy's `ci_commands` is refused before anything runs.

The supported entry is `<python> -I -m pip install --no-deps --no-index --no-build-isolation [-e] <dir>`
with `<dir>` a directory inside the checkout: it installs only the change's own tree, fetches nothing
and builds with what the base-listed `requirements-dev.txt` already installed, so the change cannot
choose a dependency. Behavioral: drives `lcb.py guard --mode ci --base-ref <sha> --run-verify` as a
subprocess on benign synthetic repositories. Installer shapes are checked with stand-in executables
that only record their argv (nothing is installed anywhere); the end-to-end case runs a real offline
pip in a throwaway virtual environment, with an in-tree stdlib build backend.
"""

from __future__ import annotations

import json
import subprocess
import sys
import sysconfig
from pathlib import Path
from typing import Any

import pytest
from p13_helpers import LCB, PY, clean_env, git, new_repo, write

CODE = "ci_install_not_isolated"
PYTEST = [PY, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"]
ISOLATED = ["--no-deps", "--no-index", "--no-build-isolation"]
FILES = {
    "README.md": "# fixture\n",
    ".gitignore": "__pycache__/\n.pytest_cache/\n*.egg-info/\n",
    "src/__init__.py": "",
    "src/app.py": "def f():\n    return 1\n",
    "tests/test_app.py": "from src.app import f\n\n\ndef test_f():\n    assert f() == 1\n",
    "pkg/README.md": "# a sub-package directory\n",
}


def _policy(ci_commands: list[list[str]]) -> str:
    return json.dumps({
        "schema_version": "1.0",
        "verify_commands": [[PY, "-m", "pytest"]],
        "ci_commands": ci_commands,
        "protected_paths": [],
        "locked_tests": ["tests/test_app.py"],
        "approvers": [],
    }, indent=2) + "\n"


def _recorder(path: Path, log: Path) -> Path:
    """An executable that appends its argv (JSON) to `log` and exits 0; it installs nothing."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!{sys.executable}\nimport json, sys\nwith open({str(log)!r}, 'a') as fh:\n"
                    "    fh.write(json.dumps(sys.argv[1:]) + '\\n')\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def _ci(repo: Path, base: str) -> tuple[int, dict[str, Any]]:
    env = clean_env(repo.parent / ".d1-home", PIP_NO_INDEX="1", PIP_DISABLE_PIP_VERSION_CHECK="1")
    proc = subprocess.run([PY, str(LCB), "--repo", str(repo), "guard", "--mode", "ci", "--base-ref", base,
                           "--run-verify"], cwd=repo, env=env, capture_output=True, text=True, timeout=600,
                          check=False)
    try:
        return proc.returncode, json.loads(proc.stdout.strip().splitlines()[-1]) if proc.stdout.strip() else {}
    except ValueError as exc:
        raise AssertionError(f"non-JSON stdout (rc={proc.returncode}): {proc.stdout!r} {proc.stderr!r}") from exc


def _change(repo: Path, rel: str = "src/app.py", text: str = "def f():\n    # same behaviour\n    return 1\n") -> None:
    write(repo, rel, text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "change")


def _repo_with(tmp_path: Path, ci_commands: list[list[str]], files: dict[str, str] | None = None) -> tuple[Path, str]:
    repo = new_repo(tmp_path / "repo", {**FILES, **(files or {}), ".lcb-policy.json": _policy(ci_commands)})
    return repo, git(repo, "rev-parse", "HEAD")


def _without_pycache_prefix(argv: list[str]) -> list[str]:
    """CI already passes every `<python>` entry `-X pycache_prefix=<fresh dir>` right after the executable
    (`ci_guard._pycache_argv`, P1.U4); that is not part of what the policy wrote."""
    if argv[:1] == ["-X"] and len(argv) > 1 and argv[1].startswith("pycache_prefix="):
        return argv[2:]
    return argv


def _codes(out: dict[str, Any]) -> list[str]:
    return [str(v.get("code")) for v in out.get("violations", [])]


# --- RED on today's code: every other installer entry is refused before any entry runs ------------------

REFUSED = {
    "pip_e_dot_resolves_deps": ["{py}", "-m", "pip", "install", "-e", "."],
    "missing_no_deps": ["{py}", "-I", "-m", "pip", "install", "--no-index", "--no-build-isolation", "-e", "."],
    "missing_no_build_isolation": ["{py}", "-I", "-m", "pip", "install", "--no-deps", "--no-index", "-e", "."],
    "missing_no_index": ["{py}", "-I", "-m", "pip", "install", "--no-deps", "--no-build-isolation", "-e", "."],
    "missing_isolated_mode": ["{py}", "-m", "pip", "install", *ISOLATED, "-e", "."],
    "head_requirements_file": ["{py}", "-I", "-m", "pip", "install", *ISOLATED, "-r", "requirements-dev.txt"],
    "constraints_file": ["{py}", "-I", "-m", "pip", "install", *ISOLATED, "-c", "constraints.txt", "."],
    "find_links_from_the_change": ["{py}", "-I", "-m", "pip", "install", *ISOLATED, "--find-links", "wheels", "."],
    "directory_outside_the_checkout": ["{py}", "-I", "-m", "pip", "install", *ISOLATED, "../sibling"],
    "absolute_directory": ["{py}", "-I", "-m", "pip", "install", *ISOLATED, "/opt/elsewhere"],
    "a_requirement_name": ["{py}", "-I", "-m", "pip", "install", *ISOLATED, "demo-pkg==1.0"],
    "extras": ["{py}", "-I", "-m", "pip", "install", *ISOLATED, ".[test]"],
    "two_targets": ["{py}", "-I", "-m", "pip", "install", *ISOLATED, ".", "pkg"],
    "bare_pip": ["{pip}", "install", *ISOLATED, "-e", "."],
    "bare_pip3_requirements": ["{pip3}", "install", "-r", "requirements-dev.txt"],
    "uv_pip_install": ["{uv}", "pip", "install", "-e", "."],
    "uv_sync": ["{uv}", "sync"],
}


@pytest.mark.parametrize("shape", sorted(REFUSED))
def test_an_installer_entry_that_lets_the_change_choose_is_refused_before_anything_runs(
    tmp_path: Path, shape: str
) -> None:
    log = tmp_path / "argv.log"
    tools = {name: str(_recorder(tmp_path / "bin" / name, log)) for name in ("python", "pip", "pip3", "uv")}
    entry = [part.format(py=tools["python"], **tools) for part in REFUSED[shape]]
    probe = [tools["python"], "-c", "print('second entry')"]  # a later entry: must not run either
    repo, base = _repo_with(tmp_path, [entry, probe, PYTEST])
    _change(repo)
    rc, out = _ci(repo, base)
    assert rc == 3, out
    refusals = [v for v in out.get("violations", []) if v.get("code") == CODE]
    assert len(refusals) == 1 and refusals[0].get("cmd") == entry, out
    assert "Next:" in str(refusals[0].get("message", "")), refusals
    assert out.get("ci_commands") == {"skipped": CODE}, out
    assert "tests_executed" not in out, out
    assert not log.exists(), f"an entry ran although the policy was refused: {log.read_text()}"


def test_every_offending_entry_is_reported(tmp_path: Path) -> None:
    log = tmp_path / "argv.log"
    py = str(_recorder(tmp_path / "bin" / "python", log))
    first = [py, "-m", "pip", "install", "-e", "."]
    second = [py, "-m", "pip", "install", "-r", "requirements-dev.txt"]
    repo, base = _repo_with(tmp_path, [first, PYTEST, second])
    _change(repo)
    rc, out = _ci(repo, base)
    assert rc == 3, out
    assert [v.get("cmd") for v in out.get("violations", []) if v.get("code") == CODE] == [first, second], out
    assert not log.exists()


# --- Controls (pass today, must keep passing) ------------------------------------------------------------


@pytest.mark.parametrize(
    "tail",
    [["-e", "."], ["."], ["-q", "--editable", "./pkg"], ["pkg"], ["--disable-pip-version-check", "--no-input", "."]],
    ids=["editable_dot", "dot", "quiet_editable_subdir", "subdir", "quiet_flags"],
)
def test_the_supported_self_install_entry_runs_in_order(tmp_path: Path, tail: list[str]) -> None:
    log = tmp_path / "argv.log"
    py = str(_recorder(tmp_path / "bin" / "python", log))
    entry = [py, "-I", "-m", "pip", "install", *ISOLATED, *tail]
    repo, base = _repo_with(tmp_path, [entry, PYTEST])
    _change(repo)
    rc, out = _ci(repo, base)
    assert rc == 0, out
    assert [r["cmd"] for r in out["ci_commands"]] == [entry, PYTEST], out
    assert out["tests_executed"] == 1, out
    assert [_without_pycache_prefix(json.loads(line)) for line in log.read_text().splitlines()] == [entry[1:]]


def test_non_installer_entries_are_untouched(tmp_path: Path) -> None:
    """`python -m pip --version`, `pip list` and `pip check` install nothing and run as before."""
    log = tmp_path / "argv.log"
    py = str(_recorder(tmp_path / "bin" / "python", log))
    pip = str(_recorder(tmp_path / "bin" / "pip", log))
    entries = [[py, "-m", "pip", "--version"], [pip, "list"], [pip, "check"]]
    repo, base = _repo_with(tmp_path, [*entries, PYTEST])
    _change(repo)
    rc, out = _ci(repo, base)
    assert rc == 0, out
    assert len(log.read_text().splitlines()) == 3


# A tiny stdlib-only PEP 517/660 backend (as in tests/unit/test_ci_base_install.py): the editable wheel is
# a .pth naming the source tree's `src`.
BACKEND = """\
import zipfile
from pathlib import Path


def build_editable(wheel_directory, config_settings=None, metadata_directory=None):
    src = (Path.cwd() / "src").resolve()
    dist = "demoproj-0.1.dist-info"
    name = "demoproj-0.1-py3-none-any.whl"
    with zipfile.ZipFile(Path(wheel_directory) / name, "w") as z:
        z.writestr("demoproj.pth", f"{src}\\n")
        z.writestr(f"{dist}/METADATA", "Metadata-Version: 2.1\\nName: demoproj\\nVersion: 0.1\\n")
        z.writestr(f"{dist}/WHEEL",
                   "Wheel-Version: 1.0\\nGenerator: lcb-demo\\nRoot-Is-Purelib: true\\nTag: py3-none-any\\n")
        z.writestr(f"{dist}/RECORD",
                   f"demoproj.pth,,\\n{dist}/METADATA,,\\n{dist}/WHEEL,,\\n{name},,\\n")
    return name


build_wheel = build_editable
"""
PYPROJECT = """\
[build-system]
requires = []
build-backend = "be"
backend-path = ["."]

[project]
name = "demoproj"
version = "0.1"
"""


@pytest.fixture(scope="module")
def venv_python(tmp_path_factory: pytest.TempPathFactory) -> str:
    """A throwaway venv with pip (offline ensurepip) that also sees this interpreter's pytest."""
    venv = tmp_path_factory.mktemp("d1-venv") / "venv"
    subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True, timeout=300, capture_output=True)
    site = next((venv / "lib").glob("python3*/site-packages"))
    (site / "outer-pytest.pth").write_text(sysconfig.get_paths()["purelib"] + "\n", encoding="utf-8")
    return str(venv / "bin" / "python")


@pytest.mark.parametrize(("body", "rc_expected"), [("# benign\nVALUE = 1\n", 0), ("VALUE = 2\n", 3)],
                         ids=["benign", "breaks_locked_test"])
def test_the_self_install_makes_the_changes_package_what_the_locked_tests_import(
    tmp_path: Path, venv_python: str, body: str, rc_expected: int
) -> None:
    """src layout: nothing but the self-install puts `demoproj` on `sys.path`, and it points at the
    checkout under review, so a change that breaks the package fails its locked test (`verify_failed`)."""
    entry = [venv_python, "-I", "-m", "pip", "install", "-q", *ISOLATED, "-e", "."]
    pytest_cmd = [venv_python, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"]
    files = {
        "pyproject.toml": PYPROJECT,
        "be.py": BACKEND,
        "src/demoproj/__init__.py": "VALUE = 1\n",
        "tests/test_app.py": "import demoproj\n\n\ndef test_value():\n    assert demoproj.VALUE == 1\n",
    }
    repo, base = _repo_with(tmp_path, [entry, pytest_cmd], files)
    _change(repo, "src/demoproj/__init__.py", body)
    rc, out = _ci(repo, base)
    assert rc == rc_expected, out
    assert out["ci_commands"][0]["exit_code"] == 0, out["ci_commands"][0]
    if rc_expected:
        assert "verify_failed" in _codes(out) and CODE not in _codes(out), out
    else:
        assert out["tests_executed"] == 1, out
