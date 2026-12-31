"""A declared src test root and a package called src are different import layouts."""

import pytest

from conftest import init_git_repo
from lib import discovery, example_probe, findings

CONFIG = '[tool.pytest]\npythonpath = ["src"]\n'
MODULE = "src/arrivals/rates.py"
CODE = '''from arrivals.settings import MULTIPLIER

def charge(days):
    """
    >>> charge(3)
    15
    """
    return days * MULTIPLIER
'''


def files():
    return {
        "pyproject.toml": CONFIG,
        "src/__init__.py": '"""Package sources."""\n',
        "src/arrivals/__init__.py": "from .rates import charge\n",
        "src/arrivals/settings.py": "MULTIPLIER = 4\n",
        MODULE: CODE,
        "tests/test_rates.py": "from arrivals.rates import charge\n\ndef test_charge():\n    assert charge(3) == 15\n",
    }


@pytest.mark.parametrize(("table", "marker"), [("pytest", ""), ("pytest.ini_options", '"""Docs."""')])
def test_src_layout_requires_an_explicit_fixed_test_root(tmp_path, monkeypatch, table, marker):
    code = files()
    code["src/__init__.py"] = marker
    code["pyproject.toml"] = CONFIG.replace("pytest", table)
    root = init_git_repo(tmp_path / "repo", files=code)
    monkeypatch.setattr(example_probe, "ROOT", root)
    assert example_probe._declared_src_package(root / MODULE)
    assert example_probe._declared_src_package(root / "src/arrivals/__init__.py")


@pytest.mark.parametrize("change", [
    {"pyproject.toml": ""},
    {"pyproject.toml": "not a table"},
    {"pyproject.toml": "[tool]\npytest = 42"},
    {"pyproject.toml": CONFIG + "[tool.pytest.ini_options]\npythonpath = ['other']"},
    {"pyproject.toml": CONFIG.replace('"src"', '"src", "other"')},
    {"pyproject.toml": CONFIG.replace('"src"', '"../src"')},
    {"src/__init__.py": '"""Setup."""\nFOO = 7'},
    {"src/__init__.py": "from .arrivals import charge"},
    {"src/__init__.py": "?"},
    {"arrivals.py": "raise RuntimeError"},
    {"arrivals/__init__.py": "raise RuntimeError"},
])
def test_do_not_reinterpret_ambiguous_roots(tmp_path, monkeypatch, change):
    root = init_git_repo(tmp_path / "repo", files=files() | change)
    monkeypatch.setattr(example_probe, "ROOT", root)
    assert not example_probe._declared_src_package(root / MODULE)


def test_declared_top_package_cannot_replace_stdlib(tmp_path, monkeypatch):
    root = init_git_repo(tmp_path / "repo", files=files() | {"src/math/__init__.py": "raise RuntimeError"})
    monkeypatch.setattr(example_probe, "ROOT", root)
    for rel in ("src/math/__init__.py", "src/__init__.py", "src/flat.py", "src/ghost/file.py"):
        assert not example_probe._declared_src_package(root / rel)


def test_both_observers_replay_and_keep_the_real_source_name(tmp_path):
    root = init_git_repo(tmp_path / "repo", files=files())
    if not findings._namespace_works(root, 8):
        pytest.skip("requires snapshot isolation")
    original = (root / "src/__init__.py").read_bytes()
    legacy = discovery._probe(root, MODULE, 8, True)
    assert legacy["error"] == "probe_error" and "ModuleNotFoundError" in legacy["detail"]
    rows, gaps = [], []
    discovery._observe(root, MODULE, 12, rows, gaps, True, "tests/test_rates.py", True, True)
    assert not gaps
    assert any(row["status"] == "defect" and row["name"] == "src.arrivals.rates.charge" for row in rows), rows
    assert any(row["status"] == "defect" and row.get("source") == "test" for row in rows), rows
    assert (root / "src/__init__.py").read_bytes() == original
