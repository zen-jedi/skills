"""Backward-compatibility regression for versioned review ballots (2026-12-13).

The released default public ballot stays generation 5: for any input its
discovery profile, selection, evidence and prompt are the pre-#52 behavior.
Generation 6 explicitly opts into the richer ordinary-pytest profile. The two
cache identities, seal specs and packet ids never collide on an identical repo
SHA and budgets, and an old v5 seal is never replaced or mutated.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import types
from pathlib import Path

import pytest

from conftest import LCB_ENTRYPOINT, init_git_repo
from lib import discovery, review_packet


def _passthrough(monkeypatch, tmp_path, source):
    """Reuse the production-path namespace fake from the paired-modules suite."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "tpm_versions", Path(__file__).parent / "test_paired_plain_modules.py"
    )
    tpm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tpm)
    tpm._passthrough(monkeypatch, tmp_path, source)


def _param_repo(path, wrong=False):
    """An ordinary module without doctests plus a parametrized paired test."""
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


def _run(monkeypatch, tmp_path, repo, **overrides):
    _passthrough(monkeypatch, tmp_path, repo)
    args = types.SimpleNamespace(
        scope="public-api", budget=8, timeout=20, paired_tests=True,
        repo=str(repo), ref="HEAD", cache_dir=None, pretty=False, ballot_version=5,
    )
    for key, value in overrides.items():
        setattr(args, key, value)
    return discovery.discover(args)


def test_default_and_explicit_five_are_byte_identical(monkeypatch, tmp_path):
    """The default ballot and an explicit --ballot-version 5 produce the same
    discovery report and byte-identical packets with the released projection."""
    repo = _param_repo(tmp_path / "five")
    default = _run(monkeypatch, tmp_path, repo, ballot_version=5)
    explicit = _run(monkeypatch, tmp_path, repo, ballot_version=None)
    assert default["selected"] == []  # classic v5 never pairs plain modules
    assert json.dumps(default, sort_keys=True) == json.dumps(explicit, sort_keys=True)
    p_default = review_packet.blind(str(repo), default)
    p_explicit = review_packet.blind(str(repo), explicit, 5)
    assert p_default["ballot_version"] == 5 and p_explicit["ballot_version"] == 5
    assert json.dumps(p_default, sort_keys=True) == json.dumps(p_explicit, sort_keys=True)


def test_v5_default_matches_pre_change_projection(monkeypatch, tmp_path):
    """The v5 default keeps the released projection: a guarded row keeps its
    plain behavior text (no witness prefix) and no synthetic fill rows."""
    repo = _param_repo(tmp_path / "classic", wrong=True)
    report = _run(monkeypatch, tmp_path, repo, ballot_version=5)
    assert report["selected"] == []
    # A report shaped like the released probe output projects without witnesses.
    rows = [
        {
            "path": "invoice.py", "name": "invoice.total", "line": 1, "source": "test",
            "test": "tests/test_invoice.py::test_total[100-0.07-107.0]", "test_line": 6,
            "expression": "assert total(price, rate) == want",
            "expected": "assert total(price, rate) == want",
            "observed": "assertion passed", "status": "guarded", "edges": [],
            "witness": "total(100, 0.07)",
        }
    ]
    report = dict(report, findings=rows, selected=["invoice.py"])
    packet = review_packet.blind(str(repo), report, 5)
    behaviors = [o["behavior"] for o in packet["options"]]
    assert behaviors == [
        "assert total(price, rate) == want | expected 'assert total(price, rate) == want'"
        " | observed 'assertion passed'"
    ]


def test_v6_keeps_richer_concrete_inputs(monkeypatch, tmp_path):
    """v6 retains the verified concrete inputs and both distinct parametrized
    cases inside the existing caps, with the witness as the behavior prefix."""
    repo = _param_repo(tmp_path / "six", wrong=False)
    report = _run(monkeypatch, tmp_path, repo, ballot_version=6)
    assert report["selected"] == ["invoice.py"]
    packet = review_packet.blind(str(repo), report, 6)
    assert packet["ballot_version"] == 6
    behaviors = [o["behavior"] for o in packet["options"]]
    assert any(b.startswith("total(100, 0.07) | ") for b in behaviors)
    assert any(b.startswith("total(50, 0.1) | ") for b in behaviors)
    # The classic packet from the same repo stays witness-free and empty here:
    # selection itself is versioned, not just the projection.
    classic = _run(monkeypatch, tmp_path, repo, ballot_version=5)
    assert classic["selected"] == []


