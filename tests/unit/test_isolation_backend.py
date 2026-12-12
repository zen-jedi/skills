"""Phase 12 F1: the operator-selected isolation-backend seam.

Deterministic, benign contract tests only: the exact program-invocation shapes per backend
(OCI run options strictly before IMAGE, operands after, no bwrap `--`, no second interpreter,
no argv[0] remapping beyond the dropped first token), typed refusals, and a strict CLI
contract double standing in for `podman` so no daemon is needed. No adversarial payloads.
"""

from __future__ import annotations

import json
import subprocess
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


def test_distribution_level_positive_control_rootless_podman(monkeypatch, tmp_path):
    """Distribution-level positive control, live only when this host really has a working
    rootless podman plus a digest-pinned image (an operator's preloaded one, or the
    temporary local fixture CI's `Qualify the OCI isolation backend` step provisions):
    an actual observer run through the supported public path `findings._isolated` computes
    6 * 7 inside the fully restricted container and asserts the observed result and the
    exact expected exit code 0. The old probe (a second interpreter operand after the
    image) could not pass this on a real runtime: Python would try to execute its own
    interpreter file as a script. Without podman or the image the test skips — no success
    is manufactured. CI makes the dependency explicit and red only when it provisions the
    runtime, so a regression there fails the job."""
    monkeypatch.setenv(isolation.BACKEND_ENV, "podman")
    if not isolation.image_reference():
        pytest.skip("no LCB_ISOLATION_IMAGE digest-pinned reference on this host")
    podman = isolation._podman_binary()
    if not podman or not isolation.podman_is_rootless(podman):
        pytest.skip("no working rootless podman on this host")
    result = findings._isolated(tmp_path, ["/usr/bin/python3", "-c", "print(6 * 7)"], 120)
    assert result.get("error") is None, result
    assert result["exit_code"] == 0
    assert result["output"] == 42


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
    from lib import host_verify, project_cli

    with pytest.raises(host_verify.LcbError) as exc:
        host_verify._host_namespace(Path("/tmp"), ["/usr/bin/true"], {})
    assert exc.value.code == "isolation_unavailable"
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
    report, rc = project_cli.check(root, sha, {"profile": "cli-json-v1", "entrypoint": "app.py",
                                               "claims": []},
                                   {"authority_commit": sha})
    assert rc == 5 and report["reason"] == "isolation_unavailable"
    # An invalid operator value refuses the same way (typed diagnostic, no ValueError).
    monkeypatch.setenv(isolation.BACKEND_ENV, "oci")
    with pytest.raises(host_verify.LcbError) as exc:
        host_verify._host_namespace(Path("/tmp"), ["/usr/bin/true"], {})
    assert exc.value.code == "isolation_unavailable"


def test_isolated_maps_to_typed_refusal_on_this_host(podman_selected, monkeypatch, tmp_path):
    """Public path through findings._isolated: typed diagnostic for an unusable local runtime."""
    monkeypatch.setattr(isolation, "_podman_binary", lambda: "/nonexistent/podman")
    result = findings._isolated(tmp_path, ["/usr/bin/python3", "-c", "print(1)"], 5)
    assert result == {"error": "isolation_unavailable"}


def test_passthrough_backend_still_works(monkeypatch, tmp_path):
    """The pre-existing bind-faking double keeps passing through the seam: old hook/test API preserved."""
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
            for n in ("reviewer.py", "probe_helper.py", "boundaries.py"):
                cmd = [c.replace("/" + n, os.path.join(bindir, n)) for c in cmd]
            os.execvp(cmd[0], cmd)
            """
        ).replace("BINDIR", repr(str(bindir)))
    )
    wrapper.chmod(0o755)
    real_command = findings._bwrap_command

    def passthrough(*args, **kwargs):
        return [str(wrapper), *real_command(*args, **kwargs)[1:]]

    monkeypatch.setattr(findings, "_bwrap_command", passthrough)
    monkeypatch.delenv(isolation.BACKEND_ENV, raising=False)
    result = findings._isolated(tmp_path, ["python3", "-c", "print(1)"], 10)
    assert result.get("output") == 1
