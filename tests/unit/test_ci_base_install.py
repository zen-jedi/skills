"""The CI guard installs base requirements from a real base working tree, not from an archive.

`git archive` applies `.gitattributes` `export-ignore` / `export-subst`, so a base whose nested
requirements file (`-r requirements-base.txt`) or constraint file is export-ignored is silently
dropped from the archived copy and the `pip install -r` under review installs less than the base
needed. The fix: materialize the actual base working tree under `RUNNER_TEMP` with a depth-1
detached fetch and install from that tree; the copy stays alive through verification so a base
`-e .` (relative) keeps working. The tests below run the shipped install step as GitHub Actions
would (`bash -eo pipefail`), with a real pip in a throwaway venv, offline (`PIP_NO_INDEX=1`), on
stdlib-only fixtures: a hand-built wheel and an in-tree PEP 517/660 backend. The project `.venv`
has no setuptools or wheel, so nothing here may depend on them or skip.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
import yaml

from conftest import git_run, init_git_repo

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = REPO_ROOT / "adapters" / "github-actions" / "lcb-guard.yml"

INSTALL_STEP = "Install test dependencies, run the policy oracle (ci_commands) and check locked tests ran"
# The steps whose side effects the install step consumes, in workflow order.
EARLIER_STEPS = ("Record the Python interpreter", "Fetch the guard from the base commit", INSTALL_STEP)

# An in-tree PEP 517/660 backend, stdlib only: a normal wheel of src/ or an editable .pth wheel.
BACKEND = '''\
"""A minimal stdlib backend: build_wheel zips src/, build_editable ships a .pth to src/."""
import zipfile
from pathlib import Path

_SRC = Path.cwd() / "src"


def _zip(dest, editable):
    wheel = Path(dest) / "demoproj-0.1-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w", zipfile.ZIP_DEFLATED) as z:
        if editable:
            z.writestr("demoproj.pth", f"{_SRC.resolve()}\\n")
        else:
            for p in sorted(_SRC.rglob("*")):
                if p.is_file() and "__pycache__" not in p.parts:
                    z.writestr(str(p.relative_to(_SRC)), p.read_bytes())
        dist = "demoproj-0.1.dist-info"
        z.writestr(f"{dist}/METADATA", "Metadata-Version: 2.1\\nName: demoproj\\nVersion: 0.1\\n")
        z.writestr(f"{dist}/WHEEL",
                   "Wheel-Version: 1.0\\nGenerator: lcb-demo\\nRoot-Is-Purelib: true\\nTag: py3-none-any\\n")
        z.writestr(f"{dist}/RECORD", f"{dist}/METADATA,,\\n{dist}/WHEEL,,\\n{wheel.name},,\\n")
    return wheel.name


def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
    return _zip(wheel_directory, editable=False)


def build_editable(wheel_directory, config_settings=None, metadata_directory=None):
    return _zip(wheel_directory, editable=True)


def get_requires_for_build_wheel(config_settings=None):
    return []


def get_requires_for_build_editable(config_settings=None):
    return []


def prepare_metadata_for_build_wheel(metadata_directory, config_settings=None):
    return _prepare_metadata(metadata_directory)


def prepare_metadata_for_build_editable(metadata_directory, config_settings=None):
    return _prepare_metadata(metadata_directory)


def _prepare_metadata(metadata_directory):
    dist = Path(metadata_directory) / "demoproj-0.1.dist-info"
    dist.mkdir(parents=True, exist_ok=True)
    (dist / "METADATA").write_text("Metadata-Version: 2.1\\nName: demoproj\\nVersion: 0.1\\n")
    return dist.name
'''

PYPROJECT = """\
[build-system]
requires = []
build-backend = "lcb_backend"
backend-path = ["backends"]