def test_v6_prompt_and_expand_round_trip(monkeypatch, tmp_path):
    """A v6 packet uses the public ballot semantics: the printed Shape line is
    a schema-valid sample answer that itself passes expand."""
    repo = _param_repo(tmp_path / "roundtrip", wrong=False)
    report = _run(monkeypatch, tmp_path, repo, ballot_version=6)
    packet = review_packet.blind(str(repo), report, 6)
    prompt = review_packet.prompt(packet)
    shape = next(line for line in prompt.splitlines() if line.startswith("Shape:"))
    answer = json.loads(shape.removeprefix("Shape: ").rstrip("."))
    answer["accept"] = ["PUBLIC"]
    result = review_packet.expand(packet, json.dumps(answer))
    assert result["findings"] and all(f["provenance"] == "replayed" for f in result["findings"])


def test_old_v5_packet_still_expands_with_same_identity():
    """An envelope saved by the released v5 code expands unchanged: the packet
    id, prompt and findings are stable across the new release."""
    packet = {
        "mode": "blind",
        "ballot_version": 5,
        "sha": "0" * 40,
        "options": [
            {
                "component": "rates.py::clamp",
                "line": 3,
                "status": "defect",
                "behavior": "clamp(11, 0, 10) | expected 10 | observed 11",
            }
        ],
        "topics": [], "relations": [], "clues": [],
        "coverage": {"modules_without_public_claims": [], "budget_exhausted": 0},
        "selected": ["rates.py"],
    }
    pid = review_packet.packet_id(packet)
    result = review_packet.expand(packet, json.dumps({"packet": pid, "accept": ["PUBLIC"], "gaps": []}))
    assert len(result["findings"]) == 1
    assert review_packet.packet_id(packet) == pid


def test_seal_spec_binds_the_ballot_version(tmp_path):
    """The seal spec records the requested generation and a v5 seal is reused
    verbatim: requesting v6 for the same SHA and budget is a mismatch, never a
    rewrite of the published seal."""
    repo = _param_repo(tmp_path / "seal")
    seal = tmp_path / "seal.json"
    base = [sys.executable, LCB_ENTRYPOINT, "--repo", str(repo), "review", "packet", "--ref", "HEAD"]

    def call(*extra):
        return subprocess.run([*base, *extra], capture_output=True, text=True)

    first = call("--seal", str(seal))
    assert first.returncode == 0, first.stderr
    saved = json.loads(seal.read_bytes())
    assert saved["spec"]["ballot_version"] == 5
    before = seal.read_bytes()

    # Re-requesting the same v5 seal reuses it byte-for-byte.
    again = call("--seal", str(seal))
    assert again.returncode == 0 and seal.read_bytes() == before

    # A v6 request for the same SHA and budget does not match the v5 seal.
    mismatch = call("--seal", str(seal), "--ballot-version", "6")
    assert mismatch.returncode != 0
    assert "does not match" in mismatch.stdout
    assert seal.read_bytes() == before  # no mutation of the old seal


def test_cache_ids_separate_versions_on_identical_sha(tmp_path, monkeypatch):
    """The static inventory cache identity includes the ballot generation: the
    same repo SHA and budgets never share or overwrite cache entries across
    the classic default and the extended v6 profile."""
    repo = _param_repo(tmp_path / "cache")
    _passthrough(monkeypatch, tmp_path, repo)
    cache = tmp_path / "outside" / "cache"
    def entries():
        return {p.name for p in cache.glob("*.json")}

    def discover(version):
        args = types.SimpleNamespace(
            scope="public-api", budget=8, timeout=20, paired_tests=True,
            repo=str(repo), ref="HEAD", cache_dir=cache, pretty=False, ballot_version=version,
        )
        return discovery.discover(args)

    first = discover(5)
    five_entries = entries()
    assert first["inventory"]["parsed"] and first["inventory"]["reused"] == []
    second = discover(6)
    six_entries = entries()
    # The v6 run parses again instead of reusing v5 entries, and writes its own keys.
    assert second["inventory"]["reused"] == []
    assert six_entries - five_entries, "v6 must not reuse v5 cache entries"
    again5 = discover(5)
    assert again5["inventory"]["reused"] == first["inventory"]["parsed"], "v5 entries stay reusable"
    assert entries() == five_entries | six_entries


@pytest.mark.parametrize("version", ["4", "7", "9"])
def test_unsupported_version_is_rejected(tmp_path, version):
    """An explicit unsupported generation is a CLI usage error with exit 2:
    legacy read-only versions (4) and future versions (7) can never label a
    newly emitted packet."""
    repo = init_git_repo(tmp_path / "rejected", files={"a.py": "x = 1\n"})
    call = subprocess.run(
        [sys.executable, LCB_ENTRYPOINT, "--repo", str(repo), "review", "packet", "--ref", "HEAD",
         "--ballot-version", version],
        capture_output=True, text=True,
    )
    assert call.returncode == 2
    assert "invalid choice" in call.stderr or "invalid choice" in call.stdout


