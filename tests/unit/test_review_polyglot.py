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
    evidence = _area(out, "main.go")["evidence"]
    assert all(item["kind"] == "definition" for item in evidence)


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
    assert _calls(out) == set()
    assert not [e for e in _area(out, "schema.sql")["evidence"] if e["kind"] != "definition"]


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

