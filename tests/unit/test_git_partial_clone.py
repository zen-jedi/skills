"""Exercise Git's partial-clone behavior with a real, local-only promisor remote."""

import os

from conftest import git_run, init_git_repo
from lib.git_ops import run_git


def test_run_git_leaves_a_promised_blob_missing(tmp_path, monkeypatch):
    # No user config, alternate object store or network transport in either arm.
    for name in list(os.environ):
        if name.startswith("GIT_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    content = "available only from the local remote\n"
    source = init_git_repo(tmp_path / "source", files={"data.txt": content})
    git_run(source, "config", "uploadpack.allowFilter", "true")
    oid = git_run(source, "rev-parse", "HEAD:data.txt").stdout.strip()
    clone = tmp_path / "partial"
    git_run(tmp_path, "clone", "--no-checkout", "--filter=blob:none", source.as_uri(), str(clone))

    def missing():
        return git_run(clone, "rev-list", "--objects", "--missing=print", "HEAD").stdout.splitlines()

    assert "?" + oid in missing()
    read = ["cat-file", "blob", oid]
    held = run_git(clone, read, env={"GIT_NO_LAZY_FETCH": "0", "GIT_ALLOW_PROTOCOL": "file"})
    assert held.returncode != 0 and held.stdout == ""
    assert "?" + oid in missing()
    # The same remote and object must work when ordinary Git is allowed to fetch.
    assert git_run(clone, *read).stdout == content
    assert "?" + oid not in missing()
    assert run_git(clone, read, check=True).stdout == content
