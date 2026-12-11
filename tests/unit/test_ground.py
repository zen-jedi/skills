"""Unit tests for `lcb.py ground` (AST/TS/MD/JSON grounding, diff drift, links, and tsc)."""

from __future__ import annotations

import json
import shutil
import stat
from pathlib import Path

import pytest

from conftest import git_run, init_git_repo
from lib import ground_links
from lib.git_ops import EXIT_MISSING_BINARY, EXIT_OK, EXIT_POLICY_FAIL
from lib.ground import _extract_markdown_links, _extract_python_symbols, _extract_symbols_for_text, _TsLexer


def test_ground_python_ast_and_citation_variants(run_lcb, tmp_path: Path) -> None:
    repo = init_git_repo(
        tmp_path / "py-repo",
        files={
            "pkg/mod.py": (
                "__all__ = ['exported_fn', 'Service', 'alias_sym']\n"
                "from .sub import real_sym as alias_sym\n"
                "\n"
                "TOP_CONST: int = 42\n"
                "\n"
                "def exported_fn(x: int) -> int:\n"
                "    return x + 1\n"
                "\n"
                "async def async_helper() -> None:\n"
                "    pass\n"
                "\n"
                "class Service:\n"
                "    class Nested:\n"
                "        def ping(self) -> str:\n"
                "            return 'pong'\n"
                "    async def run(self) -> int:\n"
                "        return 1\n"
            ),
            "pkg/sub.py": "real_sym = 1\n",
            "pkg/broken.py": "def broken(:\n",
            "docs/guide.md": "# Top Guide\n\n## API Details\n\n### API Details\n",
            "config.json": '{\n  "compilerOptions": {\n    "strict": true\n  }\n}\n',
        },
    )

    res = run_lcb(
        "--repo",
        str(repo),
        "ground",
        "--targets",
        "[pkg/mod.py:exported_fn]",
        "pkg/mod.py:async_helper",
        "pkg/mod.py:Service",
        "pkg/mod.py:Service.run",
        "pkg/mod.py:Service.Nested.ping",
        "pkg/mod.py:TOP_CONST",
        "pkg/mod.py:__all__",
        "pkg/mod.py:alias_sym",
        "[pkg/mod.py:L6-L7]",
        "pkg/mod.py:11",
        "pkg/sub.py",
        "docs/guide.md#api-details",
        "docs/guide.md#api-details-1",
        "config.json:compilerOptions.strict",
    )
    assert res.returncode == EXIT_OK, res.stdout + res.stderr
    data = json.loads(res.stdout)
    assert data["schema_version"] == "1.0"
    assert data["ok"] is True
    assert data["tsc_checked"] is False
    assert all(item["exists"] is True for item in data["citations"])
    assert data["citations"][0]["method"] == "ast"
    assert data["citations"][3]["kind"] == "async_method"
    assert data["citations"][8]["line"] == 6
    assert data["citations"][8]["end_line"] == 7

    bad = run_lcb(
        "--repo",
        str(repo),
        "ground",
        "--citations",
        "pkg/mod.py:missing_symbol",
        "pkg/mod.py:L999",
        "pkg/mod.py:L5-L2",
        "pkg/broken.py:broken",
        "docs/guide.md#no-such-heading",
    )
    assert bad.returncode == EXIT_POLICY_FAIL
    bad_data = json.loads(bad.stdout)
    assert bad_data["ok"] is False
    assert all(item["exists"] is False for item in bad_data["citations"])
    assert len(bad_data["errors"]) == 5


def test_ground_complex_ts_and_tsx_lexer(run_lcb, tmp_path: Path) -> None:
    ts_src = """\
// export function FakeInLineComment() {}
/*
  export class FakeInBlockComment {
    nope() {}
  }
*/
import type { Context } from './ctx'

declare module '@deepseek-ai/cordis' {
  interface Context {
    sessions: SessionStore
  }
  interface Events {
    'session/created'(session: string): void
  }
}

const regexWithSlash = /foo\\/bar\\/[a/b]+/gu
const divisionCheck = 10 / 2 / 5
const fakeStr = "export function FakeInString() {}"
const nestedTpl = `outer ${`inner ${ { a: 1, b: `deep ${regexWithSlash}` } }`} end`

export interface Config {
  readonly enabled: boolean
}

export const enum Mode {
  Fast = 'fast',
  Safe = 'safe',
}

export type Callback = (arg: string) => void

export const { alpha, beta: renamedBeta } = { alpha: 1, beta: 2 }

export function topFunc<T extends Record<string, unknown>>(val: T): T {
  const localHelper = () => 1
  return val
}

export class SessionStore {
  static {
    const init = 1
  }
  private secret = 0
  #privateCounter = 0

  constructor(private readonly ctx: Context) {}

  get size(): number {
    return this.#privateCounter
  }

  append(a: string): void
  append(a: string | number): void {
    this.#record(String(a))
  }

  #record(msg: string): void {
    void msg
  }

  *install(): Generator<string> {
    yield 'ok'
  }
}

const internalAlias = 99
export { internalAlias as exportedAlias }
export default SessionStore
"""

    tsx_src = """\
import React from 'react'

export const identity = <T,>(x: T): T => x
export const bounded = <T extends { id: string }>(x: T): string => x.id

export function WidgetPanel({ title }: { title: string }) {
  return (
    <>
      <List<string> label="a/b" />
      <div className="box">
        Don't break on apostrophes or https://example.com/a/b or 1 / 2!
        {`nested ${`tpl ${title}`}`}
      </div>
    </>
  )
}

export const AfterJsxSymbol = 123
"""

    repo = init_git_repo(
        tmp_path / "ts-repo",
        files={
            "src/complex.ts": ts_src,
            "src/panel.tsx": tsx_src,
        },
    )

    good = run_lcb(
        "--repo",
        str(repo),
        "ground",
        "--citations",
        "src/complex.ts:@deepseek-ai/cordis",
        "src/complex.ts:Context",
        "src/complex.ts:regexWithSlash",
        "src/complex.ts:nestedTpl",
        "src/complex.ts:Config",
        "src/complex.ts:Mode",
        "src/complex.ts:Mode.Fast",
        "src/complex.ts:Callback",
        "src/complex.ts:alpha",
        "src/complex.ts:renamedBeta",
        "src/complex.ts:topFunc",
        "src/complex.ts:SessionStore",
        "src/complex.ts:SessionStore.size",
        "src/complex.ts:SessionStore.append",
        "src/complex.ts:SessionStore.#record",
        "src/complex.ts:SessionStore.install",
        "src/complex.ts:exportedAlias",
        "src/complex.ts:default",
        "src/panel.tsx:identity",
        "src/panel.tsx:bounded",
        "src/panel.tsx:WidgetPanel",
        "src/panel.tsx:AfterJsxSymbol",
    )
    assert good.returncode == EXIT_OK, good.stdout + good.stderr
    good_data = json.loads(good.stdout)
    assert good_data["ok"] is True
    assert all(c["exists"] for c in good_data["citations"])

    # Symbols inside comments, strings, or local function bodies must NOT resolve.
    bad = run_lcb(
        "--repo",
        str(repo),
        "ground",
        "--citations",
        "src/complex.ts:FakeInLineComment",
        "src/complex.ts:FakeInBlockComment",
        "src/complex.ts:FakeInString",
        "src/complex.ts:localHelper",
        "src/complex.ts:init",
    )
    assert bad.returncode == EXIT_POLICY_FAIL
    bad_data = json.loads(bad.stdout)
    assert bad_data["ok"] is False
    assert all(not c["exists"] for c in bad_data["citations"])


