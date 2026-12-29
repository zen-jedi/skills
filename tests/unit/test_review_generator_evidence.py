"""Only a directly observed broken contract should survive a blind review."""

import ast
import json
import subprocess
import sys
from types import ModuleType

import pytest

from conftest import LCB_ENTRYPOINT, init_git_repo
from lib import contract_probe, findings

ORDER = "Encode using the alphabet. The result has the most significant digit first."


def measure(tmp_path, doc=ORDER, result="digits"):
    path = tmp_path / "radix.py"
    path.write_text(f'''def show(n, alphabet):
    """{doc}"""
    digits = ""
    while n:
        n, r = divmod(n, len(alphabet))
        digits += alphabet[r]
    return {result}
''')
    module = ModuleType("radix")
    exec(compile(path.read_bytes(), str(path), "exec"), vars(module))
    gaps = []
    return list(contract_probe.probe(module, path, tmp_path, None, gaps)), gaps


def test_documented_order_uses_distinct_digits_and_multiple_bases(tmp_path):
    rows, gaps = measure(tmp_path)
    row, = rows
    assert not gaps and row["name"] == "radix.show" and row["status"] == "defect"
    assert "expected 'bc', got 'cb'" in row["observed"]
    assert "expected 'YX', got 'XY'" in row["observed"]


@pytest.mark.parametrize("doc", [
    "", "Encode using the alphabet.", ORDER + " Only in full mode.",
    ORDER + " Unless trimmed.", ORDER.replace("most", "least"), ORDER.replace("result", "input"),
])
def test_no_implied_digit_order(tmp_path, doc):
    assert measure(tmp_path, doc) == ([], [])


@pytest.mark.parametrize("result", [
    "digits[::-1]", "digits if len(digits) > 1 else ''", "list(digits)",
    "digits if len(alphabet) == 3 else digits[::-1]", "digits.replace('cb', 'bc')",
])
def test_no_credit_for_wrong_type_failed_control_or_partial_reversal(tmp_path, result):
    assert measure(tmp_path, result=result) == ([], [])


STREAM = """import product

def test_delivery():
    channel = product.steps(4)
    channel.send(None)
    for wanted in [4, 5]:
        assert wanted == next(channel)
"""


@pytest.mark.parametrize("change", [
    "channel = product.steps(2)\n    channel.send(None)",
    "channel.send(None)\n    channel = iter([1])",
    "channel.send(None)\n    del channel",
    "channel.send(None)\n    channel, _ = iter([1]), 0",
])
def test_generator_must_have_one_binding(change):
    assert not list(contract_probe.generator_checks(ast.parse(STREAM.replace("channel.send(None)", change))))


@pytest.mark.parametrize("expr", [
    "assert wanted == next(channel, None)", "assert wanted == next(other)",
    "assert wanted == next(channel) == 1", "assert wanted == next(channel), 'message'",
    "assert wanted == next(channel); assert False", "assert wanted == wrapper(channel)",
])
def test_ambiguous_comparison_is_not_linked(expr):
    source = STREAM.replace("assert wanted == next(channel)", expr)
    assert not list(contract_probe.generator_checks(ast.parse(source)))


def defects(repo, version=6):
    if not findings._namespace_works(repo, 8):
        pytest.skip("requires snapshot isolation")
    packet = json.loads(subprocess.check_output([
        sys.executable, LCB_ENTRYPOINT, "--repo", repo, "review", "packet", "--ref", "HEAD",
        "--budget", "2", "--timeout", "15", "--ballot-version", str(version),
    ]))["packet"]
    return [row for row in packet["options"] if row["status"] == "defect"]


def subject(tmp_path, test=STREAM, last="n + 2"):
    return init_git_repo(tmp_path / "subject", files={
        "product/__init__.py": "from ._steps import steps\n",
        "product/_steps.py": f"def steps(n):\n    yield\n    yield n\n    yield {last}\n",
        "tests/test_stream.py": test,
    })


def test_actual_failed_yield_on_reexported_generator(tmp_path):
    repo = subject(tmp_path)
    assert not defects(repo, 5)
    row, = defects(repo)
    assert row["component"] == "product/_steps.py::steps"
    assert "yielded 6" in row["comparison"] and "expected 5" in row["comparison"]
    assert "test_delivery line 7" in row["comparison"]


@pytest.mark.parametrize(("test", "last"), [
    (STREAM, "n + 1"),
    (STREAM, "str(n)"),
    (STREAM, "1 << 150"),
    (STREAM.replace("    channel =", "    next = lambda obj: obj.__next__()\n    channel ="), "n + 2"),
    ("import pytest\n" + STREAM.replace("def test", "@pytest.mark.xfail\ndef test"), "n + 2"),
    (STREAM + "    assert False\n", "n + 1"),
    (STREAM.replace("wanted == next(channel)", "next(channel) == 4"), "4"),
])
def test_unconfirmed_generator_value_has_no_vote(tmp_path, test, last):
    assert not defects(subject(tmp_path, test, last))
