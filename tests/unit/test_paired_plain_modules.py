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
from lib import discovery, example_probe, findings, isolation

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

    monkeypatch.setattr(isolation, "_bwrap_command", passthrough)
    # The snapshot normally lives at /snapshot inside the namespace; the rewritten
    # copies observe the source tree directly so the passthrough stays faithful.
    # /snapshot, /probe_helper.py and /boundaries.py exist only inside the real
    # namespace; the rewritten copies observe the source tree and the real probe
    # assets directly so the passthrough stays faithful to the production route.
    # V6 loads its read-only contract worker alongside both observer scripts.
    # The passthrough runs the rewritten helper here, outside the fake bindir.
    (tmp_path / "contracts.py").write_bytes((SAMPLER.parent / "contract_probe.py").read_bytes())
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
        repo=str(repo), ref="HEAD", cache_dir=None, pretty=False, ballot_version=5,
    )
    for key, value in overrides.items():
        setattr(args, key, value)
    return discovery.discover(args)


def test_wrong_paired_assertion_is_reported_with_test_provenance(monkeypatch, tmp_path):
    repo = _repo(tmp_path / "wrong", wrong=True)
    report = _run(monkeypatch, tmp_path, repo, ballot_version=6)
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
    report = _run(monkeypatch, tmp_path, repo, ballot_version=6)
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
    report = _run(monkeypatch, tmp_path, repo, ballot_version=6)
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
    report = _run(monkeypatch, tmp_path, repo, budget=1, ballot_version=6)
    # The documented module keeps its historical claim on the budget.
    assert report["selected"] == ["a.py"]
    assert {"path": "invoice.py", "reason": "budget_exhausted"} in report["gaps"]


def _cli_packet(repo, ballot_version=None, *, budget=None):
    argv = [sys.executable, LCB_ENTRYPOINT, "--repo", repo, "review", "packet", "--ref", "HEAD"]
    if budget is not None:
        argv += ["--budget", str(budget)]
    if ballot_version is not None:
        argv += ["--ballot-version", str(ballot_version)]
    call = subprocess.run(argv, capture_output=True, text=True, check=True)
    return json.loads(call.stdout)


def test_cli_packet_selects_plain_module_for_paired_replay(tmp_path):
    """Through the public CLI: the ordinary module is selected, and where the host can
    mechanically isolate, its paired test yields a grounded wrong-behavior defect and a
    correct-behavior guarded replay, both with test provenance. Only when the existing
    capability probe establishes that isolation is unavailable is that separate expected
    gap asserted -- never a blind skip."""
    envelope = _cli_packet(_repo(tmp_path / "cli", wrong=True), ballot_version=6)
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
        right = _cli_packet(_repo(tmp_path / "cli-right", wrong=False), ballot_version=6)["packet"]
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
    report = _run(monkeypatch, tmp_path, repo, ballot_version=6)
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
    report = _run(monkeypatch, tmp_path, repo, ballot_version=6)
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
        repo=str(repo), ref="HEAD", cache_dir=None, pretty=False, ballot_version=6,
    )
    report = discovery.discover(args)
    assert report["selected"] == ["src/tinyled/blink.py"]
    assert report["findings"] == []
    assert {"path": "src/tinyled/blink.py", "reason": "isolation_unavailable"} in report["gaps"]


def _param_repo(path, wrong):
    """A committed module plus a parametrized paired test over two inputs."""
    return init_git_repo(
        path,
        files={
            "invoice.py": (
                "def total(price, tax_rate):\n"
                '    """Add the tax to a price."""\n'
                "    return round(price + price * tax_rate, 2)\n"
            ),
            "tests/test_invoice.py": (
                "import pytest\n"
                "from invoice import total\n\n"
                "@pytest.mark.parametrize('price,rate,want', "
                f"[(100, 0.07, {999.0 if wrong else 107.0}), (50, 0.1, 55.0)])\n"
                "def test_total(price, rate, want):\n"
                "    assert total(price, rate) == want\n"
            ),
        },
    )