def test_ground_diff_scoped_drift_and_range_parsing(run_lcb, tmp_path: Path) -> None:
    repo = init_git_repo(
        tmp_path / "drift-repo",
        files={
            "AGENTS.md": "Use `keepMe` from `packages/core/src/api.ts`.\n",
            "packages/core/README.md": (
                "# Core Package\n\n"
                "Call `oldRemovedFn()` or see [packages/core/src/api.ts:oldRemovedFn].\n"
            ),
            "packages/unrelated/README.md": (
                "# Unrelated\n\n"
                "Mentions `oldRemovedFn()` and [broken](does-not-exist.md) in untouched package.\n"
            ),
            "packages/core/src/api.ts": (
                "export function oldRemovedFn(): number { return 1 }\n"
                "export function keepMe(): number { return 2 }\n"
            ),
        },
    )
    base_sha = git_run(repo, "rev-parse", "HEAD").stdout.strip()

    # Remove exported function in working tree; unrelated package doc must NOT be scanned.
    (repo / "packages/core/src/api.ts").write_text(
        "export function renamedFn(): number { return 1 }\n"
        "export function keepMe(): number { return 2 }\n",
        encoding="utf-8",
    )

    drift_res = run_lcb("--repo", str(repo), "ground", "--diff", "HEAD")
    assert drift_res.returncode == EXIT_POLICY_FAIL
    drift_data = json.loads(drift_res.stdout)
    assert drift_data["ok"] is False
    dd = drift_data["diff_drift"]
    assert dd is not None
    assert dd["changed_source_files"] == ["packages/core/src/api.ts"]
    assert "packages/core/README.md" in dd["linked_docs"]
    assert "AGENTS.md" in dd["linked_docs"]
    assert "packages/unrelated/README.md" not in dd["linked_docs"]
    assert any(r["symbol"] == "oldRemovedFn" for r in dd["removed_or_renamed_symbols"])
    assert any(m["doc"] == "packages/core/README.md" for m in dd["stale_mentions"])

    # Commit the source change and test A..B range parsing!
    git_run(repo, "add", "packages/core/src/api.ts")
    git_run(repo, "commit", "-m", "refactor: rename export")
    mid_sha = git_run(repo, "rev-parse", "HEAD").stdout.strip()

    range_fail = run_lcb("--repo", str(repo), "ground", "--diff", f"{base_sha}..{mid_sha}")
    assert range_fail.returncode == EXIT_POLICY_FAIL
    assert json.loads(range_fail.stdout)["diff_drift"]["base_ref"] == f"{base_sha}..{mid_sha}"

    # Update linked README to cite the renamed symbol, commit, and re-check range.
    (repo / "packages/core/README.md").write_text(
        "# Core Package\n\nCall `renamedFn()` or see [packages/core/src/api.ts:renamedFn].\n",
        encoding="utf-8",
    )
    git_run(repo, "add", "packages/core/README.md")
    git_run(repo, "commit", "-m", "docs: update api README")
    head_sha = git_run(repo, "rev-parse", "HEAD").stdout.strip()

    range_ok = run_lcb("--repo", str(repo), "ground", "--diff", f"{base_sha}..{head_sha}")
    assert range_ok.returncode == EXIT_OK, range_ok.stdout
    ok_data = json.loads(range_ok.stdout)
    assert ok_data["ok"] is True
    assert ok_data["diff_drift"]["stale_mentions"] == []


