"""P0.U1: pinned dev tooling, ruff config in the repo, clean lint, CI workflow."""

from __future__ import annotations

import re
import shutil
import subprocess
import tomllib

from p0_helpers import LCB_ROOT


def _requirements() -> dict[str, str]:
    path = LCB_ROOT / "requirements-dev.txt"
    assert path.is_file(), "requirements-dev.txt is missing"
    reqs: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        match = re.match(r"([A-Za-z0-9_.\-]+)\s*(.*)", line)
        assert match, f"unparseable requirement: {line!r}"
        reqs[match.group(1).lower().replace("_", "-")] = match.group(2).strip()
    return reqs


def test_requirements_dev_declares_test_and_lint_deps() -> None:
    reqs = _requirements()
    for name in ("pytest", "jsonschema", "pyyaml", "ruff"):
        assert name in reqs, f"{name} missing from requirements-dev.txt"
    assert re.fullmatch(r"==\d+\.\d+\.\d+", reqs["ruff"]), "ruff must be pinned with ==X.Y.Z"


def test_installed_ruff_matches_pin() -> None:
    ruff = shutil.which("ruff")
    assert ruff, "ruff is not on PATH; install requirements-dev.txt"
    version = subprocess.run([ruff, "--version"], capture_output=True, text=True, check=True).stdout
    assert version.split()[-1] == _requirements()["ruff"].removeprefix("==")


def test_ruff_config_lives_in_repo() -> None:
    pyproject = LCB_ROOT / "pyproject.toml"
    in_pyproject = pyproject.is_file() and "ruff" in tomllib.loads(pyproject.read_text("utf-8")).get("tool", {})
    standalone = (LCB_ROOT / "ruff.toml").is_file() or (LCB_ROOT / ".ruff.toml").is_file()
    assert in_pyproject or standalone, "no ruff configuration in the repository"


def test_ruff_check_is_clean() -> None:
    ruff = shutil.which("ruff")
    assert ruff, "ruff is not on PATH"
    proc = subprocess.run(
        [ruff, "check", "scripts", "tests"], cwd=LCB_ROOT, capture_output=True, text=True, check=False
    )
    assert proc.returncode == 0, proc.stdout[-3000:]


def test_repo_ci_workflow_runs_every_gate() -> None:
    workflows = list((LCB_ROOT / ".github" / "workflows").glob("*.y*ml"))
    assert workflows, "no workflow under .github/workflows/"
    texts = [w.read_text(encoding="utf-8") for w in workflows]
    needed = ("requirements-dev.txt", "ruff check", "pytest", "validate --strict")
    assert any(all(n in t for n in needed) for t in texts), f"one workflow must contain all of {needed}"