def test_parametrized_passing_inputs_get_distinct_verified_witnesses(monkeypatch, tmp_path):
    repo = _param_repo(tmp_path / "param-right", wrong=False)
    report = _run(monkeypatch, tmp_path, repo, ballot_version=6)
    assert report["selected"] == ["invoice.py"]
    rows = [r for r in report["findings"] if r.get("source") == "test"]
    # Two distinct parametrized inputs of the same assertion line each carry a
    # verified concrete call witness naming the actual input exercised.
    assert {r.get("witness") for r in rows} == {"total(100, 0.07)", "total(50, 0.1)"}
    assert all(r["observed"] == "assertion passed" for r in rows)
    assert all(r["test"].startswith("tests/test_invoice.py::test_total[") for r in rows)


def test_plain_literal_case_keeps_its_witness(monkeypatch, tmp_path):
    repo = init_git_repo(
        tmp_path / "plain-literal",
        files={
            "invoice.py": (
                "def total(price, tax_rate):\n"
                '    """Add the tax to a price."""\n'
                "    return round(price + price * tax_rate, 2)\n"
            ),
            "tests/test_invoice.py": (
                "from invoice import total\n\n"
                "def test_total():\n"
                "    assert total(100, 0.07) == 107.0\n"
            ),
        },
    )
    report = _run(monkeypatch, tmp_path, repo, ballot_version=6)
    rows = [r for r in report["findings"] if r.get("source") == "test"]
    assert rows and rows[0]["witness"] == "total(100, 0.07)"


def test_parametrized_failure_keeps_assertion_and_carries_witness(monkeypatch, tmp_path):
    repo = _param_repo(tmp_path / "param-wrong", wrong=True)
    report = _run(monkeypatch, tmp_path, repo, ballot_version=6)
    defects = [r for r in report["findings"] if r["status"] == "defect"]
    assert len(defects) == 1 and defects[0]["source"] == "test"
    assert defects[0]["witness"] == "total(100, 0.07)"
    assert "107.0" in defects[0]["observed"]
    assert defects[0]["expected"].startswith("assert ")


def test_unsupported_shapes_keep_the_existing_evidence(monkeypatch, tmp_path):
    """Ambiguous or dynamic shapes -- a second call on one line, a compound
    condition, a call/lambda equality oracle, an indirect call -- keep the
    existing evidence with no witness at all."""
    repo = init_git_repo(
        tmp_path / "unsupported",
        files={
            "invoice.py": (
                "def total(price, tax_rate):\n"
                '    """Add the tax to a price."""\n'
                "    return round(price + price * tax_rate, 2)\n"
            ),
            "tests/test_invoice.py": (
                "from invoice import total\n\n"
                "def oracle(x):\n"
                "    return x\n\n"
                "def test_total():\n"
                "    assert total(100, 0.07) == total(100, 0.07)\n"
                "    assert total(100, 0.07) == 107.0 or total(100, 0.0) == 100.0\n"
                "    assert total(100, 0.07) == oracle(107.0)\n"
                "    helper = lambda v: v\n"
                "    assert total(100, 0.07) == helper(107.0)\n"
            ),
        },
    )
    report = _run(monkeypatch, tmp_path, repo, ballot_version=6)
    rows = [r for r in report["findings"] if r.get("source") == "test"]
    assert rows and all("witness" not in r for r in rows)
    assert all(r["observed"] == "assertion passed" for r in rows)


def test_witness_prefix_and_distinct_inputs_in_packet(monkeypatch, tmp_path):
    from lib import review_packet

    repo = _param_repo(tmp_path / "param-packet", wrong=False)
    report = _run(monkeypatch, tmp_path, repo, ballot_version=6)
    # Both distinct previously verified concrete inputs stay discoverable in the
    # packet within existing budgets: the witness is the behavior prefix and the
    # distinct witness keeps the rows from being deduplicated away.
    packet = review_packet.blind(repo, report, 6)
    behaviors = [o["behavior"] for o in packet["options"] if o["status"] == "guarded" and o.get("test")]
    assert any(b.startswith("total(100, 0.07) | ") for b in behaviors)
    assert any(b.startswith("total(50, 0.1) | ") for b in behaviors)
    assert all("assert total(price, rate) == want" in b for b in behaviors)