def test_ground_markdown_links_anchors_and_symlink_escape(run_lcb, tmp_path: Path) -> None:
    outside = tmp_path / "outside_secret.md"
    outside.write_text("# Secret\n", encoding="utf-8")

    repo = init_git_repo(
        tmp_path / "links-repo",
        files={
            "README.md": (
                "# Home\n\n"
                "See [guide](docs/guide.md#usage-notes) and [self](#home).\n"
                "Ignore `[code](missing.md)` and:\n"
                "```markdown\n[fenced](missing.md#nope)\n```\n"
            ),
            "docs/guide.md": "# Guide\n\n## Usage Notes\n\nDetails.\n",
        },
    )

    ok_res = run_lcb("--repo", str(repo), "ground", "--check-links")
    assert ok_res.returncode == EXIT_OK, ok_res.stdout
    ok_data = json.loads(ok_res.stdout)
    assert ok_data["ok"] is True
    assert len(ok_data["links"]) == 2
    assert all(link["ok"] for link in ok_data["links"])

    # Add broken anchor, missing file, and symlink escape
    escape_link = repo / "docs" / "escape.md"
    escape_link.symlink_to(outside)
    (repo / "docs" / "bad.md").write_text(
        "[missing-file](nope.md)\n"
        "[bad-anchor](guide.md#nonexistent)\n"
        "[escape](escape.md)\n"
        "[parent-escape](../../outside_secret.md)\n",
        encoding="utf-8",
    )

    bad_res = run_lcb("--repo", str(repo), "ground", "--docs", "docs/bad.md", "--check-links")
    assert bad_res.returncode == EXIT_POLICY_FAIL
    bad_data = json.loads(bad_res.stdout)
    assert bad_data["ok"] is False
    reasons = {item["reason"] for item in bad_data["links"]}
    assert "missing_target" in reasons
    assert "missing_anchor" in reasons
    assert "path_escapes_repo" in reasons

    # Citation path escape check
    cite_escape = run_lcb("--repo", str(repo), "ground", "--citations", "docs/escape.md", "../outside_secret.md")
    assert cite_escape.returncode == EXIT_POLICY_FAIL
    cite_data = json.loads(cite_escape.stdout)
    assert all(c["reason"] == "path_escapes_repo" for c in cite_data["citations"])


def test_ground_tsc_discovery_mocked_and_missing(run_lcb, tmp_path: Path) -> None:
    repo = init_git_repo(
        tmp_path / "tsc-repo",
        files={
            "tsconfig.json": '{\n  // Solution root\n  "files": [],\n  "references": []\n}\n',
            "packages/alpha/tsconfig.json": '{"compilerOptions": {"strict": true}, "include": ["src"]}\n',
            "packages/alpha/src/index.ts": "export const alphaVal = 1\n",
        },
    )

    # Without tsc installed (restricted PATH containing git only):
    # --tsc reports tsc_checked: false, exit 0; --require-tsc exits 5.
    git_only_bin = tmp_path / "git-only-bin"
    git_only_bin.mkdir()
    real_git = shutil.which("git")
    assert real_git is not None
    (git_only_bin / "git").symlink_to(real_git)

    soft_res = run_lcb(
        "--repo",
        str(repo),
        "ground",
        "--citations",
        "packages/alpha/src/index.ts:alphaVal",
        "--tsc",
        env={"PATH": str(git_only_bin)},
    )
    assert soft_res.returncode == EXIT_OK, soft_res.stdout + soft_res.stderr
    assert json.loads(soft_res.stdout)["tsc_checked"] is False

    req_res = run_lcb(
        "--repo",
        str(repo),
        "ground",
        "--citations",
        "packages/alpha/src/index.ts:alphaVal",
        "--require-tsc",
        env={"PATH": str(git_only_bin)},
    )
    assert req_res.returncode == EXIT_MISSING_BINARY, req_res.stdout + req_res.stderr
    assert json.loads(req_res.stdout)["code"] == "missing_binary"

    # Create mock node_modules/.bin/tsc that logs argv and succeeds
    bin_dir = repo / "node_modules" / ".bin"
    bin_dir.mkdir(parents=True)
    tsc_log = tmp_path / "tsc_argv.txt"
    mock_tsc = bin_dir / "tsc"
    mock_tsc.write_text(
        f"#!/usr/bin/env sh\necho \"$*\" > \"{tsc_log}\"\nexit 0\n",
        encoding="utf-8",
    )
    mock_tsc.chmod(mock_tsc.stat().st_mode | stat.S_IEXEC)

    pass_res = run_lcb(
        "--repo",
        str(repo),
        "ground",
        "--citations",
        "packages/alpha/src/index.ts:alphaVal",
        "--tsc",
    )
    assert pass_res.returncode == EXIT_OK, pass_res.stdout
    pass_data = json.loads(pass_res.stdout)
    assert pass_data["tsc_checked"] is True
    assert pass_data["tsc_ok"] is True
    assert pass_data["tsc_projects"] == ["packages/alpha/tsconfig.json"]
    assert "packages/alpha/tsconfig.json" in tsc_log.read_text(encoding="utf-8")

    # Root-level TS file with only root `"files": []` solution tsconfig must NOT run root solution config.
    (repo / "scripts").mkdir()
    (repo / "scripts" / "tool.ts").write_text("export const x = 1\n", encoding="utf-8")
    git_run(repo, "add", "scripts/tool.ts")
    git_run(repo, "commit", "-m", "add root script")
    root_skip_res = run_lcb(
        "--repo",
        str(repo),
        "ground",
        "--citations",
        "scripts/tool.ts:x",
        "--tsc",
    )
    assert root_skip_res.returncode == EXIT_OK, root_skip_res.stdout
    root_skip_data = json.loads(root_skip_res.stdout)
    assert root_skip_data["tsc_checked"] is False
    assert root_skip_data["tsc_projects"] == []

    # Make mock tsc fail with a TypeScript diagnostic
    mock_tsc.write_text(
        "#!/usr/bin/env sh\n"
        "echo 'packages/alpha/src/index.ts(1,14): error TS2322: Type string is not assignable to number.'\n"
        "exit 2\n",
        encoding="utf-8",
    )
    mock_tsc.chmod(mock_tsc.stat().st_mode | stat.S_IEXEC)

    fail_res = run_lcb(
        "--repo",
        str(repo),
        "ground",
        "--citations",
        "packages/alpha/src/index.ts:alphaVal",
        "--tsc",
    )
    assert fail_res.returncode == EXIT_POLICY_FAIL
    fail_data = json.loads(fail_res.stdout)
    assert fail_data["ok"] is False
    assert fail_data["tsc_checked"] is True
    assert fail_data["tsc_ok"] is False
    assert fail_data["tsc_diagnostics"][0]["code"] == "TS2322"


# --- P11.U2: line lists, Markdown links, one-hop `export *`, `__init__.py` re-exports --------------------


