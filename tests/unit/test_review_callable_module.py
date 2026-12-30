"""Self-exporting Python modules need a trace distinct from module doctests."""

import json
import subprocess
import sys

import pytest

from conftest import LCB_ENTRYPOINT, init_git_repo
from lib import discovery, findings, review_map

SOURCE = """import sys

def frame(word, border='*'):
    return word + border

sys.modules[__name__] = frame
"""
TEST = """import unittest
import frame

class Format(unittest.TestCase):
    def test_render(self):
        self.assertEqual(frame("abc"), "*abc")
"""


def subject(tmp_path, source=SOURCE, check=TEST):
    return init_git_repo(tmp_path / "repo", files={"frame.py": source, "test.py": check})


def links(repo, cache, extended=True):
    inventory = discovery.Inventory(cache, contracts=extended)
    mapped = review_map.snapshot_map(repo, "HEAD", analyse=inventory.analyse)
    return discovery._linked_tests(mapped["areas"], mapped["edges"])


def test_self_export_binds_only_the_v6_test_consumer(tmp_path):
    repo = subject(tmp_path)
    assert not links(repo, tmp_path, False)
    for _ in range(2):
        assert links(repo, tmp_path) == {"frame.py": {"test.py": (1, 1)}}
    assert not links(repo, tmp_path, False)


@pytest.mark.parametrize("source", [
    SOURCE.split("sys.modules")[0],
    SOURCE.replace("import sys", "import other as sys"),
    SOURCE.replace("__name__", "'frame'"),
    SOURCE.replace("= frame", "= factory(frame)"),
    SOURCE.replace("= frame", "= other"),
    SOURCE.replace("def frame", "@other\ndef frame"),
    SOURCE.replace("sys.modules", "if enabled:\n    sys.modules"),
    SOURCE.replace("sys.modules", "frame = other\nsys.modules"),
    SOURCE.replace("sys.modules", "sys = obj\nsys.modules"),
    SOURCE.replace("sys.modules", "__name__ = 'other'\nsys.modules"),
    SOURCE + "sys.modules[__name__] = other\n",
    SOURCE + "del sys.modules[__name__]\n",
])
def test_no_inference_from_ambiguous_or_dynamic_export(tmp_path, source):
    assert not links(subject(tmp_path, source), tmp_path)


def packet(repo, version):
    return json.loads(subprocess.check_output([
        sys.executable, LCB_ENTRYPOINT, "--repo", repo, "review", "packet", "--ref", "HEAD",
        "--budget", "1", "--timeout", "15", "--ballot-version", str(version),
    ]))


def test_real_export_with_omitted_default_uses_the_observed_return(tmp_path):
    repo = subject(tmp_path)
    assert not packet(repo, 5)["packet"]["selected"]
    result = packet(repo, 6)
    p = result["packet"]
    assert p["selected"] == ["frame.py"] and not p.get("preserve_behavior_from")
    if not findings._namespace_works(repo, 8):
        pytest.skip("requires isolated replay")
    row, = [o for o in p["options"] if o["status"] == "defect"]
    assert (row["component"], row["line"], row["test_line"]) == ("frame.py::frame", 3, 6)
    assert row["unittest_failure"] and "returned 'abc*'" in row["behavior"]
    assert result["probe_diagnostics"]["module_origin_mismatch"] == 1
    assert not p["relations"]


@pytest.mark.parametrize("extra", [
    "return",
    "self.skipTest('inactive')",
    "import sys\n        sys.modules['frame'] = None",
    "frame = lambda x: 'other'",
])
def test_missing_or_replaced_binding_stays_off_the_ballot(tmp_path, extra):
    check = TEST.replace("self.assertEqual", extra + "\n        self.assertEqual")
    repo = subject(tmp_path, check=check)
    if not findings._namespace_works(repo, 8):
        pytest.skip("requires isolated replay")
    p = packet(repo, 6)["packet"]
    assert not p["options"] and not p["relations"]


def test_matching_return_is_an_explicit_control(tmp_path):
    check = TEST.replace('"*abc"', '"abc*"')
    repo = subject(tmp_path, check=check)
    if not findings._namespace_works(repo, 8):
        pytest.skip("requires isolated replay")
    p = packet(repo, 6)["packet"]
    assert [(v["component"], v["status"]) for v in p["options"]] == [("frame.py::frame", "guarded")]
    assert not p["relations"]
