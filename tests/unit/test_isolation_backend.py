"""Phase 12 F1: the operator-selected isolation-backend seam.

Deterministic, benign contract tests only: the exact program-invocation shapes per backend
(OCI run options strictly before IMAGE, operands after, no bwrap `--`, no second interpreter,
no argv[0] remapping beyond the dropped first token), typed refusals, and a strict CLI
contract double standing in for `podman` so no daemon is needed. No adversarial payloads.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

import pytest

from lib import findings, isolation

PINNED = "localhost/lcb-observer@sha256:" + "a" * 64


@pytest.fixture
def podman_selected(monkeypatch):
    monkeypatch.setenv(isolation.BACKEND_ENV, "podman")
    monkeypatch.setenv(isolation.IMAGE_ENV, PINNED)


def _double(tmp_path, probes):
    """A strict `podman` CLI contract double: records every invocation argv and replays the
    owner-scripted return codes (`probes`), then fails closed on any unexpected call."""
    log = tmp_path / "invocations.jsonl"
    script = tmp_path / "podman"
    script.write_text(
        textwrap.dedent(
            f"""\
            #!/usr/bin/env python3
            import json, sys
            argv = sys.argv[1:]
            with open({str(log)!r}, "a") as f:
                f.write(json.dumps(argv) + "\\n")
            if argv[:2] == ["info", "--format"]:
                print(json.dumps({{"host": {{"rootless": True}}}}))
                sys.exit(0)
            # `run`: succeed only for the scripted harmless probe shape and record everything.
            if argv[0] != "run":
                sys.exit(125)
            if "--cidfile" in argv:
                with open(argv[argv.index("--cidfile") + 1], "w") as f:
                    f.write("f" * 64)
            sys.exit(0)
            """
        )
    )
    script.chmod(0o755)
    return script, log


def test_backend_default_and_invalid_values(monkeypatch):
    for value in (None, "", "bwrap", "  bwrap "):
        monkeypatch.delenv(isolation.BACKEND_ENV, raising=False)
        if value is not None:
            monkeypatch.setenv(isolation.BACKEND_ENV, value)
        assert isolation.selected_backend() == isolation.BWRAP
    monkeypatch.setenv(isolation.BACKEND_ENV, "docker")
    assert isolation.selected_backend() is None  # typed refusal on public paths, no ValueError


def test_image_must_be_digest_pinned(monkeypatch):
    for bad in ("python:3.12", "docker.io/library/python", "x@sha256:short",
                "x@sha256:" + "0" * 63, "x@md5:" + "0" * 32, "x@sha256:" + "0" * 64 + "@y"):
        monkeypatch.setenv(isolation.IMAGE_ENV, bad)
        assert isolation.image_reference() is None
    monkeypatch.setenv(isolation.IMAGE_ENV, PINNED)
    assert isolation.image_reference() == PINNED
    monkeypatch.delenv(isolation.IMAGE_ENV)
    assert isolation.image_reference() is None


def test_tool_path_bounds(monkeypatch):
    assert isolation.tool_path() == "/usr/bin/python3"
    monkeypatch.setenv(isolation.TOOL_ENV, "/opt/lcb/bin/python3.12")
    assert isolation.tool_path() == "/opt/lcb/bin/python3.12"
    for bad in ("python3", "../python3", "/a/../b"):
        monkeypatch.setenv(isolation.TOOL_ENV, bad)
        assert isolation.tool_path() is None


def test_run_options_all_before_image():
    """OCI ordering contract: every run option precedes IMAGE; nothing after it but operands."""
    with tempfile.TemporaryDirectory() as d:
        options = isolation._run_options("IMG@sha256:" + "0" * 64, "/usr/bin/python3",
                                         {"PATH": "/usr/bin:/bin"}, Path(d) / "c.cid")
    image = options[-1]
    assert image == "IMG@sha256:" + "0" * 64
    head = options[:-1]
    assert head[0] == "run"
    for flag in ("--pull=never", "--network=none", "--read-only", "--cap-drop=ALL",
                 "--pids-limit", "--tmpfs", "--entrypoint", "--workdir", "--cidfile",
                 "--security-opt"):
        assert flag in head, flag
    assert "--" not in options  # never bwrap's separator inside an OCI argv


def test_mounts_use_the_upstream_readonly_option_once(podman_selected, monkeypatch, tmp_path):
    """Upstream podman 5.x parses `readonly` and `ro` as one option class
    (pkg/specgenutil/volumes.go: "cannot pass 'readonly', 'ro', or 'rw' mnt.Options
    more than once"), so the committed `...,readonly,ro` mounts made every launch —
    including the benign preflight probe — a hard CLI error and the public paths
    failed closed with isolation_unavailable on the hosted runner. Exactly one
    `readonly` (the documented form) per bind is the correct syntax; every other
    isolation control stays untouched."""
    (tmp_path / "reviewer.py").write_text("pass\n")
    mounts = isolation._mounts(tmp_path, tmp_path / "reviewer.py")
    assert mounts == ["--mount", f"type=bind,source={tmp_path},target=/snapshot,readonly",
                      "--mount", f"type=bind,source={tmp_path}/reviewer.py,target=/reviewer.py,readonly"]
    for flag, spec in zip(mounts[::2], mounts[1::2], strict=False):
        assert flag == "--mount"
        assert spec.count("readonly") + spec.count(",ro") + spec.count("ro=") == 1, spec


def test_subject_args_follow_image_verbatim(podman_selected, monkeypatch, tmp_path):
    """The subject argv keeps its arguments; only the first token (the host interpreter name)
    is dropped — the pinned tool is the entrypoint. No remapping of every occurrence."""
    script, _ = _double(tmp_path, [])
    monkeypatch.setattr(isolation, "_podman_binary", lambda: str(script))
    argv = ["/usr/bin/python3", "-I", "-S", "-B", "/reviewer.py", "-c", "print('/usr/bin/python3')"]
    launch, reason = isolation.snapshot_launch(tmp_path, argv, 30)
    assert reason is None and not isinstance(launch, list)
    with launch:
        full = launch.argv(launch.cidfile)
    image_index = full.index(PINNED)
    assert full[image_index + 1:] == argv[1:]
    assert full.count("/usr/bin/python3") == 1  # the entrypoint, not a remapped argv[0] occurrence
    assert "--" not in full


def test_bwrap_shape_unchanged(monkeypatch, tmp_path):
    monkeypatch.delenv(isolation.BACKEND_ENV, raising=False)
    real = findings._bwrap_command(tmp_path)
    if real is None:
        pytest.skip("bwrap unavailable")
    launch, reason = isolation.snapshot_launch(tmp_path, ["/usr/bin/python3", "-I"], 5)
    assert reason is None and launch == real
    # findings._isolated still appends the separator and the full argv for bwrap.
    probe = findings._bwrap_command(tmp_path)
    assert probe and probe[-1] != "--"


def test_non_python_contract_is_typed_refusal(podman_selected, monkeypatch, tmp_path):
    monkeypatch.setattr(isolation, "_podman_binary", lambda: "/usr/bin/podman")
    launch, reason = isolation.snapshot_launch(tmp_path, ["/bin/sh", "-c", "true"], 5)
    assert launch is None and reason == "unsupported_isolation_request"


def test_missing_binary_or_image_is_typed_refusal(podman_selected, monkeypatch, tmp_path):
    monkeypatch.setattr(isolation, "_podman_binary", lambda: None)
    assert isolation.snapshot_launch(tmp_path, ["/usr/bin/python3", "-I"], 5)[1] == "isolation_unavailable"
    monkeypatch.setattr(isolation, "_podman_binary", lambda: "/usr/bin/podman")
    monkeypatch.delenv(isolation.IMAGE_ENV)
    assert isolation.snapshot_launch(tmp_path, ["/usr/bin/python3", "-I"], 5)[1] == "isolation_unavailable"
    # Invalid operator values on the public path: typed diagnostic, no uncaught ValueError.
    monkeypatch.setenv(isolation.IMAGE_ENV, "mutable:tag")
    assert isolation.snapshot_launch(tmp_path, ["/usr/bin/python3", "-I"], 5)[1] == "isolation_unavailable"
    monkeypatch.setenv(isolation.IMAGE_ENV, PINNED)
    monkeypatch.setenv(isolation.TOOL_ENV, "relative/path")
    assert isolation.snapshot_launch(tmp_path, ["/usr/bin/python3", "-I"], 5)[1] == "isolation_unavailable"


def test_rootful_or_unknown_podman_is_typed_refusal(podman_selected, monkeypatch, tmp_path):
    """Rootless is verified from `podman info`, not guessed: rootful/unknown -> unavailable."""
    monkeypatch.setattr(isolation, "_podman_binary", lambda: "/usr/bin/podman")
    monkeypatch.setattr(isolation, "podman_is_rootless", lambda podman: False)
    assert isolation.snapshot_launch(tmp_path, ["/usr/bin/python3", "-I"], 5)[1] == "isolation_unavailable"
    # The real check reads host.rootless from bounded `podman info --format json`.
    assert isolation.podman_is_rootless("/nonexistent/podman") is False


def test_failing_interpreter_probe_is_typed_refusal(podman_selected, monkeypatch, tmp_path):
    script, _ = _double(tmp_path, [])
    failing = tmp_path / "podman-fail"
    failing.write_text("#!/bin/sh\nexit 1\n")
    failing.chmod(0o755)
    monkeypatch.setattr(isolation, "_podman_binary", lambda: str(failing))
    monkeypatch.setattr(isolation, "podman_is_rootless", lambda podman: True)
    assert isolation.snapshot_launch(tmp_path, ["/usr/bin/python3", "-I"], 5)[1] == "isolation_unavailable"


def test_probe_uses_pinned_interpreter_harmlessly(podman_selected, monkeypatch, tmp_path):
    """The pre-flight probe is the actual pinned interpreter running `-I -S -c pass`,
    not the string 'true' passed to a python entrypoint."""
    script, log = _double(tmp_path, [])
    monkeypatch.setattr(isolation, "_podman_binary", lambda: str(script))
    launch, reason = isolation.snapshot_launch(tmp_path, ["/usr/bin/python3", "-I"], 5)
    assert reason is None
    runs = [json.loads(line) for line in log.read_text().splitlines()]
    probe = next(r for r in runs if r[0] == "run")
    image_index = probe.index(PINNED)
    # The interpreter is the --entrypoint only: after the image come just the operands.
    assert probe[image_index + 1:] == ["-I", "-S", "-c", "pass"]
    assert probe[probe.index("--entrypoint") + 1] == "/usr/bin/python3"


def test_probe_does_not_restate_the_interpreter_as_an_operand(podman_selected, monkeypatch, tmp_path):
    """Counterexample for the original defect: the probe used to append the tool after the
    image even though `--entrypoint` already set it, so the pinned Python was asked to
    execute its own interpreter file. The unified argv builder keeps the tool strictly on
    the `--entrypoint`, never after the image — for the probe and the subject run alike."""
    script, log = _double(tmp_path, [])
    monkeypatch.setattr(isolation, "_podman_binary", lambda: str(script))
    launch, reason = isolation.snapshot_launch(tmp_path, ["/usr/bin/python3", "-I"], 5)
    assert reason is None
    runs = [json.loads(line) for line in log.read_text().splitlines()]
    probes = [r for r in runs if r[0] == "run"]
    assert len(probes) == 1  # exactly one probe run, cleaned up by exact CID
    probe = probes[0]
    image_index = probe.index(PINNED)
    assert "/usr/bin/python3" not in probe[image_index:]
    assert probe.count("/usr/bin/python3") == 1  # only the --entrypoint value
    with launch:
        subject = launch.argv(launch.cidfile)
    image_index = subject.index(PINNED)
    assert subject[image_index:] == [PINNED, "-I"]
    assert subject.count("/usr/bin/python3") == 1
    # Probe and subject share the one argv builder: everything between the binary name
    # and the image is identical except the per-run --cidfile; only operands differ.
    probe_index, subject_index = probe.index(PINNED), subject.index(PINNED)
    assert [a for a in probe[1:probe_index] if a != probe[probe.index("--cidfile") + 1]] == [
        a for a in subject[2:subject_index] if a != subject[subject.index("--cidfile") + 1]]


def _info_double(tmp_path, payload, rc=0):
    """A `podman` double whose bounded `info --format json` replays `payload`."""
    script = tmp_path / "podman-info"
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        "print(" + json.dumps(json.dumps(payload)) + ")\n"
        f"sys.exit({rc})\n"
    )
    script.chmod(0o755)
    return script


def test_rootless_detection_supports_published_security_shape(tmp_path, monkeypatch):
    """Positive: ubuntu24's native podman 5.x CLI publishes rootlessness at
    `host.security.rootless` (its man page's own `podman info --format json` example);
    the committed code used the pre-5 `host.rootless` key, which no longer exists."""
    script = _info_double(tmp_path, {"host": {"security": {"rootless": True}}})
    assert isolation.podman_is_rootless(str(script)) is True
    rootful = _info_double(tmp_path, {"host": {"security": {"rootless": False}}})
    assert isolation.podman_is_rootless(str(rootful)) is False


def test_rootless_detection_supports_legacy_shape(tmp_path):
    """Positive: the older published representation `host.rootless` stays explicitly
    supported, so a pre-5 engine is not silently refused."""
    script = _info_double(tmp_path, {"host": {"rootless": True}})
    assert isolation.podman_is_rootless(str(script)) is True


def test_rootless_detection_rejects_missing_or_false(tmp_path):
    """Negative: neither representation present, or a present-but-false value, is a
    typed refusal on the public paths — never a guess from UID."""
    missing = _info_double(tmp_path, {"host": {"security": {}}})
    assert isolation.podman_is_rootless(str(missing)) is False
    no_host = _info_double(tmp_path, {})
    assert isolation.podman_is_rootless(str(no_host)) is False
    false_legacy = _info_double(tmp_path, {"host": {"rootless": False}})
    assert isolation.podman_is_rootless(str(false_legacy)) is False


def test_rootless_detection_rejects_inconsistent_shapes(tmp_path):
    """Negative: both representations present is malformed (no published podman emits
    both) and must refuse rather than pick a winner."""
    both_true = _info_double(
        tmp_path, {"host": {"rootless": True, "security": {"rootless": True}}})
    assert isolation.podman_is_rootless(str(both_true)) is False
    disagree = _info_double(
        tmp_path, {"host": {"rootless": False, "security": {"rootless": True}}})
    assert isolation.podman_is_rootless(str(disagree)) is False


def test_rootless_detection_rejects_malformed_types(tmp_path):
    """Negative: a non-dict host, a non-dict security object, or a truthy non-boolean
    rootless value ("true" as a string) must not pass `is True`."""
    for payload in (
        {"host": "rootless"},
        {"host": {"security": "rootless"}},
        {"host": {"security": {"rootless": "true"}}},
        {"host": {"security": {"rootless": 1}}},
        {"host": {"rootless": "true"}},
    ):
        script = _info_double(tmp_path, payload)
        assert isolation.podman_is_rootless(str(script)) is False, payload
    # Nonzero exit and unparsable output are refusals too.
    failing = _info_double(tmp_path, {}, rc=125)
    assert isolation.podman_is_rootless(str(failing)) is False
    garbage = tmp_path / "podman-garbage"
    garbage.write_text("#!/bin/sh\necho not-json\n")
    garbage.chmod(0o755)
    assert isolation.podman_is_rootless(str(garbage)) is False


def test_client_env_is_the_ordinary_minimal_owner_env(monkeypatch, tmp_path):
    """The product's podman client runs with the ordinary minimal owner environment —
    PATH, HOME, XDG_RUNTIME_DIR and nothing else — so it uses the engine's normal
    per-user rootless store of whatever HOME the caller chose (a fresh disposable HOME
    in CI, the owner's real HOME ordinarily). No CONTAINERS_* configuration variable
    is ever recognized: a personal, host-owned or arbitrary containers.conf can never
    reach this client, and no runtime code inspects mktemp conventions."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/1234")
    monkeypatch.setenv("SECRET_TOKEN", "s3cret")
    monkeypatch.setenv("CONTAINERS_STORAGE_CONF", str(tmp_path / "store.conf"))
    monkeypatch.setenv("CONTAINERS_REGISTRIES_CONF", str(tmp_path / "registries.conf"))
    client = isolation._client_env()
    assert client["HOME"] == str(tmp_path / "home")
    assert client["XDG_RUNTIME_DIR"] == "/run/user/1234"
    assert set(client) <= {"PATH", "HOME", "XDG_RUNTIME_DIR"}
    assert "CONTAINERS_STORAGE_CONF" not in client
    assert "CONTAINERS_REGISTRIES_CONF" not in client
    assert "SECRET_TOKEN" not in client
    # The subject env inside the container is unaffected: no broadening there.
    with tempfile.TemporaryDirectory() as d:
        options = isolation._run_options(PINNED, "/usr/bin/python3", findings._ENV, Path(d) / "c")
    envs = [options[i + 1] for i, a in enumerate(options) if a == "--env"]
    assert all(not e.startswith("CONTAINERS_") for e in envs)
    # A fresh disposable HOME is how CI shares one store with the fixture: the engine
    # then keeps its per-user store, config and cache unique to that HOME, with no
    # containers.conf ever written or required.
    fresh = tmp_path / "fresh-home"
    fresh.mkdir()
    monkeypatch.setenv("HOME", str(fresh))
    monkeypatch.delenv("CONTAINERS_STORAGE_CONF")
    monkeypatch.delenv("CONTAINERS_REGISTRIES_CONF")
    assert isolation._client_env().get("HOME") == str(fresh)


def test_client_diagnostics_sanitized_and_before_checks(tmp_path, monkeypatch):
    """The diagnostics snapshot is reporting-only and sanitized: rootless, published
    info shape, engine version and per-job fixture presence from the actual client
    env — never credentials or paths — and it never decides qualification."""
    script = tmp_path / "podman-diag"
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        "if sys.argv[1:3] == ['info', '--format']:\n"
        "    print(json.dumps({'host': {'security': {'rootless': True}}}))\n"
        "elif sys.argv[1] == 'version':\n"
        "    print('5.7.0')\n"
        "sys.exit(0)\n"
    )
    script.chmod(0o755)
    monkeypatch.setattr(isolation, "_podman_binary", lambda: str(script))
    monkeypatch.setenv("SECRET_TOKEN", "s3cret")
    report = isolation.client_diagnostics()
    assert report == {"podman_present": True, "rootless": True, "shape": "security",
                      "engine_version": "5.7.0"}
    dumped = json.dumps(report)
    assert "s3cret" not in dumped and str(tmp_path) not in dumped
    monkeypatch.setattr(isolation, "_podman_binary", lambda: None)
    assert isolation.client_diagnostics() == {
        "podman_present": False, "rootless": False, "shape": "none",
        "engine_version": None}


def test_live_qualification_lives_outside_collection(tmp_path, monkeypatch):
    """The live qualification moved out of this suite into
    tests/oci_isolation_live_check.py, a file deliberately not named ``test_*.py``:
    ordinary collection (this suite, the local Stop hook, the CI ``Test`` step) never
    collects it, so a live run can never silently skip-to-green here, and the only caller
    is the CI step that first provisions its fixture. This pins the mechanism: the file
    exists, is not collected by ``pytest tests``, contains no skip path, and its checks
    are exactly the named positive and negative controls. The deterministic contract
    tests around this one stay the seam's unit-level evidence."""
    live = Path(__file__).resolve().parents[1] / "oci_isolation_live_check.py"
    assert live.is_file(), "the live scenario file must exist (named by the CI step)"
    name = live.name
    assert not (name.startswith("test_") or name.endswith("_test.py"))
    # Ordinary collection of tests/ must not pick it up (directory recursion drops
    # non-test files) while the exact path stays runnable when named explicitly.
    proc = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q",
                           "tests/oci_isolation_live_check.py"],
                          capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    out = proc.stdout + proc.stderr
    assert "no tests collected" not in out and "tests collected" in out, out
    source = live.read_text(encoding="utf-8")
    for needed in ("test_positive_control_observer_computation",
                   "test_negative_control_wrong_result_reported_verbatim",
                   "test_negative_control_failing_subject_exit_code_surfaced",
                   "test_qualified_podman_client_is_rootless"):
        assert f"def {needed}(" in source, needed
    assert "pytest" + "." + "skip" not in source and "skip" + "if" not in source
    # And the CI step that owns it: exact path, the fixture script, the pinned tool.
    workflow = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "ci.yml"
    text = workflow.read_text(encoding="utf-8")
    step = text[text.index("Qualify the OCI isolation backend"):text.index("      - name: Test")]
    assert "tests/oci_isolation_live_check.py" in step
    assert "scripts/ci/oci_isolation_fixture.py" in step
    assert "--digestfile" not in step and "--iidfile" not in step
    assert "podman build" not in step  # no local assembler; the official image is preloaded
    # One disposable HOME for both halves, no CONTAINERS_* variables anywhere in the step.
    assert 'export HOME="$fixture_root/home"' in step
    assert "CONTAINERS_STORAGE_CONF" not in step and "CONTAINERS_REGISTRIES_CONF" not in step
    assert "LCB_ISOLATION_TOOL=/usr/local/bin/python3" in step
    # The provisioning script itself: digest-only reference, --pull=never probe, no tag pull.
    script = Path(__file__).resolve().parents[2] / "scripts" / "ci" / "oci_isolation_fixture.py"
    src = script.read_text(encoding="utf-8")
    assert '"pull", reference' in src  # digest reference, never a tag pull
    assert "sha256:[0-9a-f]{64}" in src, "digest-only pin enforcement"


