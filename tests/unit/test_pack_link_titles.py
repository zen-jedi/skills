"""Link titles must not become part of the destination checked by validate and pack."""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import init_git_repo
from lib.pack import _validate_markdown_links_and_at_loads


def _check(tmp_path: Path, text: str) -> list[dict]:
    init_git_repo(tmp_path, files={"guide.md": "# Quick start\n"})
    skill = tmp_path / "SKILL.md"
    skill.write_text("# Instructions\n\n" + text + "\n", encoding="utf-8")
    errors: list[dict] = []
    _validate_markdown_links_and_at_loads(tmp_path, skill, errors)
    return errors


@pytest.mark.parametrize(
    "link",
    [
        "[guide](guide.md (Read first))",
        "[guide](guide.md#quick-start (Section))",
        "[here](#instructions (Instructions))",
        "![diagram](guide.md (Caption))",
        r"[guide](guide.md (See \(notes\)))",
        "[guide](guide.md\n  (Read\nfirst) )",
        "[guide](guide.md 'Read first')",
        '[guide](guide.md "Read first")',
        "[guide](<guide.md> (Read first))",
        "`[example](missing.md (Example))`",
    ],
)
def test_title_keeps_valid_link(tmp_path: Path, link: str) -> None:
    assert _check(tmp_path, link) == []


@pytest.mark.parametrize("target", ["absent.md", "guide.md#absent", "#absent"])
def test_title_preserves_the_broken_target(tmp_path: Path, target: str) -> None:
    error, = _check(tmp_path, f"[guide]({target} (Read first))")
    assert error["code"] == "broken_relative_link"
    assert (error["path"], error["line"], error["target"]) == ("SKILL.md", 3, target)


@pytest.mark.parametrize(
    "link",
    [
        "[guide](guide.md (incomplete)",
        "[guide](guide.md (title) extra)",
        "[guide](guide.md (nested (title)))",
        "[guide](guide.md (first\n\nsecond))",
        "[guide](guide.md(other))",
    ],
)
def test_incomplete_or_unrelated_suffix_is_not_stripped(tmp_path: Path, link: str) -> None:
    error, = _check(tmp_path, link)
    assert error["code"] == "broken_relative_link"


def test_title_does_not_consume_the_next_link(tmp_path: Path) -> None:
    errors = _check(tmp_path, "[a](guide.md (Read)) [b](missing.md)\n[c](guide.md#bad (Help))")
    assert [(e["line"], e["target"]) for e in errors] == [(3, "missing.md"), (4, "guide.md#bad")]
