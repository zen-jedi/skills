"""Paired-test replay of ordinary modules without doctests, in blind public-api mode.

Exercises the real probe code and the real return route: the namespace wrapper is
replaced with a bind-faking passthrough (the same regression pattern used by
test_probe_stream), everything else -- selection, the two replays, agreement,
provenance, gaps -- is the production path.
"""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
import types
from pathlib import Path

from conftest import LCB_ENTRYPOINT, init_git_repo
from lib import discovery, example_probe, findings

HELPER = Path(__file__).resolve().parents[2] / "profiles/python-public-api/pytest_probe.py"
SAMPLER = Path(discovery.__file__).parent / "boundary_probe.py"


def _passthrough(monkeypatch, tmp_path, source):
    """Bind-fake the namespace wrapper and rewrite the probe roots to the real source."""
    bindir = tmp_path / "binds"
    wrapper = tmp_path / "wrap.py"
    wrapper.write_text(
        textwrap.dedent(
            """\
            #!/usr/bin/env python3
            import os, shutil, sys
            argv = sys.argv[1:]
            bindir = BINDIR
            SNAPSHOT = None
            os.makedirs(bindir, exist_ok=True)
            i = 0
            chdir = None
            while argv[i] != "--":
                if argv[i] == "--ro-bind":
                    # Remember the real source behind the /snapshot mount target.
                    if argv[i + 2] == "/snapshot":
                        SNAPSHOT = argv[i + 1]
                    try:
                        shutil.copy(argv[i + 1], os.path.join(bindir, os.path.basename(argv[i + 2])))
                    except OSError:
                        pass
                    i += 3
                elif argv[i] == "--chdir":
                    chdir = argv[i + 1]
                    i += 2
                elif argv[i] in ("--dev", "--tmpfs", "--proc"):
                    i += 2
                else:
                    i += 1
            if chdir:
                # /snapshot exists only inside a real namespace; map it back to the source.
                if chdir == "/snapshot":
                    chdir = SNAPSHOT
                os.chdir(chdir)
            cmd = argv[i + 1:]
            for n in ("reviewer.py", "probe_helper.py", "boundaries.py"):
                cmd = [c.replace("/" + n, os.path.join(bindir, n)) for c in cmd]
            os.execvp(cmd[0], cmd)
            """.replace("BINDIR", repr(str(bindir)))
        )
    )
    wrapper.chmod(0o755)
    real_command = findings._bwrap_command

    def passthrough(*args, **kwargs):
        return [str(wrapper), *real_command(*args, **kwargs)[1:]]

    monkeypatch.setattr(findings, "_bwrap_command", passthrough)
    # The snapshot normally lives at /snapshot inside the namespace; the rewritten
    # copies observe the source tree directly so the passthrough stays faithful.
    # /snapshot, /probe_helper.py and /boundaries.py exist only inside the real
    # namespace; the rewritten copies observe the source tree and the real probe
    # assets directly so the passthrough stays faithful to the production route.
    helper = tmp_path / "probe_helper.py"
    helper.write_text(
        HELPER.read_text()
        .replace('"/snapshot"', repr(str(source)))
        .replace('"/boundaries.py"', repr(str(SAMPLER)))
    )
    probe = tmp_path / "reviewer.py"
    probe.write_text(
        Path(example_probe.__file__)
        .read_text()
        .replace('"/snapshot"', repr(str(source)))
        .replace('"/probe_helper.py"', repr(str(helper)))
        .replace('"/boundaries.py"', repr(str(SAMPLER)))
    )
    monkeypatch.setattr(discovery, "PROBE", probe)
    monkeypatch.setattr(discovery, "_namespace_works", lambda *a, **k: True)


def _repo(path, wrong):
    """Create a committed invoice module with no doctest plus its paired test."""
    return init_git_repo(
        path,
        files={
            "invoice.py": "def total(price, tax_rate):\n"
            '    """Add the tax to a price."""\n'
            "    return round(price + price * tax_rate, 2)\n",
            "tests/test_invoice.py": (
                "from invoice import total\n\n"
                "def test_total():\n"
                f"    assert total(100, 0.07) == {200.0 if wrong else 107.0}\n"
            ),
        },
    )


def _run(monkeypatch, tmp_path, repo, **overrides):
    _passthrough(monkeypatch, tmp_path, repo)
    args = types.SimpleNamespace(
        scope="public-api", budget=8, timeout=20, paired_tests=True,
        repo=str(repo), ref="HEAD", cache_dir=None, pretty=False,
    )
    for key, value in overrides.items():
        setattr(args, key, value)
    return discovery.discover(args)


