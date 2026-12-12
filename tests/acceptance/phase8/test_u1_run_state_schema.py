"""P8.U1: a run checkpoint that does not match its schema is refused cleanly. See docs/specs/phase-8.md.

Every reader is driven through the CLI (`run status`, `run resume`, `run drive`, `project build`); the shared runs
and the replays call lcb in this process, with a subprocess's clean environment. Checkpoints are planted from the
host as `p6_helpers.rewrite_journal` does, but with raw bytes. The validator's own cases call
`lib.schema_check` in-process and compare it with `jsonschema` (a test-only dependency). Loopback networking only:
phase 6's fake OpenCode server, no live server or model.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from unittest import mock

import jsonschema
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase6"))

import p6_helpers as h  # noqa: E402

SCHEMA_PATH = h.LCB_ROOT / "schemas" / "run.schema.json"
README = h.LCB_ROOT / "scripts" / "lib" / "README.md"
VERIFY = [h.PY, "-c", "from pathlib import Path; assert Path('value').read_text() == 'one'"]
PASSWORD = "p8-secret-password"
ASTRAL = "\U0001f600"  # one code point outside the BMP, two UTF-16 units
IDENTITY = {"GIT_AUTHOR_NAME": "LCB", "GIT_AUTHOR_EMAIL": "lcb@localhost",
            "GIT_COMMITTER_NAME": "LCB", "GIT_COMMITTER_EMAIL": "lcb@localhost"}
SENTENCES = [
    "Every command that reads a run checkpoint (`run status`, `run resume`, `run drive` and a resumed "
    "`project build`) checks its `state.json` against `schemas/run.schema.json` with "
    "`[scripts/lib/schema_check.py:first_failure]` before it acts on that state; a checkpoint that is not one strict "
    "JSON "
    "document in UTF-8, does not match, or names another run in `run_id` is exit 3 `invalid_run_state` with the JSON "
    "pointer of the first failure in `details.pointer`, and nothing is written.",
    "`[scripts/lib/schema_check.py:check_schema]` refuses a schema that uses any keyword outside "
    "`[scripts/lib/schema_check.py:KEYWORDS]` and `[scripts/lib/schema_check.py:ANNOTATIONS]` before it looks at "
    "a checkpoint: at load time that is exit 1 `run_schema_unsupported`, and `validate` reports the same code.",
    "`run start` refuses a plan whose first checkpoint would not read back (exit 2 `invalid_run_plan`), and "
    "`[scripts/lib/run.py:_save]` reads the exact text of every other checkpoint back as a reader would and refuses "
    "one that would not read back (exit 3 `unsavable_run_state`) before it writes any Git object, so lcb never "
    "publishes a checkpoint it would refuse to read.",
]

def _schema() -> dict[str, Any]:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def _git(repo: Path, *args: str, data: bytes | None = None, env: dict[str, str] | None = None) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], input=data, capture_output=True, check=True,
                          env={**h.clean_env(repo.parent / "home"), **(env or {})})
    return proc.stdout.decode().strip()


def _git_bytes(repo: Path, *args: str) -> bytes:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True,
                          env=h.clean_env(repo.parent / "home")).stdout


def _plant(repo: Path, data: bytes, *, name: str = "state.json") -> str:
    """Publish a journal commit whose tree holds `data` at `name`, with the current checkpoint's parents (none for a
    new journal)."""
    old = h.rev(repo, h.JOURNAL)
    blob = _git(repo, "hash-object", "-w", "--stdin", data=data)
    tree = _git(repo, "mktree", data=f"100644 blob {blob}\t{name}\n".encode())
    shas = _git(repo, "show", "-s", "--format=%P", old).split() if old else []
    parents = [arg for sha in shas for arg in ("-p", sha)]
    commit = _git(repo, "commit-tree", tree, *parents, "-m", "LCB run checkpoint", env=IDENTITY)
    _git(repo, "update-ref", h.JOURNAL, commit, old or "0" * len(commit))
    return commit


def _state(repo: Path, sha: str | None = None) -> dict[str, Any]:
    return json.loads(h.git(repo, "show", f"{sha or h.rev(repo, h.JOURNAL)}:state.json").stdout)


def _mutate(repo: Path, change: Callable[[dict[str, Any]], Any]) -> str:
    state = _state(repo)
    replaced = change(state)
    return _plant(repo, json.dumps(state if replaced is None else replaced).encode())


def _checkpoints(repo: Path) -> list[str]:
    """Every journal commit reachable from the journal ref, oldest first."""
    shas = _git(repo, "rev-list", "--reverse", h.JOURNAL).split()
    return [sha for sha in shas if _git(repo, "ls-tree", "--name-only", sha).split() == ["state.json"]]


def _index(repo: Path) -> tuple[bool, str | None]:
    """Whether the index git uses exists, and its SHA-256: read before any other snapshot calls git."""
    path = Path(_git(repo, "rev-parse", "--path-format=absolute", "--git-path", "index"))
    return (True, hashlib.sha256(path.read_bytes()).hexdigest()) if path.is_file() else (False, None)


def _written(repo: Path) -> tuple[Any, ...]:
    """What a command could write: the index (first, byte for byte), refs, HEAD, the work tree, `.lcb/` and the
    object store. `git status` runs without optional locks, so the snapshot itself never rewrites the index."""
    index = _index(repo)
    objects = repo / ".git" / "objects"
    lcb_dir = repo / ".lcb"
    return (
        index,
        _git(repo, "for-each-ref", "--format=%(refname) %(objectname)"),
        h.rev(repo, h.JOURNAL),
        _git(repo, "rev-parse", "HEAD"),
        _git(repo, "status", "--porcelain=v1", "--ignored", "--untracked-files=all", env={"GIT_OPTIONAL_LOCKS": "0"}),
        sorted((p.relative_to(lcb_dir).as_posix(), p.read_bytes()) for p in lcb_dir.rglob("*") if p.is_file())
        if lcb_dir.is_dir() else None,
        sorted(p.relative_to(objects).as_posix() for p in objects.rglob("*") if p.is_file()),
    )


def _refused(rc: int, out: dict[str, Any], repo: Path, commit: str, pointer: str, keyword: str | None) -> str:
    """The refusal's fixed parts; returns the problem after the reason's fixed prefix."""
    assert rc == 3, out
    assert (out["ok"], out["code"], out["exit_code"]) == (False, "invalid_run_state", 3), out
    details = out["details"]
    assert set(details) == {"run_id", "journal_ref", "journal_commit", "pointer", "keyword", "reason", "next"}, out
    assert (details["run_id"], details["journal_ref"], details["journal_commit"]) == ("default", h.JOURNAL, commit)
    assert (details["pointer"], details["keyword"]) == (pointer, keyword), details
    prefix = f"run default's checkpoint {commit} does not match schemas/run.schema.json: "
    assert details["reason"].startswith(prefix), details
    assert details["next"] == (
        f"stop and ask a human to check how {h.JOURNAL} changed (`git show {commit}:state.json` shows it); restore "
        f"a checkpoint lcb wrote with `git update-ref {h.JOURNAL} <commit> {commit}`, then run the lcb command again"
    )
    assert out["error"] == f"{details['reason']}. lcb wrote nothing. Next: {details['next']}."
    assert h.rev(repo, h.JOURNAL) == commit, "the journal is unchanged"
    return details["reason"][len(prefix):]


# Two runs to edit, made once per worker and copied for each case.


@pytest.fixture(scope="module")
def bases(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """`build`: a manual two-wave build run with `first` integrated and `second` claimed (plan order: `second`,
    `first`). `review`: an OpenCode review run just started (no host contacted)."""
    build = tmp_path_factory.mktemp("build")
    repo = h.make_repo(build)
    plan = {"goal": "Deliver two verified waves", "mode": "build", "budget": 2,
            "tasks": [{"id": "second", "depends_on": ["first"], "verify": VERIFY}, {"id": "first", "verify": VERIFY}]}
    (build / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    assert _main(repo, "run", "start", "--plan", str(build / "plan.json"))[0] == 0
    rc, out = _main(repo, "run", "resume", "--worker", "alice")
    assert rc == 0 and out["event"] == "claimed", out
    token = out["run"]["claim"]["token"]
    h.write(repo, "value", "one")
    h.git(repo, "add", "value")
    h.git(repo, "commit", "-q", "-m", "Wave", "-m", f"LCB-Wave: {token}")
    assert _main(repo, "verify", "--", *VERIFY)[0] == 0
    rc, out = _main(repo, "run", "resume", "--token", token)
    assert rc == 0 and out["event"] == "integrated", out
    rc, out = _main(repo, "run", "resume", "--worker", "alice")
    assert rc == 0 and out["event"] == "claimed" and out["run"]["claim"]["task"] == "second", out

    review = tmp_path_factory.mktemp("review")
    repo = h.make_repo(review, with_policy=h.review_policy())
    rc, out = _main(repo, "run", "start", "--plan", str(h.review_plan(review / "review.json", "http://127.0.0.1:9")))
    assert rc == 0 and out["event"] == "started", out
    return {"build": build, "review": review}


def _copy(bases: dict[str, Path], name: str, tmp_path: Path) -> Path:
    shutil.copytree(bases[name], tmp_path / name, symlinks=True)
    repo = tmp_path / name / "repo"
    h.git(repo, "status", "--porcelain")  # refresh the copied index once, so later reads do not rewrite it
    return repo


# Real journals still read back.


def _main(repo: Path, *args: str) -> tuple[int, dict[str, Any]]:
    """lcb in this process, with the environment `p0_helpers.clean_env` gives a subprocess: the shared runs and the
    replays make many calls."""
    import lcb

    out = io.StringIO()
    with mock.patch.dict(os.environ, h.clean_env(repo.parent / "home"), clear=True), \
            contextlib.redirect_stdout(out):
        code = lcb.main(["--repo", str(repo), *args])
    return code, json.loads(out.getvalue())


def _replay(repo: Path) -> list[str]:
    """Point the journal at each checkpoint lcb wrote, oldest first, and read it with `run status`."""
    schema = _schema()
    final = h.rev(repo, h.JOURNAL)
    checkpoints = _checkpoints(repo)
    for sha in checkpoints:
        jsonschema.validate(_state(repo, sha), schema)
        _git(repo, "update-ref", h.JOURNAL, sha)
        rc, out = _main(repo, "run", "status")
        assert rc in (0, 4) and "code" not in out, (sha, out)
        assert h.rev(repo, h.JOURNAL) == sha, "status never writes"
    _git(repo, "update-ref", h.JOURNAL, final)
    return checkpoints


def test_every_checkpoint_of_a_manual_build_run_reads_back(bases: dict[str, Path], tmp_path: Path) -> None:
    """The shared build run: started, `first` claimed, `first` integrated, `second` claimed."""
    repo = _copy(bases, "build", tmp_path)
    checkpoints = _replay(repo)
    assert len(checkpoints) == 4, checkpoints
    assert _state(repo, checkpoints[2])["completed"]["first"]["verification"]["passed"] is True


def test_every_checkpoint_of_an_opencode_review_run_reads_back(tmp_path: Path) -> None:
    with h.FakeOpenCode().running() as host:
        repo = h.make_repo(tmp_path, with_policy=h.review_policy())
        rc, out = h.lcb(repo, "run", "start", "--plan", str(h.review_plan(tmp_path / "review.json", host.url)))
        assert rc == 0, out
        rc, out = h.drive(repo, env={"OPENCODE_SERVER_PASSWORD": PASSWORD})
        assert rc == 0 and out["status"] == "accepted", out
    assert out["run"]["completed"]["only"]["attempts"][0]["text"] == "73"
    checkpoints = _replay(repo)
    assert len(checkpoints) >= 4, checkpoints


def test_a_resumed_project_build_refuses_an_edited_checkpoint(tmp_path: Path) -> None:
    """A records project from `project init` with a hosted-build checkpoint planted: `project build` reads it after
    its own preconditions and refuses before it builds, lands or contacts anything."""
    target, _ = h.make_project(tmp_path)
    state = copy.deepcopy(HOSTED_STATE)
    state["completed"]["persist"]["build_receipt"] = {**_RECEIPT, "revision": "zz"}
    commit = _plant(target, json.dumps(state).encode())
    before = _written(target)
    rc, out = h.project_cli(target, "build", "--server", "http://127.0.0.1:9")
    out.pop("_stderr")
    problem = _refused(rc, out, target, commit, "/completed/persist/build_receipt/revision", "pattern")
    assert problem == ("`/completed/persist/build_receipt/revision` does not match ^([0-9a-f]{40}|[0-9a-f]{64})$ "
                       "(pattern)")
    assert _written(target) == before


# One edit per keyword: exit 3 `invalid_run_state` at the value the keyword was applied to.


def _task(state: dict[str, Any], index: int) -> dict[str, Any]:
    return state["plan"]["tasks"][index]


KEYWORD_CASES: list[tuple[str, str, Callable[[dict[str, Any]], Any], str, str]] = [
    ("type", "build", lambda s: s.update(remaining_budget="1"), "/remaining_budget", "type"),
    ("type, a list", "build", lambda s: s["completed"]["first"]["verification"].update(tests_executed="3"),
     "/completed/first/verification/tests_executed", "type"),
    ("type, the top level", "build", lambda s: [], "", "type"),
    ("const", "build", lambda s: s["completed"]["first"]["verification"].update(passed=False),
     "/completed/first/verification/passed", "const"),
    ("enum", "build", lambda s: s["plan"].update(mode="deploy"), "/plan/mode", "enum"),
    ("pattern", "build", lambda s: s.update(branch="main"), "/branch", "pattern"),
    ("$ref", "build", lambda s: s.update(run_id="-x"), "/run_id", "pattern"),
    ("minLength", "build", lambda s: s["plan"].update(goal=""), "/plan/goal", "minLength"),
    ("maxLength", "review", lambda s: s["plan"]["opencode"].update(packet_variant="v" * 65),
     "/plan/opencode/packet_variant", "maxLength"),
    ("minimum", "build", lambda s: s.update(remaining_budget=-1), "/remaining_budget", "minimum"),
    ("maximum", "review", lambda s: s["plan"]["opencode"].update(max_attempts=21), "/plan/opencode/max_attempts",
     "maximum"),
    ("minItems", "build", lambda s: _task(s, 1).update(verify=[]), "/plan/tasks/1/verify", "minItems"),
    ("uniqueItems", "build", lambda s: _task(s, 0).update(depends_on=["first", "first"]),
     "/plan/tasks/0/depends_on", "uniqueItems"),
    ("required", "build", lambda s: s["plan"].__delitem__("goal"), "/plan", "required"),
    ("required, the top level", "build", lambda s: s.__delitem__("stop_reason"), "", "required"),
    ("properties", "build", lambda s: s["claim"].update(worker=""), "/claim/worker", "minLength"),
    ("additionalProperties: false", "build", lambda s: s.update(owner="x"), "", "additionalProperties"),
    ("additionalProperties: a schema", "build", lambda s: s["completed"]["first"].update(commit="zz"),
     "/completed/first/commit", "pattern"),
    ("propertyNames", "build", lambda s: s["completed"].update({"bad id": s["completed"].pop("first")}),
     "/completed", "pattern"),
    ("items", "build", lambda s: _task(s, 1)["verify"].append(7), "/plan/tasks/1/verify/3", "type"),
    ("prefixItems", "build", lambda s: _task(s, 1)["verify"].__setitem__(0, ""), "/plan/tasks/1/verify/0",
     "minLength"),
    ("allOf, if, then", "review", lambda s: _task(s, 0).__delitem__("prompt"), "/plan/tasks/0", "required"),
    ("allOf, if, else, not", "build", lambda s: _task(s, 1).update(prompt="x"), "/plan/tasks/1", "not"),
    ("anyOf", "build", lambda s: s.update(base_sha=5), "/base_sha", "anyOf"),
    ("anyOf, one form takes the type", "build", lambda s: s.update(base_sha="abc"), "/base_sha", "pattern"),
]


@pytest.mark.parametrize(("base", "change", "pointer", "keyword"), [c[1:] for c in KEYWORD_CASES],
                         ids=[c[0] for c in KEYWORD_CASES])
def test_an_edit_against_each_keyword_is_refused_at_its_pointer(
        bases: dict[str, Path], tmp_path: Path, base: str, change: Callable[[dict[str, Any]], Any], pointer: str,
        keyword: str) -> None:
    repo = _copy(bases, base, tmp_path)
    commit = _mutate(repo, change)
    before = _written(repo)
    rc, out = h.lcb(repo, "run", "status")
    out.pop("_stderr")
    _refused(rc, out, repo, commit, pointer, keyword)
    assert _written(repo) == before


def test_the_whole_message_names_the_value_and_the_repair(bases: dict[str, Path], tmp_path: Path) -> None:
    repo = _copy(bases, "build", tmp_path)
    commit = _mutate(repo, lambda s: s["plan"].update(goal=""))
    rc, out = h.lcb(repo, "run", "status")
    out.pop("_stderr")
    _refused(rc, out, repo, commit, "/plan/goal", "minLength")
    assert out["error"] == (
        f"run default's checkpoint {commit} does not match schemas/run.schema.json: `/plan/goal` is shorter than "
        f"the minimum length 1 (minLength). lcb wrote nothing. Next: stop and ask a human to check how {h.JOURNAL} "
        f"changed (`git show {commit}:state.json` shows it); restore a checkpoint lcb wrote with "
        f"`git update-ref {h.JOURNAL} <commit> {commit}`, then run the lcb command again."
    )


# What lcb writes, it reads.


def _variant_plan(tmp_path: Path, variant: str) -> Path:
    plan = {"goal": "Review", "mode": "review",
            "opencode": {"server": "http://127.0.0.1:9", "max_attempts": 1, "packet_only": True,
                         "packet_variant": variant},
            "tasks": [{"id": "only", "prompt": "Reply 73.", "verify": [h.PY, "-c", "pass"]}]}
    path = tmp_path / "variant.json"
    path.write_text(json.dumps(plan), encoding="utf-8")
    return path


@pytest.mark.parametrize(("variant", "started"), [
    (" " + "v" * 63, True), (" " + "v" * 64, False), (ASTRAL * 64, True), (ASTRAL * 65, False), ("v" * 64, True),
], ids=["64 with a leading space", "65 with a leading space", "64 outside the BMP", "65 outside the BMP", "64"])
def test_run_start_writes_only_a_checkpoint_run_status_reads(tmp_path: Path, variant: str, started: bool) -> None:
    """`packet_variant` is at most 64 code points as written (`maxLength`), not after `strip()`: `run start` then
    `run status`, back to back. A refused start writes nothing."""
    repo = h.make_repo(tmp_path, with_policy=h.review_policy())
    before = _written(repo)
    rc, out = h.lcb(repo, "run", "start", "--plan", str(_variant_plan(tmp_path, variant)))
    if started:
        assert rc == 0 and out["event"] == "started", out
        rc, out = h.lcb(repo, "run", "status")
        assert rc == 0 and out["run"]["plan"]["opencode"]["packet_variant"] == variant, out
        return
    assert rc == 2 and out["code"] == "invalid_run_plan", out
    assert _written(repo) == before
    rc, out = h.lcb(repo, "run", "status")
    assert rc == 2 and out["code"] == "run_not_found", out


INVALID = "invalid_run_state"
# A refusal on write names the reader's code, pointer, keyword and problem.
SAVE_CASES: list[tuple[str, Callable[[dict[str, Any]], Any], str, str, str | None, str]] = [
    ("a schema failure", lambda s: s["claim"].update(worker=" "), INVALID, "/claim/worker", "pattern",
     "`/claim/worker` does not match \\S (pattern)"),
    ("an infinite number", lambda s: s.update(remaining_budget=float("inf")), INVALID, "", None,
     "state.json holds Infinity, which is not JSON"),
    ("an integer beyond 64 bits", lambda s: s.update(remaining_budget=2**63), INVALID, "", None,
     "state.json holds an integer outside the signed 64-bit range"),
    ("a lone surrogate", lambda s: s["plan"].update(goal="x\ud800"), INVALID, "", None,
     "state.json is not UTF-8 text (byte "),
    ("another version", lambda s: s.update(schema_version="2.0"), "unsupported_run_version", "/schema_version", None,
     "`/schema_version` is not 1.0"),
    ("another run", lambda s: s.update(run_id="other"), INVALID, "/run_id", None,
     '`/run_id` names run "other", not "default"'),
    # Near misses of journal `default`'s id.
    ("another case", lambda s: s.update(run_id="Default"), INVALID, "/run_id", None,
     '`/run_id` names run "Default", not "default"'),
    ("a trailing newline", lambda s: s.update(run_id="default\n"), INVALID, "/run_id", None,
     '`/run_id` names run "default\\n", not "default"'),
    ("a trailing space", lambda s: s.update(run_id="default "), INVALID, "/run_id", "pattern",
     "`/run_id` does not match ^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$ (pattern)"),
    ("a look-alike letter", lambda s: s.update(run_id="d\u0435fault"), INVALID, "/run_id", "pattern",
     "`/run_id` does not match ^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$ (pattern)"),
]


@pytest.mark.parametrize(("change", "code", "pointer", "keyword", "problem"), [c[1:] for c in SAVE_CASES],
                         ids=[c[0] for c in SAVE_CASES])
def test_lcb_refuses_to_save_a_checkpoint_it_would_refuse_to_read(
        bases: dict[str, Path], tmp_path: Path, change: Callable[[dict[str, Any]], Any], code: str, pointer: str,
        keyword: str | None, problem: str) -> None:
    """`run._save` reads back the exact text it would write to journal `default`, with the reader's own check, before
    it writes a single object; the refusal names what `run status` would answer."""
    from lib import run
    from lib.git_ops import LcbError, forget_git_dirs

    repo = _copy(bases, "build", tmp_path)
    old = h.rev(repo, h.JOURNAL)
    state = _state(repo)
    change(state)
    before = _written(repo)
    forget_git_dirs()
    try:
        with pytest.raises(LcbError) as exc:
            run._save(repo, h.JOURNAL, old, state, "refs/heads/main", _git(repo, "rev-parse", "HEAD"))
    finally:
        forget_git_dirs()
    assert (exc.value.code, exc.value.exit_code) == ("unsavable_run_state", 3), exc.value
    assert exc.value.details == {"reader_code": code, "pointer": pointer, "keyword": keyword}
    prefix = f"lcb would save a run checkpoint that it would refuse to read ({code}): "
    suffix = "; it saved nothing. Next: stop and report this as an lcb defect."
    message = str(exc.value)
    assert message.startswith(prefix + problem) and message.endswith(suffix), message
    assert _written(repo) == before


def _reply_tokens(host: h.FakeOpenCode, tokens: str) -> None:
    """Make the fake server's assistant message carry `"tokens": <tokens>`, the JSON text as given."""
    def reply(self: Any, payload: Any) -> None:
        for item in payload["data"] if isinstance(payload.get("data"), list) else []:
            if item.get("type") == "assistant":
                item["tokens"] = "TOKENS"
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(payload).replace('"TOKENS"', tokens).encode())

    host.server.RequestHandlerClass.reply = reply  # type: ignore[attr-defined]


