"""The named guard refusal already ships. Its public contract includes both recursion boundaries."""

import ast
import io
import json
import sys

import pytest
from p9_helpers import ROOT, commit, invoke, new_repo


@pytest.mark.parametrize("phase", ["parse", "walk"])
@pytest.mark.parametrize("mode,decision", [
    ("cli", None), ("ci", None), ("hook-stop", "continue"), ("hook-claude-stop", "block"),
    ("hook-zcode-stop", "block"), ("hook-opencode-stop", "block"),
])
def test_recursion_refusal_at_normal_guard_entry(tmp_path, monkeypatch, capsys, phase, mode, decision):
    repo = new_repo(tmp_path / "repo")
    (repo / "app.py").touch()
    (repo / "tests").mkdir()
    source = repo / "tests/test_app.py"
    source.write_text("def test_plain():\n    assert 1 == 1\n")
    base = commit(repo)
    if mode != "ci":
        invoke(ROOT / "scripts/lcb.py", repo, "triage", "--targets", "app.py", "--verification-cmd",
               "python3 -m unittest", "--allowed-paths", "tests/**", "app.py")
    modified = "def test_changed_boundary():\n    assert 2 == 2\n"
    source.write_text(modified)
    if mode == "ci":
        commit(repo, "Change test")

    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import lcb
    from lib import weakened_tests

    seen = []
    parse, checks = ast.parse, weakened_tests._checks
    def parse_copy(value, *a, **kw):
        if value in (modified, modified.encode()):
            seen.append("parse")
            if phase == "parse":
                raise RecursionError("fixture parser boundary")
        return parse(value, *a, **kw)

    def walk_copy(function, *a, **kw):
        if function.name == "test_changed_boundary":
            seen.append("walk")
            raise RecursionError("fixture walker boundary")
        return checks(function, *a, **kw)

    monkeypatch.setattr(ast, "parse", parse_copy)
    monkeypatch.setattr(weakened_tests, "_checks", walk_copy)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"cwd": str(repo)})))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(repo))
    flags = ["--base-ref", base] if mode == "ci" else ["--no-require-verify"]
    rc = lcb.main(["--repo", str(repo), "guard", "--mode", mode, *flags])
    out = json.loads(capsys.readouterr().out)
    assert seen == (["parse"] if phase == "parse" else ["parse", "walk"])
    if decision is None:
        assert rc == 3 and out["code"] == "test_audit_failed" and out["details"]["base"] == base
    else:
        assert rc == 0 and out["decision"] == decision and "deep" in out["reason"]

    if decision is not None:
        repeat = "continuationActive" if mode == "hook-stop" else "stop_hook_active"
        def again():
            monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"cwd": str(repo), repeat: True})))
            assert lcb.main(["--repo", str(repo), "guard", "--mode", mode, *flags]) == 0
            return json.loads(capsys.readouterr().out)
        second = again()
        if mode == "hook-claude-stop":
            assert second["decision"] == "block" and "deep" in second["reason"]
            source.write_text("def test_plain():\n    assert 1 == 1\n")
            assert again() == {}
        else:
            assert second == ({} if mode == "hook-zcode-stop" else {"decision": "allow"})


def test_internal_guard_documentation_lists_stop_replies():
    prose = (ROOT / "scripts/lib/README.md").read_text()
    section = prose.split("Stop replies for `test_audit_failed`", 1)[-1].split("\n  - ", 1)[0]
    for mode, first, repeat in [("hook-stop", "continue", "allow"), ("hook-claude-stop", "block", "block"),
                                ("hook-zcode-stop", "block", "{}"), ("hook-opencode-stop", "block", "allow")]:
        line = next((row for row in section.splitlines() if row.startswith(f"| `{mode}`") or
                     row.lstrip().startswith(f"| `{mode}`")), "")
        cells = [cell.strip() for cell in line.split("|")]
        assert len(cells) >= 4 and cells[2] == f"`decision={first}`"
        assert cells[3].startswith("`{}`" if repeat == "{}" else f"`decision={repeat}`")