@pytest.mark.parametrize(
    ("spec", "exists", "line", "end_line"),
    [
        ("1,3", True, 1, 3),
        ("L1,L2-L3", True, 1, 3),
        ("3,1", True, 1, 3),
        ("1,4", False, 1, 4),
        ("0,2", False, 0, 2),
        ("3-1,2", False, 1, 3),
        ("1,2-9", False, 1, 9),
    ],
)
def test_ground_line_list_bounds_checks_every_item(run_lcb, tmp_path: Path, spec: str, exists: bool, line: int,
                                                   end_line: int) -> None:
    repo = init_git_repo(tmp_path / "lines", files={"f.txt": "a\nb\nc\n"})
    res = run_lcb("--repo", str(repo), "ground", "--no-tsc", "--citations", f"f.txt:{spec}")
    cite = json.loads(res.stdout)["citations"][0]
    assert res.returncode == (EXIT_OK if exists else EXIT_POLICY_FAIL), res.stdout
    assert (cite["kind"], cite["exists"], cite["line"], cite["end_line"]) == ("line_list", exists, line, end_line), cite
    assert (cite["reason"] is None) is exists and (exists or cite["reason"] == "line_out_of_bounds (1..3)"), cite


def test_ground_line_list_needs_two_items() -> None:
    assert ground_links.parse_line_list("1,2") == [(1, 1), (2, 2)]
    for spec in ("1", "1-2", "1,", ",1", "1,,2", "a,b", "1, 2"):
        assert ground_links.parse_line_list(spec) is None, spec


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("[a](docs/foo(1).md)", ["docs/foo(1).md"]),
        ("[a](docs/foo\\(1\\).md)", ["docs/foo(1).md"]),
        ('[a](docs/x.md "Title (draft)")', ["docs/x.md"]),
        ("[a](<docs/a b.md>)", ["docs/a b.md"]),
        ("[a](b)(c)", ["b"]),
        ("![img](pic.png) [x](https://example.com) [y](#anchor)", ["#anchor"]),
        ("[ref]: docs/r.md", ["docs/r.md"]),
        ("   [ref]: <docs/r b.md> 'title'", ["docs/r b.md"]),
        ("    [ref]: indented-code.md", []),
        ("[^1]: See the docs.", []),
        ("`[ref]: in-code.md` and `[a](in-code.md)`", []),
        ("```\n[ref]: fenced.md\n[a](fenced.md)\n```", []),
        ("[ref]: https://example.com/x", []),
        ("[a](unclosed", []),
    ],
)
def test_markdown_links_balanced_parens_and_reference_definitions(text: str, expected: list[str]) -> None:
    assert [target for _, target in ground_links.extract_markdown_links(text)] == expected
    assert _extract_markdown_links(text) == ground_links.extract_markdown_links(text)  # the facade


def test_ts_star_targets_one_hop_inside_the_repo() -> None:
    files = {
        "src/index.ts": "export * from './store';\nexport * from './b.js';\nexport * as ns from './c';\n"
        "export * from '../../outside';\nexport * from './index';\nexport * from 'pkg';\nexport * from './dir';\n",
        "src/store.ts": "export class Store {}\nexport * from './deep';\n",
        "src/deep.ts": "export const Deep = 1;\n",
        "src/b.ts": "export const B = 1;\n",
        "src/c.ts": "export const C = 1;\n",
        "src/dir/index.tsx": "export const D = 1;\n",
    }
    reads: list[str] = []

    def read(rel: str) -> str | None:
        reads.append(rel)
        return files.get(rel)

    found = ground_links.ts_star_targets("src/index.ts", files["src/index.ts"], read)
    assert [(line, rel) for line, rel, _ in found] == [(1, "src/store.ts"), (2, "src/b.ts"), (7, "src/dir/index.tsx")]
    assert not any(rel.startswith("..") or rel == "src/index.ts" for rel in reads), reads
    _syms, exports, _method, _err = _extract_symbols_for_text(Path("src/index.ts"), files["src/index.ts"], read,
                                                              "src/index.ts")
    assert {"Store", "B", "D"} <= exports and "Deep" not in exports and "C" not in exports, exports


def test_ts_star_targets_skip_a_directory_the_git_reader_returns_text_for() -> None:
    # `git show <sha>:src/dir` exits 0 on a tree and prints a listing; that is not the barrel's target.
    files = {
        "src/index.ts": "export * from './dir';\nexport * from './store';\n",
        "src/dir": "tree HEAD:src/dir\n\nindex.ts\n",
        "src/dir/index.ts": "export const D = 1;\n",
        "src/store": "tree HEAD:src/store\n\nextra.ts\n",
        "src/store.ts": "export const S = 1;\n",
    }
    found = ground_links.ts_star_targets("src/index.ts", files["src/index.ts"], files.get)
    assert [(line, rel) for line, rel, _ in found] == [(1, "src/dir/index.ts"), (2, "src/store.ts")]


_STAR_LINE_FILES = {
    "src/a.ts": "export const fromA = 1;\n",
    "src/b.ts": "export function fromB() { return 2; }\nexport * from './deep';\n",
    "src/deep.ts": "export const deepSym = 3;\n",
}