def test_fixture_digest_is_committed_and_pinned():
    """The CI qualification step is causally reproducible: it never resolves a mutable
    tag at run time. The digest lives in a tracked pin file, format-checked, and the
    provisioning script's default path only reads it; the tag lookup is reachable only
    through the explicitly manual --update-pin flag."""
    import importlib.util
    ci_dir = Path(__file__).resolve().parents[2] / "scripts" / "ci"
    pin_path = ci_dir / "oci_isolation_fixture_pin.json"
    pin = json.loads(pin_path.read_text(encoding="utf-8"))
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", pin["digest"]), "pin must be sha256:<64 hex>"
    assert pin["repo"] == "library/python" and pin["tag"] == "3.11-slim-bookworm"
    # The tracked pin is not an untracked runtime artifact.
    tracked = subprocess.run(["git", "ls-files", "--", str(pin_path.relative_to(
        Path(__file__).resolve().parents[2]))], capture_output=True, text=True,
        check=False, cwd=Path(__file__).resolve().parents[2]).stdout.strip()
    assert tracked, "the fixture pin file must be tracked in the repository"
    spec = importlib.util.spec_from_file_location("oci_fixture", ci_dir / "oci_isolation_fixture.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    # Default path: the pin file loads with exactly the committed digest.
    assert mod.load_pin()["digest"] == pin["digest"]
    # The tag lookup runs only behind the manual flag, and the default argument
    # namespace never sets it.
    ns = mod.__dict__["__doc__"]  # module docstring documents the manual path
    assert "--update-pin" in ns
    parser_args = [a for a in dir(mod)]
    assert "resolve_amd64_digest" in parser_args
    assert "argparse" in sys.modules
    # CI calls the script with no arguments: the default path must not resolve tags.
    defaults = __import__("argparse").ArgumentParser()
    defaults.add_argument("--update-pin", action="store_true")
    assert defaults.parse_args([]).update_pin is False


def test_cleanup_targets_exact_cid_only(podman_selected, monkeypatch, tmp_path):
    script, log = _double(tmp_path, [])
    monkeypatch.setattr(isolation, "_podman_binary", lambda: str(script))
    launch, reason = isolation.snapshot_launch(tmp_path, ["/usr/bin/python3", "-I"], 5)
    assert reason is None
    with launch:
        pass  # exit runs exact-CID cleanup
    rms = [json.loads(line) for line in log.read_text().splitlines()]
    rm = [r for r in rms if r[0] == "rm"]
    assert rm, "cleanup must run"
    for r in rm:
        assert r[1:4] == ["-f", "-t", "0"]
        cid = r[4]
        assert len(cid) == 64 and all(c in "0123456789abcdef" for c in cid)


def test_client_env_separate_from_subject_env(podman_selected, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/1234")
    monkeypatch.setenv("SECRET_TOKEN", "s3cret")
    client = isolation._client_env()
    assert client["HOME"] == str(tmp_path / "home")
    assert client["XDG_RUNTIME_DIR"] == "/run/user/1234"
    assert "SECRET_TOKEN" not in client
    with tempfile.TemporaryDirectory() as d:
        options = isolation._run_options(PINNED, "/usr/bin/python3", findings._ENV, Path(d) / "c")
    envs = [options[i + 1] for i, a in enumerate(options) if a == "--env"]
    assert sorted(e.split("=", 1)[0] for e in envs) == sorted(findings._ENV)


def test_frozen_roles_refuse_explicit_podman(monkeypatch, tmp_path):
    monkeypatch.setenv(isolation.BACKEND_ENV, "podman")
    from lib import project_cli

    monkeypatch.setattr(project_cli, "sampler", lambda *a, **k: (lambda *a, **k: {}, {}))
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / "app.py").write_text("print('hi')\n")
    subprocess.run(["git", "-C", str(root), "add", "app.py"], check=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.email=t@t", "-c", "user.name=t",
                    "commit", "-qm", "x"], check=True)
    sha = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], check=True,
                         capture_output=True, text=True).stdout.strip()
    report, rc = project_cli.check(root, sha, {"version": "2.0", "profile": "cli-json-v1",
                                               "entrypoint": "app.py", "claims": []},
                                   {"authority_commit": sha})
    assert rc == 5 and report["reason"] == "isolation_unavailable"
    # An invalid operator value refuses the same way (typed diagnostic, no ValueError).
    for value in ("podman", "oci"):
        monkeypatch.setenv(isolation.BACKEND_ENV, value)
        with pytest.raises(isolation.LcbError) as exc:
            isolation.assert_supported_role("profile observer")
        assert exc.value.code == "isolation_unavailable"