@pytest.mark.parametrize("version", [0, 4, 7])
def test_generator_rejects_non_generation_versions(tmp_path, monkeypatch, version):
    """blind() itself refuses to emit a packet for a legacy read-only version
    or a future version, even when called directly with a valid report."""
    repo = _param_repo(tmp_path / f"gen{version}")
    _passthrough(monkeypatch, tmp_path, repo)
    report = discovery.discover(types.SimpleNamespace(
        scope="public-api", budget=8, timeout=20, paired_tests=True,
        repo=str(repo), ref="HEAD", cache_dir=None, pretty=False, ballot_version=5,
    ))
    with pytest.raises(ValueError, match="Unsupported ballot generation"):
        review_packet.blind(str(repo), report, version)


@pytest.fixture
def released_blind():
    return _released_blind_reference()


def _released_blind_reference():
    """Load the released (pre-change) blind() from the committed 848089a tree.

    The comparison is the real released projection: the same report and repo are
    projected by the old code and by the new v5 default, and the packets must be
    byte-identical, including the deduplication of repeated guarded literals.
    """
    import importlib.util
    import re

    root = Path(__file__).resolve().parents[2]
    base = Path(tempfile.mkdtemp(prefix="lcb-oldref-")) / "oldlib"
    base.mkdir(parents=True)
    (base.parent / "__init__.py").write_text("")
    (base / "__init__.py").write_text("")
    names = subprocess.run(
        ["git", "ls-tree", "--name-only", "848089a", "scripts/lib/"],
        cwd=root, capture_output=True, text=True, check=True,
    ).stdout.split()
    for entry in names:
        name = entry.split("/")[-1]
        if name.endswith(".py"):
            blob = subprocess.run(
                ["git", "show", "848089a:" + entry], cwd=root,
                capture_output=True, check=True,
            ).stdout
            (base / name).write_bytes(blob)
    for py in base.glob("*.py"):
        text = py.read_text()
        text = re.sub(r"from \. import", "from oldlib import", text)
        text = re.sub(r"from \.(\w+)", r"from oldlib.\1", text)
        py.write_text(text)
    sys.path.insert(0, str(base.parent))
    try:
        spec = importlib.util.spec_from_file_location("oldlib.review_packet", base / "review_packet.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules.setdefault("oldlib", __import__("oldlib"))
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(base.parent))


def test_v5_default_is_byte_identical_to_the_released_projection(tmp_path, released_blind):
    """Old/default byte-stability on a known deterministic ordinary fixture: the
    v5 packet equals the released 848089a projection exactly, including when the
    probe rows carry v6-only witness fields that the classic policy must ignore."""
    rows_spec = [
        ("bad.py", "scale", "defect", "scale(10)", "20", "15", 5),
        ("bad.py", "scale", "guarded", "scale(2)", "4", "4", 9),
        ("h1.py", "f_h1", "guarded", "f(2)", "4", "4", 3),
        ("h2.py", "f_h2", "guarded", "f(2)", "4", "4", 3),
    ]
    files = {}
    for path, name, *_rest in rows_spec:
        doc = (
            f"def {name}(x):\n    \"\"\"{name}.\n\n    >>> {name}(2)\n    4\n    \"\"\"\n    return x * 2\n"
        )
        files.setdefault(path, doc)
    repo = init_git_repo(tmp_path / "released", files=files)
    sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    rows = []
    for path, name, status, expression, expected, observed, line in rows_spec:
        row = {
            "path": path, "name": f"{path[:-3]}.{name}", "line": line, "status": status,
            "expression": expression, "expected": expected, "observed": observed,
        }
        if status == "guarded":
            row["witness"] = f"{name}(2)"  # v6-only field: v5 must ignore it
        rows.append(row)
    report = {
        "sha": sha, "findings": rows, "selected": sorted(files),
        "review_input": {"examples": [], "static_leads_to_verify": [], "omitted_examples": 0, "gap_counts": {}},
    }
    released = released_blind.blind(str(repo), json.loads(json.dumps(report)))
    current = review_packet.blind(str(repo), json.loads(json.dumps(report)), 5)
    assert json.dumps(released, sort_keys=True) == json.dumps(current, sort_keys=True)
    assert current["ballot_version"] == 5
