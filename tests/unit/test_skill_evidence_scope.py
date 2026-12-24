"""Exercise the scope parameters from the shipped recipes against real Git fixtures."""

import json
import re
import shlex
import sys

import pytest

from conftest import REPO_ROOT, git_run, init_git_repo


def recipes(skill):
    body = (REPO_ROOT / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")
    return re.findall(r"`lcb\.py ([^`]+)`", body)


def recipe(skill, marker):
    (command,) = [s for s in recipes(skill) if marker in s]
    return command.split()


def test_review_grounds_both_checks_on_the_reviewed_tree(tmp_path, run_lcb):
    repo = init_git_repo(
        tmp_path / "work",
        files={
            "worker.py": "def handle():\n    return 1\n",
            "tests/test_worker.py": "import pytest\ndef test_worker():\n    pytest.skip('offline')\n",
        },
    )
    snapshot = tmp_path / "clean copy"
    git_run(repo, "clone", "-q", "--no-local", ".", str(snapshot))
    (repo / "worker.py").write_text("# unfinished\n")
    (repo / "tests/test_worker.py").write_text("def test_worker(): pass\n")
    before = git_run(repo, "diff").stdout

    def ground(flag):
        args = recipe("lcb-deep-review", f"ground {flag}")
        reviewed = git_run(snapshot, "rev-parse", "HEAD").stdout.strip()
        slots = {"<snapshot>": str(snapshot), "<path:line...>": "worker.py:2", "<sha>": reviewed}
        result = run_lcb(*(slots.get(a, a) for a in args), cwd=repo)
        assert result.returncode == 0, result.stdout
        data = json.loads(result.stdout)
        assert data["review_sha"] == reviewed
        return data

    assert ground("--citations")["citations"][0]["exists"]
    assert ground("--assumptions")["assumption_footprint"]["counts"]["skip"] == 1
    assert git_run(repo, "diff").stdout == before


def test_first_review_recipe_can_report_counts_without_a_full_review(tmp_path, run_lcb):
    """One command must supply the requested counts even when HEAD has moved."""
    path = "tests/test_payments.py"
    repo = init_git_repo(
        tmp_path / "current",
        files={
            path: (
                "import pytest\n"
                "def test_card(): pytest.skip('offline')\n"
                "@pytest.mark.xfail(reason='pending')\n"
                "def test_wire(): assert False\n"
            ),
        },
    )
    snapshot = tmp_path / "release"
    git_run(repo, "clone", "-q", "--no-local", ".", str(snapshot))
    reviewed = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    (repo / path).write_text("def test_card(): pass\n")
    git_run(repo, "commit", "-qam", "enable payments")
    assert git_run(repo, "rev-parse", "HEAD").stdout.strip() != reviewed

    # Use the first concrete example a one-command reader encounters, skipping CLI resolution.
    first = recipes("lcb-deep-review")[0]
    slots = {"<snapshot>": str(snapshot), "<sha>": reviewed}
    result = run_lcb(*(slots.get(arg, arg) for arg in first.split()), cwd=repo)
    assert result.returncode == 0, result.stdout
    data = json.loads(result.stdout)
    assert "assumption_footprint" in data, data.keys()
    counts = data["assumption_footprint"]["counts"]
    assert (counts["skip"], counts["xfail"]) == (1, 1)
    for tree in (repo, snapshot):
        assert not git_run(tree, "status", "--porcelain").stdout


def test_drift_covers_earlier_commits_and_ignores_other_packages(tmp_path, run_lcb):
    doc = "packages/core/README.md"
    src = "packages/core/src/api.ts"
    repo = init_git_repo(
        tmp_path / "work",
        files={
            src: "export function oldPrice() { return 1 }\n",
            doc: "Call `oldPrice()`.\n",
            "packages/other/README.md": "[Unrelated](missing.md)\n",
        },
    )
    base = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    (repo / src).write_text("export function newPrice() { return 1 }\n")
    git_run(repo, "commit", "-qam", "rename export")
    (repo / "notes.txt").write_text("other change\n")
    git_run(repo, "add", "notes.txt")
    git_run(repo, "commit", "-qm", "update notes")
    args = recipe("lcb-harness-ratchet", "ground --diff")

    def check(expected):
        argv = [arg.replace("<base>", base).replace("<tip>", "HEAD") for arg in args]
        result = run_lcb(*argv, cwd=repo)
        assert result.returncode == expected, result.stdout
        drift = json.loads(result.stdout)["diff_drift"]
        assert drift["changed_source_files"] == [src]
        assert drift["linked_docs"] == [doc]
        return {row["doc"] for row in drift["stale_mentions"]}

    assert check(3) == {doc}
    (repo / doc).write_text("Call `newPrice()`.\n")
    git_run(repo, "commit", "-qam", "update usage")
    assert check(0) == set()


@pytest.mark.parametrize("supplied_ref", [False, True], ids=["working-mutation", "supplied-tag"])
def test_each_pin_must_detect_the_mutation_itself(tmp_path, run_lcb, supplied_ref):
    path = "tests/test_cost.py"
    repo = init_git_repo(
        tmp_path / "work",
        files={
            "cost.py": "def total(n): return n\n",
            path: (
                "from cost import total\n"
                "def test_positive(): assert total(5) > 0\n"
                "def test_exact(): assert total(5) == 5\n"
            ),
        },
    )
    (repo / "cost.py").write_text("def total(n): return n - 1\n")
    mutant = git_run(repo, "stash", "create").stdout.strip()
    git_run(repo, "restore", "cost.py")
    if supplied_ref:
        git_run(repo, "tag", "adjustment", mutant)
    head = git_run(repo, "rev-parse", "HEAD").stdout
    args = recipe("lcb-characterize-refactor", "prove-test --base-ref")
    split = args.index("--")
    assert args[split + 1 : split + 4] == ["python", "-m", "pytest"]
    (selector,) = args[split + 4 :]
    flags = [{"$M": "adjustment" if supplied_ref else mutant, "<path>": path}.get(arg, arg) for arg in args[:split]]
    for name, code, verdict, reason in (
        ("test_positive", 3, "UNPROVEN", "base_passed"),
        ("test_exact", 0, "PROVEN", None),
    ):
        node = selector.replace("<path>", path).replace("<node>", name)
        result = run_lcb(*flags, "--", sys.executable, "-m", "pytest", node, cwd=repo)
        data = json.loads(result.stdout)
        assert (result.returncode, data["verdict"], data["reason"]) == (code, verdict, reason), data
        assert data["base_sha"] == mutant
        assert data["receipt_path"] == ".lcb/prove_receipt.json"
        saved = json.loads((repo / data["receipt_path"]).read_bytes())
        assert (saved["verdict"], saved["base_sha"]) == (verdict, mutant)
        assert data["candidate"]["tests_executed"] == data["base"]["tests_executed"] == 1
    assert git_run(repo, "rev-parse", "HEAD").stdout == head
    assert not git_run(repo, "status", "--porcelain", "--untracked-files=no").stdout


@pytest.mark.parametrize("second,lane", [("billing", "plan"), ("client", "wave")])
def test_triage_recipe_records_requested_verification_on_first_call(tmp_path, run_lcb, second, lane):
    """Changing verification later is a scope change. The first call must already carry it."""
    skill = (REPO_ROOT / "skills/lcb-triage-gate/SKILL.md").read_text(encoding="utf-8")
    (recipe_text,) = re.findall(r"`python3 [^`]*?/lcb\.py ([^`]*triage --targets [^`]+)`", skill)
    first = "packages/billing/src/price.ts"
    other = f"packages/{second}/src/quote.ts"
    repo = init_git_repo(
        tmp_path / "shop",
        files={
            "packages/billing/package.json": '{"name":"@shop/billing"}\n',
            f"packages/{second}/package.json": '{"name":"@shop/' + second + '"}\n',
            first: "export const price = 1;\n",
            other: "export const quote = 3;\n",
            "packages/billing/tests/price.spec.ts": "import {price} from '../src/price';\n",
        },
    )
    for n in range(3):
        (repo / first).write_text(f"export function cost(n: number) {{ if (n > {n}) return 1; return n; }}\n")
        git_run(repo, "commit", "-qam", f"change price {n}")
    args = shlex.split(recipe_text.replace("<paths>", f"{first} {other}").replace("<command>", "npm test"))
    result = run_lcb(*args, cwd=repo)
    assert result.returncode == 0, result.stdout
    receipt = json.loads(result.stdout)
    saved = json.loads((repo / ".lcb/scope.json").read_text())
    assert saved == receipt["scope"]
    assert saved["verification_cmd"] == "npm test"
    assert saved["targets"] == [first, other] and saved["lane"] == lane
    assert not git_run(repo, "diff", "HEAD").stdout
    # A replacement command would require changing a frozen scope. Verify the original stays in force.
    retry = run_lcb(*[a if a != "npm test" else "npm run verify" for a in args], cwd=repo)
    assert json.loads(retry.stdout)["code"] == "scope_widening_blocked"
    assert json.loads((repo / ".lcb/scope.json").read_text()) == saved