def _nested(levels: int) -> Any:
    value: Any = "leaf"
    for _ in range(levels):
        value = [value]
    return value


def _depth(value: Any) -> int:
    """How many arrays and objects are open at once at the deepest point of `value`."""
    if isinstance(value, (dict, list)):
        items = value.values() if isinstance(value, dict) else value
        return 1 + max((_depth(item) for item in items), default=0)
    return 0


def _review_drive(tmp_path: Path, tokens: str) -> tuple[Path, int, dict[str, Any]]:
    host = h.FakeOpenCode()
    _reply_tokens(host, tokens)
    with host.running():
        repo = h.make_repo(tmp_path, with_policy=h.review_policy())
        rc, out = h.lcb(repo, "run", "start", "--plan", str(h.review_plan(tmp_path / "review.json", host.url)))
        assert rc == 0, out
        rc, out = h.drive(repo, "--wait-seconds", "20")
        assert host.options["prompt_posts"] == 1, "the prompt reached the host"
    return repo, rc, out


def test_a_drive_blocks_an_unsavable_reply_where_it_is_read_and_stays_recoverable(tmp_path: Path) -> None:
    """OpenCode answers with `1e400` in `tokens`. `run drive` refuses the reply where it is read (a blocked attempt
    with `invalid_opencode_response` and an `error` naming Infinity), saves that checkpoint, publishes nothing from
    the defective reply, and the next `run status` reads the saved journal and stays stopped."""
    from lib import schema_check

    host = h.FakeOpenCode()
    _reply_tokens(host, '{"input": 1e400}')
    with host.running():
        repo = h.make_repo(tmp_path, with_policy=h.review_policy())
        rc, out = h.lcb(repo, "run", "start", "--plan",
                        str(h.review_plan(tmp_path / "review.json", host.url)))
        assert rc == 0 and out["event"] == "started", out
        rc, out = h.drive(repo, "--wait-seconds", "20")
        assert host.options["prompt_posts"] == 1, "the prompt reached the host"
    assert (rc, out.get("code")) == (4, None), out
    assert out["ok"] is False and out["status"] == "waiting_for_input", out
    assert out["reason"] == out["next"]["reason"] == out["run"]["stop_reason"] == "invalid_opencode_response", out
    assert out["next"]["action"] == "stop" and out["next"]["task"] == "only", out
    attempt = out["run"]["claim"]["attempts"][-1]
    assert attempt["status"] == "blocked" and attempt["reason"] == "invalid_opencode_response", attempt
    assert attempt["error"] == ("The OpenCode reply holds Infinity, which is not JSON, so the run journal cannot "
                                "save it; lcb neither saves nor verifies it."), attempt
    assert "tokens" not in attempt and "text" not in attempt and "reply_id" not in attempt, attempt
    assert out["run"]["completed"] == {} and out["run"]["integrated_sha"] == out["run"]["base_sha"], out
    for sha in _checkpoints(repo):
        data = _git_bytes(repo, "show", f"{sha}:state.json")
        # Every checkpoint is one strict portable JSON document: no `Infinity` number token can survive in one,
        # so nothing from the defective reply is saved; the word appears only in the blocked attempt's `error`.
        jsonschema.validate(schema_check.load_json(data), _schema())
    journal = h.rev(repo, h.JOURNAL)
    state = json.loads(h.git(repo, "show", f"{journal}:state.json").stdout)
    assert state == out["run"], "the journal holds exactly what the drive printed"
    rc, out = h.lcb(repo, "run", "status")
    assert rc == 4 and "code" not in out, out
    assert out["next"]["action"] == "stop" and out["reason"] == "invalid_opencode_response", out
    assert out["run"]["claim"]["attempts"][-1]["status"] == "blocked", out
    assert h.rev(repo, h.JOURNAL) == journal, "a stopped run is not written again"


