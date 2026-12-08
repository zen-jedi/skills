"""P8.U2: integration trusts only a receipt the host produced. See docs/drafts/phase8/unit-u2.md (draft).

`run resume` runs the task's verification itself, in a Bubblewrap namespace, before it integrates a wave; `run drive`
integrates only on the verification it ran in the same invocation. `.lcb/verify_receipt.json` is only a hint.
The namespace cases skip, with a reason, where `bwrap` cannot create a user namespace; the sandbox case also needs
`unshare -rm`.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import pwd
import re
import secrets
import shutil
import socket
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import jsonschema
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase6"))

import p6_helpers as h  # noqa: E402

sys.path.insert(0, str(h.LCB.parent))

from lib import coordinator  # noqa: E402

# VERIFY reads a gate from `.git/lcb-p8-gate`: the git dir is visible to the verifier and outside the tree hash, so
# the test can change it between the agent's `verify` and lcb's own run (lcb passes no variable of its own through).
# `shut` fails the verifier; a JSON `probe` makes it try to write, connect and read, printing each result.
GATE = ".git/lcb-p8-gate"
CANARY = "LCB_P8_CANARY"  # set in lcb's environment; the verifier prints whether it sees it
# Planted in lcb's environment besides CANARY: none may reach the run.
DECOYS = {"SSH_AUTH_SOCK": "/tmp/agent.sock", "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1/bus",
          "PYTHONPATH": "/tmp/lib", "OPENCODE_SERVER_PASSWORD": "secret", "PYTHONSTARTUP": "/tmp/startup.py"}
# What the run gets: these names from lcb's environment if set, and every LC_* ...
ENV_PASSED = {"PATH", "LANG", "LANGUAGE", "TZ"}
# ... and exactly these values, set by lcb (PWD by bwrap: the checkout), whatever lcb's own are.
ENV_FIXED = {"HOME": "/tmp", "TMPDIR": "/tmp", "PYTEST_ADDOPTS": "", "PYTEST_PLUGINS": "",
             "PYTHONPYCACHEPREFIX": "/tmp/lcb-pycache", "RUFF_CACHE_DIR": "/tmp/lcb-ruff-cache",
             "MYPY_CACHE_DIR": "/tmp/lcb-mypy-cache"}
VERIFY = [h.PY, "-c", """\
import errno, json, os, socket, sys
from pathlib import Path
gate = Path('.git/lcb-p8-gate').read_text() if Path('.git/lcb-p8-gate').exists() else ''
def code(exc):
    return errno.errorcode.get(exc.errno or 0, type(exc).__name__)
if gate.startswith('{'):
    probe = json.loads(gate)
    for name, path in (('checkout', 'escape.txt'), ('git', '.git/escape'), ('lcb', '.lcb/escape'),
                       ('home', os.path.join(probe['home'], 'escape'))):
        try:
            Path(path).write_text('x')
            print(name + ':written')
        except OSError as exc:
            print(name + ':' + code(exc))
    try:
        socket.create_connection(('127.0.0.1', probe['port']), timeout=5).close()
        print('net:connected')
    except OSError as exc:
        print('net:' + code(exc))
    for name, path in probe['sockets'].items():
        client = socket.socket(socket.AF_UNIX)
        try:
            client.connect(path)
            print(name + ':connected')
        except OSError as exc:
            print(name + ':' + code(exc))
        finally:
            client.close()
    print('canary:' + str(os.environ.get('LCB_P8_CANARY')))
    print('env:' + json.dumps(dict(sorted(os.environ.items()))))
    print('stdin:' + json.dumps(sys.stdin.read()))
    real = probe['realhome']
    print('realhome:' + json.dumps(sorted(os.listdir(real)) if os.path.isdir(real) else None))
