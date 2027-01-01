"""ADR 0001. Observe starts, file effects and the independent finished-tree check."""

import json
import os
import subprocess
import sys

import pytest

from conftest import git_run, init_git_repo
from lib import scoped_exec
from lib.git_ops import LcbError

POLICY = {
    "schema_version": "1.0", "verify_commands": [["pytest"]], "ci_commands": [["pytest"]],
    "protected_paths": ["private/**", "pkg/locked-*.txt"], "locked_tests": ["checks/**"], "approvers": [],
}


@pytest.fixture
def workspace(tmp_path):
    return init_git_repo(tmp_path / "sample", files={
        ".lcb-policy.json": json.dumps(POLICY), "src/a": "old\n", "nested/lib/b": "old\n",
        "private/p": "private", "checks/test.py": "pass", "pkg/a": "data", "peer/x": "safe",
    })


def _triage(run_lcb, root, *allowed):
    p = run_lcb("--repo", str(root), "triage", "--verification-cmd", "pytest", "--targets", "src",
                *([] if not allowed else ["--allowed-paths", *allowed]))
    assert p.returncode == 0, (p.stdout, p.stderr)
    assert (root / ".git/lcb/scope.json").is_file()


def _exec(run_lcb, root, *args, env=None):
    return run_lcb("--repo", str(root), "sandbox-exec", "--", *args, env=env)


@pytest.mark.parametrize("allowed", [
    ("src/a",), ("src/**", "src/a"), ("src/**", "peer/new"), ("**",), ("*/**",), ("src/*",),
    ("src",), ("pkg/**",), ("private/**",), ("checks/**",), ("src/**", "src/more/**"),
])
def test_all_entries_checked_before_launch(workspace, run_lcb, allowed):
    _triage(run_lcb, workspace, *allowed)
    with pytest.raises(LcbError, match="Cannot start sandbox-exec"):
        scoped_exec._scope_directories(workspace)


@pytest.mark.parametrize("entry", [
    "./src/**", "../src/**", "/src/**", "src//**", "src/../peer/**", ".git/**", ".lcb/**",
    "src/.git/hooks/**", "src/?/**", "src/[ab]/**", "src\\x/**",
])
def test_only_canonical_whole_directories(entry):
    with pytest.raises(LcbError):
        scoped_exec._directory_name(entry)


def test_record_required_and_rechecked(workspace, run_lcb):
    with pytest.raises(LcbError):
        scoped_exec._scope_directories(workspace)
    _triage(run_lcb, workspace)
    assert scoped_exec._scope_directories(workspace) == ["src"]
    (workspace / ".lcb/scope.json").write_text("{}")
    with pytest.raises(LcbError):
        scoped_exec._scope_directories(workspace)


def test_stopped_scope_does_not_run(workspace, run_lcb):
    _triage(run_lcb, workspace)
    paths = [workspace / base / "scope.json" for base in (".lcb", ".git/lcb")]
    scope = json.loads(paths[0].read_bytes())
    for path in paths:
        path.write_text(json.dumps({**scope, "lane": "stop_for_human"}))
    with pytest.raises(LcbError, match="stopped"):
        scoped_exec._scope_directories(workspace)


def test_policy_and_pinned_link_target_survive_worktree_edits(workspace, run_lcb):
    (workspace / "checks/ref").symlink_to("../src/a")
    git_run(workspace, "add", ".")
    git_run(workspace, "commit", "-m", "protected reference")
    _triage(run_lcb, workspace)
    (workspace / "checks/ref").unlink()
    (workspace / ".lcb-policy.json").write_text("{}")
    with pytest.raises(LcbError, match="locked"):
        scoped_exec._scope_directories(workspace)


def test_later_policy_can_tighten(workspace, run_lcb):
    _triage(run_lcb, workspace)
    (workspace / ".lcb-policy.json").write_text(json.dumps({**POLICY, "protected_paths": ["src/future"]}))
    git_run(workspace, "commit", "-am", "new policy")
    with pytest.raises(LcbError, match="protected"):
        scoped_exec._scope_directories(workspace)


def test_custom_hook_directory_is_not_a_write_target(workspace, run_lcb):
    _triage(run_lcb, workspace)
    git_run(workspace, "config", "core.hooksPath", "src")
    with pytest.raises(LcbError, match="hooks"):
        scoped_exec._scope_directories(workspace)


