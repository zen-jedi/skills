#!/usr/bin/env python3
"""F12 browser-static-v1 hosted qualification, run by `.github/workflows/f12-browser.yml`.

The workflow (an ordinary pull_request/push CI job on ubuntu-22.04) provisions the stock
tools first, then runs this script. It qualifies the real product route against the
runner's packaged official Chrome ELF:

  1. pin the engine job-locally (`/etc/lcb/browser-engine.json`, digest-verified, real
     ELF under /opt or /usr, official version string checked); a preinstalled engine that
     fails the unprivileged trust precheck is replaced by the CI-only provisioning helper
     (`scripts/ci/f12_provision_chrome.py`: dedicated signed-by official dl.google.com
     source, purge + fresh authenticated install, package-hash-verified engine bytes);
  2. positive: the real product driver renders a benign authored static page and the
     observation equals the authored ground truth;
  3. negative: a deliberately wrong expected DOM goes through the SAME external project
     comparator (`project check`) and must fail it — a red check, not a string comparison
     inside this script;
  4. wrong-pin control: a tampered engine pin makes the pinned observer's `engine_spec()`
     return None, so `project check` is typed `engine_unavailable` infrastructure — never
     a green or fake pass;
  5. the public project route end to end: `pack`, `spec-check --require-approval`, an approved
     `project init` on a fresh target publishing the documented red baseline (`initialized=true`,
     `status=red`, nonzero exit), `project check` green once ONLY the entrypoint carries the
     authored fixture, then the genuinely generated public test passes on the real engine.

The subject runs under the observer's own bwrap namespace with a sanitized environment
(no secrets or tokens reach it), the engine keeps its own process sandbox (no
`--no-sandbox` or any other security-relaxing flag), and nothing is installed on the
host beyond the disposable job's own apt cache and pin file.
"""
from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "scripts/lcb.py").is_file())
sys.path.insert(0, str(ROOT))

ENGINE_CONFIG = "/etc/lcb/browser-engine.json"
# The published layout of the official google-chrome-stable package.
ENGINE_PATH = Path("/opt/google/chrome/chrome")
PIN_FILE = "observer-pins.browser-static-v1.v2.1.json"
LIB = ("release", "project", "project_cli", "project_spec", "schema_check", "findings",
       "git_ops", "approval", "policy", "sandbox", "alignment", "project_seed")
BROWSER_FILES = ("observer.py", "driver.py", "serve.py", "engine_contract.py")
# The authored fixture, expressed as its own canonical HTML root element plus the external doctype:
# the exact object a real engine parses and re-serializes as `document.documentElement.outerHTML`
# (the driver's digest input), so the expected digest is derived from the authored root alone and
# never copied from an observed run, a driver, a model or any output.
HTML_ROOT = ('<html lang="en"><head><meta charset="utf-8">'
             '<title>Static Observation Fixture</title></head><body>'
             '<h1 id="headline">Benign static headline</h1>'
             '<p class="note">Rendered by a real engine.</p>'
             '<p class="absent" data-kind="missing"></p></body></html>')
DOCTYPE = "<!doctype html>"
PAGE = DOCTYPE + HTML_ROOT
# SHA-256 of the authored HTML_ROOT bytes (UTF-8), computed here at import time, independent of the
# driver, the model and any observed output. Chrome's serializer reproduces this root byte for byte
# for this authored shape (element order, quoting and attribute order are stable), which is why the
# positive and negative controls below prove the comparison is the comparator's, not a string check.
ROOT_DIGEST = hashlib.sha256(HTML_ROOT.encode("utf-8")).hexdigest()
GROUND_TRUTH = {"title": "Static Observation Fixture",
                "values": ["Benign static headline", "Rendered by a real engine.", "", None],
                "digest": ROOT_DIGEST}
# The original unprivileged account the disposable tester drops back to inside the network-only
# namespace: recorded before anything escalates, so the test subject is never run as root. Both are
# verified numeric and nonroot before any subject command is built.
ORIG_UID = os.getuid()
ORIG_GID = os.getgid()


def note(step: str, **facts: object) -> None:
    print(json.dumps({"step": step, **facts}), flush=True)


def run(argv: list[str], **kw: object) -> subprocess.CompletedProcess:
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("check", False)
    return subprocess.run(argv, **kw)  # type: ignore[arg-type]