# In a review drive the reply's `tokens` sit 5 levels down in the claim (root, `claim`, `attempts`, the attempt,
# `tokens`) and 6 once the task is completed (root, `completed`, `only`, `attempts`, the attempt, `tokens`), so a
# reply of at most 64 minus 6 = 58 nesting levels inside `tokens` fits every published position and one deeper
# fits none: the completed record is the limit lcb refuses at observation, before verification (TD-13 revision).
@pytest.mark.parametrize(("levels", "kept"), [(57, True), (58, True), (59, False)], ids=["63 levels", "64 levels",
                                                                                        "65 levels"])
def test_a_drive_saves_64_levels_and_both_int64_ends_and_refuses_65_at_observation(
        tmp_path: Path, levels: int, kept: bool) -> None:
    """The fake OpenCode's `tokens` hold nested arrays and the two ends of the signed 64-bit range. When the deepest
    published position (the completed attempt, 64 levels with the reply) fits, the drive is accepted and every
    checkpoint reads back with the values as sent; one level deeper lcb refuses the reply where it is read: a
    blocked attempt with `invalid_opencode_response` naming the depth, nothing saved or verified from it, and the
    next `run status`/`run drive` stays stopped without asking the host again."""
    from lib import schema_check

    tokens = {"meta": _nested(levels), "low": -(2**63), "high": 2**63 - 1}
    repo, rc, out = _review_drive(tmp_path, json.dumps(tokens))
    depths = [_depth(schema_check.load_json(_git_bytes(repo, "show", f"{sha}:state.json")))
              for sha in _checkpoints(repo)]
    if kept:
        assert rc == 0 and out["status"] == "accepted", out
        assert max(depths) <= 64, depths
        assert _state(repo)["completed"]["only"]["attempts"][-1]["tokens"] == tokens
        _replay(repo)
        return
    assert (rc, out.get("code")) == (4, None), out
    assert out["ok"] is False and out["status"] == "waiting_for_input", out
    assert out["reason"] == out["next"]["reason"] == out["run"]["stop_reason"] == "invalid_opencode_response", out
    assert out["next"]["action"] == "stop" and out["next"]["task"] == "only", out
    attempt = out["run"]["claim"]["attempts"][-1]
    assert attempt["status"] == "blocked" and attempt["reason"] == "invalid_opencode_response", attempt
    assert attempt["error"] == ("The OpenCode reply nests arrays and objects more than 64 deep, so the run journal "
                                "cannot save it; lcb neither saves nor verifies it."), attempt
    assert "tokens" not in attempt and "text" not in attempt and "reply_id" not in attempt, attempt
    assert out["run"]["completed"] == {} and out["run"]["integrated_sha"] == out["run"]["base_sha"], out
    assert max(depths) <= 64, depths
    for sha in _checkpoints(repo):
        data = _git_bytes(repo, "show", f"{sha}:state.json")
        jsonschema.validate(schema_check.load_json(data), _schema())
    journal = h.rev(repo, h.JOURNAL)
    state = json.loads(h.git(repo, "show", f"{journal}:state.json").stdout)
    assert state == out["run"], "the journal holds exactly what the drive printed"
    rc, out = h.lcb(repo, "run", "status")
    assert rc == 4 and "code" not in out, out
    assert out["next"]["action"] == "stop" and out["reason"] == "invalid_opencode_response", out
    assert out["run"]["claim"]["attempts"][-1]["status"] == "blocked", out
    assert h.rev(repo, h.JOURNAL) == journal, "a stopped run is not written again"