def test_witness_literal_rendering_is_bounded_and_exact(monkeypatch, tmp_path):
    """Exact builtin scalars and containers render as literals; anything else --
    oversized, non-finite, or a custom object -- keeps the existing evidence."""
    repo = init_git_repo(
        tmp_path / "bounded",
        files={
            "ar.py": (
                "def scale(points, factor):\n"
                '    """Scale points by a factor."""\n'
                "    if isinstance(points, dict):\n"
                "        return {k: [round(v * factor, 2) for v in vs] for k, vs in points.items()}\n"
                "    if points and isinstance(points[0], (list, tuple)):\n"
                "        return [type(row)([round(v * factor, 2) for v in row]) for row in points]\n"
                "    if isinstance(points, tuple):\n"
                "        return tuple(round(p * factor, 2) for p in points)\n"
                "    return [round(p * factor, 2) for p in points]\n"
            ),
            "tests/test_ar.py": (
                "from ar import scale\n\n"
                "def test_scale():\n"
                "    assert scale([1, 2], 0.5) == [0.5, 1.0]\n"
                "    assert scale(list(range(100)), 1) == list(range(100))\n"
                "    assert scale({'k': [1]}, 1) == {'k': [1]}\n"
                "    assert scale([(1, 2)], 2) == [(2.0, 4.0)]\n"
                "    assert scale((5,), 2) == (10.0,)\n"
                "    assert scale((), 2) == ()\n"
                "    assert scale([], float('nan')) == []\n"
            ),
        },
    )
    report = _run(monkeypatch, tmp_path, repo, ballot_version=6)
    rows = [r for r in report["findings"] if r.get("source") == "test"]
    witnessed = {r.get("witness") for r in rows if r.get("witness")}
    assert "scale([1, 2], 0.5)" in witnessed
    assert "scale({'k': [1]}, 1)" in witnessed
    assert "scale([(1, 2)], 2)" in witnessed
    # Tuples keep their parenthesized exact form, singletons included.
    assert "scale((5,), 2)" in witnessed
    assert "scale((), 2)" in witnessed
    # Over-wide inputs, a dynamic equality oracle and non-finite floats keep the
    # existing evidence instead of a lossy or unbounded rendering.
    assert len(witnessed) == 5


def test_custom_metaclass_object_is_never_hashed_or_rendered(monkeypatch, tmp_path):
    """An untrusted custom object, even one whose metaclass would misbehave on
    hashing, is treated as unsupported: no witness is produced and the run keeps
    the original evidence instead of executing any subject code."""
    repo = init_git_repo(
        tmp_path / "custom-meta",
        files={
            "meta.py": (
                "def probe(value, label=None):\n"
                '    """Name the kind of a value or echo its label."""\n'
                "    return label if label is not None else type(value).__name__\n"
            ),
            "tests/test_meta.py": (
                "from meta import probe\n\n"
                "class Meta(type):\n"
                "    def __hash__(self):\n"
                "        raise RuntimeError('hashed')\n"
                "    def __eq__(self, other):\n"
                "        raise RuntimeError('compared')\n\n"
                "class Odd(metaclass=Meta):\n"
                "    pass\n\n"
                "def test_probe():\n"
                "    assert probe(Odd, 'ok') == 'ok'\n"
                "    assert probe(3, 'int') == 'int'\n"
            ),
        },
    )
    report = _run(monkeypatch, tmp_path, repo, ballot_version=6)
    rows = {r["test_line"]: r for r in report["findings"] if r.get("source") == "test"}
    # The custom-metaclass argument keeps the original evidence with no witness,
    # while the ordinary supported call in the same test keeps its positive control.
    assert rows and "witness" not in rows[13]
    assert rows[14]["witness"] == "probe(3, 'int')"
    assert all(r["observed"] == "assertion passed" for r in rows.values())