def sanitize() -> dict[str, str]:
    """An environment with no secrets, tokens or credentials: only safe host variables."""
    drop = ("TOKEN", "SECRET", "PASSWORD", "CREDENTIAL", "GITHUB", "SSH", "GPG", "KEY")
    return {k: v for k, v in os.environ.items() if not any(s in k.upper() for s in drop)}


def engine() -> Path:
    """A stock Chrome binary candidate, selected by provenance only — never executed and never
    fully read here. An untrusted stock candidate is never run, not even for `--version`: the
    bytes of a writable host binary are untrusted until the ONE shared contract verifies them,
    and the ELF magic is checked with a bounded 4-byte read, not a whole-file read. The version
    is recorded only after the shared contract has verified the engine end to end.
    """
    candidates = [Path("/opt/google/chrome/chrome"), Path("/usr/bin/google-chrome-stable")]
    for path in candidates:
        try:
            st = os.lstat(path)
        except OSError:
            continue
        # Bounded magic read: exactly four bytes, never the whole ELF just to compare them.
        if stat.S_ISREG(st.st_mode) and st.st_size >= 4:
            with path.open("rb") as stream:
                if stream.read(4) == b"\x7fELF":
                    return path
    raise SystemExit("no packaged official Chrome ELF on this runner")


def _trusted_component(st: os.stat_result | None, kind: int) -> bool:
    """One lstat result is a root-owned, non-symlink, non-group/other-writable node of `kind`."""
    return bool(st is not None and stat.S_ISLNK(st.st_mode) is False and stat.S_IFMT(st.st_mode) == kind
                and st.st_uid == 0 and not (st.st_mode & 0o022))


