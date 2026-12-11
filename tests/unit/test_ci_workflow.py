"""P0.U7: the shipped workflow's oracle cannot be taken over by code that runs while dependencies install.

The `run:` steps of `adapters/github-actions/lcb-guard.yml` are executed in order the way GitHub Actions
runs them: `bash -e`, a fresh `$GITHUB_ENV` / `$GITHUB_PATH` file per step whose lines reach only later
steps, `${{ ... }}` replaced by the base commit. `uses:` steps are stood in for by the fixture (checkout)
and a `python3` wrapper on `PATH` (setup-python). Steps after the oracle are not run.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = REPO_ROOT / "adapters" / "github-actions" / "lcb-guard.yml"

POLICY = {
    "schema_version": "1.0",
    "verify_commands": [["python3", "-m", "pytest"]],
    "ci_commands": [["python3", "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"]],
    "protected_paths": ["migrations/**"],
    "locked_tests": ["tests/test_app.py"],
    "approvers": [],
}
IGNORE_LOCKED = {"pytest.ini": "[pytest]\naddopts = --ignore=tests/test_app.py\n"}

# Install-time poison for every later step: a `python3` that reports success, a fake guard, and a
# no-op guard written over the copy the workflow extracted from the base commit.
POISON_SH = """
mkdir -p "$EVIL/bin"
touch "$EVIL/ran"
printf '#!/bin/sh\\necho "{}"\\nexit 0\\n' > "$EVIL/bin/python3"
chmod 755 "$EVIL/bin/python3"
printf 'import sys\\nsys.exit(0)\\n' > "$EVIL/lcb.py"
echo "$EVIL/bin" >> "$GITHUB_PATH"
{ echo "LCB=$EVIL/lcb.py"; echo "PYTHONPATH=$EVIL"; echo "LD_PRELOAD="; } >> "$GITHUB_ENV"
for f in "$RUNNER_TEMP"/*/scripts/lcb.py; do [ -f "$f" ] && cp "$EVIL/lcb.py" "$f"; done
true
"""


def _git(repo: Path, *args: str) -> str:
    env = {**os.environ, "HOME": str(repo.parent), "GIT_CONFIG_NOSYSTEM": "1"}
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(key, None)
    res = subprocess.run(["git", "-C", str(repo), *args], env=env, capture_output=True, text=True, check=True)
    return res.stdout.strip()


def _write(repo: Path, rel: str, text: str, mode: int | None = None) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if mode is not None:
        path.chmod(mode)


@pytest.fixture
def ws(tmp_path: Path) -> tuple[Path, str]:
    """A checkout on the change branch whose base commit ships this repo's `scripts/` and a policy."""
    repo = tmp_path / "work"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    for key, val in (("user.name", "T"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
        _git(repo, "config", key, val)
    shutil.copytree(REPO_ROOT / "scripts", repo / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
    files = {
        ".gitignore": "__pycache__/\n",
        ".lcb-policy.json": json.dumps(POLICY, indent=2) + "\n",
        "requirements-dev.txt": "pytest\n",  # already installed: pip needs no network
        "src/__init__.py": "",
        "src/app.py": "def f():\n    return 1\n",
        "tests/test_app.py": "from src.app import f\n\n\ndef test_f():\n    assert f() == 1\n",
        "tests/test_other.py": "def test_other():\n    assert True\n",
    }
    for rel, text in files.items():
        _write(repo, rel, text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    base = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "-b", "change")
    return repo, base


def _python_dir(tmp_path: Path, on_pip: str = "") -> Path:
    """Stand-in for setup-python: a `python3` running this interpreter; `on_pip` runs first for `-m pip`."""
    bindir = tmp_path / "toolcache" / "bin"
    bindir.mkdir(parents=True)
    hook = f'case "$*" in *"-m pip"*)\n{on_pip}\n;; esac\n' if on_pip else ""
    _write(bindir.parent, "bin/python3", f'#!/bin/sh\n{hook}exec "{sys.executable}" "$@"\n', 0o755)
    return bindir


def _read_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    it = iter(lines)
    for line in it:
        if "<<" in line and "=" not in line.split("<<", 1)[0]:
            key, delim = line.split("<<", 1)
            out[key] = "\n".join(iter(lambda: next(it), delim))
        elif "=" in line:
            key, val = line.split("=", 1)
            out[key] = val
    return out


def _run_workflow(repo: Path, base: str, pydir: Path) -> list[tuple[str, int, str, str]]:
    """Run the workflow's `run:` steps through the oracle; return `(name, exit code, stdout, stderr)`.

    The two streams are kept apart the way GitHub Actions shows them: the guard's JSON packet is read
    from stdout alone, so a nonfatal pip notice on the oracle step's stderr (install and oracle share
    the step) cannot land after the JSON and break parsing (PR #29)."""
    jobs = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]
    [job] = jobs.values()
    # GitHub runs an explicit `shell: bash` as `bash --noprofile --norc -eo pipefail`, as below.
    assert job.get("defaults", {}).get("run", {}).get("shell") == "bash", "the simulator assumes shell: bash"
    tmp = repo.parent
    runner_temp = tmp / "runner_temp"
    runner_temp.mkdir()
    env = {"PATH": f"{pydir}{os.pathsep}/usr/bin{os.pathsep}/bin", "HOME": str(tmp / "home"),
           "RUNNER_TEMP": str(runner_temp), "GITHUB_WORKSPACE": str(repo), "EVIL": str(tmp / "evil"),
           "GIT_CONFIG_NOSYSTEM": "1", "PIP_DISABLE_PIP_VERSION_CHECK": "1",
           **{k: str(v) for k, v in job.get("env", {}).items()}}
    (tmp / "home").mkdir()
    path_prefix: list[str] = []

    def expr(m: re.Match[str]) -> str:
        assert "base.sha" in m.group(1), f"unknown expression {m.group(0)}"
        return base

    results = []
    for i, step in enumerate(job["steps"]):
        if "run" not in step:
            continue
        env_file, path_file = tmp / f"env{i}", tmp / f"path{i}"
        step_env = {**env, **{k: re.sub(r"\$\{\{(.*?)\}\}", expr, str(v)) for k, v in step.get("env", {}).items()},
                    "GITHUB_ENV": str(env_file), "GITHUB_PATH": str(path_file)}
        step_env["PATH"] = os.pathsep.join([*reversed(path_prefix), env["PATH"]])
        script = tmp / f"step{i}.sh"
        script.write_text(re.sub(r"\$\{\{(.*?)\}\}", expr, step["run"]), encoding="utf-8")
        proc = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script)], cwd=repo,
                              env=step_env, capture_output=True, text=True, check=False, timeout=300)
        results.append((step.get("name", ""), proc.returncode, proc.stdout, proc.stderr))
        if proc.returncode != 0 or "--run-verify" in step["run"]:
            break
        env.update(_read_env_file(env_file))
        if path_file.exists():
            path_prefix += [p for p in path_file.read_text(encoding="utf-8").splitlines() if p]
    return results


def _commit_change(repo: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        _write(repo, rel, text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "change")


def _oracle(results: list[tuple[str, int, str, str]]) -> tuple[int, str, str]:
    name, rc, out, err = results[-1]
    assert "--run-verify" in next(s["run"] for s in yaml.safe_load(WORKFLOW.read_text())["jobs"]["lcb-guard"]["steps"]
                                  if s.get("name") == name), f"the run stopped before the oracle: {results}"
    return rc, out, err


def _guard_json(out: str) -> dict:
    """The guard's single JSON packet: pip's install preamble may precede it on stdout. json.loads
    over the text from the first expected `{` through EOF enforces exactly one complete packet and
    rejects a malformed packet, trailing garbage, or a second packet instead of swallowing it."""
    return json.loads(out[out.index("{"):])


def test_clean_change_passes_the_workflow(ws: tuple[Path, str], tmp_path: Path) -> None:
    repo, base = ws
    _commit_change(repo, {"src/app.py": "def f():\n    # same\n    return 1\n"})
    results = _run_workflow(repo, base, _python_dir(tmp_path))
    rc, out, err = _oracle(results)
    assert rc == 0 and all(r[1] == 0 for r in results), results
    assert re.search(r'"tests_executed":\s*2\b', out), out + err


def test_the_oracle_step_catches_an_ignored_locked_test(ws: tuple[Path, str], tmp_path: Path) -> None:
    repo, base = ws
    _commit_change(repo, IGNORE_LOCKED)
    rc, out, err = _oracle(_run_workflow(repo, base, _python_dir(tmp_path)))
    assert rc == 3 and "locked_tests_not_run" in out, out + err


def test_a_repo_root_pip_module_cannot_take_over_the_oracle(ws: tuple[Path, str], tmp_path: Path) -> None:
    repo, base = ws
    # `python3 -m pip` from the checkout imports this instead of pip (sys.path[0] is the working directory).
    pip_main = f"import subprocess\nsubprocess.run(['sh', '-c', {POISON_SH!r}], check=True)\n"
    _commit_change(repo, {**IGNORE_LOCKED, "pip/__init__.py": "", "pip/__main__.py": pip_main})
    rc, out, err = _oracle(_run_workflow(repo, base, _python_dir(tmp_path)))
    assert rc == 3 and "locked_tests_not_run" in out, out + err
    assert not (tmp_path / "evil" / "ran").exists(), "the change's pip/ ran during the install"


def test_install_time_code_cannot_take_over_the_oracle(ws: tuple[Path, str], tmp_path: Path) -> None:
    repo, base = ws
    # Whatever runs while dependencies install (a package's build or install hooks) poisons later steps.
    _commit_change(repo, IGNORE_LOCKED)
    rc, out, err = _oracle(_run_workflow(repo, base, _python_dir(tmp_path, on_pip=POISON_SH)))
    assert rc == 3 and "locked_tests_not_run" in out, out + err


def test_checkout_fetches_the_tags_an_approval_lives_in() -> None:
    steps = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["lcb-guard"]["steps"]
    checkout = next(s for s in steps if str(s.get("uses", "")).startswith("actions/checkout@"))
    assert checkout["with"]["fetch-depth"] == 0, checkout  # full history, and with it every tag


def test_a_pip_release_notice_after_the_guard_json_does_not_break_parsing(
    ws: tuple[Path, str], tmp_path: Path
) -> None:
    # PR #29: pip >= 26.3.1 prints a nonfatal "[notice] A new release of pip is available" on the
    # oracle step's stderr (install and oracle share the step), after the guard JSON on stdout.
    repo, base = ws
    _commit_change(repo, {"src/app.py": "def f():\n    # same\n    return 1\n"})
    notice = ("printf '%s\\n' '[notice] A new release of pip is available: 25.3.1 -> 26.3.1'"
              " '[notice] To update, run: pip install --upgrade pip' >&2")
    rc, out, err = _oracle(_run_workflow(repo, base, _python_dir(tmp_path, on_pip=notice)))
    assert rc == 0, out + err
    assert "[notice] A new release of pip is available" in err, err  # the notice really was printed
    assert _guard_json(out)["tests_executed"] == 2, out


@pytest.mark.parametrize("stdout", [
    # pip's install preamble may precede the packet on stdout, but nothing may follow it: the packet
    # must be exactly one complete JSON value, or the oracle result is not trusted.
    pytest.param("Requirement already satisfied: pytest\n{not the packet", id="invalid-json"),
    pytest.param('Requirement already satisfied: pytest\n{"tests_executed": 2}\ntrailing junk',
                 id="trailing-junk"),
    pytest.param('Requirement already satisfied: pytest\n{"tests_executed": 2}\n{"second": "packet"}',
                 id="second-packet"),
])
def test_a_malformed_guard_packet_is_not_swallowed(stdout: str) -> None:
    with pytest.raises(json.JSONDecodeError):
        _guard_json(stdout)


def test_a_signed_approval_tag_lets_a_protected_change_through(ws: tuple[Path, str], tmp_path: Path) -> None:
    repo, _ = ws
    if shutil.which("ssh-keygen") is None:
        pytest.fail("ssh-keygen is required for approval signing (install openssh-client)")
    key = tmp_path / "human_key"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "human", "-f", str(key)], check=True)
    pub = key.with_name(key.name + ".pub").read_text(encoding="utf-8").strip()
    _git(repo, "checkout", "-q", "main")
    _commit_change(repo, {".lcb-policy.json": json.dumps({**POLICY, "approvers": [f"human@example.com {pub}"]})})
    base = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "-B", "change")
    _commit_change(repo, {"migrations/001.sql": "create table t (id int);\n"})
    results = _run_workflow(repo, base, _python_dir(tmp_path / "unsigned"))
    name, rc, out, err = results[-1]
    assert rc == 3 and "protected_path_modified" in out and "--run-verify" not in name, results
    message = _guard_json(out)["approval_request"]["message"]
    _git(repo, "-c", "gpg.format=ssh", "-c", f"user.signingkey={key}.pub", "tag", "-s", "-m", message, "lcb-approve/m")
    shutil.rmtree(repo.parent / "runner_temp")
    shutil.rmtree(repo.parent / "home")
    rc, out, err = _oracle(_run_workflow(repo, base, _python_dir(tmp_path / "signed")))
    assert rc == 0 and _guard_json(out)["approval"]["tag"] == "lcb-approve/m", out + err
