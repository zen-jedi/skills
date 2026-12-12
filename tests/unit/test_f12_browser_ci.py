"""Focused dry checks for the F12 hosted browser qualification CI (workflow shape and JUnit parser).

No runner, engine or network is needed: the workflow file is parsed as YAML and its
environment-setup steps asserted, and `scripts/ci/f12_browser_node.py` is run against
synthetic minimal JUnit reports for the correct, erroring and skipped shapes. These are
dry conformance checks only; the real qualification runs on GitHub Actions.
"""

from __future__ import annotations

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
    setup = next(s for s in steps if "setup-python" in str(s.get("uses", "")))
    assert setup["with"]["python-version"] == "3.11", "ubuntu-22.04 stock python3 is 3.10; the suite needs 3.11+"
    uses = [str(s.get("uses", "")) for s in steps]
    assert any(u.startswith("actions/checkout@") for u in uses)
    assert any(u.startswith("actions/upload-artifact@") for u in uses), "receipts must be retained"


def test_the_workflow_runs_the_exact_node_and_parses_the_real_junit_report() -> None:
    run_steps = [s for s in _workflow()["jobs"]["qualify"]["steps"] if "run" in s]
    node_step = next(s for s in run_steps if "test_browser_driver_render_runs_where_a_qualified_engine_is_pinned" in s["run"])
    assert "--junitxml=" in node_step["run"], "the node run must produce a real JUnit report"
    assert "tests/unit/test_service_profiles.py" in node_step["run"]
    assert "junit_family=xunit1" in node_step["run"], \
        "the default xunit2 report omits the testcase `file` attribute the parser matches on"
    assert "--junit-prefix=" in node_step["run"], "classname must not be prefixed"
    parse = next(s for s in run_steps if "f12_browser_node.py" in s["run"])
    assert "junit.xml" in parse["run"]
    # The qualification program itself runs before the node, on the same interpreter.
    assert any("scripts/ci/f12_browser_gh.py" in s["run"] for s in run_steps)
    assert not any("--no-sandbox" in s["run"] for s in run_steps), "the engine sandbox is never disabled"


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
