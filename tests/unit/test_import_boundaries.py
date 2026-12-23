"""Exercise dependency diagnostics with real import syntax, without importing fixture code."""

import json
import subprocess
import sys

import pytest
import yaml

from conftest import REPO_ROOT


def check(folder, files, status):
    for name, text in files.items():
        (folder / f"{name}.py").write_text(text)
    proc = subprocess.run([sys.executable, "-I", str(REPO_ROOT / "scripts/ci/check_imports.py"), str(folder)],
                          capture_output=True, text=True)
    assert proc.returncode == status, (proc.stdout, proc.stderr)
    return json.loads(proc.stdout)


def test_a_deferred_import_can_be_one_way_but_cannot_close_a_cycle(tmp_path):
    files = {
        "driver_adapters": "def f():\n    from . import opencode\n",
        "opencode": "raise RuntimeError()\n",
    }
    report = check(tmp_path, files, 0)
    assert report == {"modules": 2, "eager_edges": 0, "all_edges": 1, "cycle": [], "violations": []}
    report = check(tmp_path, {"opencode": "from . import driver_adapters\n"}, 1)
    assert set(report["cycle"]) == {"driver_adapters", "opencode"}
    assert report["violations"] == []
    report = check(tmp_path, {"driver_adapters": "if True:\n    from . import opencode\n"}, 1)
    assert set(report["cycle"]) == {"driver_adapters", "opencode"}
    assert report["violations"] == [{"module": "driver_adapters", "dependency": "opencode", "scope": "eager"}]


def test_git_ops_cannot_call_back_into_sandbox(tmp_path):
    report = check(tmp_path, {
        "git_ops": "def f():\n    from .sandbox import profile_denied_paths\n",
        "sandbox": "from . import git_ops\n",
    }, 1)
    assert set(report["cycle"]) == {"git_ops", "sandbox"}
    assert report["violations"] == [{"module": "git_ops", "dependency": "sandbox", "scope": "local"}]


def test_library_has_no_cycles_including_function_local_imports():
    # Other boundary suggestions remain advisory. A cycle in the real package must fail pytest.
    proc = subprocess.run([sys.executable, "-I", str(REPO_ROOT / "scripts/ci/check_imports.py")],
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode in (0, 1), (proc.stdout, proc.stderr)
    assert json.loads(proc.stdout)["cycle"] == []


@pytest.mark.parametrize("statement", [
    "from . import review as x", "from .review import start", "import lib.review as r",
    "from scripts.lib import review", "from lib.review import start", "import scripts.lib.review",
])
def test_nested_import_does_not_evade_a_leaf_boundary(tmp_path, statement):
    files = {"schema_check": "async def read():\n    " + statement, "review": ""}
    report = check(tmp_path, files, 1)
    assert report["violations"] == [{"module": "schema_check", "dependency": "review", "scope": "local"}]
    assert report["cycle"] == []


def test_cycles_outside_protected_modules_are_visible(tmp_path):
    report = check(tmp_path, {"a": "from . import b", "b": "from .a import x"}, 1)
    assert report["violations"] == [] and set(report["cycle"]) == {"a", "b"}


@pytest.mark.parametrize("files", [{}, {"a": "if ("}])
def test_no_success_for_empty_or_unparseable_tree(tmp_path, files):
    assert check(tmp_path, files, 2)["error"]


def test_review_stays_advisory():
    steps = yaml.safe_load((REPO_ROOT / ".github/workflows/ci.yml").read_bytes())["jobs"]["check"]["steps"]
    step = next(step for step in steps if "scripts/ci/check_imports.py" in step.get("run", ""))
    assert step["continue-on-error"] is True


def test_type_hints_do_not_create_runtime_cycles_but_else_counts(tmp_path):
    files = {"a": "from typing import TYPE_CHECKING as tc\nif tc:\n    from . import b\nelse:\n    from . import c",
             "b": "from . import a", "c": ""}
    assert check(tmp_path, files, 0)["eager_edges"] == 2
    assert set(check(tmp_path, {"c": "import lib.a"}, 1)["cycle"]) == {"a", "c"}


@pytest.mark.parametrize("module", ["ground_links", "ts_lexer"])
def test_typescript_helpers_cannot_import_the_parser_even_lazily(tmp_path, module):
    files = {"ground": "", module: "def parse():\n    from .ground import _TsLexer\n"}
    report = check(tmp_path, files, 1)
    assert report["violations"] == [{"module": module, "dependency": "ground", "scope": "local"}]


def test_barrel_scan_does_not_load_the_ground_parser():
    program = """
import sys
sys.path.insert(0, sys.argv[1])
from lib import ground_links
source = '''const node = <div>export * from "./ignored"</div>;
export * from "./index";'''
assert ground_links._ts_star_specs("file.tsx", source) == [(2, "./index")]
assert "lib.ground" not in sys.modules
from lib import ground, ts_lexer
assert ground._TsLexer is ts_lexer._TsLexer
assert ground.TsToken is ts_lexer.TsToken
"""
    subprocess.run([sys.executable, "-I", "-B", "-c", program, str(REPO_ROOT / "scripts")],
                   check=True, timeout=30)
