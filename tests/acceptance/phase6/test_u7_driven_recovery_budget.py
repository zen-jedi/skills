"""TD-28 residual: a driven run's recovery budget through `run resume`, and the manual control.

An ordinary `run resume` over a driven plan (the recovery path after a coordinator interruption, with or
without a token) starts the trusted host verification under the same positive `DEFAULT_VERIFY_SECONDS`
wall budget `run drive` uses, including when the CLI resume carries no budget override (there is no
`run resume --verify-seconds`; none is added). A manual plan keeps the ordinary in-process semantics: the
unbounded `run_verification` path runs, never the bounded trusted child. The budget is chosen at
integration time from the persisted plan, never stored in the checkpoint and never read from a
change-controlled field. Everything runs through the public integration path (`run start` / `run drive` /
`run resume` / `verify`) with benign verifiers only, reusing the existing fake-worker and fake-OpenCode
fixtures.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import p6_helpers as h
import pytest

import lcb
from lib import host_verify, run, verify_budget
from lib.git_ops import EXIT_STOP_FOR_HUMAN, LcbError

WORKER_BODY = (
    "import os, subprocess, sys\n"
    "sys.stdin.read()\n"
    "from pathlib import Path\n"
    "Path('value').write_text('one')\n"
    "subprocess.run(['git', 'add', '-A'], check=True)\n"
    "subprocess.run(['git', 'commit', '-qm', 'w\\n\\nLCB-Wave: ' + os.environ['LCB_WAVE_TOKEN']], check=True)\n"
)
VERIFY = [h.PY, "-c", "from pathlib import Path; assert Path('value').read_text() == 'one'"]


def _bwrap_works() -> bool:
    import shutil
    import subprocess

    found = shutil.which("bwrap")
    return found is not None and subprocess.run(
        [found, "--unshare-all", "--ro-bind", "/", "/", "/bin/true"], capture_output=True, check=False
    ).returncode == 0


def _driven_repo(tmp_path: Path) -> Path:
    """A started driver-plan run (the driven protocol whose waves integrate through `run resume`'s own
    trusted verification) with a benign verifier and a fake CLI worker on PATH."""
    repo = h.make_repo(tmp_path, with_policy=h.review_policy())
    plan = {"goal": "g", "mode": "build",
            "driver": {"kind": "claude-cli", "command": ["claude"], "max_attempts": 2},
            "tasks": [{"id": "w1", "prompt": "p", "verify": VERIFY}]}
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan), encoding="utf-8")
    rc, out = h.lcb(repo, "run", "start", "--plan", str(path))
    assert rc == 0 and out["event"] == "started", out
    bins = tmp_path / "bins"
    bins.mkdir(exist_ok=True)
    worker = bins / "claude"
    worker.write_text(f"#!{h.PY}\n{WORKER_BODY}", encoding="utf-8")
    worker.chmod(0o755)
    return repo, bins


def _resume_namespace(repo: Path, token: str | None) -> SimpleNamespace:
    """The namespace the stock `run resume` handler builds: no `verify_seconds` attribute at all."""
    return SimpleNamespace(repo=repo, id="default", operation="resume", worker=None, token=token)


def _budget_spy(seen: list[float]):
    """Wrap `host_verify.driven_host_verification`, recording the budget each trusted verification was
    given and raising the same typed `verification_timeout` a verifier past that budget raises (the
    benign timeout control: nothing adversarial, nothing integrated, no receipt written)."""

    def wrapper(root, cmd, **kwargs):
        seen.append(kwargs["budget"])
        raise LcbError(
            f"lcb's own verification of this wave ran longer than the coordinator's budget "
            f"({kwargs['budget']} s) and was stopped; nothing was integrated and no receipt was written.",
            EXIT_STOP_FOR_HUMAN, code="verification_timeout",
            details={"timeout": host_verify.timeout_diagnostic(cmd, "", kwargs["budget"])},
        )

    return mock.patch.object(host_verify, "driven_host_verification", wrapper)


def _drive(repo: Path, bins: Path, *extra: str,
           monkeypatch: pytest.MonkeyPatch | None = None) -> dict:
    env = {**os.environ, "PATH": f"{bins}:{os.environ['PATH']}"}
    # The verifier below sleeps only inside lcb's isolated trusted namespace, where the allowlisted
    # environment sets PYTEST_ADDOPTS empty; drop any ambient PYTEST_ADDOPTS from this fixture's own
    # drive environment (the in-process os.environ via monkeypatch, and the subprocess copy) so the
    # ordinary first wave check cannot see that empty value and sleep too. The isolated trusted second
    # verifier still supplies its real allowlisted empty value.
    env.pop("PYTEST_ADDOPTS", None)
    if monkeypatch is not None:
        monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    old_path = os.environ["PATH"]
    os.environ["PATH"] = env["PATH"]
    import contextlib
    import io

    try:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = lcb.main(["--repo", str(repo), "run", "drive", "--wait-seconds", "60", *extra])
        out = json.loads(buf.getvalue())
    finally:
        os.environ["PATH"] = old_path
    out["_rc"] = code
    return out


@pytest.mark.skipif(not _bwrap_works(), reason="the trusted verifier runs in lcb's Bubblewrap namespace")
def test_an_interrupted_driven_run_resumes_under_the_default_budget_for_real(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """End to end with the real supervised trusted child (needs namespaces): a verifier that sleeps only
    inside lcb's isolated namespace cuts the drive at its supplied budget; the ordinary `run resume` after
    it — with and without the token, no budget override — recovers under `DEFAULT_VERIFY_SECONDS`."""
    sleeping = [h.PY, "-c",
                "import os, time\n"
                "if os.environ.get('PYTEST_ADDOPTS') == '':\n"
                "    time.sleep(120)\n"
                "from pathlib import Path; assert Path('value').read_text() == 'one'\n"]
    # No committed policy: the wave check runs the verifier with lcb's own environment (PYTEST_ADDOPTS
    # unset under pytest, as in the frozen unit pin), so it passes quickly and only the second, trusted
    # child — inside lcb's isolated namespace, where the allowlisted environment sets PYTEST_ADDOPTS
    # empty — sleeps and cuts the drive, leaving the wave open at `integrate` for the resume below.
    repo = h.make_repo(tmp_path / "real")
    plan = {"goal": "g", "mode": "build",
            "driver": {"kind": "claude-cli", "command": ["claude"], "max_attempts": 2},
            "tasks": [{"id": "w1", "prompt": "p", "verify": sleeping}]}
    plan_path = tmp_path / "plan-real.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    rc, out = h.lcb(repo, "run", "start", "--plan", str(plan_path))
    assert rc == 0 and out["event"] == "started", out
    bins = tmp_path / "bins-real"
    bins.mkdir(exist_ok=True)
    worker = bins / "claude"
    worker.write_text(f"#!{h.PY}\n{WORKER_BODY}", encoding="utf-8")
    worker.chmod(0o755)
    # 30 s headroom for the first, ordinary wave check (its own `lcb.py verify` CLI cost alone
    # can exceed 3 s under load — see PR46 evidence); the second, trusted child's genuine
    # 120 s sleep then cuts the drive at the budget it supplied: the typed
    # `verification_timeout` envelope, never a passing receipt.
    out = _drive(repo, bins, "--verify-seconds", "30", monkeypatch=monkeypatch)
    assert out["_rc"] == 4 and out.get("code") == "verification_timeout", out
    token = run.transition(SimpleNamespace(repo=repo, id="default",
                                           operation="status"))["run"]["claim"]["token"]
    before = h.rev(repo, h.JOURNAL)
    seen: list[float] = []
    for given in (None, token):
        with _budget_spy(seen):
            with pytest.raises(LcbError) as exc:
                run.transition(_resume_namespace(repo, given))
        assert exc.value.code == "verification_timeout", exc.value
        assert seen[-1] == verify_budget.DEFAULT_VERIFY_SECONDS, seen
        assert h.rev(repo, h.JOURNAL) == before, "nothing integrated, the wave stays open"


def test_an_interrupted_driven_run_resumes_under_the_default_budget(tmp_path: Path) -> None:
    """The recovery contract at the one seam the coordinator and the resume share
    (`host_verify.driven_host_verification`): the drive is cut by its own trusted verification at the
    budget it supplied (a real coordinator interruption: the wave stays open at `integrate`), and the
    ordinary `run resume` after it — with and without the token, no budget override — starts the trusted
    verification under `DEFAULT_VERIFY_SECONDS`, the same positive default `run drive` uses, each raising
    the typed `verification_timeout` (an attempt diagnostic, never a passing receipt), with nothing
    integrated, the journal unchanged and the unbounded in-process path never taken."""
    repo, bins = _driven_repo(tmp_path)
    seen: list[float] = []
    with _budget_spy(seen):
        out = _drive(repo, bins, "--verify-seconds", "30")
    assert out["_rc"] == 4 and out.get("code") == "verification_timeout", out
    status = run.transition(SimpleNamespace(repo=repo, id="default", operation="status"))
    token = status["run"]["claim"]["token"]
    before = h.rev(repo, h.JOURNAL)
    assert status["next"]["action"] == "integrate" and status["run"]["completed"] == {}, status

    for given in (None, token):  # with and without the token: both are ordinary recovery
        with _budget_spy(seen):
            with pytest.raises(LcbError) as exc:
                run.transition(_resume_namespace(repo, given))
        assert exc.value.code == "verification_timeout", exc.value
        assert seen[-1] == verify_budget.DEFAULT_VERIFY_SECONDS, seen
        assert h.rev(repo, h.JOURNAL) == before, "nothing integrated, the wave stays open"
    # The unbounded in-process path never runs for a driven plan.
    with mock.patch.object(run, "run_verification",
                           side_effect=AssertionError("a driven recovery must use the bounded child")):
        with _budget_spy(seen):
            with pytest.raises(LcbError) as exc:
                run.transition(_resume_namespace(repo, token))
    assert exc.value.code == "verification_timeout", exc.value


def test_a_supplied_budget_still_wins_for_a_driven_recovery(tmp_path: Path) -> None:
    """The coordinator's own resume (which always passes `verify_seconds`) keeps its validated limit."""
    repo, bins = _driven_repo(tmp_path)
    seen: list[float] = []
    with _budget_spy(seen):
        out = _drive(repo, bins, "--verify-seconds", "30")
    assert out["_rc"] == 4 and out.get("code") == "verification_timeout", out
    token = run.transition(SimpleNamespace(repo=repo, id="default",
                                           operation="status"))["run"]["claim"]["token"]
    before = h.rev(repo, h.JOURNAL)
    args = SimpleNamespace(repo=repo, id="default", operation="resume", worker=None, token=token,
                           verify_seconds=7)
    with _budget_spy(seen):
        with pytest.raises(LcbError) as exc:
            run.transition(args)
    assert exc.value.code == "verification_timeout", exc.value
    assert seen == [30.0, 7.0], seen
    assert h.rev(repo, h.JOURNAL) == before


