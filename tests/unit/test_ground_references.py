"""Static pytest references in citations."""

from conftest import init_git_repo
from lib import ground


def test_pytest_nodes_check_the_definition_without_collecting_cases(tmp_path):
    repo = init_git_repo(tmp_path / "repo", files={
        "tests/t.py": "raise RuntimeError('do not import')\nclass TestAPI:\n    def test_read(self): pass\n",
        "test_local.py": "def test_one(): pass\n",
    })
    expected = {
        "tests/t.py::TestAPI::test_read[id::a b:1]": None,
        "test_local.py::test_one[none]": None,
        "[tests/t.py:TestAPI.test_read]": None,
        "tests/t.py::TestAPI::test_removed[old]": "symbol_not_found",
        "test_local.py::test_two": "symbol_not_found",
        "tests/gone.py::test_read": "file_not_found",
        "tests/t.py:4": "line_out_of_bounds (1..3)",
    }
    assert {name: ground._ground_citation(repo, name)[0]["reason"] for name in expected} == expected
    assert ground._parse_citation("[tests/t.py::TestAPI::test_read[a:b]]") == (
        "tests/t.py", "TestAPI.test_read", None,
    )