def _engine_trusted(path: Path) -> bool:
    """True only when the engine binary AND every parent component are root-owned, non-symlink
    and not group/other-writable (the binary additionally regular and executable) — the simple
    provenance precheck before the shared product trust checks that follow; the full contract
    (layout, digest, identity) is still enforced by the pinned observer bytes."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if not (_trusted_component(st, stat.S_IFREG) and st.st_mode & 0o111):
        return False
    walk = path.parent
    while walk != walk.parent:
        try:
            pst = os.lstat(walk)
        except OSError:
            return False
        if not _trusted_component(pst, stat.S_IFDIR):
            return False
        walk = walk.parent
    return True


def _sudo() -> list[str]:
    return [] if os.geteuid() == 0 else ["sudo"]


def provision_engine() -> tuple[Path, dict[str, str]]:
    """Delegate engine provisioning to the CI-only helper `scripts/ci/f12_provision_chrome.py`.

    The GHA stock image preinstalls Chrome with an untrusted mode, which the shared product
    trust checks correctly reject (`engine_writable`); the bytes of an initially writable host
    binary are never trusted and never chmod'd into trust. On this disposable hosted job only,
    the small helper downloads one fresh authenticated official package through a private apt
    source list, reinstalls it and verifies the installed engine bytes against the package's
    own engine member digest — every check unprivileged and fail-closed. This helper stays
    thin: it neither duplicates the product path verifier nor trusts apt policy from
    unrelated repositories; the helper's own narrow tests pin that contract.
    """
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("engine_provisioning_refused: installing Chrome is only for a disposable "
                         "GitHub-hosted job; a workstation engine must be pinned by its operator")
    proc = run([sys.executable, str(ROOT / "scripts/ci/f12_provision_chrome.py")], timeout=1200)
    if proc.returncode != 0:
        raise SystemExit("engine_provisioning_failed: the CI-only official Chrome provisioning "
                         "helper failed; refusing to trust any preinstalled engine bytes")
    metadata: dict[str, str] = {}
    for line in (proc.stdout or "").splitlines():
        if line.startswith('{"step": "engine-installed"'):
            payload = json.loads(line)
            metadata = {k: str(v) for k, v in payload.items() if k != "step"}
            break
    if not metadata:
        raise SystemExit("engine_provisioning_failed: the provisioning helper reported no "
                         "verified installed engine")
    return ENGINE_PATH, metadata


def write_pin(path: Path, digest: str) -> None:
    """Job-local, disposable pin (root-owned outside the user tree, as the contract requires).

    When the pin directory and file are already preconfigured exactly as the contract requires
    (the hosted bookworm guest root setup precreates both), only the file's CONTENT is replaced
    through the one narrow `sudo -n tee <file>` control and the result is still verified by the
    shared product trust checks on every read — no mkdir, chown or chmod runs. Otherwise the
    ORIGINAL fresh private /etc/lcb write from 8ec0488 is retained verbatim: mkdir -p, tee,
    chown root:root, chmod 0644 with the same sudo call.
    """
    cfg = json.dumps({"path": str(path), "sha256": digest})
    if os.geteuid() == 0:
        Path("/etc/lcb").mkdir(parents=True, exist_ok=True)
        Path(ENGINE_CONFIG).write_text(cfg)
        return
    if _preconfigured_pin():
        # Content-only maintenance of a genuinely preconfigured trusted pin file: still verified
        # by the product's own trust checks on every read.
        try:
            run(["sudo", "-n", "tee", ENGINE_CONFIG], input=cfg, check=True)
        except subprocess.CalledProcessError:
            raise SystemExit(f"cannot write the job-local engine pin {ENGINE_CONFIG}; "
                             "qualification fails closed without it") from None
        return
    try:
        run(["sudo", "mkdir", "-p", "/etc/lcb"], check=True)
        run(["sudo", "tee", ENGINE_CONFIG], input=cfg, check=True)
    except subprocess.CalledProcessError:
        raise SystemExit(f"cannot write the job-local engine pin {ENGINE_CONFIG}; "
                         "qualification fails closed without it") from None
    run(["sudo", "chown", "root:root", ENGINE_CONFIG], check=True)
    run(["sudo", "chmod", "0644", ENGINE_CONFIG], check=True)


def spec(expected: dict) -> dict:
    """One claim whose positive expects `expected`; the counterexample asks a different selector set, so
    the spec validates (the wrong-DOM control is a separate spec, not this claim's counterexample)."""
    positive = [{"argv": ["observe", "h1", "p.note", "p.absent", "span.nope"],
                 "exit": 0, "expect": "json", "value": expected}]
    counter = [{"argv": ["observe", "span.nope", "p.absent"],
                 "exit": 0, "expect": "json", "value": {"title": expected["title"], "values": [None, ""],
                                                        "digest": expected["digest"]}}]
    claim = {"id": "dom", "quote": "A static page shows the headline Benign static headline and the note Rendered by a real engine.",
             "wave": "first", "positive": positive, "counterexample": counter}
    return {"version": "2.1", "profile": "browser-static-v1", "entrypoint": "static_page.html",
            "approval_tag": "owner/browser-static", "source": claim["quote"],
            "assumptions": ["The page is static HTML with no scripts."],
            "decisions": [{"question": "Engine?", "answer": "pinned official Chrome via installation config"}],
            "waves": [{"id": "first", "depends_on": [], "paths": ["static_page.html"]}],
            "claims": [claim]}


def provision_authority(install: Path, work: Path) -> tuple[Path, Path]:
    """An ephemeral, job-local owner authority (no repo credential is used or read)."""
    authority = install / "project-approvals"
    authority.mkdir()
    env = sanitize()
    key = work / "owner-key"
    run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key), "-C", "owner@qualification.local"],
        check=True, env=env)
    pins: dict[str, str] = {}
    for name in LIB:
        pins[f"{name}.py"] = _sha(install / "scripts/lib" / f"{name}.py")
    for name in BROWSER_FILES:
        pins[name] = _sha(install / "profiles/browser-static-v1" / name)
    pins["project_spec-v2.1.schema.json"] = _sha(install / "schemas/project_spec-v2.1.schema.json")
    pins["alignment_review.schema.json"] = _sha(install / "schemas/alignment_review.schema.json")
    (authority / PIN_FILE).write_text(json.dumps(pins))
    policy = {"schema_version": "1.0", "verify_commands": [], "ci_commands": [], "locked_tests": [],
              "protected_paths": [], "approvers": ["owner " + key.with_suffix(".pub").read_text().strip()]}
    (authority / ".lcb-policy.json").write_text(json.dumps(policy))
    git = ["git", "-C", str(authority)]
    run([*git, "init", "-q", "--initial-branch=main", "--template="], check=True, env=env)
    run([*git, "config", "user.name", "owner"], check=True, env=env)
    run([*git, "config", "user.email", "owner@qualification.local"], check=True, env=env)
    run([*git, "add", "-A"], check=True, env=env)
    run([*git, "commit", "-qm", "authority: browser-static-v1 v2.1 pins"], check=True, env=env)
    return authority, key