[project]
name = "demoproj"
version = "0.1"
"""


def _demo_wheel(dest: Path) -> Path:
    """A hand-built pure wheel with dist-info; installable by a real pip offline."""
    wheel = dest / "demo_pkg-1.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("demo_pkg/__init__.py", 'VERSION = "1.0"\n')
        z.writestr(
            "demo_pkg-1.0.dist-info/METADATA", "Metadata-Version: 2.1\nName: demo-pkg\nVersion: 1.0\n"
        )
        z.writestr(
            "demo_pkg-1.0.dist-info/WHEEL",
            "Wheel-Version: 1.0\nGenerator: lcb-demo\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        )
        z.writestr("demo_pkg-1.0.dist-info/RECORD", "demo_pkg-1.0.dist-info/METADATA,,\n"
                     "demo_pkg-1.0.dist-info/WHEEL,,\ndemo_pkg/__init__.py,,\n")
    return wheel


def _venv(tmp_path: Path) -> Path:
    """A throwaway venv with a real pip; `--with-pip` is the default and works offline."""
    venv = tmp_path / "venv"
    subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True, timeout=180)
    return venv


def _base_repo(tmp_path: Path, wheels: Path, *, export_ignore: bool) -> tuple[Path, str]:
    """A repo whose base commit carries a package, a nested `-r` requirements file and a
    constraint; `requirements-base.txt` is export-ignored when asked. The benign change on top
    touches only a test comment, exactly like the regression scenario."""
    req_dev = (
        f"demo-pkg @ file://{_demo_wheel(wheels)}\n"
        "-r requirements-base.txt\n"
        "-c constraints.txt\n"
        "-e .\n"
    )
    repo = init_git_repo(
        tmp_path / "repo",
        files={
            ".gitignore": "__pycache__/\n",
            # export-ignore is exactly what `git archive` would silently drop.
            ".gitattributes": "requirements-base.txt export-ignore\n" if export_ignore else "",
            # Guard stand-in: the steps only check the base has one and run it under `env -i`.
            "scripts/lcb.py": "#!/usr/bin/env python3\n",
            "requirements-dev.txt": req_dev,
            "requirements-base.txt": "-c constraints.txt\n",
            "constraints.txt": "demo-pkg==1.0\n",
            "pyproject.toml": PYPROJECT,
            "backends/lcb_backend.py": BACKEND,
            "src/__init__.py": "",
            "src/demoproj/__init__.py": 'VERSION = "0.1"\n\n\ndef value():\n    return 7\n',
            "tests/test_other.py": "def test_other():\n    assert True\n",
        },
    )
    base = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    git_run(repo, "checkout", "-q", "-b", "change")
    (repo / "tests" / "test_other.py").write_text(
        "def test_other():\n    assert True  # a benign change\n", encoding="utf-8"
    )
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-q", "-m", "benign change")
    return repo, base


def _run_install_step(repo: Path, base: str, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    """Run the workflow's `run:` steps up to and including the install step, the way GitHub
    Actions does (`bash -eo pipefail`), sharing one `$GITHUB_ENV` / `$GITHUB_PATH` and expanding
    `${{ ... }}` to the base commit. Returns the install step's result."""
    jobs = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]
    [job] = jobs.values()
    runner_temp = tmp_path / "runner_temp"
    runner_temp.mkdir(exist_ok=True)
    bindir = tmp_path / "toolbin"
    bindir.mkdir(exist_ok=True)
    (bindir / "python3").write_text(
        f'#!/bin/sh\nexec "{tmp_path / "venv" / "bin" / "python"}" "$@"\n', encoding="utf-8"
    )
    (bindir / "python3").chmod(0o755)
    env_file, path_file = tmp_path / "github_env", tmp_path / "github_path"
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("LCB_", "BASE_", "GIT_", "PIP_", "GITHUB_"))
    }
    env.update(
        RUNNER_TEMP=str(runner_temp),
        GITHUB_WORKSPACE=str(repo),
        HOME=str(tmp_path / "home"),
        PIP_NO_INDEX="1",
        PIP_DISABLE_PIP_VERSION_CHECK="1",
        GIT_CONFIG_NOSYSTEM="1",
        PATH=f"{bindir}{os.pathsep}/usr/bin{os.pathsep}/bin",
    )
    (tmp_path / "home").mkdir(exist_ok=True)
    proc = None
    for i, step in enumerate(job["steps"]):
        if "run" not in step or step.get("name") not in EARLIER_STEPS:
            continue
        step_env = {
            **env,
            "GITHUB_ENV": str(env_file),
            "GITHUB_PATH": str(path_file),
            **{k: re.sub(r"\$\{\{.*?\}\}", base, str(v)) for k, v in step.get("env", {}).items()},
        }
        script = tmp_path / f"step{i}.sh"
        script.write_text(re.sub(r"\$\{\{.*?\}\}", base, step["run"]), encoding="utf-8")
        proc = subprocess.run(
            ["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script)],
            cwd=repo,
            env=step_env,
            capture_output=True,
            text=True,
            timeout=300,
        )
        if proc.returncode != 0:
            return proc
        if env_file.exists():  # later steps see what earlier steps wrote to $GITHUB_ENV
            for line in env_file.read_text(encoding="utf-8").splitlines():
                if "=" in line:
                    key, val = line.split("=", 1)
                    env[key] = val
    assert proc is not None, "the workflow no longer has the expected steps"
    return proc


def _run(venv: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(venv / "bin" / "python"), *args],
        env={**os.environ, "PIP_NO_INDEX": "1"},
        capture_output=True,
        text=True,
        timeout=300,
    )


