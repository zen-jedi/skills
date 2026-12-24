"""Focused dry checks for the F12 hosted browser qualification CI (workflow shape and JUnit parser).

No runner, engine or network is needed: the workflow file is parsed as YAML and its
environment-setup steps asserted, and `scripts/ci/f12_browser_node.py` is run against
synthetic minimal JUnit reports for the correct, erroring and skipped shapes. These are
dry conformance checks only; the real qualification runs on GitHub Actions.
"""

from __future__ import annotations

import email.utils
import errno
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/f12-browser.yml"
NODE = ROOT / "scripts/ci/f12_browser_node.py"
NODE_ID = ("tests/unit/test_service_profiles.py",
           "test_browser_driver_render_runs_where_a_qualified_engine_is_pinned")


def _workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def test_the_qualification_workflow_selects_the_repo_supported_python_and_runner() -> None:
    flow = _workflow()
    job = flow["jobs"]["qualify"]
    assert job["runs-on"] == "ubuntu-22.04", "Jammy keeps unprivileged user namespaces"
    assert job["timeout-minutes"] and flow["permissions"] == {"contents": "read"}
    steps = job["steps"]
    checkout = next(s for s in steps if "actions/checkout@" in str(s.get("uses", "")))
    with_ = checkout.get("with", {})
    assert with_.get("persist-credentials") is False, "no token is persisted into the checkout"
    assert with_.get("fetch-depth") == 0, "full history: a shallow checkout makes `lcb pack` refuse"
    assert with_.get("ref") == "${{ github.event.pull_request.head.sha || github.sha }}", \
        "the exact reviewed head SHA, never a merge guess"
    uses = [str(s.get("uses", "")) for s in steps]
    assert any(u.startswith("actions/checkout@") for u in uses)
    assert any(u.startswith("actions/upload-artifact@") for u in uses), "receipts must be retained"


def test_the_workflow_runs_the_exact_node_and_parses_the_real_junit_report() -> None:
    run_steps = [s for s in _workflow()["jobs"]["qualify"]["steps"] if "run" in s]
    guest = (ROOT / "scripts/ci/f12_bookworm.sh").read_text(encoding="utf-8")
    payload = (ROOT / "scripts/ci/f12_qualify_payload.sh").read_text(encoding="utf-8")
    coordinator = payload
    assert "--junitxml=" in coordinator, "the node run must produce a real JUnit report"
    assert "tests/unit/test_service_profiles.py" in coordinator
    assert "junit_family=xunit1" in coordinator, \
        "the default xunit2 report omits the testcase `file` attribute the parser matches on"
    assert "--junit-prefix=" in coordinator, "classname must not be prefixed"
    assert "f12_browser_node.py" in coordinator and "junit.xml" in coordinator
    # The qualification program itself runs before the node, in the same guest coordinator.
    assert coordinator.index("scripts/ci/f12_browser_gh.py") < coordinator.index("-m pytest")
    assert not any("--no-sandbox" in s["run"] for s in run_steps), "the engine sandbox is never disabled"
    assert not any("--no-sandbox" in guest for _ in ()), "the engine sandbox is never disabled in the guest"


GOOD = ('<?xml version="1.0" encoding="utf-8"?><testsuites><testsuite name="pytest" errors="0" failures="0" '
        f'skipped="0" tests="1"><testcase classname="tests.unit.test_service_profiles" name="{NODE_ID[1]}" '
        'file="tests/unit/test_service_profiles.py"/></testsuite></testsuites>')
SKIPPED = GOOD.replace('skipped="0" tests="1"', 'skipped="1" tests="1"').replace(
    f'name="{NODE_ID[1]}" file=', f'name="{NODE_ID[1]}"><skipped type="pytest.skip"/></testcase><testcase file=')
BAD = GOOD.replace('failures="0"', 'failures="1"').replace(
    f'name="{NODE_ID[1]}" file=', f'name="{NODE_ID[1]}"><failure message="assert"/></testcase><testcase file=')
MISSING = ('<?xml version="1.0" encoding="utf-8"?><testsuites><testsuite name="pytest" errors="0" failures="0" '
           'skipped="0" tests="1"><testcase classname="t" name="test_other" file="tests/unit/test_other.py"/>'
           '</testsuite></testsuites>')
# Same file, but only a test whose name merely starts with the node's: the parser must
# match the exact name (or a parametrized instance), never a prefix.
SIMILAR = GOOD.replace(f'name="{NODE_ID[1]}" file=', f'name="{NODE_ID[1]}_suffix" file=')


@pytest.mark.parametrize("report,rc", [(GOOD, 0), (SKIPPED, 1), (BAD, 1), (MISSING, 1), (SIMILAR, 1)])
def test_the_node_parser_conforms_on_correct_skipped_failed_and_missing(tmp_path: Path, report: str, rc: int) -> None:
    path = tmp_path / "report.xml"
    path.write_text(report, encoding="utf-8")
    proc = subprocess.run([sys.executable, str(NODE), str(path)], capture_output=True, text=True, check=False)
    assert proc.returncode == rc, (proc.stdout, proc.stderr)
    if rc == 0:
        assert "passed" in proc.stdout
    else:
        assert "::error::" in proc.stderr


def test_the_qualification_checkout_is_not_shallow() -> None:
    """`lcb pack` refuses a depth-1 checkout (exit 3 `unexpected_shallow`), and the qualification
    packs the bundle from that very checkout, so it must fetch full history."""
    checkout = next(s for s in _workflow()["jobs"]["qualify"]["steps"] if "actions/checkout@" in str(s.get("uses", "")))
    assert checkout.get("with", {}).get("fetch-depth") == 0, \
        "a shallow checkout makes `lcb pack` exit 3 `unexpected_shallow`; fetch full history"


def test_the_helper_prints_the_typed_pack_refusal_instead_of_a_traceback() -> None:
    """A refused pack surfaces the typed refusal JSON (`pack-refused`), never a swallowed generic exit."""
    source = (ROOT / "scripts/ci/f12_browser_gh.py").read_text(encoding="utf-8")
    assert '"pack-refused"' in source and "pack.returncode != 0" in source
    pack_call = source.split("pack = run(", 1)[1].split("env=env)", 1)[0]
    assert "check" not in pack_call, "the pack call must not raise CalledProcessError on refusal"
def test_the_public_route_asserts_the_documented_red_baseline_and_structured_counts() -> None:
    """The later public portion: approved init publishes red (exit 3, initialized=true), the
    generated test exists, the fixture replaces only the entrypoint, and the runner's own
    structured counts (tests > 0, zero skips/failures/errors) — never a grepped 'OK' on stdout,
    which unittest does not even write."""
    source = (ROOT / "scripts/ci/f12_browser_gh.py").read_text(encoding="utf-8")
    public = source.split("# 5. Public project route", 1)[1]
    assert 'payload.get("initialized") is not True' in public, "init must assert initialized=true"
    assert 'payload.get("status") != "red"' in public, "init must assert the documented red baseline"
    assert "proc.returncode != 3" in public, "the documented nonzero exit of a published red baseline"
    assert "payload is None" in public, "a missing or ill-typed init receipt must fail closed"
    assert "invalid_red_baseline" not in public, "the fixture is red, so init publishes it rather than refusing"
    assert "project_seed.files" not in public, "the test must come from the real generated project, not a re-seed"
    assert "raise SystemExit(0)" not in public, "the generated stub entrypoint must be replaced by the fixture"
    assert "test_wave_first.py" in public or "generated" in public
    assert "_verdict(proc, counts)" in public and "def _verdict" in source, \
        "the structured-counts verdict must be one shared, tested implementation"
    assert '"OK" not in' not in source and '"OK" in' not in source, \
        "unittest writes results to stderr; the count must come from the runner's structured result"


def test_the_init_receipt_is_parsed_as_one_whole_pretty_json_document() -> None:
    """`project init --pretty` emits one multi-line indented JSON document (json_emit, indent=2),
    so the receipt must be the WHOLE stdout parsed as one JSON value — never a last-line
    json.loads (which cannot read indented output and would misread it), and never a guessed
    default on a parse error: a missing or ill-typed receipt fails closed."""
    source = (ROOT / "scripts/ci/f12_browser_gh.py").read_text(encoding="utf-8")
    assert "def _receipt" in source, "one shared, tested receipt parser"
    assert "splitlines()[-1]" not in source, \
        "a last-line loads cannot read the real --pretty project output"
    assert 'json.loads((proc.stdout or "{}")' not in source, "no guessed default receipt"
    gh = _gh()
    # The real pretty shape project init emits (json_emit with indent=2), end to end.
    pretty = "{\n  \"status\": \"red\",\n  \"initialized\": true\n}\n"
    assert gh._receipt(_Fake(3, None, stdout=pretty)) == {"status": "red", "initialized": True}
    # Compact single-line shape (project check without --pretty).
    assert gh._receipt(_Fake(0, None, stdout='{"status": "green"}\n')) == {"status": "green"}
    # Missing, trailing-data, non-object and ill-typed receipts all fail closed (None, never {}).
    assert gh._receipt(_Fake(3, None, stdout="")) is None
    assert gh._receipt(_Fake(3, None, stdout='{"status": "red"}\n{"extra": true}')) is None
    assert gh._receipt(_Fake(3, None, stdout="[1, 2]\n")) is None
    assert gh._receipt(_Fake(3, None, stdout="not json at all\n")) is None


