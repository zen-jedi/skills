"""Draft P13.U4 amendment: the CI installer check lives in its own stdlib module, `scripts/lib/ci_install.py`.

`tests/acceptance/phase13/test_u4_ci_self_install.py` pins the behaviour (26 tests). This file pins only the shape
the amended "May touch" asks for: the parser that recognises installer entries (CPython's interpreter options,
pip's general options, the `uv` prefix) is one module with two entry points, `ci_guard.py` delegates to it instead
of holding a second copy, and both files keep a hard line cap like `guard.py`'s.
"""

from __future__ import annotations

import ast
import importlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
LIB = ROOT / "scripts" / "lib"
MODULE = LIB / "ci_install.py"
CI_GUARD = LIB / "ci_guard.py"
MODULE_CAP = 200
CI_GUARD_CAP = 1000
SUPPORTED = ["python3", "-I", "-m", "pip", "install", "--no-deps", "--no-index", "--no-build-isolation", "-e", "."]


def _tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text("utf-8"), filename=str(path))


def _ci_install():
    scripts = str(ROOT / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    return importlib.import_module("lib.ci_install")


def test_the_installer_check_is_its_own_module() -> None:
    assert MODULE.is_file(), "scripts/lib/ci_install.py is missing"


def test_the_module_stays_within_its_line_cap() -> None:
    assert MODULE.is_file()
    assert len(MODULE.read_text("utf-8").splitlines()) <= MODULE_CAP


def test_the_module_imports_only_the_standard_library_and_lcb() -> None:
    stdlib = set(sys.stdlib_module_names)
    for node in ast.walk(_tree(MODULE)):
        if isinstance(node, ast.Import):
            names = [alias.name.split(".")[0] for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:  # `from .x import y`: lcb's own package
                continue
            names = [(node.module or "").split(".")[0]]
        else:
            continue
        for name in names:
            assert name in stdlib or name == "__future__", f"ci_install.py imports {name}"


@pytest.mark.parametrize("name", ["ci_install_violations", "installer_problem"])
def test_the_module_exposes_both_entry_points(name: str) -> None:
    defined = {n.name for n in _tree(MODULE).body if isinstance(n, ast.FunctionDef)}
    assert name in defined


def test_installer_problem_is_the_real_check() -> None:
    mod = _ci_install()
    assert mod.installer_problem(["pip", "install", "requests"], ROOT) is not None
    assert mod.installer_problem(SUPPORTED, ROOT) is None
    assert mod.installer_problem(["python3", "-m", "pytest", "-q"], ROOT) is None


def test_ci_guard_delegates_to_the_module() -> None:
    tree = _tree(CI_GUARD)
    imports = [
        n for n in ast.walk(tree)
        if isinstance(n, ast.ImportFrom) and n.level == 1
        and (n.module == "ci_install" or (n.module is None and any(a.name == "ci_install" for a in n.names)))
    ]
    assert imports, "ci_guard.py does not import from .ci_install"
    copies = [
        n.name for n in tree.body
        if isinstance(n, ast.FunctionDef) and n.name.startswith(("_python_module", "_installer", "_pip_shape"))
    ]
    assert copies == [], f"ci_guard.py still defines installer helpers: {copies}"


def test_ci_guard_stays_within_its_line_cap() -> None:
    assert len(CI_GUARD.read_text("utf-8").splitlines()) <= CI_GUARD_CAP
