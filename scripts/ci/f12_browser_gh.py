#!/usr/bin/env python3
"""F12 browser-static-v1 hosted qualification, run by `.github/workflows/f12-browser.yml`.

The workflow (an ordinary pull_request/push CI job on ubuntu-22.04) provisions the stock
tools first, then runs this script. It qualifies the real product route against the
runner's packaged official Chrome ELF:

  1. pin the engine job-locally (`/etc/lcb/browser-engine.json`, digest-verified, real
     ELF under /opt or /usr, official version string checked);
  2. positive: the real product driver renders a benign authored static page and the
     observation equals the authored ground truth;
  3. negative: a deliberately wrong expected DOM goes through the SAME external project
     comparator (`project check`) and must fail it — a red check, not a string comparison
     inside this script;
  4. wrong-pin control: a tampered engine pin makes the pinned observer's `engine_spec()`
     return None, so `project check` is typed `engine_unavailable` infrastructure — never
     a green or fake pass;
  5. the public project route end to end: `pack`, `spec-check --require-approval`,
     `project init` (typed `invalid_red_baseline` refusal on the all-green fixture) and
     `project check` green, then the generated public test passes on the real engine.

The subject runs under the observer's own bwrap namespace with a sanitized environment
(no secrets or tokens reach it), the engine keeps its own process sandbox (no
`--no-sandbox` or any other security-relaxing flag), and nothing is installed on the
host beyond the disposable job's own apt cache and pin file.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "scripts/lcb.py").is_file())
sys.path.insert(0, str(ROOT))

ENGINE_CONFIG = "/etc/lcb/browser-engine.json"
PIN_FILE = "observer-pins.browser-static-v1.v2.1.json"
LIB = ("release", "project", "project_cli", "project_spec", "schema_check", "findings",
       "git_ops", "approval", "policy", "sandbox", "alignment", "project_seed")
BROWSER_FILES = ("observer.py", "driver.py", "serve.py", "engine_contract.py")
PAGE = ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<title>Static Observation Fixture</title></head><body>'
        '<h1 id="headline">Benign static headline</h1>'
        '<p class="note">Rendered by a real engine.</p>'
        '<p class="absent" data-kind="missing"></p></body></html>')
GROUND_TRUTH = {"title": "Static Observation Fixture",
                "values": ["Benign static headline", "Rendered by a real engine.", "", None],
                "digest": "af2fa6f3333176cbacea0e58ce15b1bc26e8d313d6d2fad92e8ae5f1daf91bd2"}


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
    """The runner's packaged official Chrome ELF, verified real and official."""
    candidates = [Path("/opt/google/chrome/chrome"), Path("/usr/bin/google-chrome-stable")]
    for path in candidates:
        if path.is_file() and path.read_bytes()[:4] == b"\x7fELF":
            resolved = path.resolve()
            if resolved.as_posix().startswith(("/opt/", "/usr/")) and resolved.is_file():
                version = run([str(resolved), "--version"]).stdout.strip()
                if "Google Chrome" in version:
                    return resolved
    raise SystemExit("no packaged official Chrome ELF on this runner")


def write_pin(path: Path, digest: str) -> None:
    """Job-local, disposable pin (root-owned outside the user tree, as the contract requires)."""
    cfg = json.dumps({"path": str(path), "sha256": digest})
    if os.geteuid() == 0:
        Path("/etc/lcb").mkdir(parents=True, exist_ok=True)
        Path(ENGINE_CONFIG).write_text(cfg)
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


