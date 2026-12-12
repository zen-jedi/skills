"""Targeted U7 acceptance for the explicit spec version 2.1 (P12 follow-up to P11.U7).

Covers the real owner path end to end: a 2.1 `python-library-v1` spec is approved, pinned with the 2.1
schema key, and runs green through `project check`/`init`/`accept`, while a 2.0 owner (existing
approvals, unchanged pin files) keeps working and never reads the 2.1 schema. bwrap-dependent cases
skip where user namespaces are unavailable, as in `tests/acceptance/phase11/`.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase11"))
from p11_helpers import LCB, PY, clean_env, collected, commit, git, lcb, new_repo, write  # noqa: E402

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "scripts/lcb.py").is_file())
SERVICE_PROFILES = ("http-sqlite-v1", "queue-worker-v1")
LIB_PROFILE = "python-library-v1"
LIB_NAMES = ("release", "project", "project_cli", "project_spec", "schema_check", "findings", "git_ops",
             "approval", "policy", "sandbox", "alignment")


def _bwrap_works() -> bool:
    if shutil.which("bwrap") is None:
        return False
    probe = ["bwrap", "--unshare-all", "--ro-bind", "/", "/", "/bin/true"]
    return subprocess.run(probe, capture_output=True, check=False).returncode == 0


needs_bwrap = pytest.mark.skipif(not _bwrap_works(), reason="needs `bwrap` that can create a user namespace")


@pytest.fixture(name="packed", scope="session")
def _packed(tmp_path_factory: pytest.TempPathFactory) -> Path:
    dest = tmp_path_factory.mktemp("v21_bundle") / "lcb"
    home = tmp_path_factory.mktemp("v21_home")
    lcb(ROOT, "pack", "--target", "bare", "--format", "dir", "--output", dest, rc=0, home=home, cwd=ROOT)
    return dest


class Owner:
    """An owner authority whose pin files may hold either spec version's schema key."""

    def __init__(self, where: Path, bundle: Path, *, pin_v21: bool) -> None:
        self.home = where / "home"
        self.env = clean_env(self.home)
        self.env.pop("SSH_AUTH_SOCK", None)
        self.install = where / "lcb"
        shutil.copytree(bundle, self.install)
        self.bin = self.install / "scripts/lcb.py"
        self.authority = new_repo(self.install / "project-approvals")
        self.key = where / "owner-key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(self.key)],
                       env=self.env, check=True)
        policy = {"schema_version": "1.0", "verify_commands": [], "ci_commands": [], "locked_tests": [],
                  "protected_paths": [], "approvers": ["owner " + self.key.with_suffix(".pub").read_text().strip()]}
        write(self.authority, ".lcb-policy.json", json.dumps(policy))
        self.pin_v21 = pin_v21
        self.pin()
        commit(self.authority, "Owner provisioning")
        self.path = where / "spec.json"

    def _digests(self, files: list[Path]) -> dict[str, str]:
        return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files if p.is_file()}

    def pin(self) -> None:
        """One committed authority with the 2.0 files and, when `pin_v21`, the 2.1 namespaced files."""
        lib = [self.install / "scripts/lib" / (n + ".py") for n in (*LIB_NAMES, "project_seed")]
        schemas20 = [self.install / "schemas/project_spec.schema.json",
                     self.install / "schemas/alignment_review.schema.json"]
        schemas21 = [self.install / "schemas/project_spec-v2.1.schema.json",
                     self.install / "schemas/alignment_review.schema.json"]
        cli = self._digests([*lib, self.install / "profiles/cli-json-v1/observer.py", *schemas20])
        write(self.authority, "observer-pins.json", json.dumps(cli))
        if self.pin_v21:
            # The same cli-json-v1 authority, separately namespaced 2.1 pin file (the 2.1 schema key).
            cli21 = self._digests([*lib, self.install / "profiles/cli-json-v1/observer.py", *schemas21])
            write(self.authority, "observer-pins.v2.1.json", json.dumps(cli21))
        for profile in (*SERVICE_PROFILES, LIB_PROFILE):
            base = self.install / "profiles" / profile
            pins = self._digests([*lib, base / "observer.py", base / "driver.py", *schemas20])
            write(self.authority, f"observer-pins.{profile}.json", json.dumps(pins))
            if self.pin_v21:
                # Same (profile) authority, separately namespaced 2.1 pin file per (version, profile).
                pins21 = self._digests([*lib, base / "observer.py", base / "driver.py", *schemas21])
                name = "observer-pins.v2.1.json" if profile == "cli-json-v1" else \
                    f"observer-pins.{profile}.v2.1.json"
                write(self.authority, name, json.dumps(pins21))

    def sign(self, spec: dict) -> str:
        self.path.write_bytes((json.dumps(spec, ensure_ascii=False, indent=2) + "\n").encode())
        digest = hashlib.sha256(b"lcb-project-spec-v2\0" + self.path.read_bytes()).hexdigest()
        git(self.authority, "-c", "gpg.format=ssh", "-c", f"user.signingkey={self.key}", "tag", "-s", "-f",
            "-m", f"lcb-approve {digest}", spec["approval_tag"], env=self.env)
        return digest

    def cli(self, repo: Path, operation: str, *args: object, rc: int | None = None) -> tuple[int, dict]:
        return lcb(repo, "project", operation, "--spec", self.path, *args, rc=rc, lcb_path=self.bin,
                   env=self.env, cwd=repo.parent)