@pytest.mark.parametrize(
    "barrel",
    [
        "export * from './a'; export * from './b';\n",
        "export * from './a' ;export*from\"./b\"\n",
        "const x = 1; export * from './a'; export * from './b'; x;\n",
        "// header\nfunction f() { return 0; } export * from './a'; export * from './b'; // tail\n",
    ],
)
def test_ts_star_targets_every_export_star_on_a_line(run_lcb, tmp_path: Path, barrel: str) -> None:
    # External Phase 11 review: only the export-star at the start of a line was followed.
    files = {**_STAR_LINE_FILES, "src/index.ts": barrel}
    line = barrel.count("\n", 0, barrel.index("export"))
    found = ground_links.ts_star_targets("src/index.ts", barrel, files.get)
    assert [(ln, rel) for ln, rel, _ in found] == [(line + 1, "src/a.ts"), (line + 1, "src/b.ts")], found

    repo = init_git_repo(tmp_path / "star-line", files=files)
    targets = ["src/index.ts:fromA", "src/index.ts:fromB", "src/index.ts:deepSym", "src/index.ts:inNeither"]
    res = run_lcb("--repo", str(repo), "ground", "--no-tsc", "--citations", *targets)
    assert res.returncode == EXIT_POLICY_FAIL, res.stdout
    cites = {c["symbol"]: c for c in json.loads(res.stdout)["citations"]}
    for sym in ("fromA", "fromB"):
        assert (cites[sym]["exists"], cites[sym]["kind"], cites[sym]["line"]) == (True, "star_reexport", line + 1), cites
    # One hop only: `b.ts`'s own `export * from './deep'` is not followed; a symbol in no module stays missing.
    for sym in ("deepSym", "inNeither"):
        assert (cites[sym]["exists"], cites[sym]["reason"]) == (False, "symbol_not_found"), cites[sym]


def test_ts_star_targets_ignore_comments_and_literals(run_lcb, tmp_path: Path) -> None:
    barrel = (
        "export * from './a'; // export * from './b'\n"
        "const s = \"; export * from './b'\"; /* export * from './b' */\n"
        "const t = `\nexport * from './b'\n`;\n"
        "/*\nexport * from './b'\n*/\n"
    )
    files = {**_STAR_LINE_FILES, "src/index.ts": barrel}
    assert [(ln, rel) for ln, rel, _ in ground_links.ts_star_targets("src/index.ts", barrel, files.get)] == [
        (1, "src/a.ts")
    ]
    repo = init_git_repo(tmp_path / "star-comments", files=files)
    res = run_lcb("--repo", str(repo), "ground", "--no-tsc", "--citations", "src/index.ts:fromA", "src/index.ts:fromB")
    assert res.returncode == EXIT_POLICY_FAIL, res.stdout
    assert [(c["exists"], c["reason"]) for c in json.loads(res.stdout)["citations"]] == [
        (True, None),
        (False, "symbol_not_found"),
    ]


# `fromA` lives in both modules a cut-short specifier would reach: `./ab` -> `./a`, `./` -> `.` (src/index.ts).
_STAR_EOF_FILES = {"src/a.ts": "export const fromA = 1;\n", "src/index.ts": "export const fromA = 1;\n"}


@pytest.mark.parametrize(
    "barrel",
    ["export * from './ab", "export * from './", 'export * from "./ab', "export * from './a\\'"],
)
def test_ts_star_targets_skip_an_unclosed_specifier_at_end_of_file(run_lcb, tmp_path: Path, barrel: str) -> None:
    # Review of 3382513: the lexer returns an unclosed string that runs to EOF, and `[1:-1]` cut a real
    # character off it, so `'./ab` resolved `src/a.ts` and `'./` resolved `src/index.ts`.
    files = {**_STAR_EOF_FILES, "src/barrel.ts": barrel}
    assert ground_links.ts_star_targets("src/barrel.ts", barrel, files.get) == []
    repo = init_git_repo(tmp_path / "star-eof", files=files)
    res = run_lcb("--repo", str(repo), "ground", "--no-tsc", "--citations", "src/barrel.ts:fromA")
    assert res.returncode == EXIT_POLICY_FAIL, res.stdout
    [cite] = json.loads(res.stdout)["citations"]
    assert (cite["exists"], cite["reason"]) == (False, "symbol_not_found"), cite


@pytest.mark.parametrize("barrel", ["export * from './a'", 'export * from "./a"', "export * from './a';"])
def test_ts_star_targets_follow_a_closed_specifier_at_end_of_file(run_lcb, tmp_path: Path, barrel: str) -> None:
    files = {**_STAR_EOF_FILES, "src/barrel.ts": barrel}
    assert [(ln, rel) for ln, rel, _ in ground_links.ts_star_targets("src/barrel.ts", barrel, files.get)] == [
        (1, "src/a.ts")
    ]
    repo = init_git_repo(tmp_path / "star-eof-closed", files=files)
    res = run_lcb("--repo", str(repo), "ground", "--no-tsc", "--citations", "src/barrel.ts:fromA")
    assert res.returncode == EXIT_OK, res.stdout
    [cite] = json.loads(res.stdout)["citations"]
    assert (cite["exists"], cite["kind"], cite["line"]) == (True, "star_reexport", 1), cite


_AMBIENT_STAR_FILES = {"src/a.ts": "export const fromA = 1;\n", "src/b.ts": "export const fromB = 2;\n"}


@pytest.mark.parametrize(
    "block",
    [
        "declare module 'pkg' {\n  export * from './a';\n}\n",
        'declare module "pkg" { export * from \'./a\'; }\n',
        "module 'pkg' { export * from './a'; }\n",
        "declare module pkg { export * from './a'; }\n",
        "declare namespace X { export * from './a'; }\n",
        "declare global { export * from './a'; }\n",
        "declare module 'outer' { namespace N { export * from './a'; } }\n",
        "declare module 'pkg' {\n  function f() { const o = { x: 1 }; }\n  export * from './a';\n}\n",
    ],
)
def test_ts_star_targets_skips_an_export_star_inside_an_ambient_module(block: str) -> None:
    # FOLLOWUPS 284: an `export * from` inside an ambient module block widens that ambient module, not the
    # containing file, exactly as `_TsParser._record` refuses ambient exports (`in_ambient_module`); the
    # top-level `export * from './b'` after the block is still the file's own one-hop re-export.
    barrel = block + "export * from './b';\n"
    found = ground_links.ts_star_targets("src/index.ts", barrel, _AMBIENT_STAR_FILES.get)
    assert [(ln, rel) for ln, rel, _ in found] == [(block.count("\n") + 1, "src/b.ts")], found


