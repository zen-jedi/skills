"""Document-relative paths and generated JSON must have the same meaning in both snapshots."""

import re
from pathlib import Path

import pytest

from conftest import REPO_ROOT, git_run, init_git_repo
from lib import goldfish, ground, ground_links, pack, scope_paths


def check(repo, revision=None):
    return ground._check_diff_drift(repo, "HEAD", revision, "HEAD", ["pkg/README.md"])[0]


@pytest.mark.parametrize("revision", [None, "HEAD"])
def test_explicit_links_and_symbols_bind_only_to_the_document(tmp_path, revision):
    repo = init_git_repo(tmp_path / "repo", files={
        "pkg/README.md": (
            "[`./lib/README.md`](lib/README.md) and `../shared.json`\n"
            "[./mod.py:local] [../mod.py:root] [shared.py:compat]\n"
            "[`./root.json`](./root.json) [./mod.py:root] `../../outside.json`\n"
            "`lib/README.md` [bad](./missing.md)\n"
            "[root](../) [inside](./lib/)\n"
        ),
        "pkg/lib/README.md": "# Local\n", "shared.json": "{}", "root.json": "{}",
        "pkg/mod.py": "def local(): pass\n", "mod.py": "def root(): pass\n",
        "pkg/shared.py": "def compat(): pass\n",
    })
    (tmp_path / "outside.json").write_text("{}")
    stale = check(repo, revision)["stale_mentions"]
    assert {(r["line"], r["mention"], r["reason"]) for r in stale} == {
        (3, "./root.json", "missing_target"), (3, "./mod.py:root", "symbol_not_found"),
        (3, "../../outside.json", "missing_file"), (4, "lib/README.md", "missing_file"),
        (4, "./missing.md", "missing_target"),
    }


def test_bare_command_paths_can_also_use_the_project_root(tmp_path):
    repo = init_git_repo(tmp_path / "repo", files={
        "pkg/README.md": "Run `./scripts/tool.py` or `./nested/tool.py`. Typo: `./scripts/toll.py`.",
        "scripts/tool.py": "", "pkg/nested/tool.py": "",
    })
    for rev in (None, "HEAD"):
        assert check(repo, rev)["missing_files"] == ["./scripts/toll.py"]


def test_literal_brackets_empty_blobs_and_directories(tmp_path):
    repo = init_git_repo(tmp_path / "repo", files={
        "pkg/README.md": "`app/[id]/page.tsx` `pkg/empty.json` `pkg/dir.json` [literal](../app/[id])\n",
        "pkg/empty.json": "", "pkg/dir.json/file": "x", "app/d/page.tsx": "export {}",
    })
    for rev in ("HEAD", None):
        assert set(check(repo, rev)["missing_files"]) == {"app/[id]/page.tsx", "pkg/dir.json", "../app/[id]"}
    (repo / "app/[id]").mkdir()
    (repo / "app/[id]/page.tsx").write_text("export {}")
    assert check(repo)["missing_files"] == ["pkg/dir.json"]
    assert "app/[id]/page.tsx" in check(repo, "HEAD")["missing_files"]
    git_run(repo, "add", "app")
    git_run(repo, "commit", "-m", "Add the literal path")
    assert check(repo, "HEAD")["missing_files"] == ["pkg/dir.json"]


@pytest.mark.parametrize("revision", [None, "HEAD"])
def test_outputs_require_an_exact_local_schema_and_never_replace_links(tmp_path, revision):
    repo = init_git_repo(tmp_path / "repo", files={
        "pkg/README.md": (
            "[State][output:.cache/state.json] in `.cache/state.json`\n\n"
            "[output:.cache/state.json]: ../schemas/state.schema.json\n"
            "[output:.cache/typo.json]: ../schemas/state.schema.json\n"
            "[output:.cache/remote.json]: https://example.org/remote.schema.json\n"
            "```md\n[output:.cache/example.json]: ../schemas/example.schema.json\n```\n"
            "`.cache/typo.json` `.cache/example.json` `.cache/remote.json` `.lcb/scope.json`\n"
            "[must exist](../.cache/state.json) [./missing.py:example]\n"
        ),
        "schemas/state.schema.json": "{}", "schemas/example.schema.json": "{}",
    })
    errors = {(r["mention"], r["reason"]) for r in check(repo, revision)["stale_mentions"]}
    assert errors == {
        (".cache/typo.json", "missing_file"), (".cache/remote.json", "missing_file"),
        (".cache/example.json", "missing_file"), (".lcb/scope.json", "missing_file"),
        ("../.cache/state.json", "missing_target"), ("./missing.py:example", "missing_file"),
    }
    (repo / "schemas/state.schema.json").unlink()
    (repo / ".cache").mkdir()
    (repo / ".cache/state.json").write_text("{}")
    missing = check(repo)["missing_files"]
    assert "../schemas/state.schema.json" in missing and ".cache/state.json" not in missing
    assert "../schemas/state.schema.json" not in check(repo, "HEAD")["missing_files"]


def test_ambiguous_or_nonlocal_output_definitions_cannot_replace_a_file(tmp_path):
    repo = init_git_repo(tmp_path / "repo", files={
        "pkg/README.md": (
            "`data/a.json` `data/b.json` `data/c.json`\n\n"
            "[output:data/a.json]: a.schema.json\n[output:data/a.json]: ../a.schema.json\n"
            "[output:data/b.json]: /b.schema.json\n[output:data/c.json]: c.schema.json\n"
        ),
        "pkg/a.schema.json": "{}", "a.schema.json": "{}", "b.schema.json": "{}",
        "pkg/c.schema.json/inside": "{}",
    })
    for revision in (None, "HEAD"):
        missing = check(repo, revision)["missing_files"]
        assert {"data/a.json", "data/b.json", "c.schema.json"} <= set(missing)


def test_documented_output_names_match_the_writers():
    for rel in ("README.md", "scripts/lib/README.md"):
        doc = REPO_ROOT / rel
        text = doc.read_text(encoding="utf-8")
        outputs = ground_links.output_schemas(text, ground_links.extract_markdown_links(text))
        assert set(outputs) == {scope_paths.SCOPE_REL, goldfish.BUNDLE_REL, goldfish.RECEIPT_REL}
        for path, schema in outputs.items():
            expected = REPO_ROOT / "schemas" / (Path(path).stem + ".schema.json")
            assert expected.is_file() and (doc.parent / schema).resolve() == expected
            assert f"`{path}`" in text


def test_runner_and_packaging_paths_match_their_owners():
    from ci.f12_browser_gh import ENGINE_CONFIG

    ci = (REPO_ROOT / "scripts/ci/README.md").read_text(encoding="utf-8")
    lib = (REPO_ROOT / "scripts/lib/README.md").read_text(encoding="utf-8")
    assert re.findall(r"`<runner-root>([^`]+)`", ci) == [ENGINE_CONFIG]
    assert "`<repo>/hooks/hooks.json`" in lib and "`<bundle>/hooks/hooks.json`" in lib
    assert "hooks/hooks.json" in pack._FORBIDDEN_ROOT_PATHS
    assert not (REPO_ROOT / "hooks/hooks.json").exists()
