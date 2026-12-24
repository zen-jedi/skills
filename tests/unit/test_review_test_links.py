"""Review maps infer test imports only from visible, committed pytest setup."""

from collections import Counter

from conftest import git_run, init_git_repo
from lib.discovery import Inventory
from lib.review_map import snapshot_map

SETUP = """\
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "engine"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))
raise RuntimeError("reviewing a snapshot must not run conftest")
"""
CONF = "tests/conftest.py"
TEST = "tests/unit/test_bill.py"
MODULE = "engine/lib/rate.py"
FILES = {
    CONF: SETUP,
    TEST: (
        "import tool as cli\n"
        "from lib import rate as fees\n"
        "from lib.rate import total\n"
        "def test_fee():\n"
        "    assert cli.main() == fees.total() == total()\n"
    ),
    "engine/lib/__init__.py": "",
    MODULE: "def total(): return 4\n",
    "engine/tool.py": "def main(): return 4\n",
    "elsewhere/test_bill.py": "import tool\n",
    "app.py": "from lib import rate\n",
}


def targets(result, source=TEST, kind="imports"):
    return {edge["target"] for edge in result["edges"] if edge["path"] == source and edge["kind"] == kind}


def test_links_follow_the_requested_tree_and_reach_consumers(tmp_path):
    repo = init_git_repo(tmp_path / "work", files=FILES)
    sha = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    (repo / CONF).write_text("# No import root now\n")
    git_run(repo, "commit", "-qam", "remove test setup")
    (repo / CONF).write_text(SETUP)  # An uncommitted edit must not resurrect the old links.
    assert not targets(snapshot_map(repo, "HEAD"))
    result = snapshot_map(repo, sha)
    assert targets(result) == {MODULE, "engine/tool.py"}
    assert targets(result, kind="calls") == {MODULE + "::total", "engine/tool.py::main"}
    areas = {area["path"]: area for area in result["areas"]}
    assert areas[MODULE]["consumers"] == [TEST]
    assert areas["engine/tool.py"]["consumers"] == [TEST]
    assert "test" in areas[TEST]["roles"]
    assert not any(e["kind"] == "unresolved_import" for e in areas[TEST]["evidence"])
    assert not targets(result, "elsewhere/test_bill.py")
    assert not targets(result, "app.py")
    assert not any("_pytest_setup" in area for area in result["areas"])
    assert (repo / CONF).read_text() == SETUP


def test_review_discovery_cache_tracks_inherited_roots(tmp_path):
    files = {**FILES, "other/tool.py": "def main(): return 5\n"}
    repo = init_git_repo(tmp_path / "work", files=files)
    cache = tmp_path / "inventory"
    cache.mkdir()

    def scan():
        inventory = Inventory(cache)
        result = snapshot_map(repo, "HEAD", analyse=inventory.analyse)
        return inventory, targets(result)

    _, initial = scan()
    warm, again = scan()
    assert TEST in warm.hits and initial == again
    (repo / CONF).write_text(SETUP.replace('"engine"', '"other"'))
    git_run(repo, "commit", "-qam", "change only the configured test path")
    changed, updated = scan()
    assert TEST in changed.parsed and "app.py" in changed.hits
    assert initial == {MODULE, "engine/tool.py"}
    assert updated == {"other/tool.py"}


def test_selected_shard_never_fetches_an_excluded_conftest(tmp_path):
    repo = init_git_repo(tmp_path / "work", files=FILES)
    for selected, budget, expected in [({TEST}, 1, {TEST}), ({CONF, TEST}, 1, {CONF}), ({CONF, TEST}, 2, {CONF, TEST})]:
        reads = []
        result = snapshot_map(repo, "HEAD", budget, shard_paths=selected, read_counter=reads.append)
        assert Counter(reads) == Counter(expected)
        assert targets(result) == ({MODULE, "engine/tool.py"} if expected == {CONF, TEST} else set())


def test_setup_is_scoped_and_does_not_override_known_modules(tmp_path):
    files = {
        **FILES,
        "tool.py": "def main(): return 6\n",
        "tests/unit/conftest.py": SETUP.replace("parent.parent", "parent.parent.parent").replace("engine", "local"),
        "tests/unit/test_inner.py": "import helper\n",
        "tests/integration/test_outer.py": "import helper\n",
        "local/helper.py": "",
        "tests/unit/not_a_test.py": "from . import missing\n",
    }
    repo = init_git_repo(tmp_path / "work", files=files)
    result = snapshot_map(repo, "HEAD")
    assert targets(result) == {"tool.py", MODULE}
    assert targets(result, "tests/unit/test_inner.py") == {"local/helper.py"}
    assert not targets(result, "tests/integration/test_outer.py")
    assert not targets(result, "tests/unit/not_a_test.py")