def main() -> int:
    env = sanitize()
    work = Path(tempfile.mkdtemp(prefix="f12-qual-"))
    chrome = engine()
    digest = _sha(chrome)
    note("engine", path=str(chrome), sha256=digest, version=run([str(chrome), "--version"]).stdout.strip())
    write_pin(chrome, digest)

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
        try:
            payload = json.loads(proc.stdout.strip().splitlines()[-1]) if proc.stdout.strip() else {}
        except ValueError:
            payload = {}
        return proc.returncode, payload

    # 2. Positive: the real engine's observation equals the authored ground truth, green.
    rc, payload = check_spec(GROUND_TRUTH)
    note("positive", rc=rc, status=payload.get("status"))
    if rc != 0 or payload.get("status") != "green":
        note("positive-failed", payload=payload)
        stage = engine_stage(install)
        note("engine-diagnostic", **stage,
             child_render="unverified" if stage["stage"] == "ok" else "not-reached")
        return 1

    # 3. Negative: a deliberately wrong expected DOM through the SAME project comparator.
    wrong = {**GROUND_TRUTH, "title": "Ordinary Wrong Title"}
    rc, payload = check_spec(wrong)
    note("negative", rc=rc, status=payload.get("status"))
    if rc == 0 or payload.get("status") == "green":
        note("negative-did-not-fail", payload=payload)
        return 1

    # 4. Wrong-pin control: tamper the digest; the comparator must be typed unavailable.
    backup = work / "browser-engine.json"
    backup.write_text(Path(ENGINE_CONFIG).read_text())
    write_pin_text(json.dumps({"path": str(chrome), "sha256": "0" * 64}))
    rc, payload = check_spec(GROUND_TRUTH)
    note("wrong-pin", rc=rc, status=payload.get("status"), reason=payload.get("reason"))
    if payload.get("reason") != "engine_unavailable" or payload.get("status") != "infrastructure_error":
        note("wrong-pin-not-typed-unavailable", payload=payload)
        note("engine-diagnostic", **engine_stage(install), child_render="not-reached")
        return 1
    write_pin_text(backup.read_text())

    # 5. Public project route: spec-check, init (typed red-baseline refusal), check green,
    #    and the generated public test passing on the real engine.
    spec_path = work / "spec.json"  # already signed with the ground truth
    proc = run(lcb + ["--repo", str(subject), "project", "spec-check", "--spec", str(spec_path),
                      "--require-approval", "--pretty"], env=env)
    note("spec-check", rc=proc.returncode, has_approval="authority_commit" in (proc.stdout or ""))
    if proc.returncode != 0:
        note("spec-check-failed", out=proc.stdout[-2000:], err=proc.stderr[-2000:])
        return 1

    target = work / "init-target"
    target.mkdir()
    proc = run(lcb + ["--repo", str(target), "project", "init", "--spec", str(spec_path)], env=env)
    note("init", rc=proc.returncode)
    if proc.returncode != 3 or "invalid_red_baseline" not in (proc.stdout or ""):
        note("init-not-typed-red-baseline", out=proc.stdout[-2000:], err=proc.stderr[-2000:])
        return 1

    proc = run(lcb + ["--repo", str(subject), "project", "check", "--spec", str(spec_path), "--ref", "HEAD"],
               env=env)
    green = "green" in (proc.stdout or "")
    note("check", rc=proc.returncode, green=green)
    if proc.returncode != 0 or not green:
        return 1

    # The seeded project files come from the generator itself (`project_seed.files`): `init` refused to
    # publish them (the fixture is all-green), but the generated public test is exactly what `init`
    # would have written.
    seeded = work / "public"
    seeded.mkdir()
    from scripts.lib import project_spec as ps  # identical bytes to the packed install
    specd = ps.read(spec_path, approved=False)[0]
    from scripts.lib import project_seed
    for rel, text in project_seed.files(specd, {"tag": "owner/browser-static", "id": "0" * 40,
                                                "signer_fingerprint": "SHA256:x"}).items():
        out = seeded / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text)
    # The generated public test runs in the same namespace shape the product uses: the vendored driver
    # expects the pinned engine at /engine/chrome and the page server at /serve.py, exactly as
    # `project check` binds them (findings._bwrap_command plus the browser binds), never a patched copy.
    proc = run_public_test(install, seeded, env)
    note("public-test", rc=proc.returncode, ok="OK" in (proc.stdout or ""))
    if proc.returncode != 0 or "OK" not in (proc.stdout or "") or "skipped" in (proc.stdout or "").lower():
        note("public-test-failed", out=proc.stdout[-3000:], err=proc.stderr[-3000:])
        # The child-render stage: the staged engine checks all passed, so a public-test failure here
        # is a child render outcome (closed field only; the log above already carries the test output).
        note("engine-diagnostic", **engine_stage(install), child_render="failed")
        return 1
    note("qualified", engine=digest)
    return 0


def write_pin_text(cfg: str) -> None:
    if os.geteuid() == 0:
        Path(ENGINE_CONFIG).write_text(cfg)
        return
    run(["sudo", "tee", ENGINE_CONFIG], input=cfg, check=True)


def _resource_relative(resource: Path, root: Path) -> str:
    """The resource's layout under /engine relative to the engine's own installation directory,
    preserving its subdirectory structure (e.g. locales/en-US.pak), never a parent directory."""
    return resource.relative_to(root).as_posix()


def engine_resource_binds(install: Path) -> list[str]:
    """The same named, individually trust-checked read-only resource allowlist `project check` binds
    (project_cli.check), resolved through the pinned observer bytes of the packed install."""
    sys.path.insert(0, str(install / "scripts"))
    try:
        from scripts.lib import project_cli
    finally:
        sys.path.pop(0)
    contents = {"observer.py": (install / "profiles/browser-static-v1" / "observer.py").read_bytes(),
                "engine_contract.py": (install / "profiles/browser-static-v1" / "engine_contract.py").read_bytes()}
    engine = project_cli._browser_engine(contents)
    if engine is None:
        raise SystemExit("the pinned engine no longer verifies; public-test namespace cannot be built")
    root = engine["path"].parent
    return [arg for resource in engine["resources"]
            for arg in ("--ro-bind", str(resource),
                        f"/engine/{_resource_relative(resource, root)}")]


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


def run_public_test(install: Path, seeded: Path, env: dict[str, str]) -> subprocess.CompletedProcess:
    """Run the generated public test in a namespace that carries ONLY the engine's trust-checked named
    resource/helper files under /engine (no engine mount at /engine/chrome): the public driver must
    resolve the public host path itself through the vendored shared engine contract, which is the
    exact trust parity under test — the same code path the observer uses, not a patched copy."""
    sys.path.insert(0, str(install / "scripts"))
    try:
        from scripts.lib import findings
    finally:
        sys.path.pop(0)
    namespace = findings._bwrap_command(seeded)
    namespace += [*engine_resource_binds(install), "--"]
    return run([*namespace, "/usr/bin/python3", "-B", "-m", "unittest", "discover",
                "-s", "tests", "-p", "test_wave_first.py", "-v"], cwd=str(seeded), env=env, timeout=600)


if __name__ == "__main__":
    sys.exit(main())
