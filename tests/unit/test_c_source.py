"""C support through the shipped review, grounding and triage paths."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import git_run, init_git_repo
from lib.ground import _extract_symbols_for_text
from lib.polyglot_graph import MAX_DIAGNOSTICS, PolyglotIndex
from lib.review import snapshot_map
from lib.triage import _analyze_packages_and_imports

HEADER = """#ifndef CALC_H
#define CALC_H
#define OFFSET 2
typedef struct Point { int x; } Point;
int twice(int n);
static inline int offset(void) { return OFFSET; }
#endif
"""
FILES = {
    "include/calc.h": HEADER,
    "src/calc.c": '#include "../include/calc.h"\nint twice(int n) { return n + n; }\n',
    "src/main.c": '#include "../include/calc.h"\nstatic int local(void) { return 2; }\n'
    "int main(void) {\n  return twice(local()) + offset();\n}\n",
}


def _analyse(files, path="a.c"):
    index = PolyglotIndex(set(files))
    for name, text in files.items():
        index.collect(name, text)
    index.finalize()
    area = {"evidence": []}
    edges = index.analyse(path, files[path], area)
    return [(e["target"], e["line"]) for e in edges if e["kind"] == "calls"], area["evidence"]


def test_polyglot_c_uses_committed_sources_and_default_stays_off(run_lcb, tmp_path):
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    (repo / "src/main.c").write_text("int main(void){return 0;}\n")
    (repo / "include/calc.h").unlink()
    args = ("--repo", str(repo), "review", "start", "--ref", "HEAD")
    baseline = json.loads(run_lcb(*args).stdout)
    assert all(a["reason"] == "no_source_analyzer" for a in baseline["areas"])
    mapped = run_lcb(*args, "--polyglot")
    assert mapped.returncode == 0, mapped.stdout + mapped.stderr
    result = json.loads(mapped.stdout)
    assert result["blob_reads"] == 3
    assert {a["status"] for a in result["areas"]} == {"mapped"}
    assert {(e["path"], e["target"], e["line"]) for e in result["edges"] if e["kind"] == "calls"} == {
        ("src/main.c", "src/calc.c::twice", 4),
        ("src/main.c", "src/main.c::local", 4),
        ("src/main.c", "include/calc.h::offset", 4),
    }
    assert {(e["path"], e["target"]) for e in result["edges"] if e["kind"] == "imports"} == {
        ("src/main.c", "include/calc.h"),
        ("src/calc.c", "include/calc.h"),
    }
    areas = {a["path"]: a for a in result["areas"]}
    assert "src/main.c" in areas["src/calc.c"]["consumers"]
    assert not [e for a in result["areas"] for e in a["evidence"] if e["kind"].startswith("unresolved")]


def test_budget_and_shard_never_read_header_outside_selection(tmp_path):
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    reads = []
    result = snapshot_map(repo, "HEAD", budget=1, polyglot=True, shard_paths={"src/main.c"}, read_counter=reads.append)
    assert reads == ["src/main.c"]
    assert set(result["shard_excluded"]) == {"include/calc.h", "src/calc.c"}
    assert not [e for e in result["edges"] if e["target"].startswith(("src/calc.c", "include/"))]
    assert any(e["kind"] == "unresolved_import" for a in result["areas"] for e in a["evidence"])
    limited = snapshot_map(repo, "HEAD", budget=1, polyglot=True)
    assert limited["polyglot_pending"] == ["src/calc.c", "src/main.c"]
    assert limited["status"] == "partial"


def test_ground_c_symbols_and_real_line_ranges(run_lcb, tmp_path):
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    args = ("--repo", str(repo), "ground", "--targets")
    r = run_lcb(*args, "src/main.c:main", "include/calc.h:twice", "include/calc.h:Point", "include/calc.h:OFFSET")
    assert r.returncode == 0, r.stdout + r.stderr
    rows = json.loads(r.stdout)["citations"]
    assert [(i["line"], i["end_line"]) for i in rows] == [(3, 5), (5, 5), (4, 4), (3, 3)]
    assert all(i["method"] == "c_lexer" for i in rows)
    assert run_lcb(*args, "src/main.c:twice").returncode == 3  # calls do not declare symbols


def test_ground_diff_distinguishes_header_from_file_local_helpers(run_lcb, tmp_path):
    repo = init_git_repo(
        tmp_path / "repo",
        files={
            "api.h": "int gone(void);\n",
            "api.c": "static int hidden(void){return 1;}\n",
            "README.md": "Use [api.h:gone] here.\n",
        },
    )
    (repo / "api.h").write_text("int now(void);\n")
    (repo / "api.c").write_text("static int other(void){return 1;}\n")
    result = run_lcb("--repo", str(repo), "ground", "--diff", "HEAD")
    assert result.returncode == 3, result.stdout
    diff = json.loads(result.stdout)["diff_drift"]
    assert [row["symbol"] for row in diff["removed_or_renamed_symbols"]] == ["gone"]
    assert any(row["doc"] == "README.md" for row in diff["stale_mentions"])


def test_c_header_fan_in_is_local_quoted_and_excludes_tests(tmp_path):
    sources = {f"use_{i}.c": '#include "api.h"\n' for i in range(5)}
    files = {
        **sources,
        "api.h": "int read_value(void);\n",
        "other/api.h": "",
        "tests/example.c": '#include "api.h"\n',
        "noise.c": '/* #include "api.h" */\n#include <api.h>\n',
        "other/input.c": '#include "api.h"\n',
    }
    repo = init_git_repo(tmp_path / "repo", files=files)
    _, _, summary = _analyze_packages_and_imports(repo, ["api.h"], sorted(files))
    assert summary["max_internal_importers"] == len(sources)
    assert summary["per_target"]["api.h"]["internal_importers"] == sorted(sources)


def test_literals_comments_prototypes_macros_and_conditional_code_do_not_call():
    text = r"""static int task(void);
