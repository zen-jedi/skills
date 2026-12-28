"""Only replayed, scoped counterexamples reach an R1 ballot."""

import ast
import json
import subprocess
import sys
import textwrap
from types import ModuleType

import pytest

from conftest import LCB_ENTRYPOINT, init_git_repo
from lib import contract_probe, discovery, findings, review_map, review_packet


def probe(path, code):
    path.write_text(textwrap.dedent(code))
    module = ModuleType(path.stem)
    exec(compile(path.read_bytes(), str(path), "exec"), vars(module))
    gaps = []
    return list(contract_probe.probe(module, path, path.parent, None, gaps)), gaps


def test_replay_documented_and_inferred_rules(tmp_path):
    rows, gaps = probe(tmp_path / "index.py", '''
        def ordered(strings):
            """Return a naturally sorted list."""
            return sorted(strings)

        def numbered(values, start=0):
            """Equivalent of builtin enumerate."""
            return enumerate(values)

        def parts(line):
            """Splits an import statement from its comment."""
            code, _, comment = line.rpartition("#")
            return code, comment

        # X.Y.Z is encoded in nibbles xxxx.yy.zz
        def unpack_version(version):
            return (version & 0xffff0000) >> 16, (version & 0xff00) >> 10, version & 0xff
    ''')
    assert not gaps
    assert {(r["name"], r["status"]) for r in rows} == {
        ("index.ordered", "defect"), ("index.numbered", "defect"),
        ("parts", "relation"), ("unpack_version", "relation"),
    }
    assert "start=7" in rows[1]["expression"]
    assert rows[2]["observed"] == repr(("import os # x", "y"))
    assert rows[3]["expected"] == "(1, 2, 3)"


def test_no_inference_from_unrelated_or_excluded_apis(tmp_path):
    rows, gaps = probe(tmp_path / "catalog.py", '''
        def ids(strings):
            """Not a naturally sorted list."""
            raise AssertionError

        def parts(line):
            """Splits a comment."""
            return line.rpartition("#")

        def unpack_version(version):
            return (version & 0xffff0000) >> 16, (version & 0xff00) >> 10, version & 0xff

        def count(seq, start=0):
            """Equivalent of builtin enumerate except for start."""
            return enumerate(seq)
    ''')
    assert not rows and not gaps


@pytest.mark.parametrize("body", [
    "return values", "return None", "return sorted(values, reverse=True)", "raise RuntimeError",
])
def test_no_counterexample_without_successful_control(tmp_path, body):
    rows, gaps = probe(tmp_path / "module.py", 'def ordered(values):\n    """A naturally sorted list."""\n    ' + body)
    assert not rows
    assert gaps[0]["reason"] in {"contract_control_failed", "contract_measurement_unavailable"}


def test_correct_results_do_not_become_claims(tmp_path):
    rows, gaps = probe(tmp_path / "normal.py", '''
        def sort_values(values):
            """Sort an iterable naturally."""
            return sorted(values, key=lambda s: int(s[1:]))

        def split_import(line):
            """Separate an import statement from a comment."""
            line, _, note = line.partition("#")
            return line, note

        def items(values, start=0):
            """Equivalent of builtin enumerate."""
            return enumerate(values, start)
    ''')
    assert not gaps
    assert {r["status"] for r in rows} == {"sample"}


SWITCH = '''
    SPEC = "  dry : bool, optional"
    def parse_value(value, kind):
        if kind == "bool" and value in ("True", "False"):
            return value == "True"
        raise ValueError(value)

    def main(argv=None):
        if argv == ["--help"]:
            print("  --dry : bool, optional")
            raise SystemExit(0)
        return parse_value(argv[0].partition("=")[2], "bool")
'''


def test_bare_switch_needs_real_help_control_and_direct_exception(tmp_path):
    stdin = sys.stdin
    rows, gaps = probe(tmp_path / "flags.py", SWITCH)
    assert sys.stdin is stdin and not gaps
    row, = rows
    assert (row["status"], row["name"], row["observed"]) == ("relation", "parse_value", "raises ValueError")
    assert "--dry=True succeeded" in row["expression"]


@pytest.mark.parametrize(("old", "new"), [
    ("--dry :", "--dry=VALUE :"),
    ("return parse_value", "raise KeyError\n        return parse_value"),
    ('partition("=")[2]', 'partition("=")[0]'),
    ('"True", "False"', '"True", "False", ""'),
    ("return parse_value", "if '=' not in argv[0]: return parse_value('unknown', 'bool')\n        return parse_value"),
])
def test_cli_absence_and_wrong_causes_are_not_findings(tmp_path, old, new):
    stdin = sys.stdin
    rows, _ = probe(tmp_path / "flags.py", SWITCH.replace(old, new))
    assert not rows and sys.stdin is stdin


