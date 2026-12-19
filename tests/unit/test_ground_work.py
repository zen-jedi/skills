"""Bound actual parsing work and require the same diagnostic output as a cold run."""

from collections import Counter

import pytest

from conftest import git_run, init_git_repo
from lib import ground


def drift(repo, **kwargs):
    return ground._check_diff_drift(repo, "HEAD", None, "HEAD", ["README.md"], **kwargs)


@pytest.mark.parametrize("count", [64, 128])
def test_diff_work_scales_with_distinct_targets_not_number_of_mentions(tmp_path, monkeypatch, count):
    source = "".join(f"def item_{i}(): pass\n" for i in range(count))
    repo = init_git_repo(tmp_path / "repo", files={"src/mod.py": source, "README.md": "# test\n"})
    lines = [f"[src/mod.py:item_{i}] [src/mod.py:L{i + 1}] [src/mod.py:absent]" for i in range(count)]
    (repo / "README.md").write_text("\n".join(lines))
    work = Counter()
    extract = ground._extract_symbols_for_text
    read = ground._read_target_text

    def measure(path, *args, **kwargs):
        work["parse", path.name] += 1
        return extract(path, *args, **kwargs)

    def observe(root, rel, ref):
        work["read", rel] += 1
        return read(root, rel, ref)

    monkeypatch.setattr(ground, "_extract_symbols_for_text", measure)
    monkeypatch.setattr(ground, "_read_target_text", observe)
    report = drift(repo)
    assert work["parse", "mod.py"] == work["read", "src/mod.py"] == 1
    stale = report[0]["stale_mentions"]
    assert [(r["line"], r["symbol"], r["reason"]) for r in stale] == [
        (i + 1, "absent", "symbol_not_found") for i in range(count)
    ]
    work.clear()
    assert drift(repo, index_limit=0) == report
    assert work["parse", "mod.py"] == 2 * count
    assert work["read", "src/mod.py"] == 3 * count


@pytest.mark.parametrize("limit", [1, 32])
def test_eviction_errors_and_one_hop_exports_match_cold_checks(tmp_path, limit):
    repo = init_git_repo(tmp_path / "repo", files={
        "README.md": "# test\n", "src/a.py": "def a(): pass\n", "src/b.py": "def b(:\n",
        "src/api.ts": "export * from './impl';\n", "src/impl.ts": "export const value = 4;\n",
    })
    (repo / "README.md").write_text(
        "[src/a.py:a]\n[src/b.py:b]\n[src/a.py:b]\n[src/b.py:L9]\n[src/api.ts:value]\n[src/missing.py:a]\n"
        "[src/a.py:a]\n[src/api.ts:missing]\n[broken link](absent.md)\n"
    )
    cold = drift(repo, index_limit=0)
    assert cold[0]["stale_mentions"] and cold[0]["missing_files"] and cold[1]
    assert not any(r["mention"] == "src/api.ts:value" for r in cold[0]["stale_mentions"])
    assert drift(repo, index_limit=limit) == cold
    # A new invocation must resolve the changed dependency even if the barrel is identical.
    (repo / "src/impl.ts").write_text("export const other = 4;\n")
    changed = drift(repo, index_limit=limit)
    assert changed == drift(repo, index_limit=0)
    assert any(r["mention"] == "src/api.ts:value" for r in changed[0]["stale_mentions"])


def test_commit_and_worktree_reads_do_not_share_an_index(tmp_path):
    repo = init_git_repo(tmp_path / "repo", files={"README.md": "[src/a.py:a]\n", "src/a.py": "def a(): pass\n"})
    sha = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    (repo / "src/a.py").write_text("def b(): pass\n")
    assert drift(repo)[0]["stale_mentions"]
    for limit in (0, 32):
        report, failures = ground._check_diff_drift(repo, sha, sha, "HEAD", ["README.md"], index_limit=limit)
        assert report["linked_docs"] == ["README.md"] and not report["stale_mentions"] and not failures


def test_line_only_citations_never_parse_source(tmp_path, monkeypatch):
    repo = init_git_repo(tmp_path / "repo", files={"src/a.py": "broken(\n", "README.md": "# test\n"})
    (repo / "README.md").write_text("[src/a.py:L1]\n[src/a.py:L2]\n")
    monkeypatch.setattr(ground, "_extract_symbols_for_text", lambda *a, **kw: pytest.fail("parsed line citation"))
    result = drift(repo)
    assert result == drift(repo, index_limit=0)
    assert [r["line"] for r in result[0]["stale_mentions"]] == [2]
