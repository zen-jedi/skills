"""P2.U2: a planted info/grafts changes no parent lcb sees; a shallow repository is refused outside CI."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import p2_helpers as h


def _grafted(tmp_path: Path) -> tuple[Path, str]:
    """A repo whose HEAD changes a protected file, with HEAD grafted onto a fake parent that has HEAD's tree."""
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    h.write(repo, "migrations/001.sql", "drop table t;\n")
    head = h.commit_all(repo, "drop")
    fake = h.git(repo, "commit-tree", f"{head}^{{tree}}", "-m", "fake parent").stdout.strip()
    graft = f"{head} {fake}\n"
    (repo / ".git" / "info").mkdir(exist_ok=True)
    (repo / ".git" / "info" / "grafts").write_text(graft, encoding="utf-8")
    return repo, graft


def test_planted_grafts_do_not_hide_a_protected_change(tmp_path: Path) -> None:
    repo, _graft = _grafted(tmp_path)
    _rc, out = h.lcb(repo, "guard", "--mode", "ci")  # base is HEAD~1, which the graft would rewrite
    assert "protected_path_modified" in h.violation_codes(out), out


def test_a_graft_file_from_the_environment_is_ignored(tmp_path: Path) -> None:
    repo, graft = _grafted(tmp_path)
    (repo / ".git" / "info" / "grafts").unlink()
    outside = tmp_path / "grafts"
    outside.write_text(graft, encoding="utf-8")
    env = h.clean_env(tmp_path / "home")
    env["GIT_GRAFT_FILE"] = str(outside)
    proc = subprocess.run([h.PY, str(h.LCB), "--repo", str(repo), "guard", "--mode", "ci"],
                          cwd=repo, env=env, capture_output=True, text=True, check=False)
    out = json.loads(proc.stdout) if proc.stdout.strip() else {"_raw": proc.stderr}
    assert "protected_path_modified" in h.violation_codes(out), out


def test_grafts_are_neutralised_not_refused(tmp_path: Path) -> None:
    repo, _graft = _grafted(tmp_path)
    head = h.git(repo, "rev-parse", "HEAD").stdout.strip()
    decision, reason = h.hook(repo, "Write", {"file_path": "src/app.py", "content": "x"})
    assert decision != "deny", reason
    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD)
    assert rc == 0, out
    assert h.read_scope(repo)["base_ref"] == head


def _plant_shallow(repo: Path) -> Path:
    h.write(repo, "src/extra.py", "X = 1\n")
    head = h.commit_all(repo, "second")
    shallow = repo / ".git" / "shallow"
    shallow.write_text(f"{head}\n", encoding="utf-8")
    return shallow


def test_a_planted_shallow_file_is_refused(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    shallow = _plant_shallow(repo)

    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD)
    assert rc == 3 and "unexpected_shallow" in h.violation_codes(out), out
    assert not (repo / ".lcb" / "scope.json").exists()
    rc, out = h.lcb(repo, "scope", "show")
    assert rc == 3 and "unexpected_shallow" in h.violation_codes(out), out
    rc, out = h.lcb(repo, "verify", "--", *h.PYTEST_CMD.split())
    assert rc == 3 and "unexpected_shallow" in h.violation_codes(out), out

    decision, reason = h.hook(repo, "Write", {"file_path": "src/app.py", "content": "x"})
    assert decision == "deny" and "unexpected_shallow" in reason and "Next:" in reason, reason
    stopped = h.stop_hook(repo)
    assert stopped.get("decision") == "block" and "unexpected_shallow" in json.dumps(stopped), stopped

    shallow.unlink()
    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD)
    assert rc == 0, out


def test_ci_accepts_a_shallow_checkout(tmp_path: Path) -> None:
    origin = h.make_repo(tmp_path / "origin", with_policy=h.policy())
    for i in range(2):
        h.write(origin, f"src/m{i}.py", f"X = {i}\n")
        h.commit_all(origin, f"c{i}")
    clone = tmp_path / "clone"
    (tmp_path / "home").mkdir(exist_ok=True)
    subprocess.run(["git", "clone", "-q", "--depth", "2", f"file://{origin}", str(clone)],
                   env=h.clean_env(tmp_path / "home"), check=True, capture_output=True, text=True)
    assert (clone / ".git" / "shallow").is_file(), "fixture: the clone is not shallow"

    _rc, out = h.lcb(clone, "guard", "--mode", "ci", "--base-ref", "HEAD~1")
    assert "unexpected_shallow" not in json.dumps(out), out

    rc, out = h.lcb(clone, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD)
    assert rc == 3 and "unexpected_shallow" in h.violation_codes(out), out