static int task(void){return 0;}
#define RUN() \
    task()
int main(void) {
    /* task() */ const char *s = "\" task()"; char c = '\'';
    // task() \
    task();
#if FEATURE
    task();
#else
    task();
#endif
    return task();
}
"""
    calls, evidence = _analyse({"a.c": text})
    assert calls == [("a.c::task", 14)]
    assert any(e["kind"] == "unresolved_call" for e in evidence)


@pytest.mark.parametrize(
    "body",
    [
        "int use(int (*step)(void)) { return step(); }",
        "int use(void){ int (*step)(void) = 0; return (*step)(); }",
        "int use(struct ops *o){return o->step();}",
        "int use(struct ops o){return o.step();}",
        "#define step() 0\nint use(void){return step();}",
    ],
)
def test_c_indirect_calls_never_bind_to_same_spelling(body):
    calls, evidence = _analyse({"a.c": "int step(void){return 1;}\n" + body})
    assert not calls
    assert any(e["kind"] == "unresolved_call" and "step" in e["detail"] for e in evidence)


@pytest.mark.parametrize(
    "other",
    [
        {"b.c": "int f(void){return 1;}"},  # no declaration in caller
        {"b.c": "static int f(void){return 1;}", "b.h": "int f(void);"},
        {"b.c": "int f(void){return 1;}", "c.c": "int f(void){return 2;}", "b.h": "int f(void);"},
        {"b.c": "int f(void){return 1;}", "other/b.h": "int f(void);"},
    ],
)
def test_c_ambiguous_unseen_or_internal_is_unresolved(other):
    calls, evidence = _analyse({"a.c": '#include "b.h"\nint main(void){return f();}', **other})
    assert not calls
    assert any(e["kind"] == "unresolved_call" and "f" in e["detail"] for e in evidence)


def test_distinct_static_functions_and_multiline_pointer_return():
    text = "static const char *\nlabel(\n void\n) { return 0; }\nint run(void){ return label()!=0; }\n"
    calls, _ = _analyse({"a.c": text, "b.c": text})
    assert calls == [("a.c::label", 5)]
    symbols, _, _, _ = _extract_symbols_for_text(Path("a.c"), text)
    assert (symbols["label"].line, symbols["label"].end_line) == (2, 4)


def test_c_diagnostics_are_bounded_and_no_cpp_suffix(tmp_path):
    calls, evidence = _analyse({"a.c": "void run(void) {" + "missing();" * 1000 + "}"})
    assert not calls
    assert sum(e["kind"] == "unresolved_call" for e in evidence) == MAX_DIAGNOSTICS + 1
    repo = init_git_repo(tmp_path / "repo", files={"other.C": "int fun(){return 1;}", "a.h": "int f(void);"})
    git_run(repo, "update-index", "--refresh")
    out = snapshot_map(repo, "HEAD", polyglot=True)
    assert {a["path"]: a["reason"] for a in out["areas"]} == {"other.C": "no_source_analyzer", "a.h": None}


def test_macro_arguments_unevaluated_operands_and_recursive_calls():
    files = {
        "a.c": '#include "drop.h"\nint f(int n) { return n ? f(n - 1) : 0; }\n'
        "int main(void) {return DROP(f(4)) + sizeof(f(1)) + sizeof f(2);}\n",
        "drop.h": "#define DROP(x) 0\n",
    }
    calls, evidence = _analyse(files)
    assert calls == [("a.c::f", 2)]
    assert any(e["kind"] == "unresolved_call" and "DROP" in e["detail"] for e in evidence)
    assert any(e["kind"] == "entrypoint" and e["line"] == 3 for e in evidence)


def test_prototype_controls_visibility_and_definition_controls_range():
    text = "int go(void);\nint start(void){ return go(); }\nint go(void) {\n return 1;\n}\n"
    calls, _ = _analyse({"a.c": text})
    assert calls == [("a.c::go", 2)]
    syms, _, _, _ = _extract_symbols_for_text(Path("a.c"), text)
    assert (syms["go"].line, syms["go"].end_line) == (3, 5)


def test_invalid_c_stays_incomplete():
    calls, evidence = _analyse({"a.c": "void f(void) { if (1) { f(); }"})
    assert calls == []
    assert any(e["kind"] == "unresolved_call" for e in evidence)


def test_c_splices_keep_physical_positions_and_headers_are_local():
    text = "int value(void){return 1;}\nint run(void){\nreturn val\\\nue();\n}\n"
    assert _analyse({"a.c": text})[0] == [("a.c::value", 3)]
    syms, _, _, _ = _extract_symbols_for_text(Path("a.c"), text)
    assert syms["run"].end_line == 5