CALLER = """from .compact import remove_whitespace
def changed(a, b, ignore_whitespace):
    if ignore_whitespace:
        return remove_whitespace(a).strip() != remove_whitespace(b).strip()
    return a != b
"""


@pytest.mark.parametrize("source", [
    CALLER.replace("if ignore_whitespace:", "if not ignore_whitespace:"),
    CALLER.replace("(a)", "(b)"),
    CALLER.replace("!= remove", "== remove"),
    CALLER + "remove_whitespace = str\n",
    CALLER + "from .other import compact as remove_whitespace\n",
    CALLER.replace("changed(a, b,", "changed(remove_whitespace, a, b,"),
])
def test_spacing_ambiguous_caller_is_not_evidence(source):
    assert review_map.spacing_comparison(ast.parse(source)) is None


def test_spacing_needs_a_selected_sibling_and_an_explicit_vote(tmp_path):
    code = 'def remove_whitespace(text, line_separator="\\n"):\n    return text.replace(line_separator, "").replace(" ", "")\n'
    repo = init_git_repo(tmp_path / "src", files={"p/compact.py": code, "p/user.py": CALLER})
    rows, gaps = probe(tmp_path / "compact.py", code)
    assert not gaps
    row, = rows
    report = dict(sha="HEAD", selected=["p/compact.py"], findings=[dict(path="p/compact.py", **row)],
                  review_input=dict(static_leads_to_verify=[], gap_counts={}))
    missing = review_packet.blind(repo, report, version=6)
    assert not missing["relations"] and missing["coverage"]["unconfirmed_caller"] == 1
    report["selected"].append("p/user.py")
    present = review_packet.blind(repo, report, version=6)
    relation, = present["relations"]
    assert "static caller p/user.py:3" in relation["behavior"]
    assert not present["options"]


def test_small_budget_selects_replayable_boundaries_without_changing_v5(tmp_path):
    repo = init_git_repo(tmp_path / "subject", files={
        "demo.py": 'def identity(n):\n    """Test\\n    >>> identity(1)\\n    1\\n    """\n    return n\n',
        "a/__init__.py": 'def ordered(values):\n    """Return a naturally sorted list."""\n    return sorted(values)\n',
    })
    def packet(v):
        raw = subprocess.check_output([sys.executable, LCB_ENTRYPOINT, "--repo", repo, "review", "packet",
                                       "--ref", "HEAD", "--budget", "1", "--timeout", "8", "--ballot-version", str(v)])
        return json.loads(raw)["packet"]
    before, after = packet(5), packet(6)
    assert before["selected"] == ["demo.py"]
    assert after["selected"] == ["a/__init__.py"]
    if findings._namespace_works(repo, 20):
        assert [r["component"] for r in after["options"] if r["status"] == "defect"] == ["a/__init__.py::ordered"]
    assert not after.get("preserve_behavior_from")


def test_static_hints_are_scoped_and_cacheable(tmp_path):
    repo = init_git_repo(tmp_path / "subject", files={
        "sorter.py": 'def ordered(values):\n    """Return a naturally sorted list."""\n    return sorted(values)\n',
    })
    cache = tmp_path / "cache"
    cache.mkdir()
    for contracts in (False, True, True, False):
        inventory = discovery.Inventory(cache, contracts=contracts)
        area, = review_map.snapshot_map(repo, "HEAD", analyse=inventory.analyse)["areas"]
        assert area.get("contract_hints", []) == (["natural"] if contracts else [])
    assert inventory.hits == ["sorter.py"]


def test_standalone_contract_hints_require_one_supported_layout_or_a_codec(tmp_path):
    layout = (
        'def spans(values):\n'
        '    """Store ranges with begin <= key < end as (begin << 12) | end."""\n'
        '    return ()\n'
    )
    codec = 'def convert(x, encoding=None, errors=None) -> bytes:\n    return x.encode()\n'
    repo = init_git_repo(tmp_path / "subject", files={
        "layout.py": layout,
        "repeat.py": layout + layout.replace("spans", "more"),
        "wrong.py": layout.replace("begin <<", "end <<"),
        "decorated.py": "@wrapper\n" + layout,
        "codec.py": codec,
        "unrelated.py": codec.replace("x.encode()", "bytes()"),
        "test_layout.py": layout,
    })
    for enabled in (False, True):
        inventory = discovery.Inventory(None, contracts=enabled)
        areas = review_map.snapshot_map(repo, "HEAD", analyse=inventory.analyse)["areas"]
        active = {a["path"]: a["contract_hints"] for a in areas if a.get("contract_hints")}
        expected = {"layout.py": ["packed_range"], "codec.py": ["codec"]}
        assert active == (expected if enabled else {})
