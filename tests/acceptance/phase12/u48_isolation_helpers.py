"""Shared fixture helpers for the split Phase 12 isolation/deployment acceptance files.

Moved verbatim from the former combined U4/U8 file when it was split into the per-unit
files the CI `Test` step and the Stop hook resolve (both glob `test_u<unit>_*.py` per
ticked unit, so a combined `test_u4_u8_...` file cannot match the ticked P12.U8).
These are the real benign fixtures only (synthetic repo/contract/reviewer, the genuine
packed `_Owner` installation with a signed owner spec, disposable HOME environments);
no assertion was added, removed or weakened, and no behavior moved into them.
"""



from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from p12_helpers import ROOT, clean_env, git, write  # noqa: E402

PINNED = "localhost/lcb-observer@sha256:" + "a" * 64

CASE = {"id": "a", "contract": "c", "cause": "c", "component": "app.py", "claim": "c",
        "impact": "c", "argv": ["python3", "-c", "print(1)"], "expected": 1,
        "counterexample": 2}
REVIEWER = ("import json, sys\n"
            "r = json.load(sys.stdin)\n"
            "print(json.dumps({'sha': r['snapshot']['sha'],"
            " 'proposals': [{'case': 'a', 'citations': ['app.py:1']}]}))\n")


def _bwrap_works() -> bool:
    """Whether this host can create the bubblewrap namespace `review check` needs."""
    for candidate in ("/usr/bin/bwrap", "/bin/bwrap", "/usr/local/bin/bwrap"):
        if os.access(candidate, os.X_OK):
            probe = subprocess.run(
                [candidate, "--unshare-all", "--ro-bind", "/", "/", "/bin/true"],
                capture_output=True, check=False)
            return probe.returncode == 0
    return False


def _contract(repo: Path, tmp: Path) -> tuple[Path, Path, Path]:
    sha = git(repo, "rev-parse", "HEAD")
    contract = write(tmp, "contract.json", json.dumps({"sha": sha, "cases": [CASE]}))
    reviewer = write(tmp, "reviewer.py", REVIEWER)
    output = tmp / "out"
    return contract, reviewer, output


def _spec_for(app_quote: str = "print(1)") -> dict[str, Any]:
    return {
        "version": "2.0", "profile": "cli-json-v1", "entrypoint": "app.py",
        "approval_tag": "owner/cli", "source": app_quote, "decisions": [],
        "assumptions": [], "waves": [{"id": "first", "paths": ["app.py"], "depends_on": []}],
        "claims": [{"id": "sum", "quote": app_quote, "wave": "first",
                    "positive": [{"argv": ["x"], "exit": 0, "expect": "json", "value": 1}],
                    "counterexample": [{"argv": ["y"], "exit": 0, "expect": "json", "value": 2}]}],
    }


def _sign_spec(authority: Path, spec_path: Path, key: Path) -> None:
    digest = hashlib.sha256(b"lcb-project-spec-v2\0" + spec_path.read_bytes()).hexdigest()
    git(authority, "-c", "gpg.format=ssh", "-c", f"user.signingkey={key}",
        "tag", "-s", "-f", "-m", f"lcb-approve {digest}", "owner/cli")


class _Owner:
    """A genuine packed installation with a signed owner spec (the trusted P9 path)."""

    def __init__(self, where: Path) -> None:
        self.where = where
        bundle = where / "bundle"
        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts/lcb.py"), "--repo", str(ROOT), "pack",
             "--target", "bare", "--format", "dir", "--output", str(bundle)],
            env=clean_env(where / "h"), capture_output=True, text=True, timeout=300,
            check=False)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        self.install = where / "install"
        shutil.copytree(bundle, self.install)
        self.authority = self.install / "project-approvals"
        self.authority.mkdir(parents=True)
        git(self.authority, "init", "-q", "-b", "main")
        self.key = where / "owner-key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(self.key)],
                       check=True, capture_output=True)
        policy = {"schema_version": "1.0", "verify_commands": [], "ci_commands": [],
                  "locked_tests": [], "protected_paths": [],
                  "approvers": ["owner " + self.key.with_suffix(".pub").read_text().strip()]}
        write(self.authority, ".lcb-policy.json", json.dumps(policy))
        self.repin()
        self.spec_path = where / "spec.json"
        self.spec_path.write_text(json.dumps(_spec_for()), encoding="utf-8")
        _sign_spec(self.authority, self.spec_path, self.key)

    def repin(self, override: dict[str, str] | None = None) -> None:
        """Write and commit the authority's observer pins through the trusted P9 set.

        The digests come from the packed installation's own checker set, computed in a
        short child subprocess so this fixture never imports the packed `lib` into the
        pytest process: mutating sys.path/sys.modules here would contaminate every other
        in-process suite in the catalog with a stale packed `lib` module. `-B` keeps the
        child from writing bytecode into the packed installation.
        """
        proc = subprocess.run(
            [sys.executable, "-B", "-c",
             "import json, sys; sys.path.insert(0, sys.argv[1]);"
             "from lib import project_cli;"
             "print(json.dumps(project_cli.checker_digests()[0]))",
             str(self.install / "scripts")],
            capture_output=True, text=True, timeout=120, check=False,
            env=clean_env(self.where / "h-pin"))
        assert proc.returncode == 0, proc.stdout + proc.stderr
        pins = dict(json.loads(proc.stdout))
        if override:
            pins.update(override)
        write(self.authority, "observer-pins.json", json.dumps(pins))
        git(self.authority, "add", "-A")
        git(self.authority, "commit", "-m", "owner pins")

    def cli(self, repo: Path, *args: str, rc: int = 0) -> dict[str, Any]:
        proc = subprocess.run(
            [sys.executable, str(self.install / "scripts/lcb.py"), "--repo", str(repo), *args],
            env=clean_env(self.where / "h-cli"), capture_output=True, text=True,
            timeout=300, check=False)
        payload = json.loads(proc.stdout) if proc.stdout.strip() else {}
        assert proc.returncode == rc, (proc.returncode, rc, payload, proc.stderr[-2000:])
        return payload