# A reply deep enough for the active claim (root, `claim`, `attempts`, the attempt: 64 levels) but not for the
# completed record (65) is refused at observation too: the deepest position lcb will publish decides.
def test_a_reply_that_fits_the_active_claim_but_not_the_completed_record_is_refused(tmp_path: Path) -> None:
    """`tokens` nested 59 levels sit at 64 in the active claim and 65 once completed; `run drive` refuses the reply
    where it is read (blocked, `invalid_opencode_response`, the depth problem), publishes nothing from it, and the
    journal stays readable and stopped."""
    from lib import schema_check

    tokens = {"meta": _nested(59)}
    repo, rc, out = _review_drive(tmp_path, json.dumps(tokens))
    assert (rc, out.get("code")) == (4, None), out
    assert out["reason"] == "invalid_opencode_response" and out["next"]["action"] == "stop", out
    attempt = out["run"]["claim"]["attempts"][-1]
    assert attempt["status"] == "blocked" and "tokens" not in attempt, attempt
    assert attempt["error"].startswith("The OpenCode reply nests arrays and objects more than 64 deep"), attempt
    for sha in _checkpoints(repo):
        assert _depth(schema_check.load_json(_git_bytes(repo, "show", f"{sha}:state.json"))) <= 64, sha
    rc, out = h.lcb(repo, "run", "status")
    assert rc == 4 and "code" not in out and out["next"]["action"] == "stop", out