def test_usage_and_missing_backend_never_fall_back(workspace, run_lcb, monkeypatch):
    _triage(run_lcb, workspace)
    bad = run_lcb("--repo", str(workspace), "sandbox-exec", "true")
    assert bad.returncode == 2
    p = _exec(run_lcb, workspace, "touch", "src/bad", env={"LCB_ISOLATION_BACKEND": "podman"})
    assert p.returncode == 3 and json.loads(p.stdout)["code"] == "isolation_unavailable"
    monkeypatch.setattr(scoped_exec, "system_binary", lambda _: None)
    with pytest.raises(LcbError, match="bwrap"):
        scoped_exec._run_scoped(workspace, ["touch", "src/bad"])
    assert not (workspace / "src/bad").exists()


@pytest.fixture
def live():
    bwrap = scoped_exec.system_binary("bwrap")
    if sys.platform != "linux" or not bwrap:
        pytest.skip("Linux bwrap required")
    help_text = subprocess.check_output([bwrap, "--help"], text=True)
    if "--ro-bind-fd" not in help_text:
        pytest.skip("bwrap needs descriptor binds")
    if subprocess.run([bwrap, "--unshare-all", "--ro-bind", "/", "/", "/bin/true"]).returncode:
        pytest.skip("bwrap namespaces unavailable")


@pytest.mark.parametrize("entry", ["symlink", "parent", "hardlink", "missing", "nested", "fifo", "file"])
def test_unsafe_tree_prevents_start(live, workspace, run_lcb, entry):
    _triage(run_lcb, workspace, "nested/lib/**")
    parent = workspace / "nested"
    tree = parent / "lib"
    if entry in ("parent", "symlink"):
        path = parent if entry == "parent" else tree
        path.rename(path.with_name("elsewhere"))
        path.symlink_to("elsewhere")
    elif entry == "hardlink":
        os.link(workspace / "peer/x", tree / "copy")
    elif entry in ("missing", "file"):
        tree.rename(parent / "before")
        if entry == "file":
            tree.write_text("data")
    elif entry == "nested":
        (tree / ".git").mkdir()
    else:
        os.mkfifo(tree / "pipe")
    p = _exec(run_lcb, workspace, "echo", "started")
    assert p.returncode == 3 and json.loads(p.stdout)["code"] == "unsafe_sandbox_scope"


def test_multiple_binds_and_literal_argv(live, workspace, run_lcb):
    _triage(run_lcb, workspace, "src/**", "nested/lib/**")
    p = _exec(run_lcb, workspace, "sh", "-ec",
              'sed -i s/old/new/ src/a; printf %s "$1" >nested/lib/b; cd src; git status --porcelain -- a',
              "_", "--repo", env={"LCB_ISOLATION_BACKEND": "bwrap"})
    assert p.returncode == 0, (p.stdout, p.stderr)
    assert "src/a" in p.stdout
    assert (workspace / "src/a").read_text() == "new\n"
    assert (workspace / "nested/lib/b").read_text() == "--repo"


def test_real_readonly_mounts_and_exit_status(live, workspace, run_lcb):
    _triage(run_lcb, workspace)
    config = (workspace / ".git/config").read_bytes()
    cmd = """
echo started
for target in peer/x private/p checks/test.py .git/config .git/hooks/example .lcb/scope.json .lcb-policy.json new
do
    if (echo modified > "$target"); then exit 99; fi
done
test -z "$LCB_TEST_SECRET" || exit 98
exit 23
"""
    p = _exec(run_lcb, workspace, "sh", "-c", cmd, env={"LCB_TEST_SECRET": "local-only"})
    assert (p.returncode, p.stdout) == (23, "started\n"), p.stderr
    assert (workspace / "peer/x").read_text() == "safe"
    assert (workspace / ".git/config").read_bytes() == config
    assert not (workspace / "new").exists()
    assert scoped_exec._scope_directories(workspace) == ["src"]


def test_single_file_and_mixed_refuse_without_start(live, workspace, run_lcb):
    _triage(run_lcb, workspace, "src/**", "peer/x")
    p = _exec(run_lcb, workspace, "sh", "-c", "echo started; touch src/marker")
    assert p.returncode == 3 and json.loads(p.stdout)["code"] == "unsafe_sandbox_scope"
    assert not (workspace / "src/marker").exists()
    (workspace / "peer/y").write_text("outside")
    result = run_lcb("--repo", str(workspace), "guard", "--mode", "cli")
    assert result.returncode != 0 and "outside allowed_paths" in result.stdout
