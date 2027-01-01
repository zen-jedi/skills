"""The snapshot copy and its namespace, which `project` and the OpenCode build use for every check."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import git_run, init_git_repo
from lib import findings, isolation

WORKER = "def record():\n    return 1\n"


def _bwrap_works() -> bool:
    found = shutil.which("bwrap")
    return bool(found) and subprocess.run([found, "--unshare-all", "--ro-bind", "/", "/", "/bin/true"],
                                          capture_output=True, check=False).returncode == 0


live = pytest.mark.skipif(not _bwrap_works(), reason="needs bwrap user namespaces")


def _commit_link(tmp_path: Path, target: str) -> tuple[Path, str]:
    repo = init_git_repo(tmp_path / "repo", files={"worker.py": WORKER})
    (repo / "alias.py").symlink_to(target)
    git_run(repo, "add", "alias.py")
    git_run(repo, "commit", "-qm", "Link")
    return repo, git_run(repo, "rev-parse", "HEAD").stdout.strip()


def test_in_copy_links_accepted_under_symlinked_temp_dir(tmp_path):
    repo, sha = _commit_link(tmp_path, "worker.py")
    (tmp_path / "real").mkdir()
    (tmp_path / "tmp-link").symlink_to(tmp_path / "real")
    dest = tmp_path / "tmp-link" / "copy"
    dest.mkdir()
    assert findings._copy_snapshot(repo, sha, dest) is None
    assert (dest / "alias.py").read_bytes() == (repo / "worker.py").read_bytes()


@pytest.mark.parametrize("target", ["../outside", "/etc/passwd"])
def test_links_that_leave_the_copy_are_refused(tmp_path, target):
    repo, sha = _commit_link(tmp_path, target)
    dest = tmp_path / "copy"
    dest.mkdir()
    assert findings._copy_snapshot(repo, sha, dest) == "unsupported_snapshot_link"


def test_copy_holds_the_committed_blobs_not_the_checkout_or_a_replace_ref(tmp_path):
    repo = init_git_repo(tmp_path / "repo", files={"worker.py": WORKER, ".gitattributes": "worker.py export-ignore\n"})
    sha = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    (repo / "worker.py").write_text("def record():\n    return 2\n")
    fake = git_run(repo, "hash-object", "-w", "worker.py").stdout.strip()
    git_run(repo, "replace", git_run(repo, "rev-parse", "HEAD:worker.py").stdout.strip(), fake)
    dest = tmp_path / "copy"
    dest.mkdir()
    assert findings._copy_snapshot(repo, sha, dest) is None
    assert (dest / "worker.py").read_text() == WORKER


def test_missing_bwrap_is_isolation_unavailable(tmp_path, monkeypatch):
    monkeypatch.delenv(isolation.BACKEND_ENV, raising=False)
    monkeypatch.setattr(isolation, "system_binary", lambda name: None)
    assert findings._namespace_works(tmp_path, 10) is False
    assert findings._isolated(tmp_path, ["true"], 10) == {"error": "isolation_unavailable"}


@live
def test_the_program_cannot_write_the_snapshot_or_see_the_host(tmp_path):
    source = tmp_path / "copy"
    source.mkdir()
    (source / "worker.py").write_text(WORKER)
    writer = "from pathlib import Path; Path('/snapshot/worker.py').write_text('changed')"
    denied = findings._isolated(source, ["/usr/bin/python3", "-I", "-c", writer], 30)
    assert denied["error"] == "process_failed" and "Read-only file system" in denied["stderr"]
    assert (source / "worker.py").read_text() == WORKER
    look = f"import json, os; print(json.dumps([os.path.exists({str(tmp_path)!r}), sorted(os.environ)]))"
    host_visible, names = findings._isolated(source, ["/usr/bin/python3", "-I", "-c", look], 30)["output"]
    assert host_visible is False
    assert set(names) <= {*isolation._ENV, "PWD", "LC_CTYPE"}


@live
def test_the_mounted_program_reads_its_request_from_stdin(tmp_path):
    source = tmp_path / "copy"
    source.mkdir()
    program = tmp_path / "observer.py"
    program.write_text("import json, sys\nprint(json.dumps(json.load(sys.stdin)['n'] + 1))\n")
    argv = ["/usr/bin/python3", "-I", "-S", "-B", "/reviewer.py"]
    result = findings._isolated(source, argv, 30, reviewer=program, request={"n": 1})
    assert json.dumps(result) == json.dumps({"exit_code": 0, "stderr": "", "output": 2})
