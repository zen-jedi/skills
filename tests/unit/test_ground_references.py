"""Static pytest references and shell templates in project documentation."""

import pytest

from conftest import init_git_repo
from lib import ground


@pytest.mark.parametrize("revision", [None, "HEAD"])
def test_pytest_nodes_check_the_definition_without_collecting_cases(tmp_path, revision):
    repo = init_git_repo(tmp_path / "repo", files={
        "README.md": (
            "`tests/t.py::TestAPI::test_read[id::a b:1]` `test_local.py::test_one[none]`\n"
            "`tests/t.py::TestAPI::test_removed[old]` `test_local.py::test_two`\n"
            "`tests/gone.py::test_read` `tests/t.py:4` [tests/t.py:TestAPI.test_read]\n"
            "`https://example.org/x.py::test_one` `<suite>/x.py::test_one` `tests/*.py::test_one`\n"
        ),
        "tests/t.py": "raise RuntimeError('do not import')\nclass TestAPI:\n    def test_read(self): pass\n",
        "test_local.py": "def test_one(): pass\n",
    })
    drift, _ = ground._check_diff_drift(repo, "HEAD", revision, "HEAD", ["README.md"])
    assert {(m["mention"], m["reason"]) for m in drift["stale_mentions"]} == {
        ("tests/t.py::TestAPI::test_removed[old]", "symbol_not_found"),
        ("test_local.py::test_two", "symbol_not_found"),
        ("tests/gone.py::test_read", "missing_file"),
        ("tests/t.py:4", "line_out_of_bounds (1..3)"),
    }
    assert ground._parse_citation("[tests/t.py::TestAPI::test_read[a:b]]") == (
        "tests/t.py", "TestAPI.test_read", None,
    )


@pytest.mark.parametrize("revision", [None, "HEAD"])
def test_only_bare_shell_root_templates_are_dynamic(tmp_path, revision, monkeypatch):
    repo = init_git_repo(tmp_path / "repo", files={
        "README.md": (
            "`$ROOT_1/scripts/app.py` `~/.config/user.json`\n"
            "`./$ROOT/real.py` `pkg/$nested.json` `~backup/user.json` `$1x/file.py`\n"
            "`$ROOT/mod.py:missing` [file]($ROOT/oops.json) `pkg/typo.py`\n"
        ),
    })
    monkeypatch.setenv("ROOT_1", str(repo))
    drift, _ = ground._check_diff_drift(repo, "HEAD", revision, "HEAD", ["README.md"])
    assert {m["mention"] for m in drift["stale_mentions"]} == {
        "./$ROOT/real.py", "pkg/$nested.json", "~backup/user.json", "$1x/file.py",
        "$ROOT/mod.py:missing", "$ROOT/oops.json", "pkg/typo.py",
    }


@pytest.mark.parametrize("revision", [None, "HEAD"])
def test_a_frozen_reference_requires_an_exact_checksum_record_in_that_snapshot(tmp_path, revision):
    archive = "archive/" + "b" * 40 + "/SHA256SUMS"
    checksum = "a" * 64
    repo = init_git_repo(tmp_path / "repo", files={
        "pkg/README.md": (
            "`run/a.json` `run/b.json` `run/c.json` `run/d.json` `run/e.json` `run/f.json`\n"
            "[direct](run/a.json) `run/a.json:symbol`\n\n"
            f"[archive:run/a.json]: ../{archive}\n[archive:run/b.json]: ../{archive}\n"
            f"[archive:run/c.json]: ../{archive}\n[archive:run/d.json]: ../{archive}\n"
            f"[archive:run/d.json]: ../{archive}\n[archive:run/e.json]: ../SHA256SUMS\n"
            f"```md\n[archive:run/f.json]: ../{archive}\n```\n"
        ),
        archive: (f"{checksum}  run/a.json\nbad  run/b.json\n{checksum}  run/c.json\n"
                  f"{checksum}  run/c.json\n{checksum}  run/d.json\n{checksum}  run/f.json\n"),
        "SHA256SUMS": f"{checksum}  run/e.json\n",
    })

    def stale():
        drift, _ = ground._check_diff_drift(repo, "HEAD", revision, "HEAD", ["pkg/README.md"])
        return {(m["line"], m["mention"]) for m in drift["stale_mentions"]}

    expected = {(1, f"run/{key}.json") for key in "bcdef"} | {(2, "run/a.json"), (2, "run/a.json:symbol")}
    assert stale() == expected
    (repo / archive).write_text(f"{checksum}  run/other.json\n")
    assert stale() == (expected if revision else expected | {(1, "run/a.json")})


@pytest.mark.parametrize("revision", [None, "HEAD"])
def test_archive_checks_cannot_borrow_a_suffix_or_read_outside_the_repo(tmp_path, revision):
    rev = "b" * 40
    digest = "f" * 64
    outside = tmp_path / rev / "SHA256SUMS"
    outside.parent.mkdir()
    outside.write_text(f"{digest}  run/external.json\n")
    repo = init_git_repo(tmp_path / "repo", files={
        "README.md": (
            "`run/name.json` `run/external.json`\n\n"
            f"[archive:run/name.json]: {rev}/SHA256SUMS\n"
            f"[archive:run/external.json]: ../{rev}/SHA256SUMS\n"
        ),
        f"{rev}/SHA256SUMS": f"{digest}  longer  run/name.json\n",
    })
    drift, _ = ground._check_diff_drift(repo, "HEAD", revision, "HEAD", ["README.md"])
    assert {m["mention"] for m in drift["stale_mentions"] if m["line"] == 1} == {
        "run/name.json", "run/external.json",
    }
