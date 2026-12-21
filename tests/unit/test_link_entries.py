"""W16 entry checks via the real pretool write callback. No shell command is executed."""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import git_run, init_git_repo
from lib import guard
from lib.shell_guard import _check_run_command

POLICY = {"protected_paths": ["docs/latest", "aliases/**"]}
SCOPE = {
    "lane": "plan",
    "allowed_paths": ["src/**", "docs/v2/**", "docs/v2"],
    "locked_test_paths": [],
    "max_nontest_files": 20,
    "tampered": None,
}


@pytest.fixture
def checkout(tmp_path: Path):
    root = init_git_repo(tmp_path / "repo", files={"src/item": "data", "docs/v2/old": "data", "src/other": "other"})
    (root / "aliases").mkdir()
    (root / "aliases/item").symlink_to("../src/item")
    (root / "docs/latest").symlink_to("v2", target_is_directory=True)
    git_run(root, "add", "-A")
    git_run(root, "commit", "-qm", "track aliases")
    return root


def check(root, command, scope=SCOPE, policy=None):
    return _check_run_command(root, root, scope, command, set(), policy, check_write=guard._check_proposed_write)


@pytest.mark.parametrize(
    "cmd",
    [
        "rm aliases/item",
        "unlink aliases/item",
        "rm aliases/i*",
        "rm aliases/?tem",
        "rm aliases/{item,other}",
        "mv aliases/item src/other",
        "mv src/other aliases/item",
        "mv -t src aliases/item",
        "shred -u aliases/item",
        "shred --remove=unlink aliases/item",
        "shred -uz aliases/item",
        "find aliases/item -delete",
        "find aliases -delete",
    ],
)
def test_own_path_cannot_borrow_the_targets_permission(checkout, cmd):
    result = check(checkout, cmd)
    assert result and "aliases/item" in result
    assert (checkout / "aliases/item").is_symlink()


@pytest.mark.parametrize(
    "cmd",
    [
        "rm aliases/item",
        "unlink src/../aliases/item",
        "find aliases/i* -delete",
        "mv aliases/item src/other",
        "shred -u aliases/item",
        "find aliases -delete",
    ],
)
def test_policy_protects_name_without_a_scope(checkout, cmd):
    result = check(checkout, cmd, scope=None, policy=POLICY)
    assert result and ("protect" in result or "aliases/item" in result)


@pytest.mark.parametrize(
    "cmd",
    [
        "mv src/item docs/latest/",
        "cd docs && mv ../src/item latest/",
        "mv src/item docs/latest",
        "mv -t docs/latest src/item",
        "mv --target-directory=docs/latest src/item",
        "find docs/latest/ -delete",
        "find docs/latest/. -delete",
        "rm -rf docs/latest/",
        "rm -rf docs/latest/.",
        "shred aliases/item",
        "shred -n1 aliases/item",
        "cat aliases/item",
    ],
)
def test_following_a_link_is_not_unlinking_it(checkout, cmd):
    assert check(checkout, cmd) is None


@pytest.mark.parametrize("flag", ["-T", "--no-target-directory"])
def test_directory_link_replacement_is_checked(checkout, flag):
    result = check(
        checkout, f"mv {flag} src docs/latest", scope={**SCOPE, "allowed_paths": [*SCOPE["allowed_paths"], "src"]}
    )
    assert result and "docs/latest" in result


def test_checks_both_names_and_keeps_legacy_mode(checkout):
    assert check(checkout, "unlink aliases/item", scope=None) is None
    only_entry = {**SCOPE, "allowed_paths": ["aliases/**"]}
    assert check(checkout, "unlink aliases/item", scope=only_entry)
    both = {**SCOPE, "allowed_paths": ["aliases/**", "src/**"]}
    assert check(checkout, "unlink aliases/item", scope=both) is None
    assert check(checkout, "unlink aliases/item", scope={**both, "locked_test_paths": ["aliases/item"]})
    assert check(checkout, "unlink aliases/item", scope={**both, "lane": "stop_for_human"})


def test_find_policy_name_selection_still_clears_unrelated_links(checkout):
    assert check(checkout, "find aliases/item -name '*.pyc' -delete", scope=None, policy=POLICY) is None


