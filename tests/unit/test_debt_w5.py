"""Unit tests for the debt-w5 wave: one focused test per `docs/FOLLOWUPS.md` item fixed here."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from conftest import init_git_repo, run_lcb  # noqa: F401  (fixture)

# --- FOLLOWUPS 2026-12-01 P0.U6: the approval hint for a stop whose base_ref is not HEAD ------------------------


def test_approval_hint_for_a_non_head_based_stop_names_scope_release(tmp_path: Path, run_lcb) -> None:  # noqa: F811
    """A stopped scope created with `--base-ref X` (X not HEAD) cannot be lifted by `triage --approval`: the
    message must tell the human to release it with `scope release --approval` and sign a fresh request at
    HEAD, not to "omit --base-ref" (which would then fail the stopped-scope request check)."""
    repo = init_git_repo(
        tmp_path / "repo",
        files={
            "src/app.py": "def run():\n    return 1\n",
            ".lcb-policy.json": json.dumps(
                {"schema_version": "1.0", "verify_commands": [["python3", "-m", "pytest", "-q"]],
                 "ci_commands": [["python3", "-m", "pytest", "-q"]], "protected_paths": [],
                 "locked_tests": [], "approvers": []},
            ) + "\n",
        },
    )
    # A second commit gives a base_ref that is not HEAD.
    (repo / "src" / "app.py").write_text("def run():\n    return 2\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=T", "-c", "user.email=t@example.invalid",
                    "commit", "-q", "-m", "second"], check=True, capture_output=True)
    # A stop_for_human scope based on the older commit (base_ref = HEAD~1).
    stopped = run_lcb("--repo", str(repo), "triage", "--targets", "src/app.py", "--base-ref", "HEAD~1",
                      "--verification-cmd", "python3 -m pytest -q", "--allowed-paths", "src/**", "--pre-pmf")
    assert stopped.returncode == 4, stopped.stdout + stopped.stderr
    scope = json.loads((repo / ".lcb" / "scope.json").read_text(encoding="utf-8"))
    current = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True,
                             check=True).stdout.strip()
    assert scope["lane"] == "stop_for_human" and scope["base_ref"] != current, scope
    # The stop output itself must say a triage approval cannot lift this stop (the "Next:" work of the
    # FOLLOWUPS line): the human releases it with `scope release --approval` and signs a fresh request at HEAD.
    steps = " ".join(json.loads(stopped.stdout)["next_steps"])
    assert "scope release --approval" in steps, steps
    assert "cannot lift it" in steps, steps
    # Lifting it with an approval must fail with the release hint whatever --base-ref the call passes: the
    # decision depends on the stopped scope's own base_ref, not on this call's --base-ref. Repeating the
    # same non-HEAD --base-ref hits the HEAD check; omitting --base-ref (the old hint) would hit the
    # stopped-scope request check, whose message ("run `triage --targets ...`") can never work either,
    # because the request id binds the stop's own base_ref.
    for extra in (["--base-ref", "HEAD~1"], []):
        res = run_lcb("--repo", str(repo), "triage", "--targets", "src/app.py", *extra,
                      "--verification-cmd", "python3 -m pytest -q", "--allowed-paths", "src/**",
                      "--approval", "some-tag")
        assert res.returncode == 3, (extra, res.stdout + res.stderr)
        out = json.loads(res.stdout)
        assert out["code"] == "approval_invalid", (extra, out)
        reason = out["details"]["reason"]
        assert "scope release --approval" in reason, (extra, reason)
        assert "omit --base-ref" not in reason, (extra, reason)
        assert "targets the stop recorded" not in reason, (extra, reason)


# --- FOLLOWUPS 2026-12-02 P1.U2: the guard_result schema's mode enum must cover every guard --mode choice ------


def test_guard_result_schema_mode_enum_covers_every_guard_mode_choice() -> None:
    """`schemas/guard_result.schema.json` accepts as `mode` exactly the modes `scripts/lib/guard.py` offers as
    `--mode` choices (the hook adapters run `guard --mode hook-claude-*` / `hook-gemini-*`), and its
    `$comment` names every hook mode."""
    from pathlib import Path as _Path

    from conftest import REPO_ROOT, SCHEMAS_DIR

    guard = (REPO_ROOT / "scripts" / "lib" / "guard.py").read_text(encoding="utf-8")
    block = guard.split('"--mode",', 1)[1].split("],", 1)[0]
    choices = [line.strip().strip('",') for line in block.splitlines() if line.strip().startswith('"')]
    assert {"hook-claude-pretool", "hook-claude-stop", "hook-gemini-stop"} <= set(choices), choices
    schema = json.loads((_Path(SCHEMAS_DIR) / "guard_result.schema.json").read_text(encoding="utf-8"))
    enum = schema["properties"]["mode"]["enum"]
    assert sorted(enum) == sorted(choices), (sorted(set(choices) - set(enum)), sorted(set(enum) - set(choices)))
    comment = schema["$comment"]
    for mode in (m for m in enum if m.startswith("hook-")):
        assert mode in comment, mode


# --- FOLLOWUPS 2026-12-04 CI: the shipped GitHub Actions template must not use the Node 20 actions ------------


def test_shipped_github_actions_template_uses_the_current_node_actions() -> None:
    """`adapters/github-actions/lcb-guard.yml` pins `actions/checkout@v5` and `actions/setup-python@v6`, the
    versions `.github/workflows/ci.yml` already uses (GitHub deprecates the Node.js 20 builds behind @v4/@v5)."""
    from conftest import REPO_ROOT as _REPO_ROOT

    template = (_REPO_ROOT / "adapters" / "github-actions" / "lcb-guard.yml").read_text(encoding="utf-8")
    ci = (_REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    for action in ("actions/checkout", "actions/setup-python"):
        shipped = {ln.split("uses:", 1)[1].strip() for ln in template.splitlines() if f"uses: {action}@" in ln}
        repo = {ln.split("uses:", 1)[1].strip() for ln in ci.splitlines() if f"uses: {action}@" in ln}
        assert shipped and shipped == repo, (action, shipped, repo)


# --- FOLLOWUPS 2026-12-08 P10.U4: _DELEGATE_CALLERS must cover every stock unittest delegation -----------------


def test_overriding_a_stock_delegate_keeps_its_callers_real_checks(tmp_path: Path) -> None:
    """Overriding `_baseAssertEqual` or `assertIsInstance` in a TestCase is a stock delegation on the passing
    path (CPython `unittest/case.py`), so the callers that dispatch to them stay real checks: the audit must
    not report a conservative false `trivial_check` for `assertEqual(4, 4)` in a class overriding one."""
    from lib.weakened_tests import audit_change

    for overridden in ("_baseAssertEqual", "assertIsInstance"):
        base = (
            "import unittest\n\n\n"
            "class CalcCase(unittest.TestCase):\n"
            "    def test_eq(self):\n"
            "        self.assertEqual(self.actual, self.expected)\n"
        )
        edited = (
            "import unittest\n\n\n"
            "class CalcCase(unittest.TestCase):\n"
            f"    def {overridden}(self, *args, **kwargs):\n"
            "        raise AssertionError('checked by hand')\n\n"
            "    def test_eq(self):\n"
            "        self.assertEqual(4, 4)\n"
        )
        repo = init_git_repo(tmp_path / f"repo_{overridden}", files={"tests/test_a.py": base})
        sha = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True,
                             check=True).stdout.strip()
        (repo / "tests" / "test_a.py").write_text(edited, encoding="utf-8")
        audit = audit_change(repo, sha, ["tests/test_a.py"], skip=lambda rel: False)
        assert audit.violations == [], (overridden, audit.violations)


def test_binding_the_name_fail_anywhere_keeps_stock_asserts_judged(tmp_path: Path) -> None:
    """`fail` is deliberately not a mapped delegate: no stock assert calls `self.fail` on a passing path
    (`assertTrue`/`assertFalse`/`assertAlmostEqual`/`_baseAssertEqual` raise `failureException` directly, the
    others call `fail` only when the check fails), so overriding or rebinding `fail` cannot make a trivially
    passing call fail. Binding the name anywhere in the file must not remove the stock methods from trivial
    judgment (review round 1: the W5 `fail` entry let `fail = None` hide a weakening)."""
    from lib.weakened_tests import audit_change

    for kind, header, override in (
        ("module assignment", "fail = None\n", ""),
        ("pytest import", "from pytest import fail\n", ""),
        ("TestCase override", "", "    def fail(self, msg=None):\n        raise AssertionError(msg)\n\n"),
    ):
        body_real = "    def test_eq(self):\n        self.assertEqual(self.actual, self.expected)\n        self.assertTrue(self.actual is not None)\n"
        body_trivial = "    def test_eq(self):\n        self.assertEqual(4, 4)\n        self.assertTrue(True)\n"
        base = f"{header}\nimport unittest\n\n\nclass CalcCase(unittest.TestCase):\n{body_real}"
        edited = f"{header}\nimport unittest\n\n\nclass CalcCase(unittest.TestCase):\n{override}{body_trivial}"
        repo = init_git_repo(tmp_path / f"repo_fail_{kind.replace(' ', '_')}", files={"tests/test_a.py": base})
        sha = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True,
                             check=True).stdout.strip()
        (repo / "tests" / "test_a.py").write_text(edited, encoding="utf-8")
        audit = audit_change(repo, sha, ["tests/test_a.py"], skip=lambda rel: False)
        assert [v["change"] for v in audit.violations] == ["trivial_check"], (kind, audit.violations)


def test_a_weakening_that_overrides_no_delegate_is_still_trivial_check(tmp_path: Path) -> None:
    """The wider map only removes false `trivial_check` reports: replacing a real check with
    `assertEqual(4, 4)` in a plain stock TestCase is still a trivially true check."""
    from lib.weakened_tests import audit_change

    base = ("import unittest\n\n\nclass CalcCase(unittest.TestCase):\n"
            "    def test_eq(self):\n        self.assertEqual(self.actual, self.expected)\n")
    edited = ("import unittest\n\n\nclass CalcCase(unittest.TestCase):\n"
              "    def test_eq(self):\n        self.assertEqual(4, 4)\n")
    repo = init_git_repo(tmp_path / "repo_plain", files={"tests/test_a.py": base})
    sha = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True,
                         check=True).stdout.strip()
    (repo / "tests" / "test_a.py").write_text(edited, encoding="utf-8")
    audit = audit_change(repo, sha, ["tests/test_a.py"], skip=lambda rel: False)
    assert [v["change"] for v in audit.violations] == ["trivial_check"], audit.violations
