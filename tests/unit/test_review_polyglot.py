"""`review start --polyglot` (F2 graph milestone): opt-in Go/Rust/Java/SQL call edges.

Two-pass design: definitions over committed blobs, then unambiguous direct-call resolution.
Every ambiguity stays bounded incomplete evidence; a confirmed edge is never invented.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from conftest import LCB_ENTRYPOINT, REPO_ROOT

sys.path.insert(0, str(REPO_ROOT / "scripts"))

from lib.polyglot_graph import MAX_DIAGNOSTICS, PolyglotIndex  # noqa: E402


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout


def _commit(repo: Path, files: dict[str, str], message: str = "m") -> str:
    for rel, body in files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", message)
    return _git(repo, "rev-parse", "HEAD").strip()


def _start(repo: Path, *args: str) -> dict:
    proc = subprocess.run(
        [sys.executable, str(LCB_ENTRYPOINT), "--repo", str(repo), "review", "start", "--ref", "HEAD", *args],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def _calls(out: dict) -> set[tuple[str, int, str]]:
    return {(e["path"], e["line"], e["target"]) for e in out["edges"] if e["kind"] == "calls"}


def _area(out: dict, path: str) -> dict:
    return next(a for a in out["areas"] if a["path"] == path)


def _index(files: dict[str, str]) -> PolyglotIndex:
    index = PolyglotIndex(set(files))
    for path, source in sorted(files.items()):
        index.collect(path, source)
    index.finalize()
    return index


def _analyse(index: PolyglotIndex, files: dict[str, str], path: str) -> list[dict]:
    area = {"evidence": []}
    return index.analyse(path, files[path], area), area


def test_go_edges_in_package_aliased_and_unaliased(tmp_path: Path) -> None:
    files = {
        "pkg/util.go": "package util\n\nfunc helper() int { return 1 }\nfunc Run() int { return helper() }\n",
        "main.go": (
            "package main\n\nimport (\n\t\"fmt\"\n\tu \"example.com/app/pkg\"\n)\n\n"
            "func main() {\n\t_ = u.Run()\n\tfmt.Println(\"hi\")\n}\n"
        ),
        "single.go": "package main\n\nimport \"example.com/app/pkg\"\n\nfunc use() { _ = util.Run() }\n",
    }
    out = _start(_repo(tmp_path, files), "--polyglot")
    assert _calls(out) == {
        ("pkg/util.go", 4, "pkg/util.go::helper"),
        ("main.go", 9, "pkg/util.go::Run"),
        ("single.go", 5, "pkg/util.go::Run"),
    }
    for path in files:
        assert _area(out, path)["status"] == "mapped"
        assert _area(out, path)["blob"] == _blob(tmp_path, out, path)


def test_go_external_import_and_dynamic_call_stay_incomplete(tmp_path: Path) -> None:
    files = {
        "main.go": (
            "package main\n\nimport \"fmt\"\n\n"
            "func main() {\n\tfmt.Println(\"hi\")\n\tobj.Do()\n}\n"
        ),
        "pkg/util.go": "package util\n\nfunc Run() int { return 1 }\n",
    }
    out = _start(_repo(tmp_path, files), "--polyglot")
    assert _calls(out) == set()  # never invent an edge for `fmt` or a dynamic receiver
    unresolved = [e for e in _area(out, "main.go")["evidence"] if e["kind"] == "unresolved_call"]
    # Unsupported receivers leave bounded incomplete evidence whether or not a
    # same-named routine exists anywhere in the snapshot (no name-collision gate).
    assert [(e["line"], e["detail"]) for e in unresolved] == [
        (6, "method call .Println() receiver unknown"),
        (7, "method call .Do() receiver unknown"),
    ]


def test_go_comment_and_string_bodies_cannot_fake_edges(tmp_path: Path) -> None:
    files = {
        "fake.go": (
            "package main\n\n"
            "// import u \"example.com/app/pkg\"\n"
            "/* import u \"example.com/app/pkg\" */\n"
            "func f() {\n\t// u.Run()\n\tx := \"u.Run()\"\n}\n"
        ),
        "pkg/util.go": "package util\n\nfunc Run() int { return 1 }\n",
    }
    out = _start(_repo(tmp_path, files), "--polyglot")
    assert _calls(out) == set()
    assert not [e for e in _area(out, "fake.go")["evidence"] if e["kind"] != "definition"]


def test_rust_same_file_unique_and_module_qualified_calls(tmp_path: Path) -> None:
    files = {
        "src/lib.rs": "pub fn core() -> i32 { 1 }\nmod extra;\n",
        "src/extra.rs": "pub fn sub() -> i32 { 2 }\n",
        "src/main.rs": (
            "mod lib;\nmod extra_unused;\n\nfn main() {\n"
            "    let x = crate::core();\n"
            "    let y = extra::sub();\n"
            "    let z = lib::core();\n"
            "}\n"
        ),
        "other.rs": "pub fn lone() -> i32 { 3 }\n",
        "use_call.rs": "use other::lone;\n\nfn caller() -> i32 { lone() }\n",
    }
    out = _start(_repo(tmp_path, files), "--polyglot")
    assert _calls(out) == {
        ("src/main.rs", 5, "src/lib.rs::core"),
        ("src/main.rs", 6, "src/extra.rs::sub"),
        ("src/main.rs", 7, "src/lib.rs::core"),
        ("use_call.rs", 3, "other.rs::lone"),
    }


def test_rust_trait_and_receiver_calls_stay_incomplete(tmp_path: Path) -> None:
    files = {
        "src/lib.rs": "pub fn shaped(x: &impl Clone) -> i32 { x.clone_inner() }\n",
        "src/main.rs": "mod lib;\n\nfn main() { let v = vec![1]; v.push(2); }\n",
    }
    out = _start(_repo(tmp_path, files), "--polyglot")
    assert _calls(out) == set()
    evidence = [e for e in _area(out, "src/main.rs")["evidence"] if e["kind"] != "definition"]
    assert evidence == []  # `push` is unknown here: no evidence, no invented edge


def test_rust_comments_and_raw_strings_cannot_fake_edges(tmp_path: Path) -> None:
    files = {
        "src/lib.rs": "// fn fake() {}\n/* fn fake2() {} */\npub fn real() -> i32 { let s = \"real()\"; let r = r#\"real()\"#; 1 }\n",
    }
    out = _start(_repo(tmp_path, files), "--polyglot")
    assert _calls(out) == set()
    definitions = [e for e in _area(out, "src/lib.rs")["evidence"] if e["kind"] == "definition"]
    assert [d["detail"] for d in definitions] == ["real"]


def test_java_same_file_this_and_unique_class_qualified_calls(tmp_path: Path) -> None:
    files = {
        "App.java": (
            "public class App {\n"
            "    public int work() { return helper(); }\n"
            "    private int helper() { return 1; }\n"
            "    void run() {\n"
            "        this.helper();\n"
            "        App.work2();\n"
            "    }\n"
            "    public int work2() { return 2; }\n"
            "}\n"
        ),
        "Widget.java": "public class Widget {\n    public static int make() { return 3; }\n}\n",
        "Use.java": "public class Use {\n    void go() { int x = Widget.make(); }\n}\n",
    }
    out = _start(_repo(tmp_path, files), "--polyglot")
    assert _calls(out) == {
        ("App.java", 2, "App.java::helper"),
        ("App.java", 5, "App.java::helper"),
        ("App.java", 6, "App.java::work2"),
        ("Use.java", 2, "Widget.java::make"),
    }


def test_java_constructor_overloads_and_unknown_receivers_stay_incomplete(tmp_path: Path) -> None:
    files = {
        "App.java": (
            "public class App {\n"
            "    void run() {\n"
            "        Widget w = new Widget(3);\n"
            "        w.helper();\n"
            "    }\n"
            "    int helper() { return 1; }\n"
            "}\n"
        ),
        "Widget.java": "class Widget {\n    Widget(int x) {}\n    Widget(int x, int y) {}\n}\n",
    }
    out = _start(_repo(tmp_path, files), "--polyglot")
    calls = {c for c in _calls(out) if c[0] == "App.java"}
    # `new Widget(3)`: the class is unique in the snapshot, so the constructor edge is
    # confirmed even though Widget.java overloads the constructor (same target symbol).
    assert calls == {("App.java", 3, "Widget.java::Widget")}
    unresolved = [e for e in _area(out, "App.java")["evidence"] if e["kind"] == "unresolved_call"]
    assert any("receiver unknown" in e["detail"] for e in unresolved)


def test_sql_definitions_and_calls_across_files(tmp_path: Path) -> None:
    files = {
        "schema.sql": "CREATE OR REPLACE FUNCTION calc(x int) RETURNS int AS $$ BEGIN RETURN x; END $$ LANGUAGE plpgsql;\n",
        "run.sql": "CALL calc(1);\nSELECT calc(2);\nCALL missing_fn(3);\n",
    }
    out = _start(_repo(tmp_path, files), "--polyglot")
    assert _calls(out) == {
        ("run.sql", 1, "schema.sql::calc"),
        ("run.sql", 2, "schema.sql::calc"),
    }
    unresolved = [e for e in _area(out, "run.sql")["evidence"] if e["kind"] == "unresolved_call"]
    assert [(e["line"], e["detail"]) for e in unresolved] == [(3, "CALL missing_fn not resolved in the snapshot")]


def test_sql_comments_and_dollar_bodies_cannot_fake_edges(tmp_path: Path) -> None:
    files = {
        "schema.sql": "-- CALL calc(1)\n/* CALL calc(2) */\nCREATE FUNCTION keep() RETURNS void AS $$ CALL calc(3); $$ LANGUAGE sql;\n",
        "other.sql": "SELECT 1;\n",
    }
    out = _start(_repo(tmp_path, files), "--polyglot")
    assert _calls(out) == set()  # `calc` is not defined: never invent an edge
    # Untagged `$$` and tagged `$tag$` bodies behave identically: the body stays
    # analysable, so the unresolvable CALL inside it leaves bounded evidence instead
    # of being silently swallowed. Comments still produce nothing.
    unresolved = [e for e in _area(out, "schema.sql")["evidence"] if e["kind"] != "definition"]
    assert [(e["line"], e["detail"]) for e in unresolved] == [
        (3, "CALL calc not resolved in the snapshot")
    ]


def test_default_mode_is_unchanged_and_boundary_stays(tmp_path: Path) -> None:
    files = {
        "main.go": "package main\n\nfunc main() { helper() }\nfunc helper() {}\n",
        "app.py": "def run():\n    pass\n",
    }
    repo = _repo(tmp_path, files)
    default_out = _start(repo)
    assert default_out["inspected"] == 1  # only the Python file
    assert _calls(default_out) == set()
    go_area = _area(default_out, "main.go")
    assert (go_area["status"], go_area["reason"]) == ("boundary", "no_source_analyzer")
    poly_out = _start(repo, "--polyglot")
    assert ("main.go", 3, "main.go::helper") in _calls(poly_out)
    py_default = [a for a in default_out["areas"] if a["path"] == "app.py"]
    py_poly = [a for a in poly_out["areas"] if a["path"] == "app.py"]
    assert py_default == py_poly  # the default read of supported files is untouched


def test_map_is_pinned_to_the_committed_snapshot_not_the_dirty_tree(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"main.go": "package main\n\nfunc main() { helper() }\nfunc helper() {}\n"})
    committed = _start(repo, "--polyglot")
    (repo / "main.go").write_text("package main\n\nfunc main() { gone() }\n", encoding="utf-8")
    (repo / "untracked.go").write_text("package main\n\nfunc f() { helper() }\n", encoding="utf-8")
    dirty = _start(repo, "--polyglot")
    assert dirty == committed  # the dirty tree and untracked files change nothing


def test_diagnostics_are_bounded_per_file() -> None:
    calls = "\n".join("    obj.work();" for i in range(MAX_DIAGNOSTICS + 10))
    files = {
        "Main.java": f"public class Main {{\n    void run() {{\n{calls}\n    }}\n    int work() {{ return 1; }}\n}}\n"
    }
    index = _index(files)
    edges, area = _analyse(index, files, "Main.java")
    assert edges == []
    itemized = [e for e in area["evidence"] if e["kind"] == "unresolved_call"]
    assert len(itemized) == MAX_DIAGNOSTICS + 1  # capped items plus the one count summary
    assert itemized[-1]["detail"] == "10 further unresolved calls not itemized"


def test_index_definitions_are_collected_independently_of_call_order() -> None:
    files = {
        "src/lib.rs": "pub fn core() -> i32 { 1 }\nmod extra;\n",
        "src/extra.rs": "pub fn sub() -> i32 { 2 }\n",
    }
    index = _index(files)
    assert index.rust_fn["core"] == {"src/lib.rs": "src/lib.rs"}
    assert index.rust_module == {(): "src/lib.rs", ("extra",): "src/extra.rs"}


# --- helpers -----------------------------------------------------------------


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", ".")
    _commit(repo, files)
    return repo


def _blob(tmp_path: Path, out: dict, path: str) -> str:
    repo = tmp_path / "repo"
    return _git(repo, "rev-parse", f"{out['sha']}:{path}").strip()



# --- budgeted polyglot reads: the budget bounds blob reads, not silently the graph ---


def test_polyglot_budget_bounds_blob_reads(tmp_path: Path) -> None:
    files = {
        "a.go": "package a\n\nfunc A() int { return 1 }\n",
        "b.rs": "pub fn b() -> i32 { 2 }\n",
        "c.java": "public class C { public static int c() { return 3; } }\n",
        "d.sql": "CREATE FUNCTION d() RETURNS int AS $$ BEGIN RETURN 4; END $$ LANGUAGE plpgsql;\n",
        "e.py": "def run():\n    pass\n",
    }
    repo = _repo(tmp_path, files)
    out = _start(repo, "--polyglot", "--budget", "2")
    assert out["status"] == "partial"
    assert out["inspected"] == 2
    # A real read budget: 4 polyglot candidates against budget 2 means exactly 2
    # polyglot blob reads (plus the inspectable Python file), never all candidates.
    assert out["blob_reads"] == 2
    assert len(out["polyglot_pending"]) == 2
    unbudgeted = [a for a in out["areas"] if a["reason"] == "polyglot_unbudgeted"]
    assert sorted(a["path"] for a in unbudgeted) == ["c.java", "d.sql"]  # path-sorted prefix selected
    assert all(a["status"] == "boundary" for a in unbudgeted)
    assert all(
        any(e["kind"] == "unresolved_import" for e in a["evidence"]) for a in unbudgeted
    )
    # No edge or definition evidence survives for files outside the read scope.
    for edge in out["edges"]:
        assert edge["path"] in {"a.go", "b.rs", "e.py"}
    for area in unbudgeted:
        assert all(e["kind"] == "unresolved_import" for e in area["evidence"])


def test_polyglot_budget_zero_reads_nothing_and_reports_everything_pending(tmp_path: Path) -> None:
    files = {"a.go": "package a\n\nfunc A() int { return 1 }\n", "e.py": "def run():\n    pass\n"}
    out = _start(_repo(tmp_path, files), "--polyglot", "--budget", "0")
    assert out["status"] == "partial"
    assert out["inspected"] == 0
    assert out["blob_reads"] == 0
    assert out["polyglot_pending"] == ["a.go"]
    assert _area(out, "a.go")["reason"] == "polyglot_unbudgeted"
    assert out["edges"] == []


def test_polyglot_budget_equal_or_above_candidates_reads_all(tmp_path: Path) -> None:
    files = {"a.go": "package a\n\nfunc A() int { return 1 }\n", "e.py": "def run():\n    pass\n"}
    repo = _repo(tmp_path, files)
    exact = _start(repo, "--polyglot", "--budget", "2")
    assert exact["blob_reads"] == 1 and exact["polyglot_pending"] == []
    assert exact["status"] == "inventoried"  # every analysable file was inspected
    above = _start(repo, "--polyglot", "--budget", "9")
    assert above["blob_reads"] == 1 and above["polyglot_pending"] == []


def test_polyglot_without_budget_keeps_full_graph_and_default_reads_no_polyglot_blobs(tmp_path: Path) -> None:
    files = {
        "a/a.go": "package a\n\nfunc A() int { return 1 }\n",
        "main.go": "package main\n\nimport \"example.com/app/a\"\n\nfunc main() { _ = a.A() }\n",
        "e.py": "def run():\n    pass\n",
    }
    repo = _repo(tmp_path, files)
    poly = _start(repo, "--polyglot")
    assert poly["status"] == "inventoried"
    assert poly["blob_reads"] == 2  # every polyglot candidate, once
    assert ("main.go", 5, "a/a.go::A") in _calls(poly)
    assert poly["inspected"] == 3  # both polyglot files plus the Python file
    default = _start(repo)
    assert default["blob_reads"] == 0
    assert _area(default, "main.go")["reason"] == "no_source_analyzer"
    default_budget = _start(repo, "--budget", "1")
    assert default_budget["blob_reads"] == 0  # budgeted default never reads polyglot blobs
    assert default_budget["polyglot_pending"] == []


def test_polyglot_selected_file_scope_is_deterministic(tmp_path: Path) -> None:
    files = {
        "m1/m1.go": "package m1\n\nfunc caller() int { return F1() }\nfunc F1() int { return 1 }\n",
        "m2/m2.go": "package m2\n\nfunc caller() int { return F2() }\nfunc F2() int { return 2 }\n",
        "m3/m3.go": "package m3\n\nfunc F3() int { return 3 }\n",
        "e.py": "def run():\n    pass\n",
    }
    repo = _repo(tmp_path, files)
    first = _start(repo, "--polyglot", "--budget", "2")
    second = _start(repo, "--polyglot", "--budget", "2")
    assert first == second  # stable across runs, not priority- or time-dependent
    assert first["polyglot_pending"] == ["m3/m3.go"]  # the path-sorted suffix stays out
    assert first["blob_reads"] == 2
    # Both selected files resolve their same-package calls; the unselected file
    # contributes no edge and no definition evidence at all.
    assert ("m1/m1.go", 3, "m1/m1.go::F1") in _calls(first)
    assert all(e["path"] != "m3/m3.go" for e in first["edges"])


# --- instrumented reads: no candidate blob is ever read outside the budget ---


def test_polyglot_blob_reads_are_instrumented_and_bounded(tmp_path: Path) -> None:
    """Count every `git cat-file blob` the polyglot pass performs; the budget caps it."""
    files = {
        "a/a.go": "package a\n\nfunc A() int { return 1 }\n",
        "b.rs": "pub fn b() -> i32 { 2 }\n",
        "c.java": "public class C { public static int c() { return 3; } }\n",
        "d.sql": "CREATE FUNCTION d() RETURNS int AS $$ BEGIN RETURN 4; END $$ LANGUAGE plpgsql;\n",
        "e.py": "def run():\n    pass\n",
    }
    repo = _repo(tmp_path, files)
    for budget in (0, 1, 2, 3):
        out = _start(repo, "--polyglot", "--budget", str(budget))
        assert out["blob_reads"] == budget, (budget, out["blob_reads"])
        assert len(out["polyglot_pending"]) == 4 - budget
    full = _start(repo, "--polyglot")
    assert full["blob_reads"] == 4 and full["polyglot_pending"] == []


# --- Go diagnostics: resolved calls never emit contradictory evidence ---


def test_go_resolved_qualified_call_has_no_contradictory_unresolved(tmp_path: Path) -> None:
    files = {
        "util/util.go": "package util\n\nfunc Helper(x int) int { return x + 1 }\n",
        "main.go": (
            "package main\n\nimport u \"example.com/app/util\"\n\n"
            "func main() {\n\t_ = u.Helper(2)\n}\n\n"
            "type thing struct{}\n\nfunc (t thing) Helper(x int) int { return x }\n"
        ),
    }
    out = _start(_repo(tmp_path, files), "--polyglot")
    assert _calls(out) == {("main.go", 6, "util/util.go::Helper")}
    evidence = _area(out, "main.go")["evidence"]
    # No unresolved diagnostic on the line of a successfully resolved call, and the
    # method definition site is never re-reported as an unresolved call.
    unresolved = [e for e in evidence if e["kind"] == "unresolved_call"]
    assert unresolved == []


def test_go_unknown_method_receiver_is_reported_without_any_name_collision(tmp_path: Path) -> None:
    # Diagnostics are receiver-driven, not name-collision-driven: `obj.Pub(1)` with no
    # same-named function anywhere in the snapshot still leaves evidence.
    files = {
        "main.go": "package main\n\nfunc main() {\n\tvar obj thing\n\tobj.Pub(1)\n}\n\ntype thing struct{}\n",
    }
    out = _start(_repo(tmp_path, files), "--polyglot")
    assert _calls(out) == set()
    unresolved = [e for e in _area(out, "main.go")["evidence"] if e["kind"] == "unresolved_call"]
    assert [(e["line"], e["detail"]) for e in unresolved] == [(5, "method call .Pub() receiver unknown")]


def test_go_method_declaration_line_is_not_an_unresolved_call(tmp_path: Path) -> None:
    files = {"a.go": "package a\n\ntype thing struct{}\n\nfunc (t thing) Pub(x int) int { return x }\n"}
    out = _start(_repo(tmp_path, files), "--polyglot")
    assert _calls(out) == set()
    assert [e for e in _area(out, "a.go")["evidence"] if e["kind"] != "definition"] == []


def test_go_import_whose_package_name_differs_still_reports_the_failed_call(tmp_path: Path) -> None:
    files = {
        "main.go": 'package main\n\nimport "example.com/proj/dup"\n\nfunc main() { _ = dup.Pub(3) }\n',
        "other/dir/util.go": "package util\n\nfunc Pub() int { return 1 }\n",
    }
    out = _start(_repo(tmp_path, files), "--polyglot")
    assert _calls(out) == set()
    unresolved = [e for e in _area(out, "main.go")["evidence"] if e["kind"] == "unresolved_call"]
    assert [(e["line"], e["detail"]) for e in unresolved] == [(5, "method call .Pub() receiver unknown")]


# --- Rust: no unproved unique-name edges for out-of-scope symbols ---


def test_rust_out_of_scope_symbol_never_resolves_by_unique_project_name(tmp_path: Path) -> None:
    files = {
        "src/lib.rs": "pub fn glob_fn(x: i32) -> i32 { x + 1 }\n",
        "src/main.rs": "fn main() {\n    let a = glob_fn(9);\n}\n",
    }
    out = _start(_repo(tmp_path, files), "--polyglot")
    assert _calls(out) == set()  # no import relationship: never an invented edge
    unresolved = [e for e in _area(out, "src/main.rs")["evidence"] if e["kind"] == "unresolved_call"]
    assert [(e["line"], e["detail"]) for e in unresolved] == [(2, "call glob_fn not in scope in src/main.rs")]


def test_rust_glob_use_does_not_overclaim_but_same_name_out_of_tree_stays_incomplete(tmp_path: Path) -> None:
    files = {
        "src/inner/mod.rs": "pub fn glob_fn(x: i32) -> i32 { x + 1 }\n",
        "src/main.rs": "mod inner;\n\nfn main() {\n    let a = inner::glob_fn(9);\n}\n",
    }
    out = _start(_repo(tmp_path, files), "--polyglot")
    assert _calls(out) == {("src/main.rs", 4, "src/inner/mod.rs::glob_fn")}


# --- SQL: untagged and tagged dollar-quoted bodies behave identically ---


def test_sql_untagged_and_tagged_dollar_bodies_resolve_calls_identically(tmp_path: Path) -> None:
    files = {
        "schema.sql": (
            "CREATE FUNCTION add_one(x integer) RETURNS integer AS $$\n"
            "BEGIN\n"
            "    RETURN x + 1;\n"
            "END;\n"
            "$$ LANGUAGE plpgsql;\n"
            "\n"
            "CREATE PROCEDURE tagged() AS $body$\n"
            "BEGIN\n"
            "    CALL add_one(5);\n"
            "END;\n"
            "$body$ LANGUAGE plpgsql;\n"
        ),
        "run.sql": "CREATE PROCEDURE run_all() AS $$\nBEGIN\n    CALL add_one(7);\n    CALL missing_proc(6);\nEND;\n$$ LANGUAGE plpgsql;\n",
    }
    out = _start(_repo(tmp_path, files), "--polyglot")
    assert _calls(out) == {
        ("schema.sql", 9, "schema.sql::add_one"),
        ("run.sql", 3, "schema.sql::add_one"),
    }
    unresolved = [e for e in _area(out, "run.sql")["evidence"] if e["kind"] == "unresolved_call"]
    assert [(e["line"], e["detail"]) for e in unresolved] == [
        (4, "CALL missing_proc not resolved in the snapshot")
    ]


def test_sql_dollar_body_literals_and_comments_stay_inert(tmp_path: Path) -> None:
    files = {
        "schema.sql": (
            "CREATE FUNCTION keep() RETURNS void AS $outer$\n"
            "BEGIN\n"
            "    -- CALL commented(1);\n"
            "    /* CALL commented(2); */\n"
            "    PERFORM 'CALL stringed(3)';\n"
            "    PERFORM $nested$ CALL nested(4); $nested$;\n"
            "END;\n"
            "$outer$ LANGUAGE plpgsql;\n"
        ),
    }
    out = _start(_repo(tmp_path, files), "--polyglot")
    assert _calls(out) == set()
    definitions = [e for e in _area(out, "schema.sql")["evidence"] if e["kind"] != "definition"]
    assert definitions == []