def test_ts_star_targets_follows_a_star_after_a_bodyless_declare_module() -> None:
    # A shorthand `declare module 'pkg';` has no block, so a later top-level export star is not ambient.
    barrel = "declare module 'pkg';\nexport * from './a';\n"
    found = ground_links.ts_star_targets("src/index.ts", barrel, _AMBIENT_STAR_FILES.get)
    assert [(ln, rel) for ln, rel, _ in found] == [(2, "src/a.ts")], found


@pytest.mark.parametrize(
    "below",
    [
        "namespace N { export * from './a'; }\n",
        "function f() { export * from './a'; }\n",
        "const o = { m() { export * from './a'; } };\n",
    ],
)
def test_ts_star_targets_skips_an_export_star_below_top_level(below: str) -> None:
    # An `export * from` is a module item only at the file's top level: TypeScript refuses one inside a
    # namespace or function body (TS1194/TS1233) as it does a relative one inside an ambient block
    # (TS2439), so the brace-depth filter skips every star below top level; the top-level star after
    # the block is still the file's one-hop re-export (FOLLOWUPS 284, simpler rule).
    barrel = below + "export * from './b';\n"
    found = ground_links.ts_star_targets("src/index.ts", barrel, _AMBIENT_STAR_FILES.get)
    assert [(ln, rel) for ln, rel, _ in found] == [(2, "src/b.ts")], found


def test_ts_star_targets_follows_a_top_level_star_after_braces_in_literals_and_jsx() -> None:
    # Braces inside strings, templates, regexes and ordinary closed blocks never leave the depth open,
    # and JSX expression/text braces are consumed inside the `jsx` token, so a later top-level star
    # (the file's real one-hop re-export) stays visible in `.ts` and `.tsx` alike.
    ts = (
        "const s = '}{';\n"
        "const t = `a ${ { x: 1 } } b`;\n"
        "const r = /a{2,}b{/;\n"
        "namespace N { export const v = { y: 2 }; }\n"
        "export * from './b';\n"
    )
    found = ground_links.ts_star_targets("src/index.ts", ts, _AMBIENT_STAR_FILES.get)
    assert [(ln, rel) for ln, rel, _ in found] == [(5, "src/b.ts")], found
    tsx = "export const E = () => <div className={c}>{'{'}</div>;}\nexport * from './b';\n"
    found = ground_links.ts_star_targets("src/index.tsx", tsx, _AMBIENT_STAR_FILES.get)
    assert [(ln, rel) for ln, rel, _ in found] == [(2, "src/b.ts")], found


def test_ground_ambient_declare_module_reexport_is_not_the_files_export(run_lcb, tmp_path: Path) -> None:
    # FOLLOWUPS 284 through the CLI: `src/index.ts:A` must be `symbol_not_found` when `A` is re-exported
    # only inside `declare module 'pkg'`, while a top-level `export *` and a legitimate (non-declare)
    # namespace member stay file exports.
    files = {
        **_AMBIENT_STAR_FILES,
        "src/index.ts": (
            "declare module 'pkg' {\n"
            "  export * from './a';\n"
            "  export const ambientOnly = 3;\n"
            "}\n"
            "export namespace Outer {\n"
            "  export const nested = 4;\n"
            "}\n"
            "export * from './b';\n"
        ),
    }
    repo = init_git_repo(tmp_path / "ambient-star", files=files)
    targets = ["src/index.ts:fromA", "src/index.ts:ambientOnly", "src/index.ts:fromB", "src/index.ts:nested"]
    res = run_lcb("--repo", str(repo), "ground", "--no-tsc", "--citations", *targets)
    assert res.returncode == EXIT_POLICY_FAIL, res.stdout
    cites = {c["symbol"]: c for c in json.loads(res.stdout)["citations"]}
    # The ambient re-export does not put `a.ts`'s symbol in this file (the bug), while a declaration that
    # really sits inside the ambient block still grounds at its own line (parser behavior, unchanged).
    assert (cites["fromA"]["exists"], cites["fromA"]["reason"]) == (False, "symbol_not_found"), cites["fromA"]
    assert (cites["ambientOnly"]["exists"], cites["ambientOnly"]["kind"], cites["ambientOnly"]["line"]) == (
        True,
        "variable",
        3,
    ), cites["ambientOnly"]
    # Controls that keep their meaning: a top-level export star is a one-hop re-export, and a member of a
    # plain (non-`declare`) namespace is a file export.
    assert (cites["fromB"]["exists"], cites["fromB"]["kind"], cites["fromB"]["line"]) == (True, "star_reexport", 8), cites[
        "fromB"
    ]
    assert (cites["nested"]["exists"], cites["nested"]["kind"]) == (True, "variable"), cites["nested"]


def _barrel_repo(tmp_path: Path) -> tuple[Path, list[str]]:
    """c1 defines alpha/gamma in src/index.ts; c2 moves them behind `./dir` (dir/index.ts) and `./store`
    (store.ts next to a src/store/ directory); c3 drops both barrels. Returns the repo and [c1, c2, c3]."""
    repo = init_git_repo(
        tmp_path / "barrel-repo",
        files={
            "src/index.ts": "export function alpha() { return 1; }\nexport function gamma() { return 3; }\n",
            "src/store/extra.ts": "export const unrelated = 1;\n",
            "src/README.md": "# Pkg\n\nSee [src/index.ts:alpha] and [src/index.ts:gamma].\n",
        },
    )
    shas = [git_run(repo, "rev-parse", "HEAD").stdout.strip()]
    (repo / "src/dir").mkdir()
    (repo / "src/dir/index.ts").write_text("export function alpha() { return 1; }\n", encoding="utf-8")
    (repo / "src/store.ts").write_text("export function gamma() { return 3; }\n", encoding="utf-8")
    (repo / "src/index.ts").write_text("export * from './dir';\nexport * from './store';\n", encoding="utf-8")
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-m", "refactor: move behind barrels")
    shas.append(git_run(repo, "rev-parse", "HEAD").stdout.strip())
    (repo / "src/index.ts").write_text("export const other = 0;\n", encoding="utf-8")
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-m", "refactor: drop barrels")
    shas.append(git_run(repo, "rev-parse", "HEAD").stdout.strip())
    return repo, shas