@pytest.fixture(name="owner_v21")
def _owner_v21(tmp_path: Path, packed: Path) -> Owner:
    return Owner(tmp_path, packed, pin_v21=True)


@pytest.fixture(name="owner_v20")
def _owner_v20(tmp_path: Path, packed: Path) -> Owner:
    return Owner(tmp_path, packed, pin_v21=False)


def _step(argv: list[str], value: object = None, exit: int = 0) -> dict:
    return {"argv": argv, "exit": exit, "expect": "empty" if value is None else "json", "value": value}


def _spec(version: str, profile: str, claims: list[tuple[str, str, list, list]]) -> dict:
    return {
        "version": version, "profile": profile, "entrypoint": "app.py",
        "approval_tag": f"owner/{profile}-{version}", "source": " ".join(c[1] for c in claims),
        "decisions": [{"question": "Runtime?", "answer": "Python"}], "assumptions": [],
        "waves": [{"id": "core", "paths": ["app.py"], "depends_on": []}],
        "claims": [{"id": c[0], "quote": c[1], "wave": "core", "positive": c[2], "counterexample": c[3]}
                   for c in claims],
    }


def _lib_spec() -> dict:
    return _spec("2.1", LIB_PROFILE, [
        ("add", "Add two integers.",
         [_step(["call", "add", '{"args": [2, 3]}'], {"return": 5})],
         [_step(["call", "add", '{"args": [2, -3]}'], {"return": -1})]),
        ("greet", "Greet a name with default punctuation.",
         [_step(["call", "greet", '{"args": ["ann"]}'], {"return": "hello ann!"})],
         [_step(["lookup", "nope"], None, 4)]),
    ])


LIB_SUBJECT = (
    "def add(a, b):\n    return a + b\n\n\n"
    "def greet(name, punctuation='!'):\n    return 'hello ' + name + punctuation\n"
)


def _subject(repo: Path, source: str) -> str:
    write(repo, "app.py", source)
    return commit(repo, "subject")


# --- shape and dispatch ---------------------------------------------------------------------------------------


