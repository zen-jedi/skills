"""C support through the shipped grounding and triage paths."""

from __future__ import annotations

import json
from pathlib import Path

from conftest import init_git_repo
from lib.ground import _extract_symbols_for_text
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


def _ranges(text):
    symbols, _, _, _ = _extract_symbols_for_text(Path("a.c"), text)
    return {name: (symbol.line, symbol.end_line) for name, symbol in symbols.items()}


def test_multiline_pointer_return():
    text = "static const char *\nlabel(\n void\n) { return 0; }\nint run(void){ return label()!=0; }\n"
    assert _ranges(text)["label"] == (2, 4)


def test_definition_controls_range():
    text = "int go(void);\nint start(void){ return go(); }\nint go(void) {\n return 1;\n}\n"
    assert _ranges(text)["go"] == (3, 5)


def test_c_splices_keep_physical_positions():
    text = "int value(void){return 1;}\nint run(void){\nreturn val\\\nue();\n}\n"
    assert _ranges(text)["run"][1] == 5