def test_huge_string_argument_is_declined_before_repr(monkeypatch, tmp_path):
    """A str or bytes longer than the 96-character scalar cap keeps the existing
    evidence, so no oversized repr is ever allocated for it."""
    repo = init_git_repo(
        tmp_path / "huge-string",
        files={
            "echo.py": (
                "def tag(value):\n"
                '    """Return the value unchanged."""\n'
                "    return value\n"
            ),
            "tests/test_echo.py": (
                "from echo import tag\n\n"
                "def test_tag():\n"
                "    assert tag('short') == 'short'\n"
                "    assert tag('x' * 97) == 'x' * 97\n"
            ),
        },
    )
    report = _run(monkeypatch, tmp_path, repo, ballot_version=6)
    rows = {r["test_line"]: r for r in report["findings"] if r.get("source") == "test"}
    assert rows[4]["witness"] == "tag('short')"
    assert "witness" not in rows[5]
    assert all(r["observed"] == "assertion passed" for r in rows.values())


def test_resolved_assertions_beat_filename_and_repeat_from_cache(monkeypatch, tmp_path):
    repo = init_git_repo(
        tmp_path / "linked",
        files={
            "src/shop/__init__.py": "",
            "src/shop/rates.py": "def gross(x): return x + 2\ndef net(x): return x - 2\n",
            "tests/test_rates.py": "from shop.rates import net\ndef test_net():\n    assert net(5) == 3\n    assert net(2) == 0\n",
            "tests/test_checkout.py": (
                "import shop.rates as rates\n"
                "def test_gross_amount():\n    assert rates.gross(5) == 6\n"
                "def test_net():\n    assert rates.net(5) == 3\n"
            ),
        },
    )
    assert _run(monkeypatch, tmp_path, repo)["selected"] == []
    for _ in range(2):
        result = _run(monkeypatch, tmp_path, repo, ballot_version=6, budget=1, cache_dir=tmp_path / "cache")
        assert result["selected"] == ["src/shop/rates.py"]
        rows = [(r["test"], r["status"]) for r in result["findings"] if r.get("test")]
        assert sorted(rows) == [
            ("tests/test_checkout.py::test_gross_amount", "defect"),
            ("tests/test_checkout.py::test_net", "guarded"),
        ]


def test_noncanonical_pair_needs_a_test_call_to_a_local_public_function(monkeypatch, tmp_path):
    repo = init_git_repo(
        tmp_path / "direct",
        files={
            "basket/__init__.py": "from other import price\ndef subtotal(x): return x + 1\n",
            "other.py": "def price(x): return x\n",
            "unused.py": "def pay(x): return x\ndef _private(x): return x\n",
            "tests/test_cart.py": (
                "import basket, unused\n"
                "from unused import pay\n"
                "def test_subtotal():\n    assert basket.subtotal(3) == 3\n"
                "def test_price():\n    assert basket.price(1) == 1\n"
                "def test_pay(pay):\n    assert pay(3) == 3\n"
                "def test_other():\n    assert unused.pay(2) == 2\n"
                "def test__private():\n    assert unused._private(2) == 2\n"
                "def test_pay_setup():\n    unused.pay(1)\n    assert True\n"
            ),
        },
    )
    no_budget = _run(monkeypatch, tmp_path, repo, ballot_version=6, budget=0)
    assert no_budget["selected"] == []
    # test_other now supplies a resolved literal equality, independent of its title.
    assert sorted(g["path"] for g in no_budget["gaps"] if g["reason"] == "budget_exhausted") == [
        "basket/__init__.py", "unused.py"
    ]
    result = _run(monkeypatch, tmp_path, repo, ballot_version=6)
    assert sorted(result["selected"]) == ["basket/__init__.py", "unused.py"]
    assert [(r["test"], r["status"]) for r in result["findings"] if r["name"] == "pay"] == [
        ("tests/test_cart.py::test_other", "guarded")
    ]
    assert [r["name"] for r in result["findings"] if r["status"] == "defect"] == ["subtotal"]


def test_v6_spends_documentation_budget_on_more_distinct_owners(tmp_path):
    repo = init_git_repo(
        tmp_path / "owners",
        files={
            "a.py": 'def f():\n    """\n    >>> f()\n    1\n    >>> f()\n    1\n    """\n    return 1\n',
            "z.py": "".join(f'def {n}():\n    """\n    >>> {n}()\n    1\n    """\n    return 2\n' for n in ("g", "h")),
        },
    )
    assert _cli_packet(repo, budget=1)["packet"]["selected"] == ["a.py"]
    result = _cli_packet(repo, ballot_version=6, budget=1)
    packet = result["packet"]
    assert packet["selected"] == ["z.py"]
    if findings._namespace_works(tmp_path, 20):
        assert {r["component"] for r in packet["options"] if r["status"] == "defect"} == {"z.py::g", "z.py::h"}
    else:
        assert result["probe_diagnostics"]["isolation_unavailable"] == 1