@pytest.mark.parametrize("depth", [64, 65])
def test_a_checkpoint_nests_at_most_64_levels(bases: dict[str, Path], tmp_path: Path, depth: int) -> None:
    """The review run with a failed attempt claimed whose free-form `error` is nested arrays (the attempt sits 4
    levels down). The reader counts the levels itself, before parsing, so every Python gives this answer. Brackets
    and an escaped quote inside the attempt's `prompt`, which comes first, are text and count for nothing."""
    repo = _copy(bases, "review", tmp_path)
    state = _state(repo)
    attempt = {**_ATTEMPTS[0], "prompt": "[{" * 40 + '"\\', "error": _nested(depth - 4)}
    state["claim"] = {**REVIEW_STATE["claim"], "attempts": [attempt]}
    assert _depth(state) == depth
    commit = _plant(repo, json.dumps(state).encode())
    rc, out = h.lcb(repo, "run", "status")
    if depth == 64:
        jsonschema.validate(state, _schema())
        assert rc in (0, 4) and "code" not in out, out
        assert h.rev(repo, h.JOURNAL) == commit
        return
    out.pop("_stderr")
    assert _refused(rc, out, repo, commit, "", None) == "state.json nests arrays and objects more than 64 deep"


BUDGETS = [("700 digits", "9" * 700, False), ("2**63", str(2**63), False), ("2**63 - 1", str(2**63 - 1), True)]


@pytest.mark.parametrize("limit", ["640", "4300"])
@pytest.mark.parametrize(("literal", "kept"), [b[1:] for b in BUDGETS], ids=[b[0] for b in BUDGETS])
def test_a_checkpoint_integer_is_a_signed_64_bit_integer_under_any_digit_limit(
        tmp_path: Path, limit: str, literal: str, kept: bool) -> None:
    """`run start` then `run status`, under Python's smallest digit limit and its default: a budget outside the
    signed 64-bit range is refused before anything is written (by the argument reader when the limit is below its
    length, by the read-back otherwise); the largest one starts and reads back under both."""
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({**h.PLAN, "budget": "B"}).replace('"B"', literal), encoding="utf-8")
    repo = h.make_repo(tmp_path)
    before = _written(repo)
    with mock.patch.dict(os.environ, {"PYTHONINTMAXSTRDIGITS": limit}):
        rc, out = h.lcb(repo, "run", "start", "--plan", str(plan))
        if kept:
            assert rc == 0 and out["event"] == "started", out
            rc, out = h.lcb(repo, "run", "status")
            assert rc == 0 and out["run"]["remaining_budget"] == int(literal), out
            return
        assert rc == 2 and out["code"] == "invalid_run_plan", out
        if len(literal) <= int(limit):
            assert out["details"] == {"reader_code": INVALID, "pointer": "", "keyword": None}, out
            assert "state.json holds an integer outside the signed 64-bit range" in out["error"], out
        assert _written(repo) == before
        rc, out = h.lcb(repo, "run", "status")
        assert rc == 2 and out["code"] == "run_not_found", out


@pytest.mark.parametrize("limit", ["640", "4300"])
def test_a_long_integer_in_a_checkpoint_is_refused_the_same_under_any_digit_limit(
        bases: dict[str, Path], tmp_path: Path, limit: str) -> None:
    """The reader counts the digits itself: a 700-digit budget is the same refusal whatever Python's limit."""
    repo = _copy(bases, "build", tmp_path)
    commit = _plant(repo, json.dumps({**_state(repo), "remaining_budget": "B"}).replace('"B"', "9" * 700).encode())
    with mock.patch.dict(os.environ, {"PYTHONINTMAXSTRDIGITS": limit}):
        rc, out = h.lcb(repo, "run", "status")
    out.pop("_stderr")
    assert _refused(rc, out, repo, commit, "", None) == "state.json holds an integer outside the signed 64-bit range"


@pytest.mark.parametrize(("run_id", "shown"), [("other", '"other"'), ("Default", '"Default"'),
                                            ("default\n", '"default\\n"')],
                         ids=["another id", "another case", "a trailing newline"])
def test_a_checkpoint_of_another_run_is_refused(bases: dict[str, Path], tmp_path: Path, run_id: str,
                                                shown: str) -> None:
    """The comparison is exact; `default\\n` matches the id pattern (`$` matches before a final newline)."""
    repo = _copy(bases, "build", tmp_path)
    commit = _mutate(repo, lambda s: s.update(run_id=run_id))
    before = _written(repo)
    rc, out = h.lcb(repo, "run", "status")
    out.pop("_stderr")
    assert _refused(rc, out, repo, commit, "/run_id", None) == f'`/run_id` names run {shown}, not "default"'
    assert _written(repo) == before


def _reordered(state: dict[str, Any]) -> dict[str, Any]:
    """`branch` before `run_id` in the document, both wrong: the schema's order decides."""
    rest = {k: v for k, v in state.items() if k not in ("run_id", "branch")}
    return {"branch": "main", "run_id": "-x", **rest}


ORDER_CASES: list[tuple[str, Callable[[dict[str, Any]], Any], str]] = [
    ("two missing members", lambda s: [s["plan"].pop(k) for k in ("mode", "goal")] and None,
     '`/plan` lacks the required member "goal" (required)'),
    ("two members, in the schema's order", _reordered, "`/run_id` does not match ^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$ "
     "(pattern)"),
    ("two items", lambda s: [_task(s, i).update(verify=[]) for i in (1, 0)] and None,
     "`/plan/tasks/0/verify` has fewer items than the minimum 1 (minItems)"),
]


@pytest.mark.parametrize(("change", "problem"), [c[1:] for c in ORDER_CASES], ids=[c[0] for c in ORDER_CASES])
def test_the_first_of_two_failures_is_reported(bases: dict[str, Path], tmp_path: Path,
                                                change: Callable[[dict[str, Any]], Any], problem: str) -> None:
    repo = _copy(bases, "build", tmp_path)
    commit = _mutate(repo, change)
    rc, out = h.lcb(repo, "run", "status")
    out.pop("_stderr")
    assert _refused(rc, out, repo, commit, out["details"]["pointer"], out["details"]["keyword"]) == problem


# Bytes that are not one strict JSON document.