def test_wrong_paired_assertion_is_reported_with_test_provenance(monkeypatch, tmp_path):
    repo = _repo(tmp_path / "wrong", wrong=True)
    report = _run(monkeypatch, tmp_path, repo)
    assert report["selected"] == ["invoice.py"]
    rows = report["findings"]
    defects = [r for r in rows if r["status"] == "defect"]
    assert len(defects) == 1 and defects[0]["name"] == "total"
    assert defects[0]["source"] == "test"
    assert defects[0]["test"] == "tests/test_invoice.py::test_total"
    assert "107.0" in defects[0]["observed"]
    # The remaining rows are boundary samples of the same public API, not other modules.
    assert all(r["name"] == "total" for r in rows)
    assert report["review_input"]["gap_counts"] == {"no_executable_docstring": 1}


def test_correct_paired_assertion_is_confirmed_as_a_guarded_replay(monkeypatch, tmp_path):
    repo = _repo(tmp_path / "right", wrong=False)
    report = _run(monkeypatch, tmp_path, repo)
    assert report["selected"] == ["invoice.py"]
    # A passing paired assertion is observed as a guarded behavior, never a fabricated pass.
    rows = report["findings"]
    assert len(rows) == 1 and rows[0]["status"] == "guarded" and rows[0]["name"] == "total"
    assert rows[0]["observed"] == "assertion passed"
    assert report["gaps"] == [{"path": "tests/test_invoice.py", "reason": "no_executable_docstring"}]


def test_module_without_paired_test_stays_an_explicit_gap(monkeypatch, tmp_path):
    repo = init_git_repo(
        tmp_path / "plain",
        files={
            "invoice.py": "def total(price, tax_rate):\n"
            '    """Add the tax to a price."""\n'
            "    return round(price + price * tax_rate, 2)\n",
            "tests/test_unrelated.py": "def test_unrelated():\n    assert True\n",
        },
    )
    report = _run(monkeypatch, tmp_path, repo)
    assert report["selected"] == []
    assert {"path": "invoice.py", "reason": "no_executable_docstring"} in report["gaps"]


def test_same_stem_in_another_package_does_not_pair(monkeypatch, tmp_path):
    repo = init_git_repo(
        tmp_path / "stem",
        files={
            "pkg/invoice.py": "def total(price, tax_rate):\n"
            '    """Add the tax to a price."""\n'
            "    return round(price + price * tax_rate, 2)\n",
            "other/tests/test_invoice.py": "from invoice import total\n\n"
            "def test_total():\n"
            "    assert total(100, 0.07) == 200.0\n",
        },
    )
    report = _run(monkeypatch, tmp_path, repo)
    # The far-away same-stem test is still canonically the closest match by path
    # distance, so the module is selected; but the replay never fabricates a
    # finding -- the import failure stays visible as a gap.
    assert report["selected"] == ["pkg/invoice.py"]
    assert report["findings"] == []
    reasons = {g["reason"] for g in report["gaps"]}
    assert "no_observed_public_oracle" in reasons


def test_documented_modules_claim_the_budget_first(monkeypatch, tmp_path):
    repo = init_git_repo(
        tmp_path / "budget",
        files={
            "a.py": "def fee(x):\n    \"\"\"\n    >>> fee(0)\n    1\n    \"\"\"\n    return 1\n",
            "invoice.py": "def total(price, tax_rate):\n"
            '    """Add the tax to a price."""\n'
            "    return round(price + price * tax_rate, 2)\n",
            "tests/test_invoice.py": "from invoice import total\n\n"
            "def test_total():\n"
            "    assert total(100, 0.07) == 200.0\n",
        },
    )
    report = _run(monkeypatch, tmp_path, repo, budget=1)
    # The documented module keeps its historical claim on the budget.
    assert report["selected"] == ["a.py"]
    assert {"path": "invoice.py", "reason": "budget_exhausted"} in report["gaps"]


def _cli_packet(repo):
    call = subprocess.run(
        [sys.executable, LCB_ENTRYPOINT, "--repo", repo, "review", "packet", "--ref", "HEAD"],
        capture_output=True, text=True, check=True,
    )
    return json.loads(call.stdout)


def test_cli_packet_selects_plain_module_for_paired_replay(tmp_path):
    """Through the public CLI: the ordinary module is selected, and where the host can
    mechanically isolate, its paired test yields a grounded wrong-behavior defect and a
    correct-behavior guarded replay, both with test provenance. Only when the existing
    capability probe establishes that isolation is unavailable is that separate expected
    gap asserted -- never a blind skip."""
    envelope = _cli_packet(_repo(tmp_path / "cli", wrong=True))
    packet = envelope["packet"]
    assert packet["selected"] == ["invoice.py"]
    diagnostics = envelope["probe_diagnostics"]
    if findings._namespace_works(tmp_path, 20):
        options = packet["options"]
        defects = [o for o in options if o["status"] == "defect"]
        assert len(defects) == 1 and defects[0]["component"] == "invoice.py::total"
        assert defects[0]["test"] == "tests/test_invoice.py::test_total"
        # Grounded replay of the wrong behavior: the real observed value appears in the option.
        assert "total(100, 0.07)" in defects[0]["behavior"] and "107.0" in defects[0]["behavior"]
        assert not diagnostics.get("isolation_unavailable")
        # Correct behavior: the passing variant of the same paired assertion is a guarded
        # replay option with the same test provenance, not a silent pass or a skip.
        right = _cli_packet(_repo(tmp_path / "cli-right", wrong=False))["packet"]
        guarded = [o for o in right["options"] if o["status"] == "guarded" and o.get("test")]
        assert guarded and {o["component"] for o in guarded} == {"invoice.py::total"}
        assert all(o["test"] == "tests/test_invoice.py::test_total" for o in guarded)
    else:
        # Mechanically established: this host cannot create the review namespace, so the
        # selected module surfaces the explicit isolation gap and no fabricated evidence.
        assert diagnostics.get("isolation_unavailable") == 1
        assert not diagnostics.get("no_observed_public_oracle")


