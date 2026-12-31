"""Standalone entry points contribute independent examples, without launching the script."""

import ast
import json
import subprocess
import sys
from types import SimpleNamespace

import pytest

from conftest import LCB_ENTRYPOINT, init_git_repo
from lib import contract_probe, discovery, findings

DRIVER = '''import values as v

def check():
    assert "ABC" == v.upper("abc")
    assert v.lower("XYZ") == "xyz"

if __name__ == "__main__":
    check()
'''
IMPL = '''def upper(s):
    return s.lower()

def lower(s):
    return s.upper()
'''


def make(tmp_path, script=DRIVER, impl=IMPL, **extra):
    return init_git_repo(tmp_path / "repo", files={"values.py": impl, "tests/test_run.py": script, **extra})


def packet(repo, budget=1):
    if not findings._namespace_works(repo, 10):
        pytest.skip("requires isolated replay")
    return json.loads(subprocess.check_output([
        sys.executable, LCB_ENTRYPOINT, "--repo", repo, "review", "packet", "--ref", "HEAD",
        "--budget", str(budget), "--timeout", "15", "--ballot-version", "6",
    ]))


def test_each_owner_is_replayed_even_when_a_previous_check_would_abort(tmp_path):
    script = DRIVER.replace('    assert v.lower', '    assert "DEF" == v.upper("def")\n' * 40 + '    assert v.lower')
    p = packet(make(tmp_path, script))["packet"]
    failures = [o for o in p["options"] if o["status"] == "defect"]
    assert {(o["component"], o["test_line"]) for o in failures} == {("values.py::upper", 4), ("values.py::lower", 45)}
    assert all("in isolation" in o["comparison"] and "script itself was not run" in o["comparison"] for o in failures)
    assert all(o["test"] == "tests/test_run.py" for o in failures)


def test_package_alias_and_root_bootstrap_do_not_run_the_script(tmp_path):
    script = DRIVER.replace("import values as v", """import sys
import pathlib
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent.resolve()))
from values import upper as loud, lower""").replace("v.upper", "loud").replace("v.lower", "lower")
    repo = init_git_repo(tmp_path / "repo", files={
        "values/__init__.py": "from .api import upper, lower\n",
        "values/api.py": IMPL,
        "tests/test_run.py": script,
    })
    p = packet(repo)["packet"]
    assert {o["component"] for o in p["options"] if o["status"] == "defect"} == {
        "values/api.py::upper", "values/api.py::lower",
    }


def test_script_calls_do_not_inherit_state_or_credit_exceptions(tmp_path):
    impl = """saved = None

def upper(s):
    global saved
    saved = s
    raise ValueError()

def lower(s):
    return s if saved else s.lower()
"""
    data = packet(make(tmp_path, impl=impl))
    assert data["probe_diagnostics"]["script_example_unavailable"] == 1
    option, = data["packet"]["options"]
    assert option["status"] == "guarded" and option["component"] == "values.py::lower"


@pytest.mark.parametrize(("old", "new"), [
    ("check():", "check(arg=1):"),
    ("def check", "@skip\ndef check"),
    ("def check", "def test_run"),
    ("def check", "async def check"),
    ("import values as v", "from values import *"),
    ("import values as v", "from . import values as v"),
    ("import values as v", "import values as v\nimport other as v"),
    ("import values as v", "import values as v\nv = fake"),
    ("def check", "v.upper = fake\ndef check"),
    ("def check", "pytestmark = skip\ndef check"),
    ("def check", "sys.path.insert(0, '/outside')\ndef check"),
    ("    assert", "    return\n    assert"),
    ("    assert", "    if False: assert"),
    ("    assert", "    skip()\n    assert"),
    ('v.upper("abc")', 'v.upper(get())'),
    ('v.upper("abc")', 'v.upper("abc", x=run())'),
    ('"ABC" ==', 'expected =='),
    ('"ABC" ==', '"ABC" !='),
    ("if __name__", "if False and __name__"),
    ("    check()", "    other()"),
    ("    check()", "    check(1)"),
    ("    check()", "    check()\nelse:\n    pass"),
    ("    check()", "    check()\n    skip()"),
])
def test_reject_conditional_or_ambiguous_scripts(old, new):
    assert not contract_probe.script_checks(ast.parse(DRIVER.replace(old, new)), "tests/test_run.py")


def schedule(repo, monkeypatch, *, version=6, budget=1, reference=None, cache=None):
    calls = []

    def observe(source, path, timeout, findings, gaps, local, test=None, **kwargs):
        calls.append((path, test, kwargs.get("script_names", [])))

    monkeypatch.setattr(discovery, "_observe", observe)
    monkeypatch.setattr(discovery, "_namespace_works", lambda *a: True)
    monkeypatch.setattr(discovery.review_preservation, "compare", lambda *a: None)
    args = SimpleNamespace(repo=repo, ref="HEAD", scope="public-api", budget=budget, timeout=8,
                           cache_dir=cache, paired_tests=True, ballot_version=version,
                           preserve_behavior_from=reference, reference_entries={})
    discovery.discover(args)
    assert len(calls) <= budget
    return calls


def test_only_blind_v6_spends_slots_on_script_examples(tmp_path, monkeypatch):
    repo = make(tmp_path)
    cache = tmp_path / "cache"
    wanted = [("values.py", "tests/test_run.py", ["lower", "upper"])]
    assert schedule(repo, monkeypatch, cache=cache) == wanted
    assert schedule(repo, monkeypatch, reference="HEAD", cache=cache) == []
    assert schedule(repo, monkeypatch, cache=cache) == wanted
    assert schedule(repo, monkeypatch, version=5) == []
    assert schedule(repo, monkeypatch, budget=0) == []


def test_ordinary_pairs_keep_slots_before_scripts(tmp_path, monkeypatch):
    repo = make(tmp_path, **{"tests/test_values.py": 'from values import upper\ndef test_upper():\n    assert upper("abc") == "ABC"\n'})
    first = [("values.py", "tests/test_values.py", [])]
    assert schedule(repo, monkeypatch) == first
    assert schedule(repo, monkeypatch, budget=2) == [*first, ("values.py", "tests/test_run.py", ["lower"])]


def test_unrelated_or_substituted_owner_has_no_credit(tmp_path):
    repo = make(tmp_path, impl=IMPL + "\nupper = str.upper\n")
    assert {o["component"] for o in packet(repo)["packet"]["options"]} == {"values.py::lower"}


def test_deadline_and_owner_limit_do_not_reset_for_each_example(monkeypatch):
    import time

    from lib import example_probe

    calls = []

    def collect(argv, request, deadline, reason):
        calls.append((request["script_owner"], deadline))
        return [], []

    monkeypatch.setattr(example_probe, "collect_stream", collect)
    end = time.monotonic() + 20
    names = [f"owner{i}" for i in range(34)]
    request = {"script_names": names}
    _, gaps = example_probe._script_observations(request, end)
    assert calls == [(name, end) for name in names[:32]]
    assert gaps == [{"reason": "literal_assertion_budget"}]
    calls.clear()
    _, gaps = example_probe._script_observations({"script_names": names[:3]}, 0)
    assert not calls and gaps == [{"reason": "script_incomplete"}]


def test_more_examples_are_reported_without_claiming_full_script_coverage():
    gaps = []
    args = discovery._script_args("values.py", "test_run.py", {"test_run.py": 50}, {"upper", "lower"}, gaps)
    assert args == {"script_names": ["lower", "upper"]}
    assert gaps == [{"path": "values.py", "test": "test_run.py", "reason": "script_examples_omitted", "count": 48}]