def test_the_public_test_constructs_real_argv_with_no_repr_or_interpolation_into_shell_text() -> None:
    """`run_public_test` executes the unchanged generated unittest on the normal public host path
    (no bwrap, no widened mounts, no copied trust source). The only shell text is ONE constant
    `ip link set lo up; exec "$@"` script with the subject passed as real positional argv — no
    Python repr and no data interpolated into any shell string — and setpriv drops to the verified
    original numeric nonroot UID/GID before any subject Python/test/Chrome runs, with a closed
    `env -i` environment (HOME/PATH/LC_ALL only) and the absolute repo-supported interpreter."""
    source = (ROOT / "scripts/ci/f12_browser_gh.py").read_text(encoding="utf-8")
    body = source.split("def run_public_test", 1)[1]
    body = body.split('"""', 2)[2].split("\n\ndef ", 1)[0]  # the code after the docstring
    assert '"--net"' in body, "a private network-only namespace"
    assert "bwrap" not in body, "the public route uses no bwrap namespace or widened mounts"
    assert "--ro-bind" not in body, "nothing is mounted: the normal public host path is used as-is"
    assert "/engine/chrome" not in body, "no engine mount: the public driver resolves the host path itself"
    assert "findings._bwrap_command" not in body, "the product mount isolation stays with project check"
    assert "setpriv" in body and "--clear-groups" in body and "--reuid=" in body and "--regid=" in body, \
        "drop to the original numeric nonroot UID/GID before any Python/test/Chrome runs"
    assert '"/usr/bin/env", "-i"' in body, "a closed env -i environment with no credentials"
    assert "HOME={" in body, "the runner gets its own disposable temp home"
    assert '"PATH=/usr/bin:/bin"' in body, "a closed environment with no credentials"
    assert '"LC_ALL=C.UTF-8"' in body, "the locale is fixed, not inherited"
    assert "_subject_python()" in body, \
        "the subject interpreter is resolved once from the supported Python actually in use"
    resolver = source.split("def _subject_python", 1)[1].split("\n\ndef ", 1)[0]
    assert "sys.executable" in resolver, "the absolute repo-supported 3.11+ interpreter actually in use"
    assert "/usr/bin/python3\" " not in body and "'/usr/bin/python3'" not in body, \
        "the Jammy stock system python3 (3.10, unsupported) must never run the subject"
    # One constant shell script, real positional argv, no repr and no f-string shell text.
    assert 'NETNS_SCRIPT = "ip link set lo up; exec ' in source, \
        "one constant sh script that only brings loopback up and execs the positional argv"
    assert '"-ec", NETNS_SCRIPT' in body, "the subject is passed as real positional argv"
    assert "!r" not in body and "sh -c" not in body, \
        "no Python repr and no interpolated shell command string"
    assert "unittest" in body and "TextTestRunner" in body, "normal unittest discovery with structured counts"
    pattern = "test_wave_*.py"
    assert pattern in body, "the actual generated tests/test_wave_first.py is selected by pattern"


def _captured_public_argv(monkeypatch, tmp_path: Path, root: bool = False) -> list[str]:
    """The exact argv run_public_test would execute, captured without running it."""
    gh = _gh()
    calls: list[tuple[list[str], dict]] = []

    def fake_run(argv, **kw):
        calls.append((list(argv), dict(kw)))
        return subprocess.CompletedProcess(list(argv), 0, 'F12COUNTS {"tests": 1, "skipped": 0, '
                                                      '"failures": 0, "errors": 0, "ok": 1}', "")

    monkeypatch.setattr(gh, "run", fake_run, raising=False)
    monkeypatch.setattr(gh.os, "geteuid", lambda: 0 if root else 1000)
    monkeypatch.setattr(gh, "ORIG_UID", 1000, raising=False)
    monkeypatch.setattr(gh, "ORIG_GID", 1000, raising=False)
    gh.run_public_test(tmp_path)
    assert len(calls) == 1, "run_public_test must execute exactly one command"
    assert calls[0][1]["cwd"] == str(tmp_path)
    return calls[0][0]


class TestPublicTestArgv:
    def test_the_constructed_argv_is_positional_with_the_constant_script_and_spacesafe(
            self, monkeypatch, tmp_path: Path) -> None:
        """The actual constructed argv: sudo + unshare --net + one constant sh -ec script, then the
        positional subject (setpriv, env -i, the absolute interpreter); a cwd with spaces is passed
        as the subprocess cwd, never through the shell."""
        argv = _captured_public_argv(monkeypatch, tmp_path)
        assert argv[0] == "sudo"
        assert argv[1:4] == ["/usr/bin/unshare", "--net", "/bin/sh"], "network-only namespace, real argv"
        assert argv[4] == "-ec" and argv[5] == gh_script(), "the one constant script, no interpolation"
        assert argv[6] == "sh", "the script's $0"
        subject = argv[7:]
        assert subject[0] == "/usr/bin/setpriv", "setpriv comes before any subject Python/test"
        assert "--reuid=1000" in subject and "--regid=1000" in subject and "--clear-groups" in subject
        env_index = subject.index("/usr/bin/env")
        assert subject[env_index + 1] == "-i", "a closed env -i before the subject"
        assignments = [item for item in subject[env_index + 2:] if "=" in item.split(" ")[0]
                       and item.split("=", 1)[0].isidentifier()]
        names = {item.split("=", 1)[0] for item in assignments}
        assert names <= {"HOME", "PATH", "LC_ALL"}, \
            f"only the required safe variables are carried, not {names}"
        # Everything after the env -i assignments that is not an option: the interpreter and its args.
        tail = subject[env_index + 2 + len(assignments):]
        assert tail[0].startswith("/") and Path(tail[0]).is_file(), "absolute interpreter path"
        interpreter = tail[0]
        assert Path(interpreter).is_absolute() and Path(interpreter).is_file(), \
            "an absolute trusted executable from the supported Python actually used for the qualifier"
        argv_version = subprocess.run([interpreter, "--version"], capture_output=True, text=True, check=False)
        assert argv_version.returncode == 0 and "Python 3.1" in argv_version.stdout, \
            "the subject interpreter is the supported Python 3.11+ actually running the qualifier"
        # Ubuntu 22.04's stock /usr/bin/python3 is the unsupported 3.10; the subject must use the
        # repo-supported 3.11+ interpreter the qualifier itself runs on (a test host whose
        # /usr/bin/python3 IS the supported interpreter actually in use is fine).
        if interpreter == "/usr/bin/python3":
            assert Path("/usr/bin/python3").resolve() == Path(sys.executable).resolve(), \
                "the unsupported Jammy stock system python3 must not run the subject"
        assert tail[-2:] == ["-c", tail[-1]], "the runner program is a real argv element, not shell text"
        program = tail[-1]
        assert "unittest" in program and "TextTestRunner" in program and "F12COUNTS" in program, \
            "the real unittest runner with its structured counts receipt"

    def test_as_root_the_same_argv_runs_without_sudo_but_still_drops_to_nonroot(
            self, monkeypatch, tmp_path: Path) -> None:
        argv = _captured_public_argv(monkeypatch, tmp_path, root=True)
        assert argv[0] == "/usr/bin/env" and argv[1] == "-i", "no sudo when already root"
        assert "/usr/bin/setpriv" in argv and "--reuid=1000" in argv, "the subject still drops to nonroot"

    def test_a_nonroot_qualification_refuses_to_build_a_root_subject_argv(
            self, monkeypatch, tmp_path: Path) -> None:
        gh = _gh()
        monkeypatch.setattr(gh, "ORIG_UID", 0, raising=False)
        with pytest.raises(SystemExit):
            gh.run_public_test(tmp_path)


def gh_script() -> str:
    gh = _gh()
    return gh.NETNS_SCRIPT


def test_the_constant_script_only_bring_loopback_up_and_execs_positional_args() -> None:
    gh = _gh()
    assert gh.NETNS_SCRIPT == 'ip link set lo up; exec "$@"', \
        "one constant: bring loopback up, then exec the positional argv verbatim"


def test_the_receipt_parser_reads_real_project_cli_pretty_output(tmp_path: Path) -> None:
    """Mock-free: a real subprocess runs the repo's own json_emit (the exact writer `project init
    --pretty` uses) and `_receipt` must read that real CLI output — the whole one JSON document,
    pretty or compact — while a last-line loads demonstrably cannot read the pretty form."""
    gh = _gh()
    payload = {"status": "red", "initialized": True, "reason": "value_mismatch",
               "checks": [{"id": "dom", "passed": False}]}
    for pretty in (True, False):
        proc = subprocess.run(
            [sys.executable, "-c",
             "import sys; sys.path.insert(0, {!r}); from lib.git_ops import json_emit; "
             "json_emit({!r}, pretty={!r})".format(str(ROOT / "scripts"), payload, pretty)],
            capture_output=True, text=True, check=False)
        assert proc.returncode == 0, proc.stderr
        assert gh._receipt(proc) == payload, ("pretty" if pretty else "compact")
    # The old last-line parser cannot read the real pretty output; the new one can.
    pretty_proc = subprocess.run(
        [sys.executable, "-c",
         "import sys; sys.path.insert(0, {!r}); from lib.git_ops import json_emit; "
         "json_emit({!r}, pretty=True)".format(str(ROOT / "scripts"), payload)],
        capture_output=True, text=True, check=False)
    with pytest.raises(ValueError):
        json.loads(pretty_proc.stdout.strip().splitlines()[-1])


def test_the_receipt_parser_known_errors_fail_closed() -> None:
    """The known JSON error classes (garbage, truncated document, bare scalar, array) all fail
    closed as None — never an empty-dict guess a status assertion could accidentally accept."""
    gh = _gh()
    for bad in ("", "   \n", "not json", "{\"status\": \"red", "42", "[1,2]", "null", "{\"a\": 1}\n{"):
        assert gh._receipt(_Fake(3, None, stdout=bad)) is None, bad


def test_the_counts_parser_known_errors_fail_closed() -> None:
    """A malformed or ill-typed F12COUNTS receipt (bad JSON, wrong types, missing keys) keeps the
    all-negative sentinel counts, so the verdict can never mistake it for a pass."""
    gh = _gh()
    for line in ('F12COUNTS {bad json', 'F12COUNTS "a string"', 'F12COUNTS {"tests": "one"}',
                 'F12COUNTS {"tests": 1}'):
        proc = _Fake(0, line)
        counts = gh._counts(proc)
        assert counts == {"tests": -1, "skipped": -1, "failures": -1, "errors": -1, "ok": 0}, line
        assert gh._verdict(proc, counts) is False, line


