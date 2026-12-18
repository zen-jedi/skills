"""P13.U4: CI has one supported way to install the change's own package.

`installer_problem` decides whether a `ci_commands` entry is an installer entry (a bare `pip`/`pip3`
with `install`/`download`/`wheel`, `<python> [opts] -m pip` with one of them, or `uv pip install`,
`uv pip sync`, `uv sync`, `uv add`) and, if it is, whether it is the supported self-install
`<python> -I -m pip install --no-deps --no-index --no-build-isolation [-e] <dir in the checkout>`.
These tests pin the shape logic directly (nothing is installed); the end-to-end refusal and the
supported entry running in order are pinned by `tests/acceptance/phase13/test_u4_ci_self_install.py`.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import jsonschema

from conftest import git_run, init_git_repo
from lib.ci_install import ci_install_violations, installer_problem

ROOT = Path("/checkout")
LCB = Path(__file__).resolve().parents[2] / "scripts" / "lcb.py"
ISOLATED = ["--no-deps", "--no-index", "--no-build-isolation"]
SUPPORTED = ["python", "-I", "-m", "pip", "install", *ISOLATED, "-e", "."]
NEXT = (
    "Next: a human replaces it in a reviewed commit with `<python> -I -m pip install --no-deps "
    "--no-index --no-build-isolation -e .` and lists the dependencies in requirements-dev.txt at the base."
)


def _problem(argv: list[str]) -> dict | None:
    return installer_problem(list(argv), ROOT)


def _reason(argv: list[str]) -> str | None:
    problem = _problem(argv)
    return None if problem is None else problem["reason"]


# --- the supported self-install entry -------------------------------------------------------------------


def test_the_supported_self_install_shapes_are_accepted() -> None:
    """`-e`/`--editable` (or neither), quiet flags, `--no-input`, and `.`/`./pkg`/`pkg` targets."""
    for tail in (
        ["-e", "."],
        ["."],
        ["-q", "--editable", "./pkg"],
        ["pkg"],
        ["--disable-pip-version-check", "--no-input", "."],
        ["-v", "-q", "."],  # verbosity and quiet, each at most once
        ["--no-cache-dir", "-e", "pkg/sub"],
    ):
        assert _problem(["python", "-I", "-m", "pip", "install", *ISOLATED, *tail]) is None, tail


def test_any_python_executable_basename_is_accepted() -> None:
    """`python`, `python3`, `python3.12`, `pythonw.exe` and absolute paths to one."""
    for exe in ("python", "python3", "python3.12", "pythonw.exe", "/usr/bin/python3.12", "/venv/bin/python"):
        assert _problem([exe, "-I", "-m", "pip", "install", *ISOLATED, "."]) is None, exe


def test_interpreter_options_before_m_are_parsed_like_junit_parses_them() -> None:
    """`-W`, `-X` and `--check-hash-based-pycs` take a value; other clusters are flags; `-mpip` is bundled."""
    for prefix in (["-W", "d"], ["-X", "dev"], ["--check-hash-based-pycs", "always"], ["-u"], ["-Bq"]):
        assert _problem(["python", *prefix, "-I", "-m", "pip", "install", *ISOLATED, "."]) is None, prefix
    assert _problem(["python", "-I", "-mpip", "install", *ISOLATED, "."]) is None


def test_minus_p_does_not_replace_minus_i() -> None:
    """Safe-path mode alone does not select isolated mode."""
    assert _reason(["python", "-P", "-m", "pip", "install", *ISOLATED, "."]) == "not_isolated_mode"


def test_a_supported_target_may_not_exist() -> None:
    """Whether the directory exists is not checked: pip then fails the entry."""
    assert _problem(["python", "-I", "-m", "pip", "install", *ISOLATED, "no/such/dir"]) is None


# --- what makes an installer entry ----------------------------------------------------------------------


def test_installer_entries_are_recognized_by_shape() -> None:
    """Bare pip executables, `<python> -m pip` and the four uv shapes; `pip download`/`wheel` too."""
    for argv in (
        ["pip", "install", "."],
        ["pip3", "install", "."],
        ["pip3.12", "wheel", "."],
        ["/usr/bin/pip", "download", "."],
        ["python", "-m", "pip", "install", "."],
        ["python3", "-I", "-m", "pip", "wheel", "."],
        ["python", "-mpip", "install", "."],
        ["uv", "pip", "install", "."],
        ["uv", "pip", "sync", "file"],
        ["uv", "sync"],
        ["uv", "add", "pkg"],
    ):
        assert _problem(list(argv)) is not None, argv


def test_non_installer_entries_are_untouched() -> None:
    """`pip --version`/`list`/`check`, pytest, unittest and `uv run` (owner decision 5) run as today."""
    for argv in (
        ["pip", "--version"],
        ["pip", "list"],
        ["pip", "check"],
        ["pip3.12", "--version"],
        ["uv", "pip", "list"],
        ["uv", "run", "pytest", "-q", "tests"],
        ["uv", "run", "-m", "pytest", "tests"],
        ["uv", "tool", "run", "pytest"],
        ["uvx", "pytest"],
        ["python", "-m", "pip", "--version"],
        ["python", "-m", "pytest", "-q", "tests"],
        ["python", "-m", "unittest", "discover"],
        ["pytest", "-q", "tests"],
        ["make", "test"],
        ["sh", "-c", "pip install -e ."],
    ):
        assert _problem(list(argv)) is None, argv


# --- refusals -------------------------------------------------------------------------------------------


def test_a_missing_flag_is_reported_with_it() -> None:
    """Each of the three flags missing names it in `missing_flags`."""
    for flag in ISOLATED:
        argv = ["python", "-I", "-m", "pip", "install", *[f for f in ISOLATED if f != flag], "-e", "."]
        problem = _problem(argv)
        assert problem is not None and problem["reason"] == "missing_flags", argv
        assert problem["missing_flags"] == [flag], problem


def test_missing_isolated_mode_is_its_own_reason() -> None:
    """Without `-I` the flags do not matter: a repo-root `pip/` module would be imported."""
    assert _reason(["python", "-m", "pip", "install", *ISOLATED, "-e", "."]) == "not_isolated_mode"


def test_a_bare_pip_or_uv_entry_is_never_isolated() -> None:
    """A bare pip executable and every uv shape have no `-I -m pip` form to check."""
    for argv in (
        ["pip", "install", *ISOLATED, "-e", "."],
        ["pip3.12", "install", *ISOLATED, "."],
        ["uv", "pip", "install", *ISOLATED, "-e", "."],
        ["uv", "sync"],
        ["uv", "add", "pkg"],
        ["uv", "run", "pip", "install", *ISOLATED, "-e", "."],
    ):
        assert _reason(list(argv)) == "not_isolated_mode", argv


def test_pip_download_and_wheel_are_not_the_self_install() -> None:
    assert _reason(["python", "-I", "-m", "pip", "download", *ISOLATED, "."]) == "not_pip"
    assert _reason(["python", "-I", "-m", "pip", "wheel", *ISOLATED, "."]) == "not_pip"


def test_options_outside_the_allowed_set_are_refused() -> None:
    """`-r`, `-c`, `--find-links`, `--index-url`, `--target`, `--user`, `--config-settings`, `--`, ..."""
    for extra in (
        ["-r", "requirements-dev.txt"],
        ["-c", "constraints.txt"],
        ["--find-links", "wheels"],
        ["-f", "wheels"],
        ["-i", "https://example.invalid/simple"],
        ["--index-url", "https://example.invalid/simple"],
        ["--extra-index-url", "https://example.invalid/simple"],
        ["--pre"],
        ["--target", "elsewhere"],
        ["--prefix", "elsewhere"],
        ["--root", "elsewhere"],
        ["--user"],
        ["--config-settings", "x=1"],
        ["--", "."],
        ["--requirement", "requirements-dev.txt"],
        ["--constraint", "constraints.txt"],
        ["--no-python-version-warning"],  # a real pip option outside the allowed set
    ):
        argv = ["python", "-I", "-m", "pip", "install", *ISOLATED, *extra]
        assert _reason(argv) == "option_not_allowed", extra


def test_an_allowed_extra_option_is_refused_the_second_time() -> None:
    argv = ["python", "-I", "-m", "pip", "install", *ISOLATED, "-e", ".", "--editable", "."]
    assert _reason(argv) == "option_not_allowed"


def test_targets_outside_the_checkout_are_refused() -> None:
    for target in ("../sibling", "..", "pkg/../..", "/opt/elsewhere", "C:\\elsewhere"):
        assert _reason(["python", "-I", "-m", "pip", "install", *ISOLATED, target]) == "target_not_in_checkout", target


def test_targets_that_are_not_a_directory_in_the_checkout_are_refused() -> None:
    for target in ("demo-pkg==1.0", ".[test]", "pkg[test]", "pkg@1.0", "file:pkg", "pkg @ file:pkg",
                   "https://example.invalid/x.whl", "pkg-1.0.tar.gz/", "./", "pkg/", ""):
        assert _reason(["python", "-I", "-m", "pip", "install", *ISOLATED, target]) == "not_a_directory_target", target


def test_exactly_one_target_is_required() -> None:
    assert _reason(["python", "-I", "-m", "pip", "install", *ISOLATED]) == "not_a_directory_target"
    assert _reason(["python", "-I", "-m", "pip", "install", *ISOLATED, ".", "pkg"]) == "not_a_directory_target"


def test_the_violation_names_the_entry_and_the_next_step() -> None:
    argv = ["python", "-m", "pip", "install", "-e", "."]
    problem = _problem(argv)
    assert problem is not None
    assert problem["code"] == "ci_install_not_isolated"
    assert problem["path"] is None
    assert problem["cmd"] == argv
    assert problem["reason"] == "not_isolated_mode"
    assert problem["missing_flags"] == []
    assert " ".join(argv) in problem["message"]
    assert problem["message"].endswith(NEXT)


def test_every_offending_entry_is_reported_in_policy_order() -> None:
    """One violation per offending entry, in policy order; supported and non-installer entries are absent."""
    policy = {"ci_commands": [
        ["python", "-m", "pip", "install", "-e", "."],
        ["python", "-m", "pytest", "-q", "tests"],
        ["python", "-I", "-m", "pip", "install", *ISOLATED, "-e", "."],
        ["pip", "install", "-r", "requirements-dev.txt"],
    ]}
    violations = ci_install_violations(policy, ROOT)
    assert [v["cmd"] for v in violations] == [policy["ci_commands"][0], policy["ci_commands"][3]], violations
    assert [v["reason"] for v in violations] == ["not_isolated_mode", "not_isolated_mode"]


def test_a_policy_without_an_installer_entry_reports_nothing() -> None:
    policy = {"ci_commands": [["python", "-m", "pytest", "-q", "tests"], ["pip", "list"]]}
    assert ci_install_violations(policy, ROOT) == []


def test_pip_general_options_precede_the_subcommand() -> None:
    """The installer decision is pip's first non-option argument, so pip's general
    options (including the value-taking ones) may come between the executable and `install`; an
    abbreviated (`--prox`, `--tim`) or unknown option fails closed: the entry is an installer."""
    for argv in (
        ["pip", "-q", "install", "-r", "requirements-dev.txt"],
        ["pip", "--disable-pip-version-check", "install", "x"],
        ["pip", "--log", "/x", "install", "y"],
        ["pip", "--log=/x", "install", "y"],
        ["pip", "--proxy", "p", "--timeout", "5", "install", "x"],
        ["pip", "--prox", "http://x", "install", "r"],
        ["python", "-m", "pip", "--no-input", "install", "x"],
        ["python", "-m", "pip", "--tim", "5", "install", "x"],
        ["pip", "--local-log", "/x", "install", "y"],
    ):
        assert _reason(argv) == "not_isolated_mode", argv


def test_uv_global_options_precede_the_subcommand() -> None:
    """uv's global options (as junit skips them) may come before `pip`/`sync`/
    `add` and between `uv pip` and its subcommand; an unknown option before the subcommand fails
    closed: the entry is an installer whenever an installer subcommand appears in it."""
    for argv in (
        ["uv", "-q", "sync"],
        ["uv", "--directory", ".", "sync"],
        ["uv", "--quiet", "pip", "install", "-e", "."],
        ["uv", "--project", ".", "add", "x"],
        ["uv", "--directory", "/x", "pip", "sync", "file"],
        ["uv", "--cache-dir", "pip", "pip", "install", "r"],
        ["uv", "pip", "--cache-dir", "c", "install", "r"],
        ["uv", "pip", "--color", "always", "install", "x"],
        ["uv", "--newopt", "sync"],
        ["uv", "--newopt", "pip", "add", "x"],  # pip may be an option value
        ["uv", "--newopt", "pip", "install", "r"],
        ["uv", "pip", "--newopt", "install", "r"],
    ):
        assert _problem(list(argv)) is not None, argv


def test_uv_run_module_mode_pip_is_an_installer_entry() -> None:
    """`uv run -m pip install ...` is `<python> -m pip` started by uv, never with `-I`."""
    assert _reason(["uv", "run", "-m", "pip", "install", "-e", "."]) == "not_isolated_mode"
    assert _reason(["uv", "run", "-m", "pip", "--no-input", "install", "-e", "."]) == "not_isolated_mode"


def test_interpreter_clusters_are_parsed_like_cpython() -> None:
    """In `-abc...` only `I` sets isolated mode; `c`, `m`, `W` and `X` take the rest
    of the token (or the next token) as their value, so a capital `I` inside a value is not `-I`."""
    for argv in (
        ["python", "-Im", "pip", "install", *ISOLATED, "."],
        ["python", "-Impip", "install", *ISOLATED, "."],
        ["python", "-Wignore::ImportWarning", "-I", "-m", "pip", "install", *ISOLATED, "."],
        ["python", "-X", "importtime", "-I", "-m", "pip", "install", *ISOLATED, "."],
        ["python", "-W", "x", "-I", "-m", "pip", "install", *ISOLATED, "."],
        ["python", "--check-hash-based-pycs", "always", "-I", "-m", "pip", "install", *ISOLATED, "."],
    ):
        assert _problem(list(argv)) is None, argv
    for argv in (
        ["python", "-Xfoo=I", "-m", "pip", "install", *ISOLATED, "."],
        ["python", "-m", "pip", "install", *ISOLATED, "."],
    ):
        assert _reason(argv) == "not_isolated_mode", argv


def test_the_skipped_marker_only_appears_when_an_entry_was_actually_refused(tmp_path: Path) -> None:
    policy = {
        "schema_version": "1.0", "verify_commands": [[sys.executable, "-m", "pytest"]],
        "ci_commands": [], "locked_tests": ["tests/test_x.py::test_x"], "protected_paths": [], "approvers": [],
    }
    work = init_git_repo(tmp_path / "repo", files={
        ".lcb-policy.json": json.dumps(policy), "tests/test_x.py": "def test_x(): assert True\n",
    })
    base = git_run(work, "rev-parse", "HEAD").stdout.strip()
    git_run(work, "commit", "--allow-empty", "-qm", "change")
    proc = subprocess.run(
        [sys.executable, str(LCB), "--repo", str(work), "guard", "--mode", "ci", "--base-ref", base, "--run-verify"],
        cwd=work, env={**os.environ, "HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1"},
        capture_output=True, text=True, timeout=90,
    )
    assert proc.returncode == 3, proc.stdout + proc.stderr
    out = json.loads(proc.stdout)
    assert out.get("policy_ref") == base
    assert out["ci_commands"] == []
    assert out["tests_executed"] == 0
    assert any(v["code"] == "locked_tests_not_run" for v in out["violations"])


def test_bundled_clusters_name_pip_and_isolation() -> None:
    """`-Im pip`, `-Em pip` and `-Impip` are bundled clusters; the module name is the rest
    of the token after `m`, else the next token. Every supported shape is also detected as an entry."""
    for argv, isolated in (
        (["python", "-Im", "pip", "install", *ISOLATED, "."], True),
        (["python", "-Impip", "install", *ISOLATED, "."], True),
        (["python", "-I", "-mpip", "install", *ISOLATED, "."], True),
        (["python", "-Em", "pip", "install", *ISOLATED, "."], False),
        (["python", "-m", "pip", "install", *ISOLATED, "."], False),
    ):
        assert _reason(argv) == (None if isolated else "not_isolated_mode"), argv
        assert _problem([x for x in argv if x != "--no-deps"]) is not None, argv
    assert _reason(["python", "-Em", "pip", "install", "requests"]) == "not_isolated_mode"
    assert _problem(["python", "-Em", "pip", "install", "requests"]) is not None
    assert _reason(["python", "-I", "-m", "pip.__main__", "install", *ISOLATED, "."]) is None
    assert _reason(["python", "-m", "pip.__main__", "install", "x"]) == "not_isolated_mode"


def test_a_cluster_value_in_the_next_token_hides_nothing() -> None:
    """A cluster ending in `W`/`X` takes the next token as its value, so `-m pip` after it
    is still found (the old code used junit's pytest walker, which stops there)."""
    assert _reason(["python", "-EW", "ignore", "-m", "pip", "install", "x"]) == "not_isolated_mode"
    assert _reason(["python", "-bX", "dev", "-m", "pip", "install", "x"]) == "not_isolated_mode"
    assert _problem(["python", "-EW", "ignore", "-I", "-m", "pip", "install", *ISOLATED, "."]) is None
    assert _problem(["python", "-bX", "dev", "-I", "-m", "pip", "install", *ISOLATED, "."]) is None


def test_interpreter_walk_never_loops() -> None:
    """`python --version`, `--help` and a bare `--check-hash-based-pycs`/`-W` must return
    (None), not hang: every path in the walker advances or returns. Pinned with a timeout."""
    import signal

    def _handler(signum, frame):  # pragma: no cover - only on hang
        raise TimeoutError("the interpreter walker loops")

    old = signal.signal(signal.SIGALRM, _handler)
    try:
        signal.alarm(10)
        for argv in (
            ["python3", "--version"],
            ["python", "--help"],
            ["python", "--check-hash-based-pycs"],
            ["python", "-W"],
            ["python", "--check-hash-based-pycs=always", "-m", "pytest"],
            ["python3", "--check-hash-based-pycs=never", "run.py"],
            ["uv", "run", "python", "--check-hash-based-pycs=always", "-m", "pytest"],
            ["uv", "run", "python3", "--check-hash-based-pycs=never", "run.py"],
        ):
            assert _problem(list(argv)) is None, argv
        signal.alarm(0)
    finally:
        signal.signal(signal.SIGALRM, old)
        signal.alarm(0)


def test_install_must_follow_the_pip_module_token() -> None:
    """The spec says exactly `<python> -I -m pip install ...`; a pip general option between
    the pip module token and `install` is not the supported shape (`--python` re-runs pip under a
    binary from the change), and neither is an unknown option there."""
    for argv in (
        ["python", "-I", "-m", "pip", "--python", "./tool", "install", *ISOLATED, "."],
        ["python", "-I", "-m", "pip", "--no-input", "install", *ISOLATED, "."],
        ["python", "-I", "-m", "pip", "--log", "/x", "install", *ISOLATED, "."],
        ["python", "-I", "-m", "pip", "--newopt", "install", *ISOLATED, "."],
    ):
        assert _reason(argv) == "option_not_allowed", argv


def test_a_dash_inside_a_short_cluster_starts_a_long_option() -> None:
    """Both forms of -m work after the long option consumes exactly one value."""
    for module in (["-m", "pip"], ["-mpip"], ["-Bmpip"], ["-mpip.__main__"]):
        for opts, reason in (
            (["-B-check-hash-based-pycs", "default"], "not_isolated_mode"),
            (["-IB-check-hash-based-pycs", "default"], "missing_flags"),
            (["-I", "-B-check-hash-based-pycs", "default"], "missing_flags"),
        ):
            argv = ["python", *opts, *module, "install", "requests"]
            assert _reason(argv) == reason, argv
    assert _problem(["python", "-IB-check-hash-based-pycs", "default", "-mpip", "install", *ISOLATED, "."]) is None
    for tail in (["-m", "pytest"], ["run.py"], ["-c", "pass", "-mpip", "install", "x"]):
        assert _problem(["python", "-B-check-hash-based-pycs", "default", *tail]) is None
    # These long option names cause CPython to exit before it ever reads -m.
    for bad in ("-I-B-check-hash-based-pycs", "--check-hash-based-pycs=always", "-B-unknown"):
        assert _problem(["python", bad, "default", "-mpip", "install", "x"]) is None


def test_option_values_and_non_install_subcommands_are_not_installers() -> None:
    for args in (["pip", "-q", "show", "wheel"], ["pip", "--log", "install", "list"],
                 ["uv", "--project", "sync", "pip", "list"], ["uv", "run", "pytest", "install"],
                 ["python", "-Xm", "pip", "install"], ["python", "-m", "unittest", "install"]):
        assert _problem(args) is None, args
    for args in (["uv", "run", "--no-sync", "--", *SUPPORTED], ["uv", "run", "-m", "pip", "install", "x"],
                 ["uv", "run", "--module", "pip.__main__", "install", "."]):
        assert _reason(args) == "not_isolated_mode", args


def test_editable_requires_its_own_operand_and_extras_are_unique() -> None:
    for tail in ([".", "-e"], ["-e", "-q", "."], ["--editable", "--no-input", "."],
                 ["-q", "--quiet", "."], ["--verbose", "-v", "."], ["--no-input", "--no-input", "."]):
        assert _reason([*SUPPORTED[:-2], *tail]) == "option_not_allowed", tail
    assert _reason(["python", "-I", "-mpip", "install", "-e", *ISOLATED, "."]) == "option_not_allowed"


def test_an_existing_file_is_not_a_directory_target(tmp_path: Path) -> None:
    (tmp_path / "pkg.tar.gz").touch()
    (tmp_path / "alias").symlink_to("pkg.tar.gz")
    for target in ("pkg.tar.gz", "alias"):
        result = installer_problem([*SUPPORTED[:-2], target], tmp_path)
        assert result and result["reason"] == "not_a_directory_target", target


def test_directory_targets_cannot_leave_the_checkout_via_a_link(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "link").symlink_to(tmp_path, target_is_directory=True)
    (root / "nested").symlink_to("link/subdir")
    (root / "loop").symlink_to("loop")
    (root / "inside").symlink_to("pkg", target_is_directory=True)
    for target in ("link", "nested/pkg", "loop", "../pkg", "pkg/../other", "C:/pkg", r"..\pkg"):
        result = installer_problem([*SUPPORTED[:-1], target], root)
        assert result and result["reason"] == "target_not_in_checkout", target
    for target in ("inside", "pkg/sub", "./pkg", "."):
        assert installer_problem([*SUPPORTED[:-1], target], root) is None, target


def test_preflight_keeps_path_violations_and_stops_even_earlier_commands(tmp_path: Path) -> None:
    before = [sys.executable, "-c", "from pathlib import Path;Path('ran').touch()"]
    pip = tmp_path / "pip"
    pip.write_text("#!/bin/sh\ntouch installer-ran\n", encoding="utf-8")
    pip.chmod(0o755)
    rejected = [str(pip), "install", "demo"]
    policy = {
        "schema_version": "1.0", "verify_commands": [[sys.executable, "-m", "pytest"]],
        "ci_commands": [before, rejected], "locked_tests": [], "protected_paths": ["schemas/**"], "approvers": [],
    }
    work = init_git_repo(tmp_path / "repo", files={".lcb-policy.json": json.dumps(policy), "schemas/a": "old"})
    base = git_run(work, "rev-parse", "HEAD").stdout.strip()
    (work / "schemas/a").write_text("new", encoding="utf-8")
    git_run(work, "commit", "-qam", "change")
    for extra in ([], ["--run-verify"]):
        result = subprocess.run(
            [sys.executable, str(LCB), "--repo", str(work), "guard", "--mode", "ci", "--base-ref", base, *extra],
            cwd=work, env={**os.environ, "HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1"},
            capture_output=True, text=True, timeout=90,
        )
        assert result.returncode == 3, result.stderr
        report = json.loads(result.stdout)
        jsonschema.validate(report, json.loads((LCB.parents[1] / "schemas/guard_result.schema.json").read_text()))
        codes = [v["code"] for v in report["violations"]]
        assert "protected_path_modified" in codes and "approval_request" in report
        assert ("ci_install_not_isolated" in codes) == bool(extra)
        if extra:
            assert report["ci_commands"] == {"skipped": "ci_install_not_isolated"}
            assert "tests_executed" not in report
        else:
            assert "ci_commands" not in report
        assert not (work / "ran").exists() and not (work / "installer-ran").exists()