def test_v6_binds_src_package_doctest_to_its_source_definition(tmp_path):
    repo = init_git_repo(
        tmp_path / "src-doc",
        files={
            "src/shop/__init__.py": 'def tax(x):\n    """\n    >>> tax(5)\n    1\n    """\n    return x + 1\n',
        },
    )
    result = _cli_packet(repo, ballot_version=6)
    packet = result["packet"]
    if findings._namespace_works(tmp_path, 20):
        assert [r["component"] for r in packet["options"] if r["status"] == "defect"] == ["src/shop/__init__.py::tax"]
        assert [r["line"] for r in packet["topics"]] == [1]
    else:
        assert result["probe_diagnostics"]["isolation_unavailable"] == 1


def test_v6_prefers_more_distinct_direct_checks_under_one_file_budget(monkeypatch, tmp_path):
    repo = init_git_repo(tmp_path / "direct_budget", files={
        "a.py": 'def fee():\n    """\n    >>> fee()\n    1\n    """\n    return 1\n',
        "b.py": "def one(x): return x\n",
        "tests/test_repeat.py": "from b import one\ndef test_cart():\n" + "    assert one(1) == 1\n" * 6,
        "src/prices/__init__.py": "def cost(x): return x\ndef credit(x): return x\n",
        "tests/test_checkout.py": (
            "import unittest\nfrom prices import cost as amount, credit\n"
            "class Checkout(unittest.TestCase):\n"
            "    def test_invoice(self):\n        self.assertEqual(amount(2), 3)\n"
            "    def test_refund(self):\n        self.assertEqual(-1, credit(-1))\n"
        ),
    })
    assert _run(monkeypatch, tmp_path, repo, budget=1)["selected"] == ["a.py"]
    for _ in range(2):
        result = _run(monkeypatch, tmp_path, repo, ballot_version=6, budget=1, cache_dir=tmp_path / "cache")
        assert result["selected"] == ["src/prices/__init__.py"]
        assert {g["path"] for g in result["gaps"] if g["reason"] == "budget_exhausted"} == {"a.py", "b.py"}
        assert sorted((r["name"], r["status"]) for r in result["findings"] if r.get("test")) == [
            ("cost", "defect"), ("credit", "guarded"),
        ]
        assert {r["witness"] for r in result["findings"] if r.get("test")} == {"cost(2)", "credit(-1)"}


def test_v6_rejects_weak_links_and_ambiguous_returns(monkeypatch, tmp_path):
    repo = init_git_repo(tmp_path / "weak", files={
        "calc.py": "def debit(x): return x\n",
        "other.py": "def fee(x): return x\ndef _hidden(x): return x\n",
        "tests/test_invoice.py": (
            "import pytest\nfrom calc import debit\nfrom other import fee, _hidden\n"
            "def helper():\n    assert fee(1) == 0\n"
            "def test_shadow(fee):\n    assert fee(1) == 0\n"
            "def test_wrapped():\n    assert str(fee(1)) == '0'\n"
            "def test_private():\n    assert _hidden(1) == 0\n"
            "def test_prepare():\n    fee(1)\n    assert False\n"
            "def test_repeat():\n    for x in (1, 2):\n        assert debit(x) == 1\n"
            "@pytest.mark.xfail\ndef test_expected():\n    assert debit(3) == 4\n"
            "def test_later():\n    assert debit(1) == 1\n    assert False\n"
        ),
    })
    result = _run(monkeypatch, tmp_path, repo, ballot_version=6)
    assert result["selected"] == ["calc.py"]
    assert result["findings"] == []
    assert {"path": "calc.py", "reason": "no_observed_public_oracle"} in result["gaps"]