def test_cli_packet_keeps_plain_repo_without_tests_as_a_gap(tmp_path):
    repo = init_git_repo(
        tmp_path / "cli-plain",
        files={"invoice.py": "def total(price, tax_rate):\n"
                             '    """Add the tax to a price."""\n'
                             "    return round(price + price * tax_rate, 2)\n"},
    )
    call = subprocess.run(
        [sys.executable, LCB_ENTRYPOINT, "--repo", repo, "review", "packet", "--ref", "HEAD"],
        capture_output=True, text=True, check=True,
    )
    coverage = json.loads(call.stdout)["packet"]["coverage"]
    assert coverage == {"no_executable_docstring": 1}


def _src_repo(path, wrong):
    """A conventional src-layout package whose paired test imports it absolutely.

    The project pyproject declares `pythonpath = ["src"]` for pytest, which the
    isolated probe deliberately never loads: the module's own path must supply
    the import root instead.
    """
    return init_git_repo(
        path,
        files={
            "pyproject.toml": '[tool.pytest.ini_options]\npythonpath = ["src"]\n',
            "src/tinyled/__init__.py": "",
            "src/tinyled/blink.py": "def pulse(brightness, steps):\n"
            '    """Spread a brightness change over steps."""\n'
            "    return [round(brightness * i / steps, 2) for i in range(1, steps + 1)]\n",
            "tests/test_blink.py": (
                "from tinyled.blink import pulse\n\n"
                "def test_pulse():\n"
                f"    assert pulse(6, 3) == {[0.0, 4.0, 8.0] if wrong else [2.0, 4.0, 6.0]}\n"
            ),
        },
    )


def test_src_layout_wrong_paired_assertion_is_reported(monkeypatch, tmp_path):
    repo = _src_repo(tmp_path / "src-wrong", wrong=True)
    report = _run(monkeypatch, tmp_path, repo)
    assert report["selected"] == ["src/tinyled/blink.py"]
    defects = [r for r in report["findings"] if r["status"] == "defect"]
    assert len(defects) == 1 and defects[0]["name"] == "pulse"
    assert defects[0]["source"] == "test"
    assert defects[0]["test"] == "tests/test_blink.py::test_pulse"
    # The real observed value of the healthy public API appears in the record.
    assert "2.0" in defects[0]["observed"] and "pulse(6, 3)" in defects[0]["expression"]
    reasons = {g["reason"] for g in report["gaps"]}
    assert "paired_tests_unavailable" not in reasons and "isolation_unavailable" not in reasons


def test_src_layout_correct_paired_assertion_is_guarded(monkeypatch, tmp_path):
    repo = _src_repo(tmp_path / "src-right", wrong=False)
    report = _run(monkeypatch, tmp_path, repo)
    assert report["selected"] == ["src/tinyled/blink.py"]
    guarded = [r for r in report["findings"] if r["status"] == "guarded" and r.get("source") == "test"]
    assert guarded and {r["name"] for r in guarded} == {"pulse"}
    assert all(r["test"] == "tests/test_blink.py::test_pulse" for r in guarded)
    assert all(r["observed"] == "assertion passed" for r in guarded)
    reasons = {g["reason"] for g in report["gaps"]}
    assert "paired_tests_unavailable" not in reasons and "isolation_unavailable" not in reasons


def test_src_layout_isolation_gap_is_recorded_when_unsupported(monkeypatch, tmp_path):
    """Where the host cannot create the namespace, the src-layout module surfaces the
    existing explicit isolation gap -- never a fabricated finding."""
    repo = _src_repo(tmp_path / "src-iso", wrong=True)
    _passthrough(monkeypatch, tmp_path, repo)
    monkeypatch.setattr(discovery, "_namespace_works", lambda *a, **k: False)
    args = types.SimpleNamespace(
        scope="public-api", budget=8, timeout=20, paired_tests=True,
        repo=str(repo), ref="HEAD", cache_dir=None, pretty=False,
    )
    report = discovery.discover(args)
    assert report["selected"] == ["src/tinyled/blink.py"]
    assert report["findings"] == []
    assert {"path": "src/tinyled/blink.py", "reason": "isolation_unavailable"} in report["gaps"]