def test_the_install_step_installs_export_ignored_nested_base_requirements(tmp_path: Path) -> None:
    """The benign regression: the nested `-r requirements-base.txt` is export-ignored, yet the
    install step must still see it, install the wheel it pulls in, keep the base tree alive for
    the base's relative `-e .`, and leave the reviewed checkout on the change branch."""
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    repo, base = _base_repo(tmp_path, wheels, export_ignore=True)
    venv = _venv(tmp_path)
    proc = _run_install_step(repo, base, tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "Successfully installed" in proc.stdout, proc.stdout + proc.stderr
    assert "demo-pkg" in proc.stdout and "demoproj" in proc.stdout, proc.stdout
    # A real base working tree exists under RUNNER_TEMP and the export-ignored file is in it...
    base_dir = next((tmp_path / "runner_temp").glob("lcb-base-src.*"))
    assert (base_dir / "requirements-base.txt").is_file(), sorted(p.name for p in base_dir.iterdir())
    # ...and the base's relative `-e .` resolved inside it: demoproj is importable, and editable.
    proc = _run(venv, "-c", "import demoproj; assert demoproj.value() == 7; print(demoproj.VERSION)")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout.strip() == "0.1", proc.stdout
    with (base_dir / "src" / "demoproj" / "__init__.py").open("a", encoding="utf-8") as f:
        f.write("\n\ndef edited():\n    return 'yes'\n")
    proc = _run(venv, "-c", "import demoproj; assert demoproj.edited() == 'yes'")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    # The reviewed checkout is untouched: still on the change branch, clean tree.
    assert git_run(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "change"
    assert git_run(repo, "status", "--porcelain").stdout == ""


def test_a_base_without_requirements_dev_installs_nothing_and_succeeds(tmp_path: Path) -> None:
    """Ordinary absence: a base with no `requirements-dev.txt` installs nothing (the step's
    `git cat-file -e` gate) and succeeds, leaving no base tree behind."""
    repo = init_git_repo(
        tmp_path / "repo",
        files={
            ".gitignore": "__pycache__/\n",
            "scripts/lcb.py": "#!/usr/bin/env python3\n",
            "src/__init__.py": "",
            "tests/test_other.py": "def test_other():\n    assert True\n",
        },
    )
    base = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    _venv(tmp_path)  # the step's `python3`: a real pip, offline
    proc = _run_install_step(repo, base, tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert not (tmp_path / "runner_temp" / "lcb-base-src").exists()


@pytest.mark.parametrize(
    ("base_req_dev", "expect"),
    [
        pytest.param(
            "missing-pkg @ file:///nonexistent/missing-1.0.wl\n",
            "the resolver rejects a base dependency nothing provides",
            id="unresolvable-base-dependency",
        ),
        pytest.param(
            "demo-pkg @ file://{demo}\n-r requirements-base.txt\nc\n",
            "the resolver rejects a malformed nested requirements file",
            id="malformed-nested-requirements",
        ),
    ],
)
def test_the_install_step_fails_when_base_requirements_cannot_be_resolved(
    tmp_path: Path, base_req_dev: str, expect: str
) -> None:
    """Negative control: when the base requirements cannot be resolved offline (an absent
    distribution, or a nested requirements file that is itself malformed), pip must fail the
    install step instead of silently installing less than the base needed."""
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    demo = _demo_wheel(wheels)
    repo = init_git_repo(
        tmp_path / "repo",
        files={
            ".gitignore": "__pycache__/\n",
            "scripts/lcb.py": "#!/usr/bin/env python3\n",
            "requirements-dev.txt": base_req_dev.format(demo=demo),
            "requirements-base.txt": "-c constraints.txt\n",
            "constraints.txt": "demo-pkg==1.0\n",
            "src/__init__.py": "",
            "tests/test_other.py": "def test_other():\n    assert True\n",
        },
    )
    base = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    git_run(repo, "checkout", "-q", "-b", "change")
    (repo / "tests" / "test_other.py").write_text(
        "def test_other():\n    assert True  # a benign change\n", encoding="utf-8"
    )
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-q", "-m", "benign change")
    _venv(tmp_path)  # the step's `python3`: a real pip, offline
    proc = _run_install_step(repo, base, tmp_path)
    assert proc.returncode != 0, f"{expect}: {proc.stdout}{proc.stderr}"