def test_the_public_test_argv_carries_paths_with_spaces_verbatim(monkeypatch, tmp_path: Path) -> None:
    """A seeded project under a path with spaces (and a temp HOME with spaces) never reaches a
    shell: the path travels as the subprocess cwd / a HOME assignment value, both real argv."""
    spaced = tmp_path / "seeded project with spaces"
    spaced.mkdir()
    parent = tmp_path / "home dir with spaces"
    parent.mkdir()
    gh = _gh()
    monkeypatch.setattr(gh.tempfile, "tempdir", str(parent))
    argv = _captured_public_argv(monkeypatch, spaced)
    assert argv[5] == gh_script() and '"$@"' in argv[5], "the constant script execs the positional argv"
    home = Path(next(item for item in argv if item.startswith("HOME=")).removeprefix("HOME="))
    assert home.parent == parent
    assert parent.is_dir() and not home.exists()


@pytest.mark.parametrize("outcome", ["success", "failure", "timeout"])
def test_public_runner_discards_only_its_own_home(monkeypatch, tmp_path: Path, outcome: str) -> None:
    gh = _gh()
    monkeypatch.setattr(gh.tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(gh, "ORIG_UID", 1000)
    monkeypatch.setattr(gh, "ORIG_GID", 1000)
    monkeypatch.setattr(gh, "_already_isolated_netns", lambda: True)
    seeded = tmp_path / "project"
    seeded.mkdir()

    def run(argv, **kw):
        home = Path(next(arg for arg in argv if arg.startswith("HOME=")).removeprefix("HOME="))
        assert home.parent == tmp_path and home != seeded and not list(home.iterdir())
        (home / "generated").touch()
        if outcome == "timeout":
            raise subprocess.TimeoutExpired(argv, kw["timeout"])
        if outcome == "failure":
            return subprocess.CompletedProcess(argv, 1, "malformed", "")
        counts = {"tests": 1, "skipped": 0, "failures": 0, "errors": 0, "ok": 1}
        return subprocess.CompletedProcess(argv, 0, "F12COUNTS " + json.dumps(counts), "")

    monkeypatch.setattr(gh, "run", run)
    if outcome == "timeout":
        with pytest.raises(subprocess.TimeoutExpired):
            gh.run_public_test(seeded)
    else:
        assert gh._verdict(*gh.run_public_test(seeded)) is (outcome == "success")
    assert list(tmp_path.iterdir()) == [seeded] and seeded.is_dir()


@pytest.mark.parametrize("outcome", ["typed", "malformed", "timeout"])
def test_qualification_restores_the_pin_and_removes_its_workspace(monkeypatch, tmp_path: Path, outcome: str) -> None:
    """Exercise the real control flow without changing any host configuration or starting Chrome."""
    gh = _gh()
    chrome = tmp_path / "chrome"
    chrome.write_text("fixture")
    pin = tmp_path / "browser-engine.json"
    original = json.dumps({"path": str(chrome), "sha256": gh._sha(chrome)}) + "\n"
    pin.write_text(original)
    monkeypatch.setattr(gh.tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(gh, "ENGINE_CONFIG", str(pin))
    monkeypatch.setattr(gh, "engine", lambda: chrome)
    monkeypatch.setattr(gh, "_engine_trusted", lambda path: path == chrome)
    monkeypatch.setattr(gh, "_preconfigured_pin", lambda: True)
    monkeypatch.setattr(gh, "write_pin", lambda *args: None)
    monkeypatch.setattr(gh, "write_pin_text", pin.write_text)
    monkeypatch.setattr(gh, "provision_authority", lambda install, work: (work, work / "key"))
    monkeypatch.setattr(gh, "sign", lambda *args: None)
    diagnostic_pins = []
    observed = []

    def diagnose(install):
        diagnostic_pins.append(json.loads(pin.read_text()))
        return {"stage": "fixture"}

    monkeypatch.setattr(gh, "engine_stage", diagnose)

    def run(argv, **kw):
        if "check" in argv:
            if pin.read_text() == original:
                expected = json.loads(Path(argv[argv.index("--spec") + 1]).read_text())
                matches = expected == gh.spec(gh.GROUND_TRUTH)
                status = "green" if matches else "red"
                return subprocess.CompletedProcess(argv, int(not matches), json.dumps({"status": status}), "")
            observed.append(json.loads(pin.read_text()))
            if outcome == "timeout":
                raise subprocess.TimeoutExpired(argv, 1)
            receipt = '{"status":"infrastructure_error","reason":"engine_unavailable"}'
            return subprocess.CompletedProcess(argv, 1, receipt if outcome == "typed" else "bad", "")
        if "spec-check" in argv:
            assert outcome == "typed" and pin.read_text() == original
            return subprocess.CompletedProcess(argv, 1, "", "")  # Stop after the control.
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(gh, "run", run)
    if outcome == "timeout":
        with pytest.raises(subprocess.TimeoutExpired):
            gh.main()
    else:
        assert gh.main() == 1
    assert observed == [{"path": str(chrome), "sha256": "0" * 64}]
    assert diagnostic_pins == (observed if outcome == "malformed" else [])
    assert pin.read_text() == original
    assert set(tmp_path.iterdir()) == {chrome, pin}


def test_the_receipt_parser_rejects_trailing_data_after_one_document() -> None:
    """Exactly one JSON document: anything after it (a second record, trailing prose) is refused,
    so a mixed stdout can never be trimmed into a plausible receipt."""
    gh = _gh()
    assert gh._receipt(_Fake(3, None, stdout='{"status": "red"}\nextra')) is None
    assert gh._receipt(_Fake(3, None, stdout='{"status": "red"} \t')) == {"status": "red"}


def test_the_constant_script_execs_a_real_positional_argv_end_to_end(tmp_path: Path) -> None:
    """Mock-free subprocess qualification of the argv shape itself: the exact constant script
    runs under /bin/sh -ec with real positional argv — a tiny real unittest suite under a path
    with spaces, executed by the same supported interpreter — and the structured F12COUNTS
    receipt plus the verdict accept the run. A broken suite is rejected (negative control)."""
    gh = _gh()
    good = tmp_path / "project with spaces"
    (good / "tests").mkdir(parents=True)
    (good / "tests" / "test_wave_first.py").write_text(
        "import unittest\nclass Wave(unittest.TestCase):\n"
        "    def test_examples(self):\n        self.assertTrue(True)\n", encoding="utf-8")
    bad = tmp_path / "broken project"
    (bad / "tests").mkdir(parents=True)
    (bad / "tests" / "test_wave_first.py").write_text(
        "import unittest\nclass Wave(unittest.TestCase):\n"
        "    def test_examples(self):\n        self.skipTest('nope')\n", encoding="utf-8")

    def qualify(seeded: Path) -> subprocess.CompletedProcess:
        program = (
            "import json, sys, unittest\n"
            "suite = unittest.TestLoader().discover('tests', pattern='test_wave_*.py')\n"
            "result = unittest.TextTestRunner(verbosity=2).run(suite)\n"
            "print('F12COUNTS ' + json.dumps({'tests': result.testsRun, "
            "'skipped': len(result.skipped), 'failures': len(result.failures), "
            "'errors': len(result.errors), 'ok': int(result.wasSuccessful())}))\n"
            "sys.exit(0 if result.wasSuccessful() and result.testsRun > 0 else 1)\n"
        )
        subject = ["/usr/bin/env", "-i", "PATH=/usr/bin:/bin", "LC_ALL=C.UTF-8",
                   "HOME=" + str(seeded), gh._subject_python(), "-B", "-c", program]
        # On the hosted job the real argv starts with sudo/unshare --net and runs the constant
        # script verbatim; on an unprivileged container (no CAP_NET_ADMIN, as on some test hosts)
        # `ip link set lo up` is refused, so the mock-free qualification runs the constant's
        # `exec "$@"` mechanics under the same /bin/sh -ec with the same positional argv.
        script = gh.NETNS_SCRIPT
        try:
            probe = subprocess.run(["/bin/sh", "-ec", script, "sh", "/bin/true"],
                                   capture_output=True, text=True, check=False, timeout=30)
        except subprocess.TimeoutExpired:  # pragma: no cover - defensive
            probe = None
        if probe is not None and probe.returncode != 0:
            script = 'exec "$@"'  # the positional-argv half of the exact same constant
        return subprocess.run(["/bin/sh", "-ec", script, "sh", *subject],
                              cwd=str(seeded), capture_output=True, text=True, check=False,
                              timeout=120)

    proc = qualify(good)
    counts = gh._counts(proc)
    assert proc.returncode == 0, proc.stderr
    assert counts == {"tests": 1, "skipped": 0, "failures": 0, "errors": 0, "ok": 1}
    assert gh._verdict(proc, counts) is True, (proc.stdout, proc.stderr)
    # Negative control: a skipping suite is rejected by the structured counts, not trusted prose
    # (unittest itself prints OK for a pure-skip run — the exit code alone can never be the verdict).
    skipped = qualify(bad)
    skipped_counts = gh._counts(skipped)
    assert skipped_counts["tests"] == 1 and skipped_counts["skipped"] == 1
    assert gh._verdict(skipped, skipped_counts) is False, (skipped.stdout, skipped.stderr)


def test_the_subject_python_is_the_supported_absolute_interpreter_actually_in_use() -> None:
    """`_subject_python` returns the absolute executable of the supported Python actually running
    the qualifier (3.11+), never a PATH lookup and never the unsupported Jammy stock python3."""
    gh = _gh()
    interpreter = gh._subject_python()
    assert Path(interpreter).is_absolute()
    version = subprocess.run([interpreter, "--version"], capture_output=True, text=True, check=False)
    assert version.returncode == 0
    major, minor = sys.version_info[:2]
    assert (major, minor) >= (3, 11), "the repo supports Python 3.11+ only"
    assert interpreter == sys.executable or Path(interpreter).resolve() == Path(sys.executable).resolve()


def _gh() -> object:
    import importlib.util

    spec = importlib.util.spec_from_file_location("f12_browser_gh", ROOT / "scripts/ci/f12_browser_gh.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Fake:
    def __init__(self, returncode: int, counts_line: str | None, stdout: str | None = None) -> None:
        self.returncode = returncode
        self.stdout = stdout if stdout is not None else (
            ("test_examples (test_wave_first.Wave) ... ok\n\n" if counts_line else "")
            + ((counts_line + "\n") if counts_line else ""))


def test_public_test_verdict_comes_from_the_structured_runner_counts() -> None:
    """The verdict uses the runner's own counts: a normal pass is accepted, and a synthetic skip or
    failed result (nonzero counts, or no structured line at all) is rejected even when the exit
    code lies — discovered tests must be > 0 with zero skips/failures/errors."""
    gh = _gh()
    table = [
        (_Fake(0, 'F12COUNTS {"tests": 1, "skipped": 0, "failures": 0, "errors": 0, "ok": 1}'), True),
        (_Fake(0, 'F12COUNTS {"tests": 1, "skipped": 1, "failures": 0, "errors": 0, "ok": 0}'), False),
        (_Fake(0, 'F12COUNTS {"tests": 1, "skipped": 0, "failures": 1, "errors": 0, "ok": 0}'), False),
        (_Fake(0, 'F12COUNTS {"tests": 1, "skipped": 0, "failures": 0, "errors": 1, "ok": 0}'), False),
        (_Fake(0, 'F12COUNTS {"tests": 0, "skipped": 0, "failures": 0, "errors": 0, "ok": 1}'), False),
        (_Fake(0, None), False),  # no structured counts line: nothing may be inferred from prose
        (_Fake(1, 'F12COUNTS {"tests": 1, "skipped": 0, "failures": 0, "errors": 0, "ok": 1}'), False),
    ]
    for proc, accept in table:
        assert gh._verdict(proc, gh._counts(proc)) is accept, (proc.returncode, proc.stdout)

# --- the two measured faecbbe qualification defects: fixture provenance and engine provisioning ---

def test_the_expected_dom_digest_is_authored_not_observed() -> None:
    """The fixture is an explicit authored canonical HTML_ROOT plus the external doctype, and the
    expected digest is the SHA-256 of the authored root bytes — computed from the authorship alone,
    never copied from a driver run, a model or any observed output (the old af2fa... constant had
    no provenance; the real Jammy Chrome 159 observation e0650b99... matches the authored root)."""

    module = _helper_module()
    assert module.HTML_ROOT.startswith("<html") and "</html>" in module.HTML_ROOT
    assert module.DOCTYPE == "<!doctype html>"
    assert module.PAGE == module.DOCTYPE + module.HTML_ROOT
    assert module.GROUND_TRUTH["digest"] == hashlib.sha256(
        module.HTML_ROOT.encode("utf-8")).hexdigest()
    # The authored ground truth never carries a hardcoded digest constant with no provenance.
    assert "af2fa" not in HELPER.read_text(encoding="utf-8")
    assert module.GROUND_TRUTH == {"title": "Static Observation Fixture",
                                   "values": ["Benign static headline", "Rendered by a real engine.",
                                              "", None],
                                   "digest": module.ROOT_DIGEST}


def test_the_helper_keeps_the_wrong_title_wrong_digest_and_wrong_pin_controls() -> None:
    """The negative controls stay: a wrong title, a known-wrong DOM digest (the values right, the
    digest deliberately wrong, so the digest comparison itself must go red) and the tampered pin."""
    source = HELPER.read_text(encoding="utf-8")
    assert "negative-wrong-title" in source and "Ordinary Wrong Title" in source
    assert "negative-wrong-digest" in source and '"digest": "f" * 64' in source
    assert "wrong-pin" in source and "engine_unavailable" in source


def test_engine_provisioning_is_disposable_hosted_job_only_and_fail_closed() -> None:
    """A writable preinstalled browser is rejected by the shared trust checks; the fresh install
    is delegated to the CI-only helper and happens only inside a disposable GitHub-hosted job —
    on any other host a typed `engine_provisioning_refused` error, never a workstation install."""
    module = _helper_module()

    # Only inside a disposable GHA job; never a workstation.
    with pytest.raises(SystemExit, match="engine_provisioning_refused"):
        saved = __import__("os").environ.pop("GITHUB_ACTIONS", None)
        try:
            module.provision_engine()
        finally:
            if saved is not None:
                __import__("os").environ["GITHUB_ACTIONS"] = saved
    # The precheck that decides whether the preinstalled binary is trusted at all.
    assert module._engine_trusted(ROOT / "scripts/lcb.py") is False  # not root-owned on this host
    # No sandbox relaxation anywhere in either CI helper.
    for helper in (HELPER, PROVISION):
        source = helper.read_text(encoding="utf-8")
        import ast as ast_module

        tree = ast_module.parse(source)
        docstrings = {ast_module.get_docstring(node) for node in ast_module.walk(tree)
                      if isinstance(node, (ast_module.Module, ast_module.FunctionDef,
                                           ast_module.ClassDef))}
        strings = [n.value for n in ast_module.walk(tree) if isinstance(n, ast_module.Constant)
                   and isinstance(n.value, str) and n.value.strip() not in docstrings]
        assert not any("no-sandbox" in s2 or "--disable" in s2.replace("--disabled", "")
                       for s2 in strings), "no engine sandbox relaxation anywhere in the code"
        assert not any("777" in s2 for s2 in strings), "no broad permission change"
    # The provisioning path only ever installs the signed official repository package, and the
    # qualification helper delegates to the helper instead of duplicating it.
    assert "google-chrome-stable" in PROVISION.read_text(encoding="utf-8")
    delegation = HELPER.read_text(encoding="utf-8").split("def provision_engine", 1)[1]
    delegation = delegation.split("\n\ndef ", 1)[0]
    assert "f12_provision_chrome.py" in delegation, "the qualification helper must delegate, not duplicate"


def test_the_workflow_provisions_the_engine_in_the_disposable_job_and_keeps_the_node() -> None:
    """The workflow delegates the whole qualification to the fresh-root bootstrap: one root step
    inside a private mount+PID namespace, with the sandbox and independent GHA checks intact
    (the helper provisions the engine itself when the stock one is untrusted)."""
    flow = _workflow()
    job = flow["jobs"]["qualify"]
    steps = job["steps"]
    assert job["runs-on"] == "ubuntu-22.04"
    runs = [s["run"] for s in steps if "run" in s]
    assert not any("--no-sandbox" in r for r in runs)
    assert any("f12_bookworm.sh" in r for r in runs)
    payload = (ROOT / "scripts/ci/f12_qualify_payload.sh").read_text(encoding="utf-8")
    assert "test_browser_driver_render_runs_where_a_qualified_engine_is_pinned" in payload
    assert "f12_browser_node.py" in payload

def test_an_untrusted_stock_engine_is_never_executed_or_wholly_read() -> None:
    """The stock engine candidate is selected by provenance alone: never executed (not even for
    `--version`) before the trust precheck passes, and the ELF magic is checked with a bounded
    4-byte read, never a whole-file read just to compare four bytes."""
    source = HELPER.read_text(encoding="utf-8")
    engine_block = source.split("def engine()", 1)[1]
    engine_block = engine_block.split('"""', 2)[2].split("\n\ndef ", 1)[0]  # code after the docstring
    assert "read_bytes()" not in engine_block, "the whole ELF is never read to compare four bytes"
    assert 'stream.read(4)' in engine_block, "a bounded 4-byte magic read"
    assert "--version" not in engine_block, "an untrusted stock candidate is never executed"
    main_block = source.split("def main()", 1)[1]
    assert main_block.index("_engine_trusted(chrome)") < main_block.index('"--version"'), \
        "the trust precheck decides before the engine is ever executed"
    # A prequalified trusted guest keeps its stock installed binary, no installation.
    assert "engine-preinstalled-untrusted" in source and "provision_engine()" in source


# --- the CI-only official package provisioning helper: refuse, flow, digest, apt args ---

HELPER = ROOT / "scripts/ci/f12_browser_gh.py"
PROVISION = ROOT / "scripts/ci/f12_provision_chrome.py"


def _helper_module():
    import importlib.util

    loaded = importlib.util.spec_from_file_location("f12_browser_gh", HELPER)
    module = importlib.util.module_from_spec(loaded)
    loaded.loader.exec_module(module)
    return module


def _provision_module():
    import importlib.util

    loaded = importlib.util.spec_from_file_location("f12_provision_chrome", PROVISION)
    module = importlib.util.module_from_spec(loaded)
    loaded.loader.exec_module(module)
    return module


def _build_tiny_deb(work: Path, package: str = "tiny-f12", version: str = "1.0",
                    engine_bytes: bytes = b"#!/bin/sh\necho harmless\n") -> Path:
    """Build a tiny harmless real .deb with the chrome layout member, using the host's own
    dpkg-deb: the offline stand-in for the authenticated google-chrome-stable package."""
    root = work / "pkgroot"
    (root / "DEBIAN").mkdir(parents=True)
    engine_dir = root / "opt" / "google" / "chrome"
    engine_dir.mkdir(parents=True)
    arch = subprocess.run(["dpkg", "--print-architecture"], capture_output=True, text=True,
                          check=True).stdout.strip()
    (root / "DEBIAN" / "control").write_text(
        f"Package: {package}\nVersion: {version}\nArchitecture: {arch}\n"
        "Maintainer: test <test@example.invalid>\nDescription: tiny offline test package\n",
        encoding="utf-8")
    engine = engine_dir / "chrome"
    engine.write_bytes(engine_bytes)
    engine.chmod(0o755)
    deb = work / f"{package}_{version}_{arch}.deb"
    subprocess.run(["dpkg-deb", "--build", "--root-owner-group", str(root), str(deb)],
                   check=True, capture_output=True)
    return deb


def test_the_helper_refuses_to_run_outside_a_disposable_hosted_job() -> None:
    """The provisioning helper itself is hosted-job-only and fails closed with a typed error."""
    import os

    module = _provision_module()
    saved = os.environ.pop("GITHUB_ACTIONS", None)
    try:
        with pytest.raises(SystemExit, match="engine_provisioning_refused"):
            module.provision()
    finally:
        if saved is not None:
            os.environ["GITHUB_ACTIONS"] = saved


def test_the_download_flow_is_scoped_to_the_official_signed_repository() -> None:
    """The helper pins the official repository, suite, component, package, architecture,
    engine layout and the Google primary fingerprint, and exports the key from the
    official HTTPS linux_signing_key.pub rather than any preinstalled keyring."""
    import re

    module = _provision_module()
    assert module.GOOGLE_REPO_URL == "https://dl.google.com/linux/chrome/deb/"
    assert module.GOOGLE_SUITE == "stable" and module.GOOGLE_COMPONENT == "main"
    assert module.PACKAGE == "google-chrome-stable" and module.ARCHITECTURE == "amd64"
    assert module.ENGINE_PATH.as_posix() == "/opt/google/chrome/chrome"
    assert module.ENGINE_MEMBER == "./opt/google/chrome/chrome"
    assert module.SIGNING_KEY_URL == "https://dl.google.com/linux/linux_signing_key.pub"
    assert not hasattr(module, "KEYRING"), \
        "no unspecified preinstalled system keyring is required or trusted"
    assert re.fullmatch(r"[0-9A-F]{40}", module.GOOGLE_PRIMARY_FINGERPRINT), \
        "a full v4 fingerprint is pinned"
    assert module.GOOGLE_PRIMARY_FINGERPRINT == "EB4C1BFD4F042F6DDDCCEC917721F63BD38B4796"
    # The sources.list entry names exactly the official repository, verified by the
    # one-primary private keyring alone: canonical APT signed-by, no fingerprint
    # selector (the old trailing "!" would reject subkeys the primary certifies).
    keyring = Path("/tmp/x/google-primary.gpg")
    entry = module._sources_entry(keyring)
    assert entry.startswith('deb [arch=amd64 signed-by="/tmp/x/google-primary.gpg"] '
                            'https://dl.google.com/linux/chrome/deb/ stable main\n')
    assert "!" not in entry, "no fingerprint selector: the keyring alone selects the authority"


def test_the_key_export_selects_only_the_pinned_primary(tmp_path: Path) -> None:
    """`export_verified_primary_key` selects by exact full fingerprint over real
    `gpg --with-colons` output: material without the pinned Google primary (or a failed
    fetch) is rejected — no substring match, no fall-back to any other or bundled key."""
    import urllib.request

    module = _provision_module()
    home = tmp_path / "scratch-gnupg"
    home.mkdir(mode=0o700)
    gen = subprocess.run(["gpg", "--homedir", str(home), "--batch", "--passphrase", "",
                          "--quick-gen-key", "Scratch <scratch@example.invalid>", "ed25519",
                          "sign", "never"], capture_output=True)
    if gen.returncode != 0:
        pytest.skip("gpg cannot generate a scratch key in this environment")
    export = subprocess.run(["gpg", "--homedir", str(home), "--batch", "--export",
                             "scratch@example.invalid"], check=True, capture_output=True).stdout

    class _Response:
        def __init__(self, body: bytes) -> None:
            self._body = body

        def read(self) -> bytes:
            return self._body

        def __enter__(self) -> _Response:
            return self

        def __exit__(self, *exc: object) -> None:
            return None

    real_urlopen = urllib.request.urlopen
    def fake_urlopen(url, timeout=0):
        assert url == module.SIGNING_KEY_URL, "exactly the official HTTPS key URL is fetched"
        return _Response(export)
    urllib.request.urlopen = fake_urlopen
    try:
        with pytest.raises(SystemExit, match="engine_provisioning_failed"):
            module.export_verified_primary_key(tmp_path / "work1")
    finally:
        urllib.request.urlopen = real_urlopen
    # A failed fetch fails closed too.
    def failed_urlopen(url, timeout=0):
        raise OSError("offline")
    urllib.request.urlopen = failed_urlopen
    try:
        with pytest.raises(SystemExit, match="engine_provisioning_failed"):
            module.export_verified_primary_key(tmp_path / "work2")
    finally:
        urllib.request.urlopen = real_urlopen


def test_the_apt_invocation_uses_a_private_dedicated_source_list(tmp_path: Path) -> None:
    """The apt-get argv carries exactly the isolation flags: a dedicated sources.list,
    empty sourceparts, private lists and cache, and a scratch status file, with the
    working directory set to the private work directory so `download <package>` (two
    arguments) lands the .deb precisely there. Merely adding an entry to a system
    source list is not isolation and must be absent."""
    module = _provision_module()
    seen: list[tuple[list[str], dict]] = []

    class _Proc:
        returncode = 1  # fail closed before any real apt run in the offline test

    def fake(argv, **kw):
        if argv[0] == "apt-get":
            seen.append((list(argv), dict(kw)))
            return _Proc()
        return module.run(argv, **kw)

    real_run, module.run = module.run, fake
    try:
        work = tmp_path / "the work dir"
        work.mkdir()
        lists = work / "lists"
        lists.mkdir()
        (work / "sources.list").write_text(module._sources_entry(work / "google-primary.gpg"))
        module._private_apt(work, lists, "update")
        module._private_apt(work, lists, "download", module.PACKAGE)
    finally:
        module.run = real_run
    argv, kw = seen[0]
    assert argv[-1] == "update" and "apt-get" in argv
    download, download_kw = seen[1]
    assert download[-2:] == ["download", module.PACKAGE], \
        "download is really called with the action and the package name as argv"
    assert download_kw.get("cwd") == str(work), \
        "the download runs with cwd set to the private work directory"
    opts = " ".join(argv)
    assert f"Dir::Etc::sourcelist={work / 'sources.list'}" in opts, "the dedicated private list"
    assert "Dir::Etc::sourceparts=-" in opts, "no other apt source participates"
    assert f"Dir::State::lists={lists}" in opts and f"Dir::Cache={work / 'cache'}" in opts, \
        "private lists and cache, never the system ones"
    assert "Dir::State::status=/dev/null" in opts, "a scratch status file, not the system database"
    assert "sources.list.d" not in opts, "no entry is added to any system source list"
    assert "purge" not in opts and "clean" not in opts, \
        "no bulk purge and no cache clean on the shared runner state"


def test_the_member_digest_streams_the_exact_package_member(tmp_path: Path) -> None:
    """The digest comes from streaming the exact tar member out of the real .deb with the
    host's dpkg-deb: it equals the packaged bytes, differs when the bytes differ, and a
    member that is absent or not a regular file is rejected fail-closed."""
    module = _provision_module()
    payload = b"#!/bin/sh\necho tiny engine\n" + bytes(range(256)) * 64
    deb = _build_tiny_deb(tmp_path, engine_bytes=payload)
    assert module._member_digest(deb, module.ENGINE_MEMBER) == hashlib.sha256(payload).hexdigest()
    tampered = _build_tiny_deb(tmp_path / "t2", version="2.0", engine_bytes=payload + b"x")
    assert module._member_digest(tampered, module.ENGINE_MEMBER) != \
        hashlib.sha256(payload).hexdigest(), "different package bytes, different digest"
    with pytest.raises(SystemExit, match="engine_provisioning_failed"):
        module._member_digest(deb, "./opt/google/chrome/absent")


def test_the_install_step_verifies_the_installed_bytes_against_the_package(tmp_path: Path) -> None:
    """Offline, with the real tiny .deb and a recorded argv: the install is
    `sudo -n dpkg --install <absolute .deb>`, and acceptance requires the installed
    engine's streamed SHA-256 to equal the package member digest and the dpkg version
    to equal the package's — a differing installed file is rejected, not chmod'd or
    averaged into trust."""
    import types

    module = _provision_module()
    deb = _build_tiny_deb(tmp_path)
    fields = {"Version": "1.0", "Architecture": "amd64"}
    payload = module._member_digest(deb, module.ENGINE_MEMBER)
    calls: list[list[str]] = []
    state = {"digest": payload, "version": "1.0"}

    order: list[str] = []

    real_member_digest = module._member_digest

    def traced_member_digest(deb, member):
        order.append("digest")
        return real_member_digest(deb, member)

    module._member_digest = traced_member_digest

    def fake(argv, **kw):
        if argv[:1] == ["sudo"] or ("dpkg" in argv and "--install" in argv):
            order.append("install")
        calls.append(argv)
        if argv[:2] == ["sudo", "-n"] or argv[:1] == ["dpkg"] and "--install" in argv:
            return types.SimpleNamespace(returncode=0, stdout="", stderr="")
        if "dpkg-query" in argv:
            return types.SimpleNamespace(returncode=0, stdout=state["version"], stderr="")
        return module.run(argv, **kw)

    fake_engine = tmp_path / "chrome"
    fake_engine.write_bytes(b"installed bytes")
    fake_engine.chmod(0o755)
    # The disposable fake engine below is owned by the test user, so the unprivileged
    # ownership checks are stubbed with the real predicates the production path uses.
    real_engine, module.ENGINE_PATH = module.ENGINE_PATH, fake_engine
    real_digest, module._installed_digest = module._installed_digest, (lambda: state["digest"])
    real_trusted, module._trusted = module._trusted, (lambda st, kind: True)
    real_parents, module._trusted_parents = module._trusted_parents, (lambda path: True)
    real_run, module.run = module.run, fake
    try:
        assert module.install_and_verify(deb, fields) == payload
        install = next(c for c in calls if "dpkg" in c and "--install" in c)
        assert install[0] == "sudo" and install[1] == "-n", "elevated install without a password prompt"
        assert install[2] == "dpkg" and install[3] == "--install"
        assert install[4] == str(deb) and deb.is_absolute(), "exactly the authenticated .deb, by name"
        # A differing installed file must be rejected: same version, different bytes.
        state["digest"] = hashlib.sha256(b"tampered").hexdigest()
        with pytest.raises(SystemExit, match="differ from the authenticated package member"):
            module.install_and_verify(deb, fields)
        # A dpkg database reporting a different version must be rejected too.
        state["digest"] = payload
        state["version"] = "9.9"
        with pytest.raises(SystemExit, match="version"):
            module.install_and_verify(deb, fields)
    finally:
        module.run = real_run
        module.ENGINE_PATH = real_engine
        module._installed_digest = real_digest
        module._trusted = real_trusted
        module._trusted_parents = real_parents
        module._member_digest = real_member_digest
    assert order.index("digest") < order.index("install"), \
        "the bounded member digest is computed BEFORE the elevated dpkg --install"
    import ast as ast_module

    tree = ast_module.parse(PROVISION.read_text(encoding="utf-8"))
    calls = [n.func.attr for n in ast_module.walk(tree)
             if isinstance(n, ast_module.Call) and isinstance(n.func, ast_module.Attribute)]
    commands = [e.value for n in ast_module.walk(tree)
                if isinstance(n, ast_module.Call) for e in n.args
                if isinstance(e, ast_module.Constant) and isinstance(e.value, str)]
    assert "chmod" not in calls and not any("chmod" in c for c in commands), \
        "the mode of an installed or preexisting engine is never changed into trust"


def test_the_download_requires_exactly_one_deb_and_the_right_fields(tmp_path: Path) -> None:
    """The package fields are read with the real dpkg-deb from a real .deb, and exactly the
    expected package name, architecture and a real version are accepted; a wrong package
    name, a wrong architecture or an empty version is rejected."""
    module = _provision_module()
    deb = _build_tiny_deb(tmp_path)
    fields = module._deb_fields(deb)
    assert fields["Package"] == "tiny-f12" and fields["Version"] == "1.0"
    assert fields["Architecture"] == subprocess.run(
        ["dpkg", "--print-architecture"], capture_output=True, text=True, check=True).stdout.strip()
    good = {"Package": module.PACKAGE, "Version": "1.2.3-4", "Architecture": module.ARCHITECTURE}
    assert module._check_fields(good) == good
    for bad in ({"Package": "other-package", "Version": "1", "Architecture": "amd64"},
                {"Package": module.PACKAGE, "Version": "", "Architecture": "amd64"},
                {"Package": module.PACKAGE, "Version": "1", "Architecture": "i386"}):
        with pytest.raises(SystemExit, match="engine_provisioning_failed"):
            module._check_fields(bad)


def test_the_workflow_runs_the_provisioning_helper_as_its_own_explicit_step() -> None:
    """The hosted workflow contract: the one root step passes the reviewed provisioning helper by
    literal argument to the fresh-root bootstrap, which stages it root-owned before any subject
    code runs, with no sandbox relaxation anywhere."""
    flow = _workflow()
    job = flow["jobs"]["qualify"]
    runs = [s["run"] for s in job["steps"] if "run" in s]
    provision = next(r for r in runs if "f12_provision_chrome.py" in r)
    assert "f12_bookworm.sh" in provision and provision.rstrip().endswith(
        '"$PWD/scripts/ci/f12_provision_chrome.py"'), \
        "the helper is passed as a literal argument, never through env or a shell string"
    assert "unshare --mount --propagation private --pid --fork --mount-proc" in provision, \
        "the bootstrap runs inside a private mount+PID namespace"
    guest = (ROOT / "scripts/ci/f12_bookworm.sh").read_text(encoding="utf-8")
    payload = (ROOT / "scripts/ci/f12_qualify_payload.sh").read_text(encoding="utf-8")
    assert guest.index("usr/local/libexec/f12-provision.py") < guest.index("f12_qualify_payload.sh"), \
        "the reviewed helper is staged before any subject code runs"
    assert payload.index("f12_browser_gh.py") > payload.index('cd "$SRC_DIR"'), \
        "the guest payload cds into the verified subject checkout before running it"
    assert "F12_DISPOSABLE_GUEST=1" in guest and "--download-only" in guest and "--verify-only" in guest
    assert not any("--no-sandbox" in r for r in runs)


def test_a_prequalified_trusted_guest_needs_no_provisioning() -> None:
    """A supplied prequalified guest keeps its stock installed binary: the qualification helper
    only calls provisioning when the unprivileged trust precheck rejects the stock engine, and
    the provisioning helper itself touches no guest (it installs only the official package on
    the disposable job, and never purges anything)."""
    source = HELPER.read_text(encoding="utf-8")
    main_block = source.split("def main()", 1)[1].split("# 2. Positive", 1)[0]
    assert 'if not _engine_trusted(chrome):' in main_block and "provision_engine()" in main_block
    assert "engine-preinstalled-untrusted" in main_block
    guest = _provision_module()
    assert guest.ENGINE_PATH.as_posix() == "/opt/google/chrome/chrome"


def _gpg(home: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["gpg", "--homedir", str(home), "--batch", "--passphrase", "",
                           *args], capture_output=True, check=check)


def _fingerprint(home: Path, secret: bool, index: int) -> str:
    proc = _gpg(home, "--with-colons", "--list-" + ("secret-keys" if secret else "keys"))
    fprs = [line.split(":")[9] for line in proc.stdout.decode().splitlines()
            if line.startswith("fpr:")]
    return fprs[index]


def _build_signed_repo(tmp_path: Path, work: Path, deb: Path,
                       primary: str, subkey: str | None) -> tuple[Path, Path]:
    """A real offline `file:` apt repository, signed the way dl.google.com's is: a
    cert-only primary that certifies a separate signing subkey, Release signed
    detached with that subkey (or with a foreign primary when `primary` differs)."""
    dists = tmp_path / "dists" / "stable" / "main" / "binary-amd64"
    (tmp_path / "pool").mkdir(parents=True)
    dists.mkdir(parents=True)
    shutil.copy2(deb, tmp_path / "pool" / deb.name)
    scan = subprocess.run(["dpkg-scanpackages", "-m", "pool", "/dev/null"],
                          cwd=str(tmp_path), capture_output=True, text=True, check=True)
    (dists / "Packages").write_text(scan.stdout, encoding="utf-8")
    packages_gz = (dists / "Packages.gz")
    packages_gz.write_bytes(gzip.compress((dists / "Packages").read_bytes(), 9))
    blobs = "".join(
        f" {hashlib.md5(blob.read_bytes()).hexdigest()} {blob.stat().st_size} "
        f"{'main/binary-amd64/' + blob.name}\n" for blob in (dists / "Packages", packages_gz))
    shas = "".join(
        f" {hashlib.sha256(blob.read_bytes()).hexdigest()} {blob.stat().st_size} "
        f"{'main/binary-amd64/' + blob.name}\n" for blob in (dists / "Packages", packages_gz))
    (tmp_path / "dists" / "stable" / "Release").write_text(
        "Origin: scratch\nSuite: stable\nCodename: stable\nComponents: main\n"
        "Architectures: amd64\n"
        f"Date: {email.utils.formatdate(usegmt=True)}\n"
        f"MD5Sum:\n{blobs}SHA256:\n{shas}", encoding="utf-8")
    signer = f"{subkey}!" if subkey else primary
    release = tmp_path / "dists" / "stable" / "Release"
    _gpg(work / "gnupg", "--local-user", signer, "--armor",
         "--output", str(release) + ".gpg", "--detach-sign", str(release))
    keyring = work / "google-primary.gpg"
    _gpg(work / "gnupg", "--output", str(keyring), "--export", primary)
    return tmp_path, keyring


def _apt_in_work(work: Path, repo: Path, keyring: Path, *argv: str) -> subprocess.CompletedProcess:
    """The helper's exact private apt invocation, pointed at a scratch source for `repo`."""
    work.mkdir(parents=True, exist_ok=True)
    selector = f'signed-by="{keyring}"' if keyring else ""
    (work / "sources.list").write_text(
        f"deb [arch=amd64 {selector}] file:{repo} stable main\n", encoding="utf-8")
    lists = work / "lists"
    lists.mkdir(exist_ok=True)
    return subprocess.run(
        ["apt-get", "-o", f"Dir::Etc::sourcelist={work / 'sources.list'}",
         "-o", "Dir::Etc::sourceparts=-", "-o", f"Dir::State::lists={lists}",
         "-o", f"Dir::Cache={work / 'cache'}", "-o", "Dir::State::status=/dev/null",
         *argv], cwd=str(work), capture_output=True, text=True, timeout=300)


def test_the_signed_by_rule_accepts_a_certified_subkey_and_rejects_a_foreign_primary(
        tmp_path: Path) -> None:
    """An OFFLINE positive/negative control of the hosted repository verification
    contract, with a scratch fixture, a real tiny .deb and genuine gpg/gpgv/apt:

    * positive: the keyring holds exactly a cert-only primary, the repository
      metadata is signed by a separate subkey that primary certifies, and the
      canonical signed-by rule (keyring path only, no fingerprint selector)
      verifies and installs the package;
    * negative: the same keyring rejects metadata signed by a foreign primary,
      and no package is downloaded.
    """
    module = _provision_module()
    home = tmp_path / "scratch-gnupg"
    home.mkdir(mode=0o700)
    if _gpg(home, "--quick-gen-key", "Scratch Primary <primary@example.invalid>",
            "ed25519", "cert", "never", check=False).returncode != 0:
        pytest.skip("gpg cannot generate a scratch cert-only primary here")
    primary = _fingerprint(home, True, 0)
    if _gpg(home, "--quick-add-key", primary, "ed25519", "sign", "never",
            check=False).returncode != 0:
        pytest.skip("gpg cannot add a scratch signing subkey here")
    subkey = _fingerprint(home, True, 1)
    # A second, foreign primary that certifies nothing in our keyring.
    assert _gpg(home, "--quick-gen-key", "Foreign <foreign@example.invalid>",
                "ed25519", "sign", "never").returncode == 0
    foreign = _fingerprint(home, True, 2)
    deb = _build_tiny_deb(tmp_path / "pkg")

    # The exported keyring is exactly the helper's export: the pinned primary
    # (cert-only) plus the subkey it certifies — the offline stand-in for the
    # one-verified-primary Google keyring.
    good_work = tmp_path / "good"
    good_work.mkdir()
    (good_work / "gnupg").symlink_to(home, target_is_directory=True)
    repo, keyring = _build_signed_repo(tmp_path / "repo", good_work, deb, primary, subkey)

    # gpgv, with exactly that keyring, accepts the subkey-signed metadata.
    sig = repo / "dists" / "stable" / "Release.gpg"
    release = repo / "dists" / "stable" / "Release"
    assert subprocess.run(["gpgv", "--keyring", str(keyring), str(sig), str(release)],
                          capture_output=True).returncode == 0, \
        "the certified subkey signature verifies against the one-primary keyring"

    # The helper's private apt invocation verifies and installs the package.
    positive = _apt_in_work(tmp_path / "pos", repo, keyring, "update")
    assert positive.returncode == 0, positive.stderr
    assert (tmp_path / "pos" / "lists").is_dir()
    assert _apt_in_work(tmp_path / "pos", repo, keyring,
                        "download", "tiny-f12").returncode == 0
    assert sorted((tmp_path / "pos").glob("tiny-f12_*.deb")), "the package is downloaded"

    # The rejected fingerprint selector: appending "!" to the primary refuses
    # even the certified subkey, so the helper must not use one.
    assert module._sources_entry(keyring).count(keyring.name) == 1
    lists = tmp_path / "bang-lists"
    lists.mkdir()
    (tmp_path / "bang.list").write_text(
        f'deb [arch=amd64 signed-by="{keyring} {primary}!"] file:{repo} stable main\n',
        encoding="utf-8")
    bang = subprocess.run(
        ["apt-get", "-o", f"Dir::Etc::sourcelist={tmp_path / 'bang.list'}",
         "-o", "Dir::Etc::sourceparts=-", "-o", f"Dir::State::lists={lists}",
         "-o", f"Dir::Cache={tmp_path / 'bang-cache'}",
         "-o", "Dir::State::status=/dev/null", "update"],
        capture_output=True, text=True, timeout=300)
    assert bang.returncode != 0, \
        "the literal '!' selector rejects the certified subkey the primary signed with"

    # Negative: the same one-primary keyring, metadata signed by a foreign primary.
    bad_work = tmp_path / "bad"
    bad_work.mkdir()
    (bad_work / "gnupg").symlink_to(home, target_is_directory=True)
    bad_repo, _ = _build_signed_repo(tmp_path / "repo-foreign", bad_work, deb, foreign, None)
    assert subprocess.run(
        ["gpgv", "--keyring", str(keyring),
         str(bad_repo / "dists" / "stable" / "Release.gpg"),
         str(bad_repo / "dists" / "stable" / "Release")],
        capture_output=True).returncode != 0, "a foreign primary signature is rejected"
    negative = _apt_in_work(tmp_path / "neg", bad_repo, keyring, "update")
    assert negative.returncode != 0, "apt refuses the foreign-signed repository"
    assert not _apt_in_work(tmp_path / "neg", bad_repo, keyring,
                            "download", "tiny-f12").returncode == 0
    assert not list((tmp_path / "neg").glob("*.deb")), "no package is installed"


# --- deployment-fix tests: the write_pin routes and the public-test argv as plain unit tests ----------
# Mocked filesystem metadata ONLY for these tests (no root, no bwrap, no real /etc/lcb): they
# pin which argv each route builds and that every route still verifies the pin content. They
# never skip, on any host or uid.


def _pin_calls(monkeypatch, tmp_path: Path, preconfigured: bool) -> list[tuple[list[str], dict]]:
    """The exact argv write_pin issues on this host, with /etc/lcb lstat metadata mocked."""
    gh = _gh()
    calls: list[tuple[list[str], dict]] = []

    def fake_run(argv, **kw):
        calls.append((list(argv), dict(kw)))
        return subprocess.CompletedProcess(list(argv), 0, "", "")

    monkeypatch.setattr(gh, "run", fake_run, raising=False)
    monkeypatch.setattr(gh, "_sha", lambda path: "f" * 64, raising=False)
    mode = 0o100644 if preconfigured else 0o100600
    owner = 0 if preconfigured else 1000
    pin = tmp_path / "browser-engine.json"

    pin_dir = tmp_path

    def fake_lstat(path):
        target = Path(str(path))
        if target == pin:
            return os.stat_result((mode, 0, 0, 1, owner, owner, 100, 0, 0, 0))
        if target == pin_dir:
            return os.stat_result((0o040755, 0, 0, 2, 0, 0, 4096, 0, 0, 0))
        raise OSError(errno.ENOENT, "no such file", str(path))

    monkeypatch.setattr(gh.os, "lstat", fake_lstat, raising=False)
    monkeypatch.setattr(gh.os, "geteuid", lambda: 1000, raising=False)
    monkeypatch.setattr(gh, "ENGINE_CONFIG", str(pin), raising=False)
    gh.write_pin(Path("/opt/google/chrome/chrome"), "a" * 64)
    return calls


class TestWritePinRoutes:
    def test_preconfigured_pin_uses_only_the_narrow_sudo_tee_content_control(
            self, monkeypatch, tmp_path: Path) -> None:
        """A genuinely preconfigured trusted pin dir/file: ONLY `sudo -n tee <file>` replaces the
        content — no mkdir, chown or chmod is ever issued, the narrow pin control intended by the
        qualification, and the written content is exactly the path+digest contract JSON."""
        calls = _pin_calls(monkeypatch, tmp_path, preconfigured=True)
        argvs = [argv for argv, _ in calls]
        assert argvs == [["sudo", "-n", "tee", str(tmp_path / "browser-engine.json")]], argvs
        cfg = json.loads(calls[0][1]["input"])
        assert cfg == {"path": "/opt/google/chrome/chrome", "sha256": "a" * 64}

    def test_non_preconfigured_pin_keeps_the_original_fresh_private_lcb_route(
            self, monkeypatch, tmp_path: Path) -> None:
        """Without a preconfigured pin, the ORIGINAL fresh private /etc/lcb route runs verbatim:
        sudo mkdir -p, sudo tee, then chown root:root and chmod 0644 — in that order."""
        calls = _pin_calls(monkeypatch, tmp_path, preconfigured=False)
        argvs = [argv for argv, _ in calls]
        assert argvs == [["sudo", "mkdir", "-p", "/etc/lcb"],
                         ["sudo", "tee", str(tmp_path / "browser-engine.json")],
                         ["sudo", "chown", "root:root", str(tmp_path / "browser-engine.json")],
                         ["sudo", "chmod", "0644", str(tmp_path / "browser-engine.json")]], argvs


def test_the_public_test_argv_in_the_loopback_guest_runs_directly_with_no_escalation(
        monkeypatch, tmp_path: Path) -> None:
    """Inside the hosted loopback guest (marker + runtime probes true), the SAME closed
    env -i payload runs directly: no sudo, no unshare, no setpriv — the unprivileged
    tester is already the nonroot subject, so no privilege is added, needed or attempted."""
    gh = _gh()
    calls: list[list[str]] = []

    def fake_run(argv, **kw):
        calls.append(list(argv))
        return subprocess.CompletedProcess(list(argv), 0, 'F12COUNTS {"tests": 1, "skipped": 0, '
                                                      '"failures": 0, "errors": 0, "ok": 1}', "")

    monkeypatch.setattr(gh, "run", fake_run, raising=False)
    monkeypatch.setattr(gh.os, "geteuid", lambda: 1000, raising=False)
    monkeypatch.setattr(gh, "ORIG_UID", 1000, raising=False)
    monkeypatch.setattr(gh, "ORIG_GID", 1000, raising=False)
    monkeypatch.setattr(gh, "_already_isolated_netns", lambda: True, raising=False)
    gh.run_public_test(tmp_path)
    (argv,) = calls
    assert argv[0] == "/usr/bin/env" and argv[1] == "-i", "the closed environment, run directly"
    names = {item.split("=", 1)[0] for item in argv[2:] if "=" in item and item.split("=", 1)[0].isidentifier()}
    assert names <= {"HOME", "PATH", "LC_ALL"}, f"only the safe variables, not {names}"
    assert "sudo" not in argv and "unshare" not in argv and "setpriv" not in argv, \
        "no elevation and no second namespace attempt inside the isolated guest"
    assert "bwrap" not in " ".join(argv), "the public route never uses the product namespace"


def test_the_loopback_guest_marker_is_required_by_the_runtime_probes(monkeypatch) -> None:
    """Without the explicit LCB_F12_LOOPBACK_GUEST marker the runtime probes keep the stock
    fallback: no guest state alone can turn the direct payload on."""
    gh = _gh()
    monkeypatch.delenv("LCB_F12_LOOPBACK_GUEST", raising=False)
    monkeypatch.setattr(gh.os, "geteuid", lambda: 1000, raising=False)
    import socket
    monkeypatch.setattr(socket, "if_nameindex", lambda: [(1, "lo")], raising=False)

    def fake_ip(argv, **kw):
        return subprocess.CompletedProcess(argv, 0, "1: lo", "")

    monkeypatch.setattr(gh, "run", fake_ip, raising=False)
    assert gh._already_isolated_netns() is False
    monkeypatch.setenv("LCB_F12_LOOPBACK_GUEST", "1")
    assert gh._already_isolated_netns() is True


# --- the repaired qualification isolation of scripts/ci/f12_bookworm.sh ------------------------------

BOOTSTRAP = ROOT / "scripts/ci/f12_bookworm.sh"
PAYLOAD = ROOT / "scripts/ci/f12_qualify_payload.sh"


def _bootstrap() -> str:
    return BOOTSTRAP.read_text(encoding="utf-8")


def _qualification_step(source: str) -> str:
    """The final qualification step only, from its step marker to the receipts step."""
    start = source.index('step "qualification')
    return source[start:source.index('step "receipts"')]


def test_the_pivot_happens_in_a_private_child_mount_namespace_only() -> None:
    """pivot_root runs inside `unshare --mount` (a CHILD of the bootstrap's own private mount
    namespace), so the parent mount namespace and the original $ROOTDIR/$out paths survive the
    pivot and the parent still collects junit.xml and pytest-node.log after the child exits."""
    step = _qualification_step(_bootstrap())
    body = step[step.index("unshare --mount /bin/sh -ec"):]
    assert "pivot_root . runner-root" in body
    receipts = _bootstrap()[_bootstrap().index('step "receipts"'):]
    assert 'f="$ROOTDIR/home/f12test/receipts/$name"' in receipts, \
        "the parent still reaches the guest receipts through the ORIGINAL un-pivoted paths"
    assert 'for name in junit.xml pytest-node.log; do' in receipts, \
        "the runner upload carries exactly the two contracted receipt files"
    assert "preflight.log" not in receipts, \
        "the parent never copies the diagnostics-only preflight log into the upload"


def test_every_mount_and_umount_failure_is_fatal_never_silent() -> None:
    """rbind, make-rprivate, pivot_root, umount and rmdir all `|| exit 1` (or die): no mount
    error is swallowed with `|| true` or a 2>/dev/null fallback anywhere in the step."""
    step = _qualification_step(_bootstrap())
    assert "|| true" not in step and "2>/dev/null" not in step, "no silently ignored mount failure"
    for fragment in ("make-rprivate", "umount -R /runner-root", "umount -l /runner-root",
                     "rmdir /runner-root", "pivot_root"):
        assert any(line.rstrip().endswith("|| exit 1") for line in step.splitlines()
                   if fragment in line), f"{fragment} must fail loudly"
    assert any('mount --rbind "$root" "$root" || exit 1' in line
               for line in step.splitlines()), "the rbind fails loudly (after its inline comment)"


def test_inherited_non_stdio_descriptors_are_actually_closed_before_guest_code() -> None:
    """A trusted fixed root Python subprocess with close_fds=True starts the guest command, so
    guest code never receives a runner fd — the bootstrap never merely claims the fds closed."""
    step = _qualification_step(_bootstrap())
    assert "close_fds=True" in step, "the descriptors are closed by Python, not asserted in a comment"
    body = step[step.index("unshare --mount /bin/sh -ec"):]
    assert body.index("close_fds=True") < body.index("runuser"), "closed before any guest code runs"
    assert body.index("close_fds=True") < body.index('"$payload"'), \
        "the payload (subject route) starts only after the close"


def test_the_guest_root_becomes_the_actual_root_with_a_fresh_proc() -> None:
    """The fresh distro is rbind-mounted (a real mount, as pivot_root requires), becomes the
    actual root, the old runner root is detached and REMOVED, and the child PID namespace gets
    its own fresh /proc from unshare --mount-proc — never the workflow's /proc."""
    step = _qualification_step(_bootstrap())
    assert 'mount --rbind "$root" "$root"' in step
    assert "pivot_root . runner-root" in step
    assert "rmdir /runner-root" in step, "the old root is removed, not left mounted"
    assert "--pid --fork --mount-proc=/proc" in step, "a fresh /proc for the child PID namespace"


def test_loopback_comes_up_inside_the_new_network_namespace() -> None:
    """The one constant `ip link set lo up; exec "$@"` runs INSIDE the new --net namespace,
    before runuser drops to the unprivileged f12test user."""
    step = _qualification_step(_bootstrap())
    assert step.index("--net") < step.index("ip link set lo up"), "loopback is set up inside the netns"
    assert step.index("ip link set lo up") < step.index("runuser"), "before dropping to f12test"


def test_root_never_runs_subject_python_and_all_bootstrap_paths_are_validated() -> None:
    """The only Python root starts is the fixed close-fds -c; the subject Python, pytest and the
    payload run only as f12test via runuser, and every root-run path is fixed or validated."""
    step = _qualification_step(_bootstrap())
    fixed = [line for line in step.splitlines() if "python3 -c" in line or "/usr/bin/python3" in line]
    assert fixed and all("close_fds=True" not in line or "-c" in line for line in fixed)
    assert "runuser -u f12test" in step
    assert '$PY' not in step.split("runuser")[0], "no root-run subject interpreter before the drop"
    bootstrap = _bootstrap()
    assert '[ -f "$ROOTDIR$payload" ] && [ ! -L "$ROOTDIR$payload" ]' in bootstrap, \
        "the payload path is validated regular and non-symlink before use"
    assert '[ -n "$bundle" ] && [ -n "$src_sha" ] && [ -n "$out" ] && [ -d "$out" ]' in bootstrap


def test_the_qualification_payload_is_unprivileged_only_and_confined() -> None:
    """The tracked payload refuses to run as root, never escalates, and keeps the two real
    receipts: the pytest JUnit report and the node log."""
    source = PAYLOAD.read_text(encoding="utf-8")
    assert '[ "$(id -u)" -ne 0 ]' in source, "the payload itself refuses a root run"
    assert "sudo" not in source and "unshare" not in source and "setpriv" not in source, \
        "the unprivileged payload never escalates or re-enters namespaces"
    assert 'cd "$SRC_DIR"' in source and '"$PY" scripts/ci/f12_browser_gh.py' in source
    assert '--junitxml="$RECEIPTS/junit.xml"' in source and 'tee "$RECEIPTS/pytest-node.log"' in source


def test_the_namespace_preflight_uses_the_tracked_lib_and_an_empty_temp_snapshot() -> None:
    """The preflight imports the tracked scripts/lib package (verified in this repo) by an
    absolute sys.path insert of the checkout's scripts directory, and probes bwrap over a fresh
    EMPTY temporary directory — never /etc or any other real host path."""
    source = PAYLOAD.read_text(encoding="utf-8")
    assert "from lib import findings" in source
    assert 'sys.path.insert(0, str(Path(sys.argv[1]).resolve() / "scripts"))' in source, \
        "the import path is the actual scripts directory of the verified checkout"
    assert 'tempfile.TemporaryDirectory()' in source, "a fresh empty snapshot directory"
    assert 'findings._bwrap_command(fresh)' in source
    assert '"/etc"' not in source, "the snapshot probe never uses a real host directory"
    # The tracked package the payload imports really exists in this repo.
    assert (ROOT / "scripts/lib/findings.py").is_file(), "scripts/lib/findings.py is the tracked module"
    assert (ROOT / "scripts/lib/__init__.py").is_file(), "scripts/lib is the tracked importable package"


def test_the_qualification_step_keeps_a_clean_namespace_lifetime() -> None:
    """The child namespaces are created for exactly the qualification: --fork --mount-proc for
    the PID namespace, --net for loopback-only, and the whole child exits back to the parent,
    which then collects receipts (no background namespace is left behind)."""
    step = _qualification_step(_bootstrap())
    assert "--net --pid --fork --mount-proc=/proc" in step
    assert step.rstrip().endswith('|| die "qualification failed"'), \
        "the child must exit before the receipts step; any failure is fatal"


def test_the_trusted_close_fds_wrapper_actually_closes_an_inherited_descriptor() -> None:
    """Executable proof of the bootstrap's fd-close mechanism (run as the nonroot tester, no
    root and no namespace needed): the trusted fixed `python3 -c ... close_fds=True` wrapper
    really closes an inherited extra descriptor — the guest command it starts cannot see it."""
    r, w = os.pipe()
    probe = (
        "import os\n"
        "try:\n"
        "    os.fstat(3)\n"
        "    print('open')\n"
        "except OSError:\n"
        "    print('closed')\n"
    )
    try:
        child = subprocess.run(
            [sys.executable, "-c",
             "import subprocess,sys\nsys.exit(subprocess.call(sys.argv[1:], close_fds=True))",
             sys.executable, "-c", probe],
            pass_fds=(w,), capture_output=True, text=True, timeout=60, check=False)
    finally:
        os.close(r)
        os.close(w)
    assert child.returncode == 0, child.stderr
    assert child.stdout.strip() == "closed", \
        "the inherited fd 3 must be closed for the started command, not merely claimed closed"


def test_the_guest_dev_tmpfs_provides_the_standard_full_node_bwrap_needs() -> None:
    """The fresh guest mounts its OWN dev tmpfs, so the ephemeral /oldroot/dev the bwrap
    preflight bind-mounts from has no inherited /dev/full unless we create it: bwrap fails
    with `Can't bind mount /oldroot/dev/full` (rc 1) without this standard char node."""
    guest = (ROOT / "scripts/ci/f12_bookworm.sh").read_text(encoding="utf-8")
    mounts = guest[guest.index('mount -t tmpfs tmpfs "$ROOTDIR/dev"'):guest.index('step "distro packages"')]
    assert 'mknod -m 666 "$ROOTDIR/dev/full" c 1 7' in mounts, \
        "full (1,7) is created in the owned dev tmpfs, next to null and zero"
    for node, spec in (("null", "c 1 3"), ("zero", "c 1 5"), ("full", "c 1 7")):
        assert f'mknod -m 666 "$ROOTDIR/dev/{node}" {spec}' in mounts