def sign(authority: Path, key: Path, spec_path: Path) -> None:
    digest = hashlib.sha256(b"lcb-project-spec-v2\0" + spec_path.read_bytes()).hexdigest()
    env = sanitize()
    run(["git", "-C", str(authority), "-c", "gpg.format=ssh", "-c", f"user.signingkey={key}",
         "tag", "-s", "-f", "-a", "owner/browser-static", "-m", f"lcb-approve {digest}"], check=True, env=env)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _preconfigured_pin() -> bool:
    """True only when the fixed pin dir and file already exist exactly as the contract requires:
    /etc/lcb a root-owned non-symlink non-group/other-writable directory and the pin file a
    root-owned regular 0644 non-symlink. When they are preconfigured (the hosted bookworm guest
    root setup precreates both), the qualification only ever replaces the file's CONTENT through
    the one narrow `sudo tee <file>` control — no mkdir, chown or chmod is ever run."""
    try:
        dirst = os.lstat(Path(ENGINE_CONFIG).parent)
        filest = os.lstat(ENGINE_CONFIG)
    except OSError:
        return False
    return (_trusted_component(dirst, stat.S_IFDIR) and _trusted_component(filest, stat.S_IFREG)
            and (filest.st_mode & 0o777) == 0o644)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="f12-qual-") as work:
        return _qualify(Path(work))