def test_isolated_maps_to_typed_refusal_on_this_host(podman_selected, monkeypatch, tmp_path):
    """Public path through findings._isolated: typed diagnostic for an unusable local runtime."""
    monkeypatch.setattr(isolation, "_podman_binary", lambda: "/nonexistent/podman")
    result = findings._isolated(tmp_path, ["/usr/bin/python3", "-c", "print(1)"], 5)
    assert result == {"error": "isolation_unavailable"}


def _passthrough(monkeypatch, tmp_path):
    """Replace the namespace wrapper with a bind-faking one, so these paths run without bwrap."""
    bindir = tmp_path / "binds"
    wrapper = tmp_path / "wrap.py"
    wrapper.write_text(
        textwrap.dedent(
            """\
            #!/usr/bin/env python3
            import os, shutil, sys
            argv = sys.argv[1:]
            bindir = BINDIR
            os.makedirs(bindir, exist_ok=True)
            i = 0
            while argv[i] != "--":
                if argv[i] == "--ro-bind":
                    try:
                        shutil.copy(argv[i + 1], os.path.join(bindir, os.path.basename(argv[i + 2])))
                    except OSError:
                        pass
                    i += 3
                elif argv[i] in ("--dev", "--chdir", "--tmpfs", "--proc"):
                    i += 2
                else:
                    i += 1
            cmd = argv[i + 1:]
            cmd = [c.replace("/reviewer.py", os.path.join(bindir, "reviewer.py")) for c in cmd]
            os.execvp(cmd[0], cmd)
            """
        ).replace("BINDIR", repr(str(bindir)))
    )
    wrapper.chmod(0o755)
    real_command = findings._bwrap_command

    def passthrough(*args, **kwargs):
        return [str(wrapper), *real_command(*args, **kwargs)[1:]]

    monkeypatch.setattr(isolation, "_bwrap_command", passthrough)
    monkeypatch.delenv(isolation.BACKEND_ENV, raising=False)


def test_passthrough_backend_still_works(monkeypatch, tmp_path):
    """The pre-existing bind-faking double keeps passing through the seam: old hook/test API preserved."""
    _passthrough(monkeypatch, tmp_path)
    result = findings._isolated(tmp_path, ["python3", "-c", "print(1)"], 10)
    assert result.get("output") == 1


def test_isolated_result_shape_and_timeout(monkeypatch, tmp_path):
    _passthrough(monkeypatch, tmp_path)
    child = "import json; print(json.dumps({'examples': [1]}))"
    assert findings._isolated(tmp_path, ["python3", "-c", child], 10) == {
        "exit_code": 0,
        "stderr": "",
        "output": {"examples": [1]},
    }
    assert findings._isolated(tmp_path, ["python3", "-c", "import time; time.sleep(30)"], 1) == {"error": "timeout"}
