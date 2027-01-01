"""Links and removed names in documents must have the same meaning in both snapshots."""

import re

import pytest

from conftest import REPO_ROOT, git_run, init_git_repo
from lib import ground, pack


def broken_links(repo, revision=None):
    links = ground._check_diff_drift(repo, "HEAD", revision, "HEAD", ["pkg/README.md"])[1]
    return {(r["line"], r["target"], r["reason"]) for r in links if not r["ok"]}


@pytest.mark.parametrize("revision", [None, "HEAD"])
def test_explicit_links_bind_only_to_the_document(tmp_path, revision):
    repo = init_git_repo(tmp_path / "repo", files={
        "pkg/README.md": (
            "[`./lib/README.md`](lib/README.md)\n"
            "[`./root.json`](./root.json)\n"
            "[bad](./missing.md)\n"
            "[root](../) [inside](./lib/)\n"
        ),
        "pkg/lib/README.md": "# Local\n", "root.json": "{}",
    })
    assert broken_links(repo, revision) == {
        (2, "./root.json", "missing_target"), (3, "./missing.md", "missing_target"),
    }


def test_literal_brackets_in_a_link_name_their_own_path(tmp_path):
    repo = init_git_repo(tmp_path / "repo", files={
        "pkg/README.md": "[literal](../app/[id])\n", "app/d/page.tsx": "export {}",
    })
    missing = {(1, "../app/[id]", "missing_target")}
    assert broken_links(repo) == broken_links(repo, "HEAD") == missing
    (repo / "app/[id]").mkdir()
    (repo / "app/[id]/page.tsx").write_text("export {}")
    assert broken_links(repo) == set() and broken_links(repo, "HEAD") == missing
    git_run(repo, "add", "app")
    git_run(repo, "commit", "-m", "Add the literal path")
    assert broken_links(repo, "HEAD") == set()


@pytest.mark.parametrize("revision", [None, "HEAD"])
def test_only_names_removed_from_the_cited_file_are_reported(tmp_path, revision):
    """Missing files, unknown symbols and lines past the end were the noise (ADR 0004): only removed names count."""
    repo = init_git_repo(tmp_path / "repo", files={
        "pkg/mod.py": "def gone(): pass\n", "other/mod.py": "def gone(): pass\n",
    })
    (repo / "pkg/README.md").write_text(
        "`pkg/missing.py` [pkg/mod.py:never_there] [pkg/mod.py:L99] [other/mod.py:gone]\n"
        "[./mod.py:gone]\n[pkg/mod.py:gone]\nUse `gone()`.\n```\ngone()\n```\n[mod.py:gone_too]\n"
    )
    (repo / "pkg/mod.py").write_text("def kept(): pass\n")
    if revision:
        git_run(repo, "add", "-A")
        git_run(repo, "commit", "-m", "remove")
    base = "HEAD~1" if revision else "HEAD"
    stale = ground._check_diff_drift(repo, base, revision, base, [])[0]["stale_mentions"]
    assert [(r["line"], r["mention"], r["file"], r["reason"]) for r in stale] == [
        (2, "./mod.py:gone", "pkg/mod.py", "removed_or_renamed_symbol"),
        (3, "pkg/mod.py:gone", "pkg/mod.py", "removed_or_renamed_symbol"),
        (4, "gone", "pkg/mod.py", "removed_or_renamed_symbol"),
    ]


def test_runner_and_packaging_paths_match_their_owners():
    from ci.f12_browser_gh import ENGINE_CONFIG

    ci = (REPO_ROOT / "scripts/ci/README.md").read_text(encoding="utf-8")
    lib = (REPO_ROOT / "scripts/lib/README.md").read_text(encoding="utf-8")
    assert re.findall(r"`<runner-root>([^`]+)`", ci) == [ENGINE_CONFIG]
    assert "`<repo>/hooks/hooks.json`" in lib and "`<bundle>/hooks/hooks.json`" in lib
    assert "hooks/hooks.json" in pack._FORBIDDEN_ROOT_PATHS
    assert not (REPO_ROOT / "hooks/hooks.json").exists()
