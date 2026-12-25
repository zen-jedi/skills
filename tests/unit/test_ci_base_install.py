"""The CI install step installs base requirements from a real base working tree.

`git archive` applies `export-ignore`, so a nested `-r requirements-base.txt` that the base's
`.gitattributes` export-ignores would be silently dropped; the shipped step instead materializes
the base commit under `$RUNNER_TEMP` and runs a real offline pip there, so relative `-e .`
resolves inside that tree. These tests run the step's `run:` block through bash with a real pip.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from conftest import ci_step_env, git_run, init_git_repo

REPO_ROOT = Path(__file__).resolve().parents[2]
INSTALL_STEP = "Install test dependencies, run the policy oracle (ci_commands) and check locked tests ran"

# A tiny stdlib-only PEP 517/660 backend: an editable wheel is a .pth pointing at the base src.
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


def _base_repo(tmp_path: Path, files: dict[str, str]) -> tuple[Path, str]:
    """A repo whose base commit carries the given files, plus a benign change on top."""
    repo = init_git_repo(
        tmp_path / "repo",
        files={
            # The guard stand-in: the step only runs it; the oracle has coverage elsewhere.
            "scripts/lcb.py": "",
            **files,
        },
    )
    base = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    git_run(repo, "checkout", "-q", "-b", "change")
    (repo / "README.md").write_text("# changed\n", encoding="utf-8")
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-q", "-m", "benign change")
    return repo, base


def _run_install_step(repo: Path, base: str, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    """Run the workflow's install step `run:` block through real bash, like GitHub Actions."""
    venv = tmp_path / "venv"
    subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True, timeout=180)
    jobs = yaml.safe_load((REPO_ROOT / "adapters" / "github-actions" / "lcb-guard.yml").read_text())["jobs"]
    run_block = next(s["run"] for j in jobs.values() for s in j["steps"] if s.get("name") == INSTALL_STEP)
    script = tmp_path / "install_step.sh"
    script.write_text(run_block.replace("${{ github.event.pull_request.base.sha || github.before }}", base))
    runner_temp = tmp_path / "runner_temp"
    runner_temp.mkdir()
    env = ci_step_env("PIP_", "LCB_", "BASE_", "GITHUB_")
    env.update(
        HOME=str(tmp_path / "home"),
        RUNNER_TEMP=str(runner_temp),
        PIP_NO_INDEX="1",
        PIP_DISABLE_PIP_VERSION_CHECK="1",
        GIT_CONFIG_NOSYSTEM="1",
        LCB_PY=str(venv / "bin" / "python"),
        LCB="scripts/lcb.py",
        BASE_ARGS=f"--base-ref {base}",
        BASE_SHA=base,
    )
    (tmp_path / "home").mkdir(exist_ok=True)
    return subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script)],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )


def _working_base_files() -> dict[str, str]:
    """The regression base: an export-ignored nested `-r` file, a constraint and `-e .`."""
    return {
        ".gitattributes": "requirements-base.txt export-ignore\n",
        "requirements-dev.txt": "-c constraints.txt\n-r requirements-base.txt\n-e .\n",
        "requirements-base.txt": "-e .\n",
        "constraints.txt": "demoproj==0.1\n",
        "pyproject.toml": PYPROJECT,
        "be.py": BACKEND,
        "src/__init__.py": "",
        "src/demoproj/__init__.py": 'VALUE = "base"\n',
    }


def test_install_step_installs_export_ignored_base_requirements_from_a_real_base_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The export-ignored nested requirements file is still installed, and the base's relative
    `-e .` resolves inside the base tree: the venv imports the base-only value even though the
    checkout under review now carries a different one."""
    repo, base = _base_repo(tmp_path, _working_base_files())
    # A developer's exported git function must not shadow the runner's real git.
    monkeypatch.setenv("BASH_FUNC_git%%", "() { return 97; }")
    proc = _run_install_step(repo, base, tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "Successfully installed" in proc.stdout, proc.stdout + proc.stderr
    base_tree = next((tmp_path / "runner_temp").glob("lcb-base-src.*"))
    assert (base_tree / "requirements-base.txt").is_file()
    check = subprocess.run(
        [str(tmp_path / "venv" / "bin" / "python"), "-c", "import demoproj; print(demoproj.VALUE)"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert check.returncode == 0, check.stdout + check.stderr
    assert check.stdout.strip() == "base"
    # The reviewed checkout is untouched: still on the change branch, clean tree.
    assert git_run(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "change"
    assert git_run(repo, "status", "--porcelain").stdout == ""


def test_install_step_skips_install_when_base_has_no_requirements_dev(tmp_path: Path) -> None:
    """A base without `requirements-dev.txt` installs nothing and the step still succeeds."""
    repo, base = _base_repo(tmp_path, {"src/__init__.py": "", "src/demoproj/__init__.py": 'VALUE = "base"\n'})
    proc = _run_install_step(repo, base, tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "pip" not in proc.stdout and not list((tmp_path / "runner_temp").glob("lcb-base-src.*"))


@pytest.mark.parametrize(
    "broken",
    [
        pytest.param(
            {"requirements-dev.txt": "-r requirements-base.txt\n"},  # the include does not exist
            id="missing-include",
        ),
        pytest.param(
            {**_working_base_files(), "constraints.txt": "demoproj==9.9\n"},
            id="incompatible-pinned-constraint",
        ),
    ],
)
def test_install_step_fails_when_base_requirements_cannot_be_resolved(tmp_path: Path, broken: dict[str, str]) -> None:
    """A base whose requirements pip cannot resolve offline fails the step instead of silently
    installing less than the base needed."""
    repo, base = _base_repo(tmp_path, broken)
    proc = _run_install_step(repo, base, tmp_path)
    assert proc.returncode != 0, f"pip should have failed: {proc.stdout}{proc.stderr}"