def test_ground_diff_resolves_directory_index_and_sibling_barrels_in_git(run_lcb, tmp_path: Path) -> None:
    repo, (c1, c2, c3) = _barrel_repo(tmp_path)
    removed = {("src/index.ts", "alpha"), ("src/index.ts", "gamma")}

    # Head side: symbols moved behind `./dir` and `./store` are still exported, and the doc still grounds.
    moved = run_lcb("--repo", str(repo), "ground", "--diff", f"{c1}..{c2}")
    assert moved.returncode == EXIT_OK, moved.stdout
    dd = json.loads(moved.stdout)["diff_drift"]
    assert {(r["file"], r["symbol"]) for r in dd["removed_or_renamed_symbols"]} & removed == set(), dd
    assert dd["stale_mentions"] == [], dd

    # Base side: the barrels resolve in the base commit, so dropping them reports both symbols removed.
    dropped = run_lcb("--repo", str(repo), "ground", "--diff", f"{c2}..{c3}")
    assert dropped.returncode == EXIT_POLICY_FAIL, dropped.stdout
    dd = json.loads(dropped.stdout)["diff_drift"]
    assert removed <= {(r["file"], r["symbol"]) for r in dd["removed_or_renamed_symbols"]}, dd
    assert {m["mention"] for m in dd["stale_mentions"]} == {"src/index.ts:alpha", "src/index.ts:gamma"}, dd

    # Working tree at c2: the same citations ground through both barrels.
    git_run(repo, "checkout", "-q", c2)
    cites = run_lcb("--repo", str(repo), "ground", "--citations", "src/index.ts:alpha", "src/index.ts:gamma")
    assert cites.returncode == EXIT_OK, cites.stdout
    assert [(c["target"], c["exists"]) for c in json.loads(cites.stdout)["citations"]] == [
        ("src/index.ts:alpha", True),
        ("src/index.ts:gamma", True),
    ]
    wt = run_lcb("--repo", str(repo), "ground", "--diff", c1)
    assert wt.returncode == EXIT_OK, wt.stdout
    assert json.loads(wt.stdout)["diff_drift"]["stale_mentions"] == []


def test_init_py_relative_imports_are_reexports_only_without_all() -> None:
    text = "from os import path\nfrom .store import Foo, _private\nfrom . import sub\nfrom .x import Bar as Baz\n"
    _syms, exports, _err = _extract_python_symbols(text, filename="pkg/__init__.py")
    assert exports == {"Foo", "sub", "Baz"}, exports
    _syms, exports, _err = _extract_python_symbols(text, filename="pkg/mod.py")
    assert not exports & {"Foo", "sub", "Baz", "path"}, exports
    _syms, exports, _err = _extract_python_symbols(text + "__all__ = ['Foo']\n", filename="pkg/__init__.py")
    assert exports == {"Foo"}, exports


# --- 2026-12-11 reporting debt: ECMAScript line terminators, escaped module specifiers ----------------------------


@pytest.mark.parametrize(
    "barrel",
    [
        "export * from './store';\n",  # ordinary path: unchanged
        "export * from './st\\u006fre';\n",
        "export * from './st\\x6fre';\n",
        "export * from '.\\u002Fstore';\n",
        "export * from './st\\u006fre'; export * from './st\\x6fre';\n",
    ],
)
def test_ts_star_targets_decode_module_specifier_escapes(barrel: str) -> None:
    # docs/FOLLOWUPS.md, "2026-12-11 External review of the Phase 11 hotfixes": the specifier is a string
    # literal, so its escapes are decoded before the path resolves (Node resolves `'./a\u002Ejs'` to `./a.js`).
    files = {"src/store.ts": "export class Store {}\n"}
    found = ground_links.ts_star_targets("src/index.ts", barrel, files.get)
    assert [(ln, rel) for ln, rel, _ in found] == [(1, "src/store.ts")] * barrel.count("export * from"), found


@pytest.mark.parametrize(
    "barrel",
    [
        "export * from './no\\u0070e';\n",  # decodes to `./nope`: no such file
        "export * from '.\\\\store';\n",  # decodes to `.\store`: a backslash, not a separator
        "export * as ns from './st\\u006fre';\n",  # namespace re-export is left to the TS parser
    ],
)
def test_ts_star_targets_escaped_specs_still_need_a_real_file(barrel: str) -> None:
    files = {"src/store.ts": "export class Store {}\n"}
    assert ground_links.ts_star_targets("src/index.ts", barrel, files.get) == []


def test_ts_star_targets_escaped_spec_citation_and_control(run_lcb, tmp_path: Path) -> None:
    files = {
        "src/store.ts": "export class Store {}\n",
        "src/index.ts": "export * from './st\\u006fre';\n",
    }
    repo = init_git_repo(tmp_path / "star-esc", files=files)
    res = run_lcb("--repo", str(repo), "ground", "--no-tsc", "--citations", "src/index.ts:Store",
                  "src/index.ts:inNeither")
    assert res.returncode == EXIT_POLICY_FAIL, res.stdout
    cites = {c["symbol"]: c for c in json.loads(res.stdout)["citations"]}
    assert (cites["Store"]["exists"], cites["Store"]["kind"], cites["Store"]["line"]) == (True, "star_reexport", 1)
    assert (cites["inNeither"]["exists"], cites["inNeither"]["reason"]) == (False, "symbol_not_found")


@pytest.mark.parametrize(
    "sep",
    ["\n", "\r", "\r\n", "\u2028", "\u2029"],
)
def test_ts_lexer_counts_every_ecmascript_line_terminator_once(sep: str) -> None:
    # docs/FOLLOWUPS.md, "2026-12-11 External review of the Phase 11 hotfixes": CR, CRLF (one line), U+2028 and
    # U+2029 are line terminators, so a declaration after any of them sits on the next line.
    src = f"export const A = 1{sep}export const B = 2"
    symbols, _exports, _method, _err = _extract_symbols_for_text(Path("src/a.ts"), src)
    assert (symbols["A"].line, symbols["B"].line) == (1, 2), (sep, symbols)