def test_v20_schema_is_byte_frozen_and_v21_extends_it() -> None:
    v20 = (ROOT / "schemas/project_spec.schema.json").read_bytes()
    # Frozen against the P13 commit (bc15a05) whose schema is blob b8eae1f; `HEAD^` moves with merges.
    assert v20 == subprocess.run(["git", "-C", str(ROOT), "show", "bc15a05:schemas/project_spec.schema.json"],
                                 capture_output=True, check=True).stdout
    v21 = json.loads((ROOT / "schemas/project_spec-v2.1.schema.json").read_text(encoding="utf-8"))
    assert v21["properties"]["version"] == {"const": "2.1"}
    assert v21["properties"]["profile"]["enum"] == [
        "cli-json-v1", "http-sqlite-v1", "queue-worker-v1", LIB_PROFILE, "browser-static-v1"]


def test_unknown_version_is_exit_2_invalid_spec(owner_v21: Owner, tmp_path: Path) -> None:
    spec = _lib_spec()
    spec["version"] = "2.2"
    owner_v21.sign(spec)
    repo = new_repo(tmp_path / "repo")
    rc, out = owner_v21.cli(repo, "check")
    assert (rc, out.get("code")) == (2, "invalid_project_spec"), out
    assert "Unsupported project spec version" in out["error"]


def test_v20_spec_rejects_the_library_profile(owner_v21: Owner, tmp_path: Path) -> None:
    spec = _lib_spec()
    spec["version"] = "2.0"
    owner_v21.sign(spec)
    repo = new_repo(tmp_path / "repo")
    rc, out = owner_v21.cli(repo, "check")
    assert (rc, out.get("code")) == (2, "invalid_project_spec"), out


# --- existing v2.0 owners keep working (regression control) ----------------------------------------------------


@needs_bwrap
def test_v20_owner_and_approvals_are_unchanged(owner_v20: Owner, tmp_path: Path) -> None:
    """An owner whose pin files hold only 2.0 schema digests keeps green 2.0 projects and never reads 2.1."""
    spec = _spec("2.0", "cli-json-v1", [
        ("sum", "Add signed integers.", [_step(["sum", "-3", "4"], 1)], [_step(["sum", "0", "0"], 0)]),
    ])
    owner_v20.sign(spec)
    repo = new_repo(tmp_path / "repo")
    _subject(repo, "import sys\nprint(int(sys.argv[2]) + int(sys.argv[3]))\n")
    rc, out = owner_v20.cli(repo, "check")
    assert (rc, out.get("status")) == (0, "green"), out
    # The 2.1 schema is absent from this owner's pin files; a 2.1 spec fails closed, without fallback.
    owner_v20.sign(_lib_spec())
    rc, out = owner_v20.cli(repo, "check")
    assert (rc, out.get("status"), out.get("reason")) == (5, "infrastructure_error", "observer_pin_mismatch"), out


# --- 2.1 end to end -------------------------------------------------------------------------------------------


@needs_bwrap
def test_v21_library_spec_is_green_through_check(owner_v21: Owner, tmp_path: Path) -> None:
    owner_v21.sign(_lib_spec())
    repo = new_repo(tmp_path / "repo")
    sha = _subject(repo, LIB_SUBJECT)
    rc, out = owner_v21.cli(repo, "check")
    assert (rc, out.get("status")) == (0, "green"), out
    assert out["commit"] == sha
    assert sum(len(c[k]) for c in out["checks"] for k in ("positive", "counterexample")) == 4


@needs_bwrap
def test_v21_wrong_schema_pin_fails_without_fallback(owner_v21: Owner, tmp_path: Path) -> None:
    """A 2.1 pin file that pins the 2.0 schema bytes under the 2.1 name is exit 5, not a silent 2.0 read."""
    owner_v21.sign(_lib_spec())
    repo = new_repo(tmp_path / "repo")
    _subject(repo, LIB_SUBJECT)
    pinfile = owner_v21.authority / f"observer-pins.{LIB_PROFILE}.v2.1.json"
    pins = json.loads(pinfile.read_text())
    pins["project_spec-v2.1.schema.json"] = hashlib.sha256(
        (owner_v21.install / "schemas/project_spec.schema.json").read_bytes()).hexdigest()
    pinfile.write_text(json.dumps(pins))
    commit(owner_v21.authority, "Wrong 2.1 schema pin")
    rc, out = owner_v21.cli(repo, "check")
    assert (rc, out.get("status"), out.get("reason"), out.get("checks")) == (
        5, "infrastructure_error", "observer_pin_mismatch", []), out