def test_v6_direct_failure_beats_test_name_and_adjacent_assignment(monkeypatch, tmp_path):
    repo = init_git_repo(tmp_path / "binding", files={
        "codec.py": "def encode(x): return x\ndef decode(x): return x + 1\n",
        "tests/test_suite.py": (
            "from codec import encode, decode\n"
            "def test_encode_roundtrip():\n    value = encode(2)\n    assert decode(value) == 2\n"
        ),
    })
    result = _run(monkeypatch, tmp_path, repo, ballot_version=6)
    assert [(r["name"], r["test_line"]) for r in result["findings"] if r["status"] == "defect"] == [
        ("decode", 4)
    ]


def test_dense_direct_checks_preserve_exception_and_literal_evidence(monkeypatch, tmp_path):
    repo = init_git_repo(tmp_path / "dense", files={
        "codes.py": (
            "def get_code(name):\n    if name.isupper(): raise ValueError\n    return name\n"
            "def amount(n): return n\n"
        ),
        "tests/test_codes.py": (
            "from codes import get_code, amount\n"
            "def test_pair():\n    assert get_code('a') is not None\n    assert get_code('B') is not None\n"
            "def test_prices():\n    assert amount(2) == 3\n"
            "def test_control():\n    assert amount(4) == 4\n"
            "def test_setup():\n    assert False\n"
            "def helper():\n" + "    assert True\n" * 110
        ),
    })
    report = _run(monkeypatch, tmp_path, repo, ballot_version=6)
    assert {(row["name"], row["observed"]) for row in report["findings"] if row.get("test")} == {
        ("get_code", "raised ValueError"), ("amount", "returned 2"), ("amount", "assertion passed"),
    }


def test_membership_preserves_the_actual_parameter_and_bounded_choices(monkeypatch, tmp_path):
    repo = init_git_repo(tmp_path / "membership", files={
        "colors.py": (
            "def shade(key, fallback='red'): return None\n"
            "def style(key): return 'extra'\n"
            "def mask(key): raise AssertionError('not the membership check')\n"
        ),
        "test_colors.py": (
            "import pytest\nfrom colors import shade, style, mask\n"
            "@pytest.mark.parametrize('key, allowed', [('dawn', ['pink', 'red'])])\n"
            "def test_shade(key, allowed):\n    assert shade(key) in allowed\n"
            "@pytest.mark.parametrize('key, allowed', [('tone', ['red'])])\n"
            "def test_style(key, allowed):\n    assert style(key) in allowed + ['other']\n"
            "@pytest.mark.parametrize('key, allowed', [('x', ['red'])])\n"
            "def test_mask(key, allowed):\n    assert mask(key) in allowed\n"
        ),
    })
    report = _run(monkeypatch, tmp_path, repo, ballot_version=6)
    assert [r["membership"] for r in report["findings"] if r.get("membership")] == [
        "shade('dawn') returned None. Required a member of ['pink', 'red']."
    ]


def test_result_field_requires_the_same_object_from_the_bound_call(monkeypatch, tmp_path):
    repo = init_git_repo(tmp_path / "returned", files={
        "reader.py": (
            "class Info:\n    def __init__(self, title): self.title, self.kind = title, 'note'\n"
            "def read(raw): return Info(raw.lower())\n"
            "def other(raw): return Info(raw)\n"
        ),
        "tests/test_reader.py": (
            "from reader import read, other\n"
            "def test_notes():\n    result = read(\n        'Map'\n    )\n"
            "    assert result.kind == 'note'\n    assert result.title == 'Map'\n"
            "def test_mutated():\n    result = other('Right')\n    result.title = 'bad'\n"
            "    assert result.title == 'Right'\n"
            "def test_rebound():\n    result = read('Right')\n    result = other('bad')\n"
            "    assert result.title == 'Right'\n"
            "def test_fixture():\n    result = read('Fixed')\n    assert False\n"
            "    assert result.title == 'Fixed'\n"
        ),
    })
    report = _run(monkeypatch, tmp_path, repo, ballot_version=6)
    matched = [r for r in report["findings"] if r.get("result_field")]
    assert [(r["name"], r["test_line"], r["expected"], r["observed"]) for r in matched] == [
        ("read", 7, "'Map'", "'map'"),
        ("other", 15, "'Right'", "'bad'"),
    ]