def test_dynamic_or_inactive_setup_never_guesses_a_directory(tmp_path):
    setup = """\
import sys
from pathlib import Path
root = Path(__file__).parent.parent
if False:
    sys.path.insert(0, str(root / "engine"))
sys.path.insert(0, str(root / choose()))
"""
    repo = init_git_repo(tmp_path / "work", files={**FILES, CONF: setup})
    result = snapshot_map(repo, "HEAD")
    assert not targets(result)
    area = next(a for a in result["areas"] if a["path"] == TEST)
    assert any(e["kind"] == "unresolved_import" for e in area["evidence"])


def test_only_explicit_module_imports_in_generated_js_are_edges(tmp_path):
    # A path mentioned in prose or read as data is not an import. A runtime path is unknown.
    module = """\
import json
from conftest import ROOT as BASE
def test_script(tmp_path):
    script = tmp_path / "check.mjs"
    script.write_text(f'''
const helper = await import({json.dumps((BASE / "web" / "helper.mjs").as_uri())});
// const ignored = await import({json.dumps((BASE / "web" / "other.mjs").as_uri())});
const data = {json.dumps((BASE / "web" / "other.mjs").as_uri())};
const unknown = await import({json.dumps((where / "web" / "other.mjs").as_uri())});
''')
    note = tmp_path / "notes.txt"
    note.write_text(f'''const ignored = await import({json.dumps((BASE / "web" / "other.mjs").as_uri())});''')
"""
    local = """\
import json
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
def test_local(tmp_path):
    script = tmp_path / "local.js"
    script.write_text(f'''const x = await import({json.dumps((ROOT / "web" / "helper.mjs").as_uri())});''')
"""
    helper = "web/helper.mjs"
    second = "tests/unit/test_local.py"
    files = {CONF: SETUP, TEST: module, second: local, helper: "", "web/other.mjs": ""}
    repo = init_git_repo(tmp_path / "work", files=files)
    result = snapshot_map(repo, "HEAD")
    assert targets(result) == {CONF, helper}
    assert targets(result, second) == {helper}
    assert [(e["path"], e["line"]) for e in result["edges"] if e["target"] == helper] == [(TEST, 6), (second, 6)]
    reads = []
    partial = snapshot_map(repo, "HEAD", shard_paths={TEST}, read_counter=reads.append)
    assert reads == [TEST]
    assert helper not in targets(partial)


def test_no_synthetic_child_of_an_existing_package(tmp_path):
    files = {**FILES, "lib/__init__.py": "", "tests/other/test_local.py": "from lib import rate\n"}
    repo = init_git_repo(tmp_path / "work", files=files)
    result = snapshot_map(repo, "HEAD")
    assert targets(result, "tests/other/test_local.py") == {"lib/__init__.py"}


def test_shadowed_path_and_conditional_assignment_are_not_import_evidence(tmp_path):
    script = """\
import json
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
def test_shadowed(tmp_path, ROOT):
    helper = tmp_path / "demo.mjs"
    helper.write_text(f"const mod = await import({json.dumps((ROOT / 'app.mjs').as_uri())});")
def test_conditional(tmp_path, flag):
    if flag:
        ROOT = choose()
    helper = tmp_path / "conditional.mjs"
    helper.write_text(f"const mod = await import({json.dumps((ROOT / 'app.mjs').as_uri())});")
"""
    repo = init_git_repo(tmp_path / "work", files={TEST: script, "app.mjs": ""})
    assert not targets(snapshot_map(repo, "HEAD"))


def test_malformed_conftest_does_not_create_links_or_poison_other_files(tmp_path):
    repo = init_git_repo(tmp_path / "work", files={**FILES, CONF: SETUP + "def broken(\n"})
    result = snapshot_map(repo, "HEAD")
    areas = {a["path"]: a for a in result["areas"]}
    assert areas[CONF]["reason"] == "unparseable_python"
    assert areas[TEST]["status"] == "mapped"
    assert not targets(result)
