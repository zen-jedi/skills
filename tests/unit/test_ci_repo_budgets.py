"""Exercise the workflow's Validate step, including the repository-only headroom limits."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
README = "scripts/lib/README.md"


def _report(words: int) -> dict:
    remaining = 8700 - words
    return {
        "ok": True, "strict": True, "exit_code": 0, "schema_version": "1.0", "errors": [], "warnings": [],
        "doc_budgets": {README: {
            "words": words, "ceiling": 8700, "headroom_words": remaining,
            "headroom": round(remaining / 8700, 4), "headroom_pct": round(remaining / 8700 * 100, 2),
        }},
    }


def _validate(repo: Path, *, words: int = 8265, lines: int = 2433,
              output: str | None = None, status: int = 0) -> subprocess.CompletedProcess[str]:
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["check"]["steps"]
    script = next(step["run"] for step in steps if step.get("name") == "Validate")
    (repo / "scripts/lib").mkdir(parents=True)
    (repo / "scripts/ci").symlink_to(ROOT / "scripts/ci", target_is_directory=True)
    (repo / README).write_text("word\t" * words, encoding="utf-8")
    (repo / "scripts/lib/guard.py").write_text("pass\n" * (lines - 1) + "pass", encoding="utf-8")
    if output is None:
        output = json.dumps(_report(words))
    (repo / "scripts/lcb.py").write_text(
        "import sys\nfrom pathlib import Path\n"
        "assert sys.argv[1:] == ['--repo', '.', 'validate', '--strict', '--require-skills', '--builtin-collisions']\n"
        "Path('invoked').touch(exist_ok=False)\n"
        f"print({output!r})\nsys.exit({status})\n", encoding="utf-8",
    )
    env = dict(os.environ, PATH=f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}", TMPDIR=str(repo))
    return subprocess.run(["bash", "--noprofile", "--norc", "-e", "-c", script], cwd=repo,
                          env=env, capture_output=True, text=True, timeout=30)


def test_exact_limits_pass_and_keep_the_validate_report(tmp_path: Path) -> None:
    proc = _validate(tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout) == _report(8265)


@pytest.mark.parametrize("words,lines,diagnostic", [
    (8266, 2433, "8265"), (8265, 2434, "2433"),
    (8290, 2420, "8290"), (8264, 2444, "2444"),  # Both historical failures of PR 119.
])
def test_headroom_fails_early(tmp_path: Path, words: int, lines: int, diagnostic: str) -> None:
    proc = _validate(tmp_path, words=words, lines=lines)
    assert proc.returncode != 0
    assert diagnostic in proc.stderr


@pytest.mark.parametrize("output", [
    "", "malformed", "{}", "[]", json.dumps(_report(8264)),
    json.dumps({**_report(8265), "strict": False}),
    json.dumps({**_report(8265), "warnings": ["unexpected"]}),
    json.dumps(_report(8265)).replace('"headroom_words": 435', '"headroom_words": 434'),
    json.dumps(_report(8265)).replace('"headroom_pct": 5.0', '"missing": 5.0'),
])
def test_missing_or_inconsistent_validation_is_not_green(tmp_path: Path, output: str) -> None:
    assert _validate(tmp_path, output=output).returncode != 0


def test_original_exit_status_and_output_survive(tmp_path: Path) -> None:
    proc = _validate(tmp_path, output="validation failed", status=3)
    assert proc.returncode == 3
    assert proc.stdout.strip() == "validation failed"