def test_a_manual_plan_keeps_the_unbounded_in_process_verification(tmp_path: Path,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    """Positive control: a manual build plan's `run resume` (no driver, no opencode host) never enters the
    bounded trusted-child path; the ordinary in-process `run_verification` runs and integrates the wave."""
    repo = h.make_repo(tmp_path, with_policy=h.review_policy())
    verify = [h.PY, "-c", "assert True"]
    plan = {"goal": "g", "mode": "build", "tasks": [{"id": "w1", "verify": verify}]}
    path = tmp_path / "manual.json"
    path.write_text(json.dumps(plan), encoding="utf-8")
    rc, out = h.lcb(repo, "run", "start", "--plan", str(path))
    assert rc == 0 and out["event"] == "started", out

    claimed = run.transition(SimpleNamespace(repo=repo, id="default", operation="resume",
                                             worker="human", token=None))
    token = claimed["run"]["claim"]["token"]
    h.write(repo, "note.txt", "wave\n")
    h.git(repo, "add", "-A")
    h.git(repo, "commit", "-qm", "wave\n\nLCB-Wave: " + token)
    # The manual protocol's own benign `verify` writes the worktree receipt that says when to try.
    rc, vout = h.lcb(repo, "verify", "--", *verify)
    assert rc == 0 and vout["passed"] is True, vout
    before = run.transition(SimpleNamespace(repo=repo, id="default", operation="status"))
    assert before["next"]["action"] == "integrate", before

    seen: list[tuple] = []

    def manual_verification(root, cmd, **kwargs):
        seen.append((cmd, kwargs.get("isolated")))
        return run._receipt(root)[0], False  # the receipt the manual `verify` just wrote, read in-process

    never = mock.Mock(side_effect=AssertionError("a manual resume must not use the bounded trusted child"))
    monkeypatch.setattr(run, "run_verification", manual_verification)
    monkeypatch.setattr("lib.host_verify.driven_host_verification", never)
    result = run.transition(_resume_namespace(repo, token))
    assert result["event"] == "integrated" and result["status"] == "accepted", result
    assert result["host_receipt"]["passed"] is True
    assert seen and seen[0] == (verify, True)  # isolated, in-process, unbounded
    never.assert_not_called()


def test_the_budget_is_chosen_from_the_persisted_plan() -> None:
    """`_resume_budget` reads the plan the journal already stores (the same fact that picks the driven
    protocol), so no checkpoint field gains authority; a driven plan without the attribute still gets the
    default, a manual plan and a namespace-less call keep the unbounded run, and a supplied budget always
    wins."""
    driven = {"driver": {"kind": "claude-cli", "command": ["claude"], "max_attempts": 2}, "mode": "build"}
    opencode = {"opencode": {"server": "http://127.0.0.1:9"}, "mode": "review"}
    manual = {"mode": "review"}
    no_attribute = SimpleNamespace(repo=None, id="x", operation="resume", worker=None, token=None)
    assert run._resume_budget(no_attribute, driven) == verify_budget.DEFAULT_VERIFY_SECONDS
    assert run._resume_budget(no_attribute, opencode) == verify_budget.DEFAULT_VERIFY_SECONDS
    assert run._resume_budget(no_attribute, manual) is None
    assert run._resume_budget(None, driven) is None  # no namespace at all: never a budget
    override = SimpleNamespace(repo=None, id="x", operation="resume", worker=None, token=None, verify_seconds=7)
    assert run._resume_budget(override, driven) == 7
    assert run._resume_budget(override, manual) == 7