def _duplicate(state: dict[str, Any]) -> bytes:
    return json.dumps(state)[:-1].encode() + b', "claim": null}'


def _not_utf8(state: dict[str, Any]) -> bytes:
    return json.dumps(state).encode().replace(b'"Deliver', b'"\xffDeliver')


DECODE_CASES: list[tuple[str, Callable[[dict[str, Any]], bytes], str]] = [
    ("a repeated member", _duplicate, 'state.json repeats the member name "claim"'),
    ("NaN", lambda s: json.dumps({**s, "remaining_budget": float("nan")}).encode(),
     "state.json holds NaN, which is not JSON"),
    ("Infinity", lambda s: json.dumps({**s, "remaining_budget": float("-inf")}).encode(),
     "state.json holds -Infinity, which is not JSON"),
    ("a number beyond a double", lambda s: json.dumps({**s, "remaining_budget": "N"}).replace('"N"', "1e400").encode(),
     "state.json holds a number beyond the range of a double"),
    ("an integer beyond 64 bits", lambda s: json.dumps({**s, "remaining_budget": 2**63}).encode(),
     "state.json holds an integer outside the signed 64-bit range"),
    ("an integer below 64 bits", lambda s: json.dumps({**s, "remaining_budget": -(2**63) - 1}).encode(),
     "state.json holds an integer outside the signed 64-bit range"),
    ("a lone surrogate", lambda s: json.dumps({**s, "stop_reason": "x\ud800"}).encode(),
     "state.json holds a lone surrogate (U+D800), so it is not UTF-8 text"),
    ("deep nesting", lambda s: b"[" * 200_000 + b"]" * 200_000, "state.json nests arrays and objects more than 64 deep"),
]


@pytest.mark.parametrize(("build", "problem"), [c[1:] for c in DECODE_CASES], ids=[c[0] for c in DECODE_CASES])
def test_bytes_that_are_not_one_strict_json_document_are_refused(
        bases: dict[str, Path], tmp_path: Path, build: Callable[[dict[str, Any]], bytes], problem: str) -> None:
    repo = _copy(bases, "build", tmp_path)
    commit = _plant(repo, build(_state(repo)))
    before = _written(repo)
    rc, out = h.lcb(repo, "run", "status")
    out.pop("_stderr")
    assert _refused(rc, out, repo, commit, "", None) == problem
    assert _written(repo) == before


def test_bytes_that_are_not_utf8_are_refused_at_their_offset(bases: dict[str, Path], tmp_path: Path) -> None:
    repo = _copy(bases, "build", tmp_path)
    data = _not_utf8(_state(repo))
    offset = data.index(b"\xff")
    commit = _plant(repo, data)
    rc, out = h.lcb(repo, "run", "status")
    out.pop("_stderr")
    assert _refused(rc, out, repo, commit, "", None) == f"state.json is not UTF-8 text (byte {offset})"


@pytest.mark.parametrize("data", [b'{"schema_version": "1.0",', b"", b"{} {}", b"\xef\xbb\xbf{}"],
                         ids=["truncated", "empty", "two documents", "a byte order mark"])
def test_text_that_is_not_json_is_refused(bases: dict[str, Path], tmp_path: Path, data: bytes) -> None:
    repo = _copy(bases, "build", tmp_path)
    commit = _plant(repo, data)
    rc, out = h.lcb(repo, "run", "status")
    out.pop("_stderr")
    assert _refused(rc, out, repo, commit, "", None).startswith("state.json is not one JSON document (")


def test_a_checkpoint_without_state_json_is_refused(bases: dict[str, Path], tmp_path: Path) -> None:
    repo = _copy(bases, "build", tmp_path)
    commit = _plant(repo, json.dumps(_state(repo)).encode(), name="other.json")
    rc, out = h.lcb(repo, "run", "status")
    out.pop("_stderr")
    assert _refused(rc, out, repo, commit, "", None) == "the commit has no state.json"


# Nothing is written, whichever command reads the checkpoint.


def test_no_reader_writes_anything_on_a_refusal(bases: dict[str, Path], tmp_path: Path) -> None:
    """The build run made idle with `remaining_budget: -1`: without the check, `run resume --worker` would claim
    `second` and save a budget of -2."""
    repo = _copy(bases, "build", tmp_path)
    token = _state(repo)["claim"]["token"]
    commit = _mutate(repo, lambda s: s.update(claim=None, remaining_budget=-1))
    before = _written(repo)
    answers = []
    for args in (["run", "status"], ["run", "resume"], ["run", "resume", "--worker", "bob"],
                 ["run", "resume", "--token", token], ["run", "drive", "--wait-seconds", "1"]):
        rc, out = h.lcb(repo, *args)
        out.pop("_stderr")
        _refused(rc, out, repo, commit, "/remaining_budget", "minimum")
        answers.append(out)
        assert _written(repo) == before, args
    assert all(answer == answers[0] for answer in answers)


# What does not change.


def test_another_schema_version_is_still_unsupported_run_version(bases: dict[str, Path], tmp_path: Path) -> None:
    repo = _copy(bases, "build", tmp_path)
    commit = _mutate(repo, lambda s: s.update(schema_version="2.0", owner="a newer lcb"))
    rc, out = h.lcb(repo, "run", "status")
    assert rc == 3 and out["code"] == "unsupported_run_version", out
    assert out["error"] == "Unsupported run state version." and h.rev(repo, h.JOURNAL) == commit


def test_run_start_on_an_existing_run_is_still_run_exists(bases: dict[str, Path], tmp_path: Path) -> None:
    repo = _copy(bases, "build", tmp_path)
    commit = _mutate(repo, lambda s: s["plan"].update(goal=""))
    (tmp_path / "plan.json").write_text(json.dumps(h.PLAN), encoding="utf-8")
    rc, out = h.lcb(repo, "run", "start", "--plan", str(tmp_path / "plan.json"))
    assert rc == 3 and out["code"] == "run_exists", out
    assert h.rev(repo, h.JOURNAL) == commit


def test_json_white_space_around_the_document_still_reads(bases: dict[str, Path], tmp_path: Path) -> None:
    """RFC 8259 allows space, tab, line feed and carriage return before and after the value."""
    repo = _copy(bases, "build", tmp_path)
    commit = _plant(repo, b" \t\r\n" + json.dumps(_state(repo), indent=1).encode() + b"\n \t\r")
    rc, out = h.lcb(repo, "run", "status")
    assert rc == 0 and "code" not in out and out["run"]["claim"]["task"] == "second", out
    assert h.rev(repo, h.JOURNAL) == commit


def test_a_rewrite_the_schema_allows_still_reads(bases: dict[str, Path], tmp_path: Path) -> None:
    """The schema is the contract: a value it allows reads back, even one lcb would not write."""
    repo = _copy(bases, "review", tmp_path)
    commit = _mutate(repo, lambda s: s.update(stop_reason="anything", remaining_budget=7))
    rc, out = h.lcb(repo, "run", "status")
    assert rc == 0 and out["run"]["remaining_budget"] == 7, out
    assert h.rev(repo, h.JOURNAL) == commit


# The validator itself, in-process.


def _keywords(schema: Any) -> set[str]:
    found: set[str] = set()
    pending = [schema]
    while pending:
        node = pending.pop()
        if not isinstance(node, dict):
            continue
        for key, value in node.items():
            found.add(key)
            if key in ("properties", "$defs"):
                pending.extend(value.values())
            elif key in ("anyOf", "allOf", "prefixItems"):
                pending.extend(value)
            elif isinstance(value, dict):
                pending.append(value)
    return found


