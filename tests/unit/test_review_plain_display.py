"""An exact plain-text display remains an unresolved example on the v6 ballot."""

import doctest
from types import ModuleType

import pytest

from lib import example_probe


def observe(want, value, *, call="show()", body=None, witness=True):
    module = ModuleType("formatters")
    module.__file__ = "/snapshot/formatters.py"
    source = f"def show(label=None):\n    {body or 'return ' + repr(value)}\n"
    exec(compile(source, module.__file__, "exec"), vars(module))
    case = doctest.DocTestParser().get_doctest(
        f">>> {call}\n{want}\n", vars(module), "formatters.show", module.__file__, 0
    )
    runner = example_probe.Observer(True, witness=witness)
    runner.run(case, out=lambda _: None)
    return [r["status"] for r in runner.rows]


@pytest.mark.parametrize("text", ["<note/>", "two words", "Café au lait", "Item: two"])
def test_identical_text_with_implicit_quotes_is_only_a_gap(text):
    assert observe(text, text) == ["representation_only"]
    assert observe(text, text, call="show('token')") == ["representation_only"]
    assert observe(text, text, witness=False) == ["defect"]
    assert observe(text, text + "!") == ["defect"]


@pytest.mark.parametrize("want", ["42", "-1", "False", "None", "'text'", "[1, 2]", "b'x'", "name", "Point(x=3)"])
def test_string_in_place_of_a_valid_expression_is_still_a_mismatch(want):
    assert observe(want, want) == ["defect"]


def test_extra_stdout_and_indirect_calls_cannot_explain_the_display():
    assert observe("two words", None, body="print('extra'); return 'two words'") == ["defect"]
    assert "representation_only" not in observe("two words", "two words", call="show(str(2))")
    assert "representation_only" not in observe("two words", "two words", call="str(show())")
    assert observe("two words", b"two words") == ["defect"]


def test_display_gap_does_not_hide_an_independent_root_check(tmp_path):
    import json
    import subprocess
    import sys

    from conftest import LCB_ENTRYPOINT, init_git_repo
    from lib import findings

    repo = init_git_repo(tmp_path / "repo", files={
        "report.py": '''def title():
    """
    >>> title()
    Two words
    """
    return "Two words"


def count(seq):
    return len(seq) + 1
''',
        "test.py": '''import unittest
from report import count

class Size(unittest.TestCase):
    def test_sequence(self):
        self.assertEqual(count("xy"), 2)
''',
    })
    if not findings._namespace_works(repo, 8):
        pytest.skip("requires snapshot isolation")
    result = json.loads(subprocess.check_output([
        sys.executable, LCB_ENTRYPOINT, "--repo", repo, "review", "packet", "--ref", "HEAD",
        "--budget", "1", "--timeout", "12", "--ballot-version", "6",
    ]))
    assert result["probe_diagnostics"]["representation_only"] == 1
    packet = result["packet"]
    assert [r["component"] for r in packet["options"] + packet["relations"]] == ["report.py::count"]