def test_ts_lexer_line_terminators_end_line_comments(run_lcb, tmp_path: Path) -> None:
    # A `//` comment ends at any line terminator, so code after U+2028/U+2029 is real code on the next line,
    # while commented code before a plain newline is never attributed.
    src = "// export const Fake = 1\u2028export const Real = 2\n// export const AlsoFake = 3\n"
    symbols, _exports, _method, _err = _extract_symbols_for_text(Path("src/a.ts"), src)
    assert "Fake" not in symbols and "AlsoFake" not in symbols
    assert (symbols["Real"].line, symbols["Real"].kind) == (2, "variable")

    src_ps = "// export const Fake = 1\u2029export const Real = 2\n"
    symbols_ps, *_ = _extract_symbols_for_text(Path("src/a.ts"), src_ps)
    assert "Fake" not in symbols_ps and symbols_ps["Real"].line == 2

    repo = init_git_repo(tmp_path / "ls-comment", files={"src/a.ts": src})
    res = run_lcb("--repo", str(repo), "ground", "--no-tsc", "--citations", "src/a.ts:Real", "src/a.ts:Fake",
                  "src/a.ts:2")
    assert res.returncode == EXIT_POLICY_FAIL, res.stdout
    cites = {c["symbol"] or c["kind"]: c for c in json.loads(res.stdout)["citations"]}
    assert (cites["Real"]["exists"], cites["Real"]["line"]) == (True, 2), cites
    assert (cites["Fake"]["exists"], cites["Fake"]["reason"]) == (False, "symbol_not_found")
    assert (cites["line"]["exists"], cites["line"]["line"]) == (True, 2), cites


def test_ts_lexer_line_terminators_in_block_comments_and_strings() -> None:
    # A block comment spans U+2028; a string literal may contain U+2028/U+2029 (ES2019) without ending, and the
    # line count still advances, as Python's `str.splitlines` (the `line_bounds` method) already does.
    block = "/* c1\u2028c2 */ export const A = 1"
    symbols, *_ = _extract_symbols_for_text(Path("src/a.ts"), block)
    assert symbols["A"].line == 2

    string = 'export const s = "a\u2028b"\nexport function f() {}'
    symbols, *_ = _extract_symbols_for_text(Path("src/a.ts"), string)
    assert (symbols["s"].line, symbols["f"].line) == (1, 3), symbols

    # A raw CR or CRLF cannot sit in a string literal (a syntax error); the lexer stops the string safely at
    # the CR and counts the CRLF as one line, so later tokens keep their real line numbers.
    crlf = 'const s = "a\r\nb"\nfunction f() {}'
    toks = _TsLexer(crlf, is_tsx=False).tokenize()
    strings = [t for t in toks if t.kind == "string"]
    assert strings[0].value == '"a\r\n' and (strings[0].line, strings[0].end_line) == (1, 2), strings
    assert [t.line for t in toks if t.kind == "ident" and t.value == "f"] == [3], toks


@pytest.mark.parametrize(
    "barrel",
    [
        # A UTF-16 surrogate pair in the specifier is one code point in the value, so it names a real non-BMP
        # filename; the braced form `\u{...}` writes the same code point.
        "export * from './st\\uD83D\\uDE00re';\n",
        "export * from './st\\u{1F600}re';\n",
    ],
)
def test_ts_star_targets_decode_surrogate_pairs_into_real_filenames(barrel: str) -> None:
    files = {"src/st\U0001F600re.ts": "export class Store {}\n"}
    found = ground_links.ts_star_targets("src/index.ts", barrel, files.get)
    assert [(ln, rel) for ln, rel, _ in found] == [(1, "src/st\U0001F600re.ts")], found


@pytest.mark.parametrize(
    "barrel",
    [
        "export * from './st\\u12re';\n",  # truncated \u: the fourth hex digit is missing
        "export * from './st\\x6';\n",  # truncated \x: only one hex digit
        "export * from './st\\u{}re';\n",  # empty braces hold no digits
        "export * from './st\\u{1234567}re';\n",  # seven hex digits
        "export * from './st\\u{110000}re';\n",  # above U+10FFFF
        "export * from './st\\uD800re';\n",  # a lone high surrogate
        "export * from './st\\uDC00re';\n",  # a lone low surrogate
        "export * from './st\\0re';\n",  # a NUL cannot be in a filesystem path
        "export * from './st\\08re';\n",  # a legacy octal escape, illegal in a module
    ],
)
def test_ts_star_targets_malformed_or_unrepresentable_specs_stay_unresolved(barrel: str) -> None:
    # A malformed escape is a syntax error in real code, so the specifier must resolve to nothing: the old
    # decoder kept a truncated escape's digits as plain text and falsely hit a real `src/stu12re.ts`.
    files = {"src/stu12re.ts": "export class Store {}\n", "src/st6.ts": "export class Store {}\n"}
    assert ground_links.ts_star_targets("src/index.ts", barrel, files.get) == []


@pytest.mark.parametrize("spec", [r"./st\uD800re", r"./st\0re"])
def test_ts_star_targets_unrepresentable_specs_never_reach_the_filesystem(run_lcb, tmp_path: Path, spec: str) -> None:
    # A lone surrogate or a NUL from an escape cannot be encoded into a path: reading the base version of a
    # changed barrel through `git show` used to end in an internal error instead of an unresolved specifier.
    repo = init_git_repo(tmp_path / "unrep", files={"src/index.ts": f"export * from '{spec}';\nexport class Local {{}}\n"})
    (repo / "src/index.ts").write_text("export class Local {}\n", encoding="utf-8")
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-m", "clean the barrel")
    res = run_lcb("--repo", str(repo), "ground", "--no-tsc", "--diff", "HEAD~1")
    assert res.returncode == EXIT_OK, (spec, res.stdout, res.stderr)