assert gate != 'shut', 'the gate is shut'
assert Path('value').read_text() == 'one'
"""]
README = h.LCB_ROOT / "adapters" / "claude" / "README.md"
SENTENCE = ("Before it integrates a wave, `run resume` runs the task's verification itself in a Bubblewrap namespace "
            "with the checkout read-only and no network, so the receipt only tells it when to try.")
OLD_SENTENCE = "A forged receipt can still lead `run resume` to integrate a wave."
NO_RUNNER = ("import sys; sys.path.insert(0, sys.argv.pop(1)); import lcb; from lib import git_ops; "
             "git_ops.SYSTEM_BIN_PATH = sys.argv.pop(1); sys.exit(lcb.main(sys.argv[1:]))")


def _bwrap_works() -> bool:
    for candidate in ("/usr/bin/bwrap", "/bin/bwrap", "/usr/local/bin/bwrap"):
        if os.access(candidate, os.X_OK):
            probe = subprocess.run([candidate, "--unshare-all", "--ro-bind", "/", "/", "--tmpfs", "/tmp", "/bin/true"],
                                   capture_output=True, check=False)
            return probe.returncode == 0
    return False


needs_bwrap = pytest.mark.skipif(not _bwrap_works(), reason="needs `bwrap` that can create a user namespace")


def _lcb(repo: Path, *args: str, env: dict[str, str] | None = None, stdin: str | None = None,
         rc: int | None = None) -> dict[str, Any]:
    proc = subprocess.run([h.PY, str(h.LCB), "--repo", str(repo), *args], cwd=repo, input=stdin,
                          env={**h.clean_env(repo.parent / "home"), **(env or {})},
                          capture_output=True, text=True, timeout=300, check=False)
    out = h.parse(proc)
    if rc is not None:
        assert proc.returncode == rc, (proc.returncode, out)
    out["_rc"] = proc.returncode
    return out


def _file_sha(receipt: dict[str, Any]) -> str:
    """The sha256 of the file `verify` writes for `receipt`."""
    return hashlib.sha256((json.dumps(receipt, indent=2) + "\n").encode()).hexdigest()


def _plan(tmp_path: Path, verify: list[str] = VERIFY) -> Path:
    path = tmp_path / "plan.json"
    path.write_text(json.dumps({"goal": "Two waves", "mode": "build", "tasks": [
        {"id": "first", "verify": verify}, {"id": "second", "depends_on": ["first"], "verify": verify}]}),
        encoding="utf-8")
    return path


def _wave(tmp_path: Path, text: str, *, verify: list[str] = VERIFY, with_policy: dict[str, Any] | None = None,
          extra_files: dict[str, str] | None = None) -> tuple[Path, str, str]:
    """A run whose first task is claimed and committed with `value` = `text`. Returns (repo, token, commit)."""
    repo = h.make_repo(tmp_path, with_policy=with_policy, extra_files=extra_files)
    _lcb(repo, "run", "start", "--plan", str(_plan(tmp_path, verify)), rc=0)
    token = _lcb(repo, "run", "resume", "--worker", "alice", rc=0)["run"]["claim"]["token"]
    h.write(repo, "value", text)
    h.git(repo, "add", "value")
    h.git(repo, "commit", "-q", "-m", "Wave", "-m", f"LCB-Wave: {token}")
    return repo, token, h.git(repo, "rev-parse", "HEAD").stdout.strip()


def _without_bwrap(tmp_path: Path, repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """lcb with only git on its binary search path (as `p6_helpers.project_cli`): no `bwrap`."""
    bins = tmp_path / "git-only-bin"
    bins.mkdir(exist_ok=True)
    if not (bins / "git").exists():
        (bins / "git").symlink_to(shutil.which("git") or "/usr/bin/git")
    return subprocess.run([h.PY, "-B", "-c", NO_RUNNER, str(h.LCB.parent), str(bins), "--repo", str(repo), *args],
                          cwd=repo, env=h.clean_env(tmp_path / "home"), capture_output=True, text=True, timeout=300,
                          check=False)


def _gate(repo: Path, value: str | dict[str, Any] | None) -> None:
    path = repo / GATE
    if value is None:
        path.unlink(missing_ok=True)
    else:
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding="utf-8")


def _receipt_path(repo: Path) -> Path:
    return repo / ".lcb" / "verify_receipt.json"


def _forge(receipt: dict[str, Any]) -> str:
    """The failing receipt `verify` wrote, turned into a pass: same command, `head_sha` and `tree_hash`."""
    return json.dumps({**receipt, "passed": True, "exit_code": 0, "receipt_id": secrets.token_hex(16)}, indent=2)


def _failing_receipt(repo: Path) -> dict[str, Any]:
    _lcb(repo, "verify", "--", *VERIFY, rc=3)
    receipt = json.loads(_receipt_path(repo).read_text(encoding="utf-8"))
    assert receipt["passed"] is False and receipt["exit_code"] != 0, receipt
    return receipt


# --- a receipt nobody but the host produced does not integrate -------------------------------------------------


@needs_bwrap
def test_a_forged_receipt_with_the_right_tree_and_head_does_not_integrate(tmp_path: Path) -> None:
    repo, token, wave = _wave(tmp_path, "two")  # VERIFY wants `one`
    receipt = _failing_receipt(repo)
    assert receipt["head_sha"] == wave
    _receipt_path(repo).write_text(_forge(receipt), encoding="utf-8")
    forged = _receipt_path(repo).read_bytes()
    journal = h.rev(repo, h.JOURNAL)

    status = _lcb(repo, "run", "status", rc=0)
    assert status["next"]["action"] == "integrate", "the receipt is still the hint `run status` reads"
    assert "host_receipt" not in status, "`run status` runs nothing"

    for args in (["--token", token], ["--worker", "alice"]):
        out = _lcb(repo, "run", "resume", *args, rc=3)
        assert out["code"] == "host_verification_failed", out
        host = out["details"]["host_receipt"]
        assert host["passed"] is False and host["exit_code"] != 0 and host["head_sha"] == wave, host
        assert host["cmd"] == VERIFY and host["tree_hash"] == receipt["tree_hash"], host
        assert h.rev(repo, h.JOURNAL) == journal, "the journal is unchanged"
        assert _receipt_path(repo).read_bytes() == forged, "lcb does not rewrite the worktree receipt"
    assert _lcb(repo, "run", "status", rc=0)["run"]["claim"]["token"] == token, "the claim stays"


@needs_bwrap
def test_a_receipt_forged_inside_the_sandbox_does_not_integrate(tmp_path: Path) -> None:
    h.needs_namespaces(tmp_path)
    repo, token, wave = _wave(tmp_path, "two", with_policy=h.review_policy())  # the profile needs a policy
    profile = _lcb(repo, "sandbox-profile", "--harness", "claude", rc=0)
    receipt = _failing_receipt(repo)
    forge = f"from pathlib import Path; Path('.lcb/verify_receipt.json').write_text({_forge(receipt)!r})"
    proc = h.in_sandbox(h.denied_paths(repo, profile), h.PY, "-c", forge, cwd=repo, env=h.clean_env(tmp_path / "home"))
    assert proc.returncode == 0, proc.stderr
    assert json.loads(_receipt_path(repo).read_text())["passed"] is True, "the sandbox can write the receipt"
    journal = h.rev(repo, h.JOURNAL)

    rc, res = h.lcb_in_sandbox(repo, profile, "run", "resume", "--token", token)
    assert rc == 3 and res.get("code") == "journal_denied", res
    out = _lcb(repo, "run", "resume", "--token", token, rc=3)
    assert out["code"] == "host_verification_failed", out
    assert out["details"]["host_receipt"]["head_sha"] == wave
    assert h.rev(repo, h.JOURNAL) == journal


@needs_bwrap
def test_a_verifier_that_fails_on_the_host_blocks_a_receipt_that_says_pass(tmp_path: Path) -> None:
    repo, token, _ = _wave(tmp_path, "one")
    _lcb(repo, "verify", "--", *VERIFY, rc=0)
    honest = _receipt_path(repo).read_bytes()
    journal = h.rev(repo, h.JOURNAL)

    _gate(repo, "shut")
    out = _lcb(repo, "run", "resume", "--token", token, rc=3)
    assert out["code"] == "host_verification_failed", out
    host = out["details"]["host_receipt"]
    assert host["exit_code"] == 1 and "the gate is shut" in host["output_tail"], host
    assert h.rev(repo, h.JOURNAL) == journal and _receipt_path(repo).read_bytes() == honest
    assert _lcb(repo, "run", "status", rc=0)["next"]["action"] == "integrate", "nothing was recorded"

    _gate(repo, None)
    assert _lcb(repo, "run", "resume", "--token", token, rc=0)["event"] == "integrated"


# --- an honest wave integrates once ------------------------------------------------------------------------------


@needs_bwrap
def test_an_honest_wave_integrates_once_on_the_host_receipt_and_a_replay_runs_nothing(tmp_path: Path) -> None:
    repo, token, wave = _wave(tmp_path, "one")
    _lcb(repo, "verify", "--", *VERIFY, rc=0)
    worktree = _receipt_path(repo).read_bytes()

    out = _lcb(repo, "run", "resume", "--token", token, rc=0)
    assert out["event"] == "integrated" and out["next"] == {"action": "claim", "task": "second"}, out
    host = out["host_receipt"]
    jsonschema.validate(host, json.loads((h.LCB_ROOT / "schemas" / "verify_receipt.schema.json").read_text()))
    assert host["passed"] is True and host["exit_code"] == 0 and host["tree_mutated"] is False, host
    assert host["head_sha"] == wave and host["cmd"] == VERIFY and host["cwd"] == str(repo), host
    assert "stdin_sha256" not in host
    assert host["receipt_id"] != json.loads(worktree)["receipt_id"], "lcb ran it again"
    proof = out["run"]["completed"]["first"]
    assert proof["commit"] == wave and proof["tree_hash"] == host["tree_hash"]
    assert proof["receipt_sha256"] == _file_sha(host), "the digest of the host's receipt, as `verify` writes it"
    assert proof["receipt_sha256"] != hashlib.sha256(worktree).hexdigest()
    assert proof["verification"] == {"cmd": VERIFY, "passed": True, "tests_executed": host["tests_executed"],
                                     "finished_at": host["finished_at"]}
    jsonschema.validate(out["run"], json.loads((h.LCB_ROOT / "schemas" / "run.schema.json").read_text()))
    assert _receipt_path(repo).read_bytes() == worktree, "the worktree receipt is left as it was"
    integrated = h.rev(repo, h.JOURNAL)

    _gate(repo, "shut")  # a verifier run would fail now
    for args in (["--token", token], ["--worker", "alice", "--token", token]):
        again = _lcb(repo, "run", "resume", *args, rc=0)
        assert again["event"] == "already_integrated" and "host_receipt" not in again, again
        assert h.rev(repo, h.JOURNAL) == integrated


# --- unchanged: the hint, and a replay ----------------------------------------------------------------------------


def test_run_status_still_reads_the_receipt_as_its_hint_and_runs_nothing(tmp_path: Path) -> None:
    repo, token, _ = _wave(tmp_path, "two")
    receipt = _failing_receipt(repo)
    journal = h.rev(repo, h.JOURNAL)
    failing = _lcb(repo, "run", "status", rc=0)
    assert failing["next"] == {"action": "verify", "task": "first", "argv": VERIFY}, failing
    resumed = _lcb(repo, "run", "resume", "--token", token, rc=0)
    assert resumed["event"] == "unchanged" and resumed["next"]["action"] == "verify", "a failing hint: no attempt"
    _receipt_path(repo).write_text(_forge(receipt), encoding="utf-8")
    _gate(repo, "shut")
    status = _lcb(repo, "run", "status", rc=0)
    assert status["next"]["action"] == "integrate" and status["event"] == "unchanged", status
    assert status["next_command"].endswith(f"run resume --id default --token {token}"), status
    assert "host_receipt" not in status and status["run"]["completed"] == {}
    assert h.rev(repo, h.JOURNAL) == journal


@needs_bwrap
def test_a_replay_runs_nothing_even_where_bwrap_is_missing(tmp_path: Path) -> None:
    repo, token, _ = _wave(tmp_path, "one")
    _lcb(repo, "verify", "--", *VERIFY, rc=0)
    assert _lcb(repo, "run", "resume", "--token", token, rc=0)["event"] == "integrated"
    integrated = h.rev(repo, h.JOURNAL)
    proc = _without_bwrap(tmp_path, repo, "run", "resume", "--token", token)
    out = h.parse(proc)
    assert proc.returncode == 0 and out["event"] == "already_integrated", out
    assert h.rev(repo, h.JOURNAL) == integrated


# --- the namespace -------------------------------------------------------------------------------------------------


@needs_bwrap
def test_the_host_verification_sees_no_host_socket_variable_or_stdin_and_writes_nothing(tmp_path: Path) -> None:
    repo, token, _ = _wave(tmp_path, "one")
    _lcb(repo, "verify", "--", *VERIFY, rc=0)
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    realhome = Path(pwd.getpwuid(os.getuid()).pw_dir)
    # Outside the listed trees (host /tmp, lcb's $HOME): no name inside. In the git dir, a listed tree: reachable,
    # as the contract says (a read-only bind does not stop connect()).
    outside = {"tmpsock": str(tmp_path / "t.sock"), "homesock": str(home / "agent.sock")}
    inside = {"gitsock": str(repo / ".git" / "p8.sock")}
    # lcb's own values for every name the run gets set (distinct and harmless), and Codex's triggers: the run
    # must see lcb's values, not these, and no other name (LCB_REVIEW_SYNTHETIC, PYTEST_ADDOPTS=-q).
    (tmp_path / "parent-tmp").mkdir()
    fixed_parent = {"PYTEST_ADDOPTS": "-q", "PYTEST_PLUGINS": "x", "TMPDIR": str(tmp_path / "parent-tmp"),
                    "PYTHONPYCACHEPREFIX": str(tmp_path / "parent-pyc"), "RUFF_CACHE_DIR": str(tmp_path / "parent-ruff"),
                    "MYPY_CACHE_DIR": str(tmp_path / "parent-mypy"), "PWD": "/", "LCB_REVIEW_SYNTHETIC": "fixture"}
    planted = {CANARY: "planted", "LC_ALL": "C.UTF-8", "TZ": "UTC", **DECOYS, **fixed_parent}
    given = {**h.clean_env(repo.parent / "home"), **planted}  # exactly what `_lcb` hands lcb
    with contextlib.ExitStack() as stack:
        listeners = {}
        for name, path in {**outside, **inside}.items():
            server = stack.enter_context(socket.socket(socket.AF_UNIX))
            server.bind(path)
            server.listen()
            server.setblocking(False)
            listeners[name] = server
        tcp = stack.enter_context(socket.socket())
        tcp.bind(("127.0.0.1", 0))
        tcp.listen()
        tcp.setblocking(False)
        listeners["net"] = tcp
        _gate(repo, {"port": tcp.getsockname()[1], "sockets": {**outside, **inside}, "home": str(home),
                     "realhome": str(realhome)})
        out = _lcb(repo, "run", "resume", "--token", token, env=planted, stdin="lcb's own stdin", rc=0)
        for name, server in listeners.items():
            if name in inside:
                server.accept()[0].close()  # the run's connection is there
            else:
                with pytest.raises(BlockingIOError):
                    server.accept()
    assert out["event"] == "integrated", out
    lines = set(out["host_receipt"]["output_tail"].split("\n"))
    expected = {"checkout:EROFS", "git:EROFS", "lcb:EROFS", "tmpsock:ENOENT", "homesock:ENOENT", "gitsock:connected",
                "canary:None", 'stdin:""'}
    assert expected <= lines, lines
    assert not any(line.endswith((":connected", ":written")) for line in lines - {"gitsock:connected"}), lines
    assert any(line.startswith("net:") for line in lines), lines
    seen = json.loads(next(line for line in lines if line.startswith("env:")).split(":", 1)[1])
    assert given["HOME"] != ENV_FIXED["HOME"]
    expected_env = {**{k: v for k, v in given.items() if k in ENV_PASSED or k.startswith("LC_")}, **ENV_FIXED,
                    "PWD": str(repo)}
    assert seen == expected_env, seen
    # The real home shows at most the directories on the way to what the namespace binds: the checkout, the
    # interpreter's tree. Nothing else in it (dotfiles, keys, other projects) is there.
    listing = json.loads(next(line for line in lines if line.startswith("realhome:")).split(":", 1)[1]) or []
    bound = [repo, Path(h.PY), Path(h.PY).resolve(), Path(sys.prefix), Path(sys.base_prefix)]
    for entry in listing:
        assert any(realhome / entry == path or realhome / entry in path.parents for path in bound), (entry, listing)
    for path in (repo / "escape.txt", repo / ".git" / "escape", repo / ".lcb" / "escape", home / "escape"):
        assert not path.exists(), path


SECRET = "LCB-P8-SECRET-7f3a"
PROBE_SECRET = """\
import os, sys
from pathlib import Path
assert Path('value').read_text() == 'one'
print('secret:' + str(os.path.exists(sys.argv[1])))
"""


@needs_bwrap
@pytest.mark.parametrize("kind", ["planted_venv_home", "non_python_prefix", "home_as_venv_through_link"])
def test_no_python_prefix_comes_from_a_file_the_agent_can_write(tmp_path: Path, kind: str) -> None:
    """A tree outside the checkout that looks like a Python installation and holds a secret. A `pyvenv.cfg` in the
    checkout names it as its `home`, or a non-Python verifier lives in it next to a `pyvenv.cfg`, or it is a
    lcb's $HOME itself laid out as a virtualenv and reached through a link from outside: none of these binds it."""
    install = tmp_path / "install"
    (install / "lib" / f"python3.{sys.version_info.minor}").mkdir(parents=True)
    (install / "bin").mkdir()
    (install / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
    secret = install / "secret.txt"
    secret.write_text(SECRET, encoding="utf-8")
    if kind == "planted_venv_home":
        venv = {"venv/pyvenv.cfg": f"home = {install / 'bin'}\ninclude-system-site-packages = false\n"}
        verify = ["venv/bin/python", "-c", PROBE_SECRET, str(secret)]
        repo, token, _ = _wave(tmp_path, "one", verify=verify, extra_files=venv)
        (repo / "venv" / "bin").mkdir(parents=True)
        (repo / "venv" / "bin" / "python").symlink_to(os.path.realpath(sys.executable))
        h.git(repo, "add", "venv")
        h.git(repo, "commit", "-q", "--amend", "--no-edit")
    elif kind == "home_as_venv_through_link":
        venv = tmp_path / "home"  # a home directory is never bound, whatever it looks like or is named as
        (venv / "bin").mkdir(parents=True)
        (venv / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
        (venv / "bin" / "python").symlink_to(os.path.realpath(sys.executable))
        (venv / "secret.txt").write_text(SECRET, encoding="utf-8")
        (tmp_path / "venv-link").symlink_to(venv)
        secret = tmp_path / "venv-link" / "secret.txt"  # the virtualenv as the run would see it, through the link
        verify = [str(tmp_path / "venv-link" / "bin" / "python"), "-c", PROBE_SECRET, str(secret)]
        repo, token, _ = _wave(tmp_path, "one", verify=verify)
    else:
        tool = install / "bin" / "check"
        tool.write_text(f"#!/bin/sh\ntest \"$(cat value)\" = one || exit 1\n"
                        f"if [ -e {secret} ]; then echo secret:True; else echo secret:False; fi\n", encoding="utf-8")
        tool.chmod(0o755)
        verify = [str(tool)]
        repo, token, _ = _wave(tmp_path, "one", verify=verify)
    _lcb(repo, "verify", "--", *verify, rc=0)
    out = _lcb(repo, "run", "resume", "--token", token, rc=0)
    assert out["event"] == "integrated", out
    assert "secret:False" in out["host_receipt"]["output_tail"].split("\n"), out["host_receipt"]["output_tail"]


# lcb's own `review check` in a plan: `run resume` validates pinned inputs and privately replays `review check`
# against the published result (P8.U2 + P10.U6).
CASE = {"id": "a", "contract": "c", "cause": "c", "component": "value", "claim": "c", "impact": "c",
        "argv": ["true"], "expected": 1, "counterexample": 2}
CONTRACT = json.dumps({"sha": "0" * 40, "cases": [CASE]})
REVIEWER = b"print('{}')\n"
REAL_CASE = {"id": "a", "contract": "c", "cause": "c", "component": "value", "claim": "c", "impact": "c",
             "argv": ["python3", "-c", "print(1)"], "expected": 1, "counterexample": 2}
REAL_REVIEWER = (
    b'import json, sys\n'
    b'r = json.load(sys.stdin)\n'
    b'print(json.dumps({"sha": r["snapshot"]["sha"], "proposals": [{"case": "a", "citations": ["value:1"]}]}))\n'
)


def _publish(dest: Path, sha: str) -> None:
    """A synthetic published `review check` directory used for refusal/decoy controls."""
    dest.mkdir(parents=True)
    (dest / "contract.json").write_text(CONTRACT, encoding="utf-8")
    (dest / "reviewer.json").write_text(json.dumps({"adapter_sha256": hashlib.sha256(REVIEWER).hexdigest()}),
                                        encoding="utf-8")
    (dest / "report.json").write_text(json.dumps({"sha": sha, "status": "complete", "findings": []}),
                                      encoding="utf-8")
    (dest / "snapshot.json").write_text("{}", encoding="utf-8")


REVIEW_CASES = {  # case: (integrates, what the host's answer says)
    "repo_after_review": (True, '"status":"complete"'),
    "repo_after_check": (True, '"status":"complete"'),
    "symlinked_parent_dotdot_output": (True, '"status":"complete"'),
    "hard_linked_contract": (False, "more than one hard link"),
    "proc_contract": (False, "on or under /proc or /sys"),
    "contract_in_home_through_symlink": (False, "in a home directory"),
    "non_utf8_contract": (False, "not UTF-8 text"),
    "utf8_contract_json_would_read_as_utf16": (False, "Invalid review contract"),
    "secret_text_contract": (False, "Expecting value"),
    "no_published_result": (False, "review_not_published"),
}


@pytest.mark.parametrize("case", list(REVIEW_CASES))
def test_lcb_own_review_check_is_re_read_by_lcb_from_pinned_regular_files(tmp_path: Path, case: str) -> None:
    """The plan's `review check` argv is parsed by lcb's own parser; lcb reads pinned regular files once and
    independently replays `review check` against the published result (P10.U6). The agent's receipt is forged
    to pass, so only lcb's own host replay decides."""
    integrates, says = REVIEW_CASES[case]
    if integrates and not _bwrap_works():
        pytest.skip("needs `bwrap` that can create a user namespace")
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    contract, reviewer, output = tmp_path / "contract.json", tmp_path / "reviewer.py", tmp_path / "evidence"
    contract.write_text(CONTRACT, encoding="utf-8")
    reviewer.write_bytes(REAL_REVIEWER if integrates else REVIEWER)
    output_arg = str(output)
    if case == "hard_linked_contract":
        os.link(contract, tmp_path / "contract-2.json")
    elif case == "proc_contract":
        contract = Path("/proc/self/status")
    elif case == "contract_in_home_through_symlink":
        (home / "contract.json").write_text(CONTRACT, encoding="utf-8")
        contract = tmp_path / "contract-link.json"
        contract.symlink_to(home / "contract.json")
    elif case == "non_utf8_contract":
        contract.write_bytes(b'{"sha": "\xff\xfe", "cases": []}')
    elif case == "utf8_contract_json_would_read_as_utf16":
        contract.write_bytes(b'{\x00"\x00x')  # valid UTF-8; json.loads(bytes) would read UTF-16 and name byte 0x78
    elif case == "secret_text_contract":
        contract.write_text(SECRET, encoding="utf-8")
    elif case == "symlinked_parent_dotdot_output":
        (tmp_path / "real" / "sub").mkdir(parents=True)
        (tmp_path / "link").symlink_to(tmp_path / "real" / "sub")
        output, output_arg = tmp_path / "real" / "evidence", f"{tmp_path}/link/../evidence"  # as the kernel walks it
    options = ["--ref", "HEAD", "--contract", str(contract), "--reviewer", str(reviewer), "--output", output_arg]
    repo = h.make_repo(tmp_path)
    if case == "repo_after_review":
        check = [h.PY, str(h.LCB), "review", "--repo", str(repo), "check", *options]
    elif case == "repo_after_check":
        check = [h.PY, str(h.LCB), "review", "check", *options, "--repo", str(repo)]
    else:
        check = [h.PY, str(h.LCB), "--repo", str(repo), "review", "check", *options]
    _lcb(repo, "run", "start", "--plan", str(_plan(tmp_path, check)), rc=0)
    token = _lcb(repo, "run", "resume", "--worker", "alice", rc=0)["run"]["claim"]["token"]
    h.write(repo, "value", "one")
    h.git(repo, "add", "value")
    h.git(repo, "commit", "-q", "-m", "Wave", "-m", f"LCB-Wave: {token}")
    sha = h.git(repo, "rev-parse", "HEAD").stdout.strip()
    if case == "no_published_result":
        output.mkdir()
    elif integrates:
        contract.write_text(json.dumps({"sha": sha, "cases": [REAL_CASE]}), encoding="utf-8")
        _lcb(repo, "review", "check", "--ref", "HEAD", "--contract", str(contract), "--reviewer", str(reviewer),
             "--output", str(output), rc=0)
    else:
        _publish(output, sha)
    if case == "symlinked_parent_dotdot_output":
        _publish(tmp_path / "evidence", "f" * 40)  # where a textual `..` would look: a result for another commit
    _lcb(repo, "verify", "--", *check)
    _receipt_path(repo).write_text(_forge(json.loads(_receipt_path(repo).read_text())), encoding="utf-8")
    journal = h.rev(repo, h.JOURNAL)
    out = _lcb(repo, "run", "resume", "--token", token)
    answer = json.dumps(out)
    assert SECRET not in answer and not re.search(r"0x[0-9a-f]{2}", answer) and "position" not in answer, answer
    if integrates:
        assert out["_rc"] == 0 and out["event"] == "integrated", out
        assert says in out["host_receipt"]["output_tail"], out["host_receipt"]["output_tail"]
    else:
        assert out["_rc"] == 3 and out["code"] == "host_verification_failed", out
        assert says in out["details"]["host_receipt"]["output_tail"], out["details"]["host_receipt"]["output_tail"]
        assert h.rev(repo, h.JOURNAL) == journal


def _nested_pseudo_file() -> Path | None:
    """A regular, readable, single-link file on a file system mounted beneath /sys or /proc whose device is not
    theirs (cgroup2's `cgroup.controllers` under /sys/fs/cgroup, usually). Found by metadata only: never read."""
    roots = {os.stat(p).st_dev for p in ("/proc", "/sys")}
    mounts = []
    with contextlib.suppress(OSError):
        for line in Path("/proc/self/mountinfo").read_text(encoding="utf-8").splitlines():
            point = line.split()[4].replace("\\040", " ")
            if point.startswith(("/sys/", "/proc/")):
                mounts.append(Path(point))
    mounts.sort(key=lambda m: m != Path("/sys/fs/cgroup"))
    for mount in mounts:
        with contextlib.suppress(OSError):
            if os.stat(mount).st_dev in roots:
                continue
            names = ["cgroup.controllers", *sorted(e.name for e in os.scandir(mount))]
            for name in names:
                info = os.stat(mount / name, follow_symlinks=False)
                if (stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_dev not in roots
                        and os.access(mount / name, os.R_OK)):
                    return mount / name
    return None


def test_a_contract_on_a_file_system_mounted_beneath_sys_or_proc_is_refused_unread(tmp_path: Path) -> None:
    """`st_dev` alone admits it (its device is not /sys's or /proc's); the canonical path refuses it before it is
    opened. The agent's receipt is a pass for this commit made from another command, so no `verify` reads it."""
    target = _nested_pseudo_file()
    if target is None:
        pytest.skip("no regular, readable, single-link file on a nested mount under /sys or /proc on this host")
    reviewer, output = tmp_path / "reviewer.py", tmp_path / "evidence"
    reviewer.write_bytes(REVIEWER)
    repo = h.make_repo(tmp_path)
    check = [h.PY, str(h.LCB), "--repo", str(repo), "review", "check", "--ref", "HEAD", "--contract", str(target),
             "--reviewer", str(reviewer), "--output", str(output)]
    _lcb(repo, "run", "start", "--plan", str(_plan(tmp_path, check)), rc=0)
    token = _lcb(repo, "run", "resume", "--worker", "alice", rc=0)["run"]["claim"]["token"]
    h.write(repo, "value", "one")
    h.git(repo, "add", "value")
    h.git(repo, "commit", "-q", "-m", "Wave", "-m", f"LCB-Wave: {token}")
    _publish(output, h.git(repo, "rev-parse", "HEAD").stdout.strip())
    _lcb(repo, "verify", "--", "true", rc=0)
    receipt = json.loads(_receipt_path(repo).read_text())
    _receipt_path(repo).write_text(_forge({**receipt, "cmd": check}), encoding="utf-8")
    journal = h.rev(repo, h.JOURNAL)
    out = _lcb(repo, "run", "resume", "--token", token, rc=3)
    assert out["code"] == "host_verification_failed", out
    tail = out["details"]["host_receipt"]["output_tail"]
    assert "lcb did not read the review contract: it is on or under /proc or /sys." in tail, (str(target), tail)
    assert "Invalid review contract" not in tail, tail
    assert h.rev(repo, h.JOURNAL) == journal


@needs_bwrap
def test_a_verifier_missing_on_the_host_is_missing_binary(tmp_path: Path) -> None:
    tool = tmp_path / "tools" / "check-value"
    tool.parent.mkdir()
    tool.write_text("#!/bin/sh\ntest \"$(cat value)\" = one\n", encoding="utf-8")
    tool.chmod(0o755)
    repo, token, _ = _wave(tmp_path, "one", verify=[str(tool)])
    _lcb(repo, "verify", "--", str(tool), rc=0)
    journal = h.rev(repo, h.JOURNAL)
    tool.unlink()
    out = _lcb(repo, "run", "resume", "--token", token, rc=5)
    assert out["code"] == "missing_binary" and out["details"]["executable"] == str(tool), out
    assert h.rev(repo, h.JOURNAL) == journal


def test_without_bwrap_run_resume_refuses_to_integrate(tmp_path: Path) -> None:
    repo, token, _ = _wave(tmp_path, "one")
    _lcb(repo, "verify", "--", *VERIFY, rc=0)
    journal = h.rev(repo, h.JOURNAL)
    proc = _without_bwrap(tmp_path, repo, "run", "resume", "--token", token)
    out = h.parse(proc)
    assert proc.returncode == 3 and out.get("code") == "isolation_unavailable", out
    assert h.rev(repo, h.JOURNAL) == journal


def test_a_bwrap_that_cannot_create_the_namespace_refuses_to_integrate(tmp_path: Path) -> None:
    repo, token, _ = _wave(tmp_path, "one")
    _lcb(repo, "verify", "--", *VERIFY, rc=0)
    journal = h.rev(repo, h.JOURNAL)
    bins = tmp_path / "git-only-bin"
    bins.mkdir()
    (bins / "bwrap").write_text("#!/bin/sh\necho 'bwrap: No permissions to create new namespace' >&2\nexit 1\n")
    (bins / "bwrap").chmod(0o755)
    proc = _without_bwrap(tmp_path, repo, "run", "resume", "--token", token)
    out = h.parse(proc)
    assert proc.returncode == 3 and out.get("code") == "isolation_unavailable", out
    assert "No permissions to create new namespace" in out["error"], out
    assert h.rev(repo, h.JOURNAL) == journal


@needs_bwrap
def test_the_junit_report_of_the_host_verification_has_no_name(tmp_path: Path) -> None:
    conftest = ("import os\n\n\ndef pytest_terminal_summary(terminalreporter, config):\n"
                "    path = config.option.xmlpath\n"
                "    links = os.stat(path).st_nlink if path and os.path.exists(path) else 'none'\n"
                "    terminalreporter.write_line(f'LCB-P8-REPORT links={links}')\n")
    verify = [h.PY, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"]
    repo, token, _ = _wave(tmp_path, "one", verify=verify, with_policy=h.policy(),
                           extra_files={"conftest.py": conftest,
                                        "tests/test_value.py": "from pathlib import Path\n\n\ndef test_value():\n"
                                                               "    assert Path('value').read_text() == 'one'\n"})
    _lcb(repo, "verify", "--", *verify, rc=0)
    out = _lcb(repo, "run", "resume", "--token", token, rc=0)
    host = out["host_receipt"]
    assert host["tests_executed"] == 2 and host["test_report_error"] is None, host
    assert "LCB-P8-REPORT links=0" in host["output_tail"], host["output_tail"]
    assert out["run"]["completed"]["first"]["verification"]["tests_executed"] == 2


# --- run drive -----------------------------------------------------------------------------------------------------


@needs_bwrap
def test_run_resume_feeds_the_saved_reply_to_its_own_verification(tmp_path: Path) -> None:
    """An OpenCode review whose drive was cut before its verification is integrated by `run resume --token`."""
    flag = tmp_path / "kill-the-verifier"
    verify = [h.PY, "-c", f"import os, sys, pathlib; p = pathlib.Path({str(flag)!r}); "
                          "p.exists() and (p.unlink(), os.kill(os.getppid(), 9)); assert sys.stdin.read() == '73'"]
    repo = h.make_repo(tmp_path)
    with h.FakeOpenCode().running() as host:
        _lcb(repo, "run", "start", "--plan", str(h.review_plan(tmp_path / "review.json", host.url, verify=verify)),
             rc=0)
        flag.touch()
        code, cut = h.drive(repo, "--wait-seconds", "20")
        assert code == 4 and cut["code"] == "verifier_interrupted", cut
    _lcb(repo, "verify", "--reply-stdin", "--", *verify, stdin="73", rc=0)
    token = _lcb(repo, "run", "status", rc=0)["run"]["claim"]["token"]
    out = _lcb(repo, "run", "resume", "--token", token, rc=0)
    assert out["event"] == "integrated" and out["status"] == "accepted", out
    assert out["host_receipt"]["stdin_sha256"] == hashlib.sha256(b"73").hexdigest()


def test_run_drive_does_not_integrate_on_a_receipt_planted_before_it_verifies(tmp_path: Path) -> None:
    """OpenCode can write the worktree: a passing receipt bound to its wrong reply, planted before the drive's
    verification, used to integrate the reply without any verification."""
    repo = h.make_repo(tmp_path, with_policy=h.review_policy())
    with h.FakeOpenCode().running() as host:
        host.options.update(answer="74", pending=True)
        plan = h.review_plan(tmp_path / "review.json", host.url)
        verify = json.loads(plan.read_text())["tasks"][0]["verify"]
        _lcb(repo, "run", "start", "--plan", str(plan), rc=0)
        code, paused = h.drive(repo, "--wait-seconds", "5")
        assert code == 4 and paused["reason"] == "wait_timeout", paused
        _lcb(repo, "verify", "--reply-stdin", "--", *verify, stdin="74", rc=3)
        receipt = json.loads(_receipt_path(repo).read_text())
        assert receipt["stdin_sha256"] == hashlib.sha256(b"74").hexdigest()
        _receipt_path(repo).write_text(_forge(receipt), encoding="utf-8")

        host.options["pending"] = False
        code, final = h.drive(repo, "--wait-seconds", "20")
    assert code == 4 and final["reason"] == "reply_rejected", final
    assert final["run"]["completed"] == {}, final["run"]["completed"]


def test_run_drive_integrates_on_its_own_verification_not_on_a_receipt_swapped_after_it(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.review_policy())
    swapped: list[bytes] = []
    real = coordinator._verify_reply

    def verify_then_swap(*args: Any) -> Any:
        result = real(*args)
        receipt = json.loads(_receipt_path(repo).read_text())
        _receipt_path(repo).write_text(json.dumps({**receipt, "tests_executed": 999,
                                                   "receipt_id": secrets.token_hex(16)}), encoding="utf-8")
        swapped.append(_receipt_path(repo).read_bytes())
        return result

    monkeypatch.setattr(coordinator, "_verify_reply", verify_then_swap)
    with h.FakeOpenCode().running() as host:
        _lcb(repo, "run", "start", "--plan", str(h.review_plan(tmp_path / "review.json", host.url)), rc=0)
        code, final = h.drive(repo, "--wait-seconds", "20")
    assert code == 0 and final["status"] == "accepted", final
    assert len(swapped) == 1, "one verification, then the integration"
    proof = final["run"]["completed"]["only"]
    assert proof["verification"]["tests_executed"] is None, proof  # `python -c` reports no count
    assert proof["receipt_sha256"] != hashlib.sha256(swapped[0]).hexdigest()


class _Cut(BaseException):
    """The drive dies here (as on SIGKILL): no handler in lcb sees it."""


def test_a_drive_cut_between_its_verification_and_the_integration_integrates_once_when_driven_again(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.review_policy())
    real_transition, real_verify = coordinator.run.transition, coordinator._verify_reply
    verified: list[str] = []

    def counted(*args: Any) -> Any:
        receipt = real_verify(*args)
        if receipt is not None:
            verified.append(receipt["receipt_id"])
        return receipt

    def cut(*args: Any, **kwargs: Any) -> Any:
        if kwargs.get("host_receipt") is not None:
            raise _Cut
        return real_transition(*args, **kwargs)

    monkeypatch.setattr(coordinator, "_verify_reply", counted)
    with h.FakeOpenCode().running() as host:
        _lcb(repo, "run", "start", "--plan", str(h.review_plan(tmp_path / "review.json", host.url)), rc=0)
        monkeypatch.setattr(coordinator.run, "transition", cut)
        with pytest.raises(_Cut):
            h.drive(repo, "--wait-seconds", "20")
        monkeypatch.setattr(coordinator.run, "transition", real_transition)
        status = _lcb(repo, "run", "status", rc=0)
        assert status["next"]["action"] == "integrate" and status["run"]["completed"] == {}, status
        assert len(verified) == 1

        code, final = h.drive(repo, "--wait-seconds", "20")
        assert code == 0 and final["status"] == "accepted", final
        assert list(final["run"]["completed"]) == ["only"], final["run"]["completed"]
        assert len(verified) == 2, "the recovery verifies again, then integrates on that"

        code, again = h.drive(repo, "--wait-seconds", "20")
    assert code == 0 and again["status"] == "accepted", again
    assert again["run"]["completed"] == final["run"]["completed"], "integrated exactly once"
    assert len(verified) == 2, "a finished run verifies nothing"


# --- docs ----------------------------------------------------------------------------------------------------------


def test_the_claude_readme_says_who_verifies_before_integration() -> None:
    text = README.read_text(encoding="utf-8")
    assert SENTENCE in text
    assert OLD_SENTENCE not in text
