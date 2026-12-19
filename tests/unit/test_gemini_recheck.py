"""A late Git state failure must use the same Gemini refusal protocol as a tool denial."""

import io
import json

import lcb
from conftest import init_git_repo
from lib.git_ops import LcbError


def test_gemini_recheck_discards_the_held_allow(tmp_path, monkeypatch, capsys):
    repo = init_git_repo(tmp_path / "repo", files={"app.py": "pass\n"})
    payload = {"cwd": str(repo), "tool_name": "write_file", "tool_input": {"file_path": "app.py"}}

    def refuse():
        raise LcbError("Git state changed during the tool check")

    monkeypatch.setattr(lcb, "recheck_git_dirs", refuse)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    rc = lcb.main(["--repo", str(repo), "guard", "--mode", "hook-gemini-pretool"])
    answer = capsys.readouterr()
    assert (rc, answer.out) == (2, "")
    assert "Git state changed" in answer.err and "Next:" in answer.err