def test_the_validator_implements_exactly_the_keywords_the_schema_uses() -> None:
    from lib import schema_check

    assert schema_check.ANNOTATIONS == {"$schema", "$id", "$defs", "$comment", "title", "description"}
    assert schema_check.KEYWORDS == {
        "type", "const", "enum", "pattern", "minLength", "maxLength", "minimum", "maximum", "minItems",
        "uniqueItems", "required", "properties", "additionalProperties", "propertyNames", "items", "prefixItems",
        "anyOf", "allOf", "not", "if", "then", "else", "$ref",
    }
    assert _keywords(_schema()) - schema_check.ANNOTATIONS == schema_check.KEYWORDS
    schema_check.check_schema(_schema())


UNSUPPORTED = [
    ("format", "date-time"), ("patternProperties", {"^x": {}}), ("unevaluatedProperties", False),
    ("dependentRequired", {"a": ["b"]}), ("exclusiveMinimum", 0), ("$dynamicRef", "#meta"), ("default", None),
    ("contains", {"type": "string"}), ("multipleOf", 2),
]


@pytest.mark.parametrize(("keyword", "value"), UNSUPPORTED, ids=[k for k, _ in UNSUPPORTED])
def test_a_schema_with_another_keyword_is_refused_before_any_checkpoint(keyword: str, value: Any) -> None:
    from lib import schema_check

    schema = _schema()
    schema["$defs"]["proof"]["properties"]["verification"]["properties"]["finished_at"][keyword] = value
    location = f"#/$defs/proof/properties/verification/properties/finished_at/{keyword}"
    idle = {**BUILD_STATE, "completed": {}}  # never reaches the keyword
    with pytest.raises(schema_check.SchemaError) as exc:
        schema_check.first_failure(idle, schema)
    assert exc.value.location == location
    with pytest.raises(schema_check.SchemaError):
        schema_check.check_schema(schema)


@pytest.mark.parametrize(("where", "change"), [
    ("#/$defs/task/properties/id/$ref", lambda s: s["$defs"]["task"]["properties"]["id"].update({"$ref": "#/$defs/x"})),
    ("#/$defs/id/pattern", lambda s: s["$defs"]["id"].update(pattern="(")),
    ("#/$defs/plan/properties/goal/minLength", lambda s: s["$defs"]["plan"]["properties"]["goal"].update(minLength="1")),
    ("#/$defs/oid/type", lambda s: s["$defs"]["oid"].update(type="text")),
    ("#", lambda s: s.update({"$schema": "http://json-schema.org/draft-07/schema#"})),
], ids=["unresolved $ref", "bad pattern", "string minLength", "unknown type", "another dialect"])
def test_a_keyword_value_the_validator_cannot_use_is_refused(where: str, change: Callable[[dict], Any]) -> None:
    from lib import schema_check

    schema = _schema()
    change(schema)
    with pytest.raises(schema_check.SchemaError) as exc:
        schema_check.check_schema(schema)
    assert exc.value.location == where


REFS = ["#/$defs/plan/allOf/0", "#/$defs/plan/properties/goal", "#/$defs/id/", "#/$defs/nope", "#",
        "https://lcb.local/schemas/run.schema.json#/$defs/id", "run.schema.json#/$defs/id", "#/$defs/i~1d"]


@pytest.mark.parametrize("ref", REFS)
def test_only_a_ref_to_a_named_definition_is_accepted(ref: str) -> None:
    from lib import schema_check

    schema = _schema()
    schema["properties"]["run_id"]["$ref"] = ref
    with pytest.raises(schema_check.SchemaError) as exc:
        schema_check.check_schema(schema)
    assert exc.value.location == "#/properties/run_id/$ref"


def test_a_ref_cycle_that_stays_on_one_value_is_refused() -> None:
    """`digest` -> `token` -> `digest` without moving into a member or an item; `digest` comes first in `$defs`."""
    from lib import schema_check

    schema = _schema()
    schema["$defs"]["token"] = {"allOf": [{"$ref": "#/$defs/digest"}]}
    schema["$defs"]["digest"] = {"anyOf": [{"type": "null"}, {"not": {"$ref": "#/$defs/token"}}]}
    with pytest.raises(schema_check.SchemaError) as exc:
        schema_check.check_schema(schema)
    assert exc.value.location == "#/$defs/digest"
    recursive = _schema()  # a ref back to itself under a member moves on, so it ends
    recursive["$defs"]["attempt"]["properties"]["verification"] = {"$ref": "#/$defs/attempt"}
    schema_check.check_schema(recursive)


def test_validate_reports_an_unsupported_keyword(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path)
    h.write(repo, "plugin.json", (h.LCB_ROOT / "plugin.json").read_text(encoding="utf-8"))
    h.write(repo, "schemas/run.schema.json", SCHEMA_PATH.read_text(encoding="utf-8"))
    rc, out = h.lcb(repo, "validate")
    assert rc == 0 and out["errors"] == [], out
    schema = _schema()
    schema["$defs"]["attempt"]["properties"]["tokens"]["format"] = "json"
    h.write(repo, "schemas/run.schema.json", json.dumps(schema, indent=2))
    rc, out = h.lcb(repo, "validate")
    assert rc == 3 and out["ok"] is False, out
    location = "#/$defs/attempt/properties/tokens/format"
    assert out["errors"] == [{
        "code": "run_schema_unsupported", "path": "schemas/run.schema.json", "location": location,
        "message": f"schemas/run.schema.json: {location} is the keyword 'format', which lcb's validator does not "
                   "implement",
    }], out["errors"]