def _qualify(work: Path) -> int:
    env = sanitize()
    chrome = engine()
    engine_metadata: dict[str, str] = {}
    if not _engine_trusted(chrome):
        # The measured GHA stock image defect: the preinstalled Chrome binary sits under an
        # ancestor the shared product trust checks correctly reject. An untrusted candidate is
        # never executed, not even for `--version`: on this disposable hosted job only, the
        # existing CI-only helper replaces it; on any other host this is a fail-closed typed
        # error (no workstation change, no chmod-into-trust of host bytes).
        note("engine-preinstalled-untrusted", path=str(chrome))
        chrome, engine_metadata = provision_engine()
    if not _engine_trusted(chrome):
        note("engine-still-untrusted", path=str(chrome))
        return 1
    digest = _sha(chrome)
    # write_pin itself keeps the ORIGINAL fresh private /etc/lcb route (mkdir -p, tee,
    # chown, chmod) whenever the pin dir/file is not already preconfigured, and only replaces
    # the CONTENT of a genuinely preconfigured trusted pin file through the narrow
    # `sudo -n tee <file>` control — the trusted contract is enforced by the product checks.
    if _preconfigured_pin():
        note("pin-preconfigured")
    else:
        note("pin-fresh-private-lcb")
    write_pin(chrome, digest)
    # Only now that the engine is trusted (root-owned, non-writable, verified parents) may it be
    # executed to record its actual version; the pinned contract verifies the digest again.
    version = run([str(chrome), "--version"], timeout=60).stdout.strip()
    note("engine", path=str(chrome), sha256=digest, version=version, **engine_metadata)

    # A standalone bundle install with its own authority (the qualification never touches the checkout).
    # The pack refusal is never swallowed: a non-zero exit prints the typed refusal JSON so the
    # hosted log shows exactly why (e.g. `unexpected_shallow` on a depth-1 checkout).
    install = work / "lcb"
    pack = run([sys.executable, str(ROOT / "scripts/lcb.py"), "--repo", str(ROOT), "pack", "--target", "bare",
                "--format", "dir", "--output", str(install)], env=env)
    if pack.returncode != 0:
        note("pack-refused", rc=pack.returncode, out=pack.stdout[-4000:], err=pack.stderr[-4000:])
        return 1
    authority, key = provision_authority(install, work)

    # The offline fixture subject: one benign authored static page, no credentials.
    subject = work / "subject"
    subject.mkdir()
    (subject / "static_page.html").write_text(PAGE)
    git = ["git", "-C", str(subject)]
    run([*git, "init", "-q", "--initial-branch=main", "--template="], check=True, env=env)
    run([*git, "add", "-A"], check=True, env=env)
    run([*git, "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid",
         "commit", "-qm", "benign static HTML fixture (offline)"], check=True, env=env)

    lcb = [sys.executable, str(install / "scripts/lcb.py")]

    def check_spec(expected: dict) -> tuple[int, dict]:
        spec_path = work / "spec.json"
        spec_path.write_text(json.dumps(spec(expected), ensure_ascii=False, indent=2) + "\n")
        sign(authority, key, spec_path)
        proc = run(lcb + ["--repo", str(subject), "project", "check", "--spec", str(spec_path), "--ref", "HEAD"],
                   env=env)
        # One real JSON document exactly as the CLI emitted it (json_emit writes one compact line;
        # no --pretty is used here). A missing or ill-typed receipt is None — never a guessed {} —
        # so every status assertion on it fails closed.
        return proc.returncode, _receipt(proc)

    # 2. Positive: the real engine's observation equals the authored ground truth, green.
    rc, payload = check_spec(GROUND_TRUTH)
    note("positive", rc=rc, status=payload.get("status") if payload else None)
    if rc != 0 or payload is None or payload.get("status") != "green":
        note("positive-failed", payload=payload)
        stage = engine_stage(install)
        note("engine-diagnostic", **stage,
             child_render="unverified" if stage["stage"] == "ok" else "not-reached")
        return 1

    # 3. Negative controls: deliberately wrong expectations through the SAME project comparator.
    # 3a. wrong title: the observation is real, the expectation is not.
    wrong_title = {**GROUND_TRUTH, "title": "Ordinary Wrong Title"}
    rc, payload = check_spec(wrong_title)
    note("negative-wrong-title", rc=rc, status=payload.get("status") if payload else None)
    if rc == 0 or payload is None or payload.get("status") == "green":
        note("negative-wrong-title-did-not-fail", payload=payload)
        return 1
    # 3b. known-wrong DOM digest: the exact title and selector values are right, but the expected
    # digest is a known-wrong constant, so the comparator must go red on the digest mismatch alone —
    # this proves the digest comparison is a real check, not a decoration next to the values.
    wrong_digest = {**GROUND_TRUTH, "digest": "f" * 64}
    rc, payload = check_spec(wrong_digest)
    note("negative-wrong-digest", rc=rc, status=payload.get("status") if payload else None)
    if rc == 0 or payload is None or payload.get("status") == "green":
        note("negative-wrong-digest-did-not-fail", payload=payload)
        return 1

    # 4. Wrong-pin control: tamper the digest; the comparator must be typed unavailable.
    original_pin = Path(ENGINE_CONFIG).read_text()
    try:
        write_pin_text(json.dumps({"path": str(chrome), "sha256": "0" * 64}))
        rc, payload = check_spec(GROUND_TRUTH)
        note("wrong-pin", rc=rc, status=payload.get("status") if payload else None,
             reason=payload.get("reason") if payload else None)
        if (payload is None or payload.get("reason") != "engine_unavailable"
                or payload.get("status") != "infrastructure_error"):
            note("wrong-pin-not-typed-unavailable", payload=payload)
            note("engine-diagnostic", **engine_stage(install), child_render="not-reached")
            return 1
    finally:
        write_pin_text(original_pin)

    # 5. Public project route: spec-check, an approved `project init` publishing the red baseline on the
    #    authored benign fixture, a green `project check` after the fixture entrypoint replaces the stub,
    #    and the genuinely generated public test passing on the real engine.
    spec_path = work / "spec.json"  # already signed with the ground truth
    proc = run(lcb + ["--repo", str(subject), "project", "spec-check", "--spec", str(spec_path),
                      "--require-approval", "--pretty"], env=env)
    note("spec-check", rc=proc.returncode, has_approval="authority_commit" in (proc.stdout or ""))
    if proc.returncode != 0:
        note("spec-check-failed", out=proc.stdout[-2000:], err=proc.stderr[-2000:])
        return 1

    target = work / "init-target"
    target.mkdir()
    proc = run(lcb + ["--repo", str(target), "project", "init", "--spec", str(spec_path), "--pretty"], env=env)
    # `project init --pretty` emits one multi-line indented JSON document (json_emit, indent=2):
    # the receipt is the WHOLE stdout parsed as exactly one JSON value, never a last-line loads
    # (which would misread the indented output) and never a guessed default on a parse error.
    payload = _receipt(proc)
    note("init", rc=proc.returncode, status=payload.get("status") if payload else None,
         initialized=payload.get("initialized") if payload else None)
    # The documented contract of a successful initialization (docs/drafts/phase9/unit-u4.md): a nonzero
    # exit 3 with `initialized=true` and `status=red` — the stub entrypoint observes red, never green.
    if (proc.returncode != 3 or payload is None or payload.get("initialized") is not True
            or payload.get("status") != "red"):
        note("init-did-not-publish-a-red-baseline", out=proc.stdout[-2000:], err=proc.stderr[-2000:])
        return 1
    generated = target / "tests" / "test_wave_first.py"
    if not generated.is_file():
        note("init-missing-generated-test", target=str(generated))
        return 1

    # Change ONLY the target app entrypoint from the generated stub to the exact authored fixture, commit
    # with a local test identity, and let the real packed product comparator go green on the result.
    try:
        contract = json.loads((target / "project" / "contract.json").read_text())
        entry = target / contract["spec"]["entrypoint"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        note("init-contract-unreadable", error=str(exc))
        return 1
    if not entry.is_file():
        note("init-contract-entrypoint-missing", entry=str(entry))
        return 1
    entry.write_text(PAGE)
    genv = {**env, "GIT_AUTHOR_NAME": "fixture", "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
            "GIT_COMMITTER_NAME": "fixture", "GIT_COMMITTER_EMAIL": "fixture@example.invalid"}
    gt = ["git", "-C", str(target)]
    run([*gt, "add", "-A"], check=True, env=genv)
    run([*gt, "commit", "-qm", "the authored benign static fixture (offline)"], check=True, env=genv)
    proc = run(lcb + ["--repo", str(target), "project", "check", "--spec", str(spec_path), "--ref", "HEAD"],
               env=env)
    checked = _receipt(proc)
    note("check", rc=proc.returncode, status=checked.get("status") if checked else None)
    if (proc.returncode != 0 or checked is None or checked.get("status") != "green"):
        note("check-failed", out=proc.stdout[-2000:], err=proc.stderr[-2000:])
        return 1

    # The generated public test runs as an ordinary unprivileged runner in its own engine sandbox, own
    # temp home and no credentials (the sanitized env), on the disposable host's public route: the
    # vendored driver resolves the public host engine path through the ONE shared engine contract
    # (source "host"), the vendored serve.py serves the page over loopback, and the engine keeps its
    # own process sandbox. Counts come from the runner's own structured result, so a skip, a failure or
    # an error can never masquerade as a pass.
    proc, counts = run_public_test(target)
    note("public-test", rc=proc.returncode, **counts)
    if not _verdict(proc, counts):
        note("public-test-failed", out=proc.stdout[-3000:], err=proc.stderr[-3000:])
        # The child-render stage: the staged engine checks all passed, so a public-test failure here
        # is a child render outcome (closed field only; the log above already carries the test output).
        note("engine-diagnostic", **engine_stage(install), child_render="failed")
        return 1
    note("qualified", engine=digest)
    return 0


def _receipt(proc: subprocess.CompletedProcess) -> dict | None:
    """The one JSON document a real lcb CLI wrote to stdout, or None when it is missing/ill-typed.

    Every `json_emit` call (compact or --pretty, indent=2) writes exactly one JSON document followed
    by one newline; `_run_rechecked` flushes that whole document before the process exits. So the
    receipt is stdout parsed as exactly one JSON value — whole-document, not a last-line loads
    (which cannot read the indented pretty form and would misread multi-record compact output).
    Anything else (empty stdout, trailing data, a non-object, wrong types) is None, and every
    caller's status assertion on it then fails closed: no guessed {}, no permissive default.
    """
    try:
        value = json.loads(proc.stdout or "")
    except ValueError:
        return None
    if not isinstance(value, dict):
        return None
    return value


def write_pin_text(cfg: str) -> None:
    if os.geteuid() == 0:
        Path(ENGINE_CONFIG).write_text(cfg)
        return
    run(["sudo", "-n", "tee", ENGINE_CONFIG], input=cfg, check=True)


def engine_stage(install: Path) -> dict[str, object]:
    """Which staged trust check of the pinned engine failed: closed diagnostic fields only.

    The staged resolution (spec -> resources -> identity) is the exact trusted code
    `project check` runs (the pinned observer bytes of the packed install, with the same
    injected contract source). Only the closed stage name and the typed failure reason
    are reported — never an environment dump, a URL or a credential — and the ordinary
    positive fixture needs no re-run: this reads the same pinned components.
    """
    contents = {"observer.py": (install / "profiles/browser-static-v1" / "observer.py").read_bytes(),
                "engine_contract.py": (install / "profiles/browser-static-v1" / "engine_contract.py").read_bytes()}
    implementation: dict[str, object] = {"CONTRACT_SOURCE": contents["engine_contract.py"]}
    exec(compile(contents["observer.py"], "profiles/browser-static-v1/observer.py", "exec"), implementation)
    spec, reason = implementation["engine_spec"]()
    if not spec:
        return {"stage": "spec", "reason": reason}
    resources, reason = implementation["engine_resources"](spec)
    if resources is None:
        return {"stage": "resources", "reason": reason}
    if not implementation["verify_engine"](spec):
        return {"stage": "identity", "reason": None}
    return {"stage": "ok", "reason": None}


def _subject_python() -> str:
    """The absolute interpreter of this (already running, repo-supported 3.11+) qualifier.

    The public test must run on the same supported Python the qualification itself runs on:
    Ubuntu 22.04's stock system python3 is 3.10, which the repo does not support, so the absolute
    path of sys.executable is used — never a PATH lookup, and never /usr/bin/python3, which on
    Jammy is the unsupported stock interpreter. It must be an existing absolute executable file.
    """
    candidate = Path(sys.executable)
    if not candidate.is_absolute() or not candidate.is_file() or not os.access(candidate, os.X_OK):
        raise SystemExit(f"public-test runner unavailable: {candidate} is not an absolute executable")
    return str(candidate)


# The ONE shell string ever executed for the public test: a constant with no interpolation and no
# Python repr in it. It only brings loopback up inside the fresh network-only namespace and then
# `exec`s its positional arguments verbatim, so the subject command stays a real argv list passed
# by the parent (paths with spaces, newlines or quotes are never re-parsed by a shell).
NETNS_SCRIPT = "ip link set lo up; exec \"$@\""


def _already_isolated_netns() -> bool:
    """True only when the explicit hosted-bootstrap marker is set AND the actual process state
    confirms it: a nonzero euid, `socket.if_nameindex()` listing exactly `lo`, and the loopback
    interface UP. The guest runs in a private network namespace with no /sys mount, so the
    /sys/class/net probe of a normal host is unusable there; the marker names the deployment,
    and the runtime probes verify it (fail-closed: any mismatch keeps the stock fallback)."""
    if os.environ.get("LCB_F12_LOOPBACK_GUEST") != "1":
        return False
    try:
        if os.geteuid() == 0:
            return False
        import socket
        names = [name for _index, name in socket.if_nameindex()]
        if sorted(names) != ["lo"]:
            return False
        proc = run(["/bin/sh", "-c", "ip -o link show up dev lo"], timeout=30)
        if proc.returncode != 0 or not (proc.stdout or "").strip():
            return False
    except Exception:
        return False
    return True


def run_public_test(seeded: Path) -> tuple[subprocess.CompletedProcess, dict]:
    """Run the genuinely generated, unmodified public unittest on the normal public host path.

    This is deliberately a different consumer interface from `project check` (which keeps its
    unchanged product bwrap mount isolation): the public driver resolves the public host engine
    path itself through the ONE shared engine contract (source "host") from `/etc/lcb`, so no
    bwrap namespace, no widened mounts, no copied or simulated trust source and no ownership
    spoofing are involved. The only isolation added is a private network-only namespace on this
    disposable tester: `sudo unshare --net` runs ONE constant shell string — `ip link set lo up;
    exec "$@"`, with the subject passed as real positional argv, never interpolated or repr'd into
    the shell text — and setpriv drops to the verified original numeric nonroot UID/GID BEFORE any
    subject Python, test or Chrome runs. The runner is the original unprivileged account with an
    empty temporary HOME and a closed, credential-free `env -i` environment naming only the
    required safe variables: HOME (the disposable temp home), PATH (/usr/bin:/bin) and LC_ALL
    (C.UTF-8) — nothing else is carried, and no code on this route reads any other variable.
    unittest's own structured TextTestRunner supplies the counts, so a skip, a failure or an
    error can never masquerade as a pass.

    When the WHOLE qualification already runs inside the network-only namespace the hosted
    bootstrap created before dropping to the unprivileged user (verified by the explicit
    `LCB_F12_LOOPBACK_GUEST=1` marker plus runtime probes: nonzero euid, `if_nameindex()`
    listing exactly `lo`, loopback UP), the unprivileged payload runs DIRECTLY in that
    namespace: no second `sudo`/`setpriv` escalation is attempted (the unprivileged user
    cannot clear groups or unshare again, and the deployment has no wildcard sudoers).
    Anything else keeps the original stock caller path: the outer `sudo unshare --net`
    plus `setpriv` and the same payload.
    """
    if not (isinstance(ORIG_UID, int) and isinstance(ORIG_GID, int) and ORIG_UID > 0 and ORIG_GID > 0):
        raise SystemExit("public-test runner unavailable: the qualification must run as a nonroot user")
    # The runner program is a single argv ELEMENT handed to the subject interpreter — never text
    # interpolated or repr'd into a shell string (there is no shell between setpriv and Python).
    # It runs the real unittest discovery and reports the runner's own structured counts on one
    # receipt line, exiting nonzero unless at least one test ran and all of them passed, so the
    # parent's verdict never has to guess from prose.
    program = (
        "import json, sys, unittest\n"
        "suite = unittest.TestLoader().discover('tests', pattern='test_wave_*.py')\n"
        "result = unittest.TextTestRunner(verbosity=2).run(suite)\n"
        "print('F12COUNTS ' + json.dumps({'tests': result.testsRun, 'skipped': len(result.skipped),\n"
        " 'failures': len(result.failures), 'errors': len(result.errors),\n"
        " 'ok': int(result.wasSuccessful())}))\n"
        "sys.exit(0 if result.wasSuccessful() and result.testsRun > 0 else 1)\n"
    )
    with tempfile.TemporaryDirectory(prefix="f12-public-home-") as home:
        payload = ["/usr/bin/env", "-i",
                   f"HOME={home}", "PATH=/usr/bin:/bin", "LC_ALL=C.UTF-8",
                   _subject_python(), "-B", "-c", program]
        # The outer command is a real argv list too: the constant NETNS_SCRIPT is the only shell text,
        # and everything after `sh` is positional. When the whole qualification already runs inside
        # an isolated network namespace whose only interface is the up loopback (the hosted bookworm
        # guest), `sudo unshare --net` is unavailable (no wildcard sudoers) and the same subject
        # argv runs directly under the already-isolated namespace with no added privilege.
        subject = ["/usr/bin/setpriv", f"--reuid={ORIG_UID}", f"--regid={ORIG_GID}", "--clear-groups",
                   *payload]
        unshare = ["/usr/bin/unshare", "--net", "/bin/sh", "-ec", NETNS_SCRIPT, "sh", *subject]
        if _already_isolated_netns():
            # The hosted bookworm guest runs the WHOLE qualification inside a network namespace whose
            # only interface is the already-up loopback (created by the root setup, which then dropped
            # to this unprivileged user) and already as the unprivileged user: a second
            # `sudo unshare --net` or `setpriv` is both unavailable (the deployment has no wildcard
            # sudoers; the unprivileged user cannot clear groups) and unnecessary, so the SAME
            # unprivileged payload runs directly — no privilege is added, needed or attempted.
            argv = payload
        elif os.geteuid() == 0:
            argv = ["/usr/bin/env", "-i", "PATH=/usr/bin:/bin", "LC_ALL=C.UTF-8", "HOME=/tmp", *unshare]
        else:
            argv = ["sudo", *unshare]
        proc = run(argv, cwd=str(seeded), env={}, timeout=1200)
        return proc, _counts(proc)


def _counts(proc: subprocess.CompletedProcess) -> dict:
    """The structured counts from the runner's own result line; all -1 (never zero) when absent
    or ill-typed, so a missing or malformed receipt can never look like a pass."""
    counts = {"tests": -1, "skipped": -1, "failures": -1, "errors": -1, "ok": 0}
    for line in (proc.stdout or "").splitlines():
        if line.startswith("F12COUNTS "):
            try:
                found = json.loads(line.split(" ", 1)[1])
            except ValueError:
                break
            if (isinstance(found, dict)
                    and all(isinstance(found.get(k), int) for k in
                            ("tests", "skipped", "failures", "errors", "ok"))):
                counts = found
            break
    return counts


def _verdict(proc: subprocess.CompletedProcess, counts: dict) -> bool:
    """Accepted only with a zero exit and the runner's own counts: discovered tests > 0 and zero
    skips, failures and errors — a synthetic skip or failed result is rejected."""
    return (proc.returncode == 0 and counts.get("tests", 0) > 0
            and not counts.get("skipped") and not counts.get("failures") and not counts.get("errors"))


if __name__ == "__main__":
    sys.exit(main())