@needs_bwrap
def test_v21_init_and_accept(owner_v21: Owner, tmp_path: Path) -> None:
    owner_v21.sign(_lib_spec())
    repo = tmp_path / "app"
    rc, out = owner_v21.cli(repo, "init", rc=3)
    assert out.get("initialized") is True and out.get("status") == "red", out
    driver_copy = repo / "tests/lcb_profile_driver.py"
    assert driver_copy.read_bytes() == (owner_v21.install / f"profiles/{LIB_PROFILE}/driver.py").read_bytes()

    git(repo, "config", "user.name", "Fixture")
    git(repo, "config", "user.email", "fixture@example.invalid")
    _subject(repo, LIB_SUBJECT)
    public = subprocess.run([PY, "-B", "-m", "unittest", "discover", "-s", "tests", "-p", "test_wave_core.py"],
                            cwd=repo, capture_output=True, text=True, timeout=300, env=clean_env(tmp_path / "ph"))
    assert public.returncode == 0 and "Ran 1 test" in public.stderr, public.stderr

    rc, receipt = owner_v21.cli(repo, "accept")
    assert (rc, receipt.get("status")) == (0, "accepted"), receipt
    assert (receipt["inputs"]["profile"], receipt["inputs"]["spec_id"]) == (
        LIB_PROFILE, hashlib.sha256(b"lcb-project-spec-v2\0" + owner_v21.path.read_bytes()).hexdigest())
    assert "project_spec-v2.1.schema.json" in receipt["checker_files"]
    assert "project_spec.schema.json" not in receipt["checker_files"]


@needs_bwrap
def test_one_authority_approves_v20_and_v21_cli_specs(owner_v21: Owner, tmp_path: Path) -> None:
    """Compatibility control: one committed authority serves a 2.0 and a 2.1 cli-json-v1 spec at once."""
    v20_spec = _spec("2.0", "cli-json-v1", [
        ("sum", "Add signed integers.", [_step(["sum", "-3", "4"], 1)], [_step(["sum", "0", "0"], 0)]),
    ])
    v21_spec = _spec("2.1", "cli-json-v1", [
        ("sum", "Add signed integers.", [_step(["sum", "-3", "4"], 1)], [_step(["sum", "0", "0"], 0)]),
    ])
    owner_v21.sign(v20_spec)
    repo20 = new_repo(tmp_path / "repo20")
    _subject(repo20, "import sys\nprint(int(sys.argv[2]) + int(sys.argv[3]))\n")
    rc, out = owner_v21.cli(repo20, "check")
    assert (rc, out.get("status")) == (0, "green"), out
    owner_v21.sign(v21_spec)
    repo21 = new_repo(tmp_path / "repo21")
    _subject(repo21, "import sys\nprint(int(sys.argv[2]) + int(sys.argv[3]))\n")
    rc, out = owner_v21.cli(repo21, "check")
    assert (rc, out.get("status")) == (0, "green"), out
    # The ordinary approval controls (spec-check) report each version and its own signing request id.
    rc, out = owner_v21.cli(repo21, "spec-check")
    assert (rc, out.get("version")) == (0, "2.1"), out
    assert out["approval_request"]["id"] == hashlib.sha256(
        b"lcb-project-spec-v2\0" + owner_v21.path.read_bytes()).hexdigest()


def test_this_file_collects_expected_count(tmp_path: Path) -> None:
    assert LCB.is_file()
    assert collected(Path(__file__), tmp_path / "home") == 9