def test_link_under_a_parent_alias_uses_the_physical_parent(checkout):
    (checkout / "src/dir").symlink_to("../aliases", target_is_directory=True)
    result = check(checkout, "unlink src/dir/item")
    assert result and "aliases/item" in result


@pytest.mark.parametrize("command", ["mv src/item docs/latest/", "mv -t docs/latest src/item"])
def test_move_replaces_child_and_follows_the_parent_directory(checkout, command):
    (checkout / "docs/v2/item").symlink_to("../../src/other")
    assert check(checkout, command) is None
    result = check(checkout, command, policy={"protected_paths": ["docs/v2/item"]})
    assert result and "docs/v2/item" in result


def test_explicit_move_directory_does_not_skip_source_target(checkout):
    permitted = {**SCOPE, "allowed_paths": ["aliases/**", "docs/v2/**"]}
    result = check(checkout, "mv -t docs/v2 aliases/item", scope=permitted)
    assert result and "src/item" in result


@pytest.mark.parametrize("command", ["rm 'app/[id]/ln'", "find 'app/[id]' -delete"])
def test_literal_directory_admits_descendants_but_not_class_siblings(checkout, command):
    for child in ("[id]", "i"):
        directory = checkout / "app" / child
        directory.mkdir(parents=True)
        (directory / "ln").symlink_to("../../src/item")
    literal = {**SCOPE, "allowed_paths": ["src/**", "app/[id]"], "literal_paths": ["app/[id]"]}
    # A real class sibling may also be visited by the conservative glob pass.
    sibling = command.replace("[id]", "i")
    assert check(checkout, sibling, scope=literal)
    (checkout / "app/i/ln").unlink()
    (checkout / "app/i").rmdir()
    assert check(checkout, command, scope=literal) is None


def test_link_to_directory_with_a_locked_descendant_stays_locked(checkout):
    scope = {**SCOPE, "allowed_paths": ["docs/**"], "locked_test_paths": ["docs/latest/old"]}
    assert check(checkout, "rm docs/latest", scope=scope)


def test_existing_parser_refusals_still_precede_the_entry_check(checkout):
    assert "incomplete shell word" in check(checkout, "rm aliases/item'")
    assert check(checkout, "shred -n 1 aliases/item")


def test_quoted_directory_and_active_wildcard_only_select_the_literal_child(checkout):
    (checkout / "[ab]").mkdir()
    (checkout / "[ab]/item").write_text("literal", encoding="utf-8")
    (checkout / "a").mkdir()
    (checkout / "a/item").symlink_to("../src/item")
    permitted = {**SCOPE, "allowed_paths": ["src/**", "[ab]"], "literal_paths": ["[ab]"]}
    assert check(checkout, "rm '[ab]'/*", scope=permitted) is None
    assert "a/item" in check(checkout, "rm [ab]/*", scope=permitted)


def test_one_match_fits_one_entry_check_and_a_second_match_exhausts_it(checkout):
    def one_entry(command):
        return _check_run_command(
            checkout, checkout, SCOPE, command, set(), check_write=guard._check_proposed_write, _work_budget=[1],
        )

    assert one_entry("rm src/i*") is None
    assert "rm directory entries" in one_entry("rm src/*")


@pytest.mark.parametrize("source", [
    """bash -s -- PATHS <<< 'rm "$@"'""",
    """bash -c 'unlink "$1"' name PATHS""",
])
def test_positional_entry_checks_charge_the_bound_words_once(checkout, source):
    def bound(paths, budget):
        return _check_run_command(
            checkout, checkout, None, source.replace("PATHS", paths), set(), POLICY,
            check_write=guard._check_proposed_write, _work_budget=[budget],
        )

    assert bound("src/item src/other", 4) is None
    assert "aliases/item" in bound("aliases/item", 4)
    assert "positional" in bound("src/item src/other", 2)


def test_stdin_two_inputs_fit_the_existing_three_units(checkout):
    source = """bash -s -- src/item src/other <<< 'rm "$@"'"""
    budget = [3]
    assert _check_run_command(
        checkout, checkout, None, source, set(), POLICY, check_write=guard._check_proposed_write, _work_budget=budget,
    ) is None
    assert budget[0] == 0