def _lcb_copy(tmp_path: Path, schema: dict[str, Any] | None) -> Path:
    """lcb's `scripts/` and `schemas/` side by side, as in every bundle `pack` builds."""
    root = tmp_path / "lcb-copy"
    shutil.copytree(h.LCB_ROOT / "scripts", root / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
    (root / "schemas").mkdir()
    if schema is not None:
        (root / "schemas" / "run.schema.json").write_text(json.dumps(schema), encoding="utf-8")
    return root / "scripts" / "lcb.py"


@pytest.mark.parametrize("case", ["unchanged", "format", "missing"])
def test_lcb_reads_the_schema_next_to_its_scripts_and_refuses_one_it_cannot_use(
        bases: dict[str, Path], tmp_path: Path, case: str) -> None:
    repo = _copy(bases, "build", tmp_path)
    schema: dict[str, Any] | None = _schema()
    if case == "format":
        assert schema is not None
        schema["properties"]["branch"]["format"] = "uri-reference"
    elif case == "missing":
        schema = None
    script = _lcb_copy(tmp_path, schema)
    before = _written(repo)
    proc = subprocess.run([h.PY, str(script), "--repo", str(repo), "run", "status"], cwd=repo,
                          env=h.clean_env(repo.parent / "home"), capture_output=True, text=True, check=False)
    out = json.loads(proc.stdout)
    if case == "unchanged":
        assert proc.returncode == 0 and out["run"]["claim"]["task"] == "second", out
        return
    assert proc.returncode == 1 and out["code"] == "run_schema_unsupported", out
    assert str(script.parents[1] / "schemas" / "run.schema.json") in out["error"], out
    assert _written(repo) == before


BUILD_STATE: dict[str, Any] = {
    "schema_version": "1.0", "run_id": "default", "branch": "refs/heads/main",
    "base_sha": "a" * 40, "integrated_sha": "b" * 40,
    "plan": {"goal": "Deliver two verified waves", "mode": "build", "budget": 2, "tasks": [
        {"id": "second", "depends_on": ["first"], "verify": ["python3", "-m", "pytest"]},
        {"id": "first", "depends_on": [], "verify": ["python3", "-m", "pytest", "tests/test_app.py"]}]},
    "plan_version": "c" * 64, "policy_version": None, "remaining_budget": 0,
    "claim": {"task": "second", "worker": "alice", "token": "d" * 32, "prior_receipt": "e" * 64},
    "completed": {"first": {
        "commit": "b" * 40, "tree_hash": "f" * 40, "receipt_sha256": "e" * 64, "worker": "alice", "token": "1" * 32,
        "verification": {"cmd": ["python3", "-m", "pytest", "tests/test_app.py"], "passed": True,
                         "tests_executed": 3, "finished_at": "2026-12-06T00:00:00+00:00"}}},
    "stop_reason": None,
}
_ATTEMPTS = [
    {"status": "failed", "session": "ses_1", "message": "msg_1", "prompt": "p", "reason": "session_failed",
     "error": {"name": "UnknownError"}, "last_wait": "wait_timeout"},
    {"status": "answered", "session": "ses_2", "message": "msg_2", "prompt": "p", "text": "{}", "reply_id": "r",
     "tokens": {"input": 1, "output": 2}, "verification": {"passed": True}},
]
_RECEIPT = {"revision": "9" * 40, "public": {"tests": 3}, "observation": {"status": "accepted"}}
HOSTED_STATE: dict[str, Any] = {
    **BUILD_STATE,
    "plan": {"goal": "Build the records CLI", "mode": "build", "budget": 2,
             "opencode": {"server": "http://127.0.0.1:8080", "max_attempts": 3},
             "tasks": [{"id": "persist", "depends_on": [], "verify": ["python3", "-m", "unittest"], "prompt": "Do."},
                       {"id": "validate", "depends_on": ["persist"], "verify": ["python3"], "prompt": "Then."}]},
    "baseline_evidence": {"sha": "8" * 64, "public": {"tests": 0}, "first_failure": "persist_sorted",
                          "reason": "behavior_mismatch"},
    "claim": {"task": "validate", "worker": "opencode", "token": "2" * 32, "prior_receipt": None,
              "attempts": _ATTEMPTS, "candidate": _RECEIPT},
    "completed": {"persist": {**BUILD_STATE["completed"]["first"], "attempts": _ATTEMPTS[1:], "build_receipt": _RECEIPT}},
    "stop_reason": "host_budget_exhausted",
}
REVIEW_STATE: dict[str, Any] = {
    **BUILD_STATE,
    "plan": {"goal": "Review", "mode": "review", "budget": 1,
             "opencode": {"server": "http://127.0.0.1:9", "max_attempts": 1, "packet_only": True,
                          "packet_variant": "v1"},
             "tasks": [{"id": "only", "depends_on": [], "verify": ["python3", "-c", "pass"], "prompt": "Reply 73."}]},
    "claim": {"task": "only", "worker": "opencode", "token": "3" * 32, "prior_receipt": None,
              "attempts": [{"status": "pending", "session": "s", "message": "m", "prompt": "p"}]},
    "completed": {},
}


def _pointer(path: Any) -> str:
    return "".join("/" + str(part).replace("~", "~0").replace("/", "~1") for part in path)


def _nodes(value: Any, path: tuple[Any, ...] = ()) -> Iterator[tuple[tuple[Any, ...], Any]]:
    yield path, value
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _nodes(item, (*path, key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _nodes(item, (*path, index))


def _replace(state: dict[str, Any], path: tuple[Any, ...], new: Any) -> Any:
    if not path:
        return new
    doc = copy.deepcopy(state)
    node = doc
    for part in path[:-1]:
        node = node[part]
    if new is _DELETE:
        del node[path[-1]]
    else:
        node[path[-1]] = new
    return doc


_DELETE = object()


def _variants(value: Any) -> Iterator[Any]:
    """Edits of one value, chosen by its JSON type, that reach every assertion keyword the schema uses."""
    yield "x" if value is None else None
    if isinstance(value, bool):
        yield 0
    elif isinstance(value, int | float):
        yield from (-1, 21, 1.5, 2.0, True)
    elif isinstance(value, str):
        yield from ("", "v" * 65, ASTRAL * 65, 0)
    elif isinstance(value, list):
        yield from ([], {})
        if value:
            yield from ([*value, copy.deepcopy(value[-1])], [*value, 7])
    elif isinstance(value, dict):
        yield from ({}, [], {**value, "prompt": "x"})
        if value:
            yield {**value, "bad id": next(iter(value.values()))}


def _corpus() -> Iterator[Any]:
    for base in (BUILD_STATE, HOSTED_STATE, REVIEW_STATE):
        yield base
        for path, value in list(_nodes(base)):
            for new in _variants(value):
                yield _replace(base, path, new)
            if path and isinstance(path[-1], str):
                yield _replace(base, path, _DELETE)


def _all_errors(errors: list[Any]) -> Iterator[Any]:
    for error in errors:
        yield error
        yield from _all_errors(list(error.context or ()))


ASSERTIONS = {"type", "const", "enum", "pattern", "minLength", "maxLength", "minimum", "maximum", "minItems",
              "uniqueItems", "required", "additionalProperties", "anyOf", "not"}


def test_the_validator_agrees_with_jsonschema_on_a_corpus() -> None:
    """Valid exactly when `jsonschema` finds no error. Each failure is one `jsonschema` reports (at the top level or
    inside an `anyOf`), with the same instance location and keyword; when `jsonschema`'s first error is not an
    `anyOf`, it is that error, and for `required` it names the same member. Every assertion keyword fails at least
    once."""
    from lib import schema_check

    schema = _schema()
    validator = jsonschema.Draft202012Validator(schema)
    for base in (BUILD_STATE, HOSTED_STATE, REVIEW_STATE):
        jsonschema.validate(base, schema)
    valid = invalid = 0
    failed: set[str] = set()
    for doc in _corpus():
        failure = schema_check.first_failure(doc, schema)
        errors = list(validator.iter_errors(doc))
        assert (failure is None) == (not errors), (doc, failure, [e.message for e in errors])
        if failure is None:
            valid += 1
            continue
        invalid += 1
        failed.add(failure[1])
        reported = {(_pointer(e.absolute_path), e.validator) for e in _all_errors(errors)}
        assert failure[:2] in reported, (failure, sorted(reported))
        first = errors[0]
        if first.validator != "anyOf":
            assert failure[:2] == (_pointer(first.absolute_path), first.validator), (failure, first.message)
            if first.validator == "required":
                assert failure[2] == f"lacks the required member {json.dumps(first.message.split(chr(39))[1])}"
    assert failed == ASSERTIONS, sorted(failed)
    assert valid >= 100 and invalid >= 700, (valid, invalid)


# The docs.


@pytest.mark.parametrize("sentence", SENTENCES, ids=["the check", "the keywords", "the writes"])
def test_the_sentence_is_in_the_readme(sentence: str) -> None:
    assert sentence in README.read_text(encoding="utf-8")


def test_every_reference_in_the_sentences_resolves() -> None:
    refs = sorted({part.split("]")[0] for sentence in SENTENCES for part in sentence.split("[")[1:]})
    assert refs == ["scripts/lib/run.py:_save", "scripts/lib/schema_check.py:ANNOTATIONS",
                    "scripts/lib/schema_check.py:KEYWORDS", "scripts/lib/schema_check.py:check_schema",
                    "scripts/lib/schema_check.py:first_failure"]
    proc = subprocess.run([h.PY, str(h.LCB), "--repo", str(h.LCB_ROOT), "ground", "--no-tsc", "--citations", *refs],
                          cwd=h.LCB_ROOT, env=h.clean_env(Path(h.LCB_ROOT) / ".no-home"), capture_output=True,
                          text=True, timeout=300, check=False)
    out = json.loads(proc.stdout)
    assert proc.returncode == 0 and out["ok"] is True and all(c["exists"] for c in out["citations"]), out
