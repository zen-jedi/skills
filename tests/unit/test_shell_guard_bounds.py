"""Unit tests for the F4 bounded read-only decision path in `shell_guard` and `release`.

Only normal maintenance input, over-limit benign lists, and synthetic data/AST fixtures: no
command is executed by these tests; every input is a string analyzed in isolation.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from conftest import init_git_repo
from lib import shell_commands, shell_guard
from lib.shell_guard import _check_run_command

POLICY = {
    "schema_version": "1.0",
    "verify_commands": [[sys.executable, "-m", "pytest"]],
    "ci_commands": [[sys.executable, "-m", "pytest"]],
    "protected_paths": ["migrations/**"],
    "locked_tests": [],
    "approvers": [],
}

SCOPE: dict[str, Any] = {
    "lane": "plan",
    "locked_test_paths": [],
    "allowed_paths": ["src/**", "tests/**"],
    "tampered": None,
}


def _allow(*_args: Any, **_kw: Any) -> None:
    # The write-target decision belongs to guard.py's _check_proposed_write; these tests exercise
    # shell_guard's own segment/token decisions only.
    return None


def _run(root: Path, cmd: str, scope: dict[str, Any] | None, policy: dict[str, Any] | None = None) -> str | None:
    return _check_run_command(root, root, scope, cmd, set(), policy, check_write=_allow)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return init_git_repo(
        tmp_path / "repo",
        files={"README.md": "# r\n", "src/app.py": "x = 1\n", "tests/test_a.py": "def test_a():\n    pass\n"},
    )


# --- R1: bounded segment / glob analysis ---------------------------------------------------------------


def test_segment_bound_refuses_instead_of_truncating(repo: Path) -> None:
    line = " && ".join(["ls"] * (shell_guard._MAX_SEGMENTS + 1))
    reason = _run(repo, line, SCOPE)
    assert reason is not None and "oversized command" in reason and "Next:" in reason


def test_maintenance_sized_segment_lists_stay_allowed(repo: Path) -> None:
    line = " && ".join(["cat src/app.py"] * 200)  # below _MAX_SEGMENTS
    assert _run(repo, line, SCOPE) is None
    assert _run(repo, line, None, POLICY) is None


def test_maintenance_command_set_stays_allowed(repo: Path) -> None:
    for line in (
        "git status && git log --oneline -3 && git diff HEAD~1",
        "git add . && git commit -m 'x'",
        f"{sys.executable} -m pytest -q tests",
        "cat src/app.py | grep x",
        "find tests -name '*.py'",
        "mkdir -p build && touch build/x",
    ):
        assert _run(repo, line, SCOPE) is None, line
        assert _run(repo, line, None, POLICY) is None, line


def test_harmless_reads_of_lcb_state_stay_allowed(repo: Path) -> None:
    for line in ("cat .lcb/scope.json", "ls .lcb", "git log --oneline -3 -- .lcb"):
        assert _run(repo, line, SCOPE) is None, line


def test_glob_expansion_bound_refuses_partial_view(repo: Path) -> None:
    (repo / "d").mkdir()
    for i in range(shell_guard._MAX_GLOB_EXPANSION + 10):
        (repo / "d" / f"f{i}.txt").write_text("x\n", encoding="utf-8")
    reason = _run(repo, "rm -rf d/*.txt", SCOPE)
    assert reason is not None and "cannot see all its targets" in reason


def test_small_glob_removals_keep_exact_behavior(repo: Path) -> None:
    (repo / "d").mkdir()
    (repo / "d" / "a.txt").write_text("x\n", encoding="utf-8")
    assert _run(repo, "rm d/*.txt", SCOPE) is None


# --- R2: unsupported structured syntax is uniformly not read-only --------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        "cat .lcb/scope.json $(ls)",
        "cat .lcb/scope.json `ls`",
        "cat .lcb/scope.json <(echo x)",
        "tee .lcb/scope.json <<< x",
    ],
)
def test_unsupported_constructs_are_not_read_only(repo: Path, line: str) -> None:
    assert shell_guard._command_is_read_only(line) is False
    reason = _run(repo, line, SCOPE)
    assert reason is not None, line


def test_supported_reader_with_heredoc_to_dev_null_stays_read_only() -> None:
    # A heredoc on a segment with no file redirect remains a recognized harmless read.
    assert shell_guard._has_unsupported_constructs("cat <<EOF") is False
    assert shell_guard._has_unsupported_constructs("cat x >out.txt <<EOF") is True
    assert shell_guard._has_unsupported_constructs("cat $(x)") is True


# --- R3: ambiguous tokenization never allows on the guarded path ---------------------------------------


def test_ambiguous_quoting_mentioning_state_is_refused(repo: Path) -> None:
    # Unbalanced quote -> shlex ValueError; seg.split() loses the quoting. Refuse under scope/policy.
    # Refused under the existing "names LCB state ... and does more than read it" reason (the
    # read-only classifier fails closed on ambiguous tokenization before the segment loop).
    reason = _run(repo, 'cat ".lcb/scope.json', SCOPE)
    assert reason is not None and "names LCB state" in reason


def test_ambiguous_quoting_without_state_mentions_is_unchanged(repo: Path) -> None:
    assert _run(repo, 'echo "unbalanced', SCOPE) is None


# --- R4: cross-root write targets ----------------------------------------------------------------------


def test_git_c_outside_root_with_write_target_refused(repo: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    reason = _run(repo, f"git -C {outside} status > out.txt", SCOPE)
    assert reason is not None and "escaping repository root" in reason


def test_git_c_inside_root_with_write_target_allowed(repo: Path) -> None:
    (repo / "sub").mkdir()
    assert _run(repo, "git -C sub status > sub/out.txt", SCOPE) is None


def test_git_c_readers_outside_root_unchanged(repo: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    assert _run(repo, f"git -C {outside} status", SCOPE) is None


def test_recursive_copy_destination_above_root_refused(repo: Path, tmp_path: Path) -> None:
    reason = _run(repo, f"cp -r src {tmp_path}/above", SCOPE)
    assert reason is not None and "escaping repository root" in reason


def test_recursive_copy_inside_root_allowed(repo: Path) -> None:
    assert _run(repo, "cp -r src src_copy", SCOPE) is None


# --- F4: release skips seed enumeration on a non-root base --------------------------------------------


def test_valid_project_base_root_vs_non_root(repo: Path, tmp_path: Path) -> None:
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "a"], check=True, capture_output=True)
    root = subprocess.run(
        ["git", "-C", str(repo), "rev-list", "--max-parents=0", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.split()[0]
    head = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    from lib.release import _valid_project_base

    assert _valid_project_base(repo, root, head) is True
    assert _valid_project_base(repo, head, head) is False  # non-root commit as base
    assert _valid_project_base(repo, "", head) is False


# --- F4: protected Git option tokens, classified offline -----------------------------------------------


def _git_hooks_path_attached_value(key_eq_value: str) -> bool:
    # `-c key=value`: an innocent value must not be mistaken for the key (helper mirrors the
    # classifier's `=` handling for one token).
    return shell_guard._hits_hooks_path(key_eq_value)


def test_no_verify_option_token_classifier() -> None:
    # The token name decides, independent of any attached value; conservative prefixes are refused.
    assert shell_guard._is_no_verify_spelling("--no-verify") is True
    assert shell_guard._is_no_verify_spelling("--no-verif") is True
    assert shell_guard._is_no_verify_spelling("--no-veri") is True
    assert shell_guard._is_no_verify_spelling("--no-verify=anything") is True
    assert shell_guard._is_no_verify_spelling("--no-verify-checks") is False
    assert shell_guard._is_no_verify_spelling("--verbose") is False
    assert shell_guard._is_no_verify_spelling("-n") is False  # handled by the existing -n rule
    assert shell_guard._is_no_verify_spelling("--") is False
    assert shell_guard._is_no_verify_spelling("no-verify") is False  # operand, not an option token


def test_hooks_path_key_classifier() -> None:
    # One key per call: Git compares the exact key, ignoring case only. Prefixes and differently
    # dashed spellings are distinct keys (measured with a harmless toy alphabet config), and a
    # value after `=` is never parsed as a key.
    assert shell_guard._hits_hooks_path("core.hooksPath") is True
    assert shell_guard._hits_hooks_path("CORE.HOOKSPATH") is True
    assert shell_guard._hits_hooks_path("TOY.AlphaBet") is False
    # Prefix and differently dashed spellings name distinct keys, so they stay benign.
    assert shell_guard._hits_hooks_path("core.hooksP") is False
    assert shell_guard._hits_hooks_path("core.hooks") is False
    assert shell_guard._hits_hooks_path("core.hook") is False
    # A key without its `core.` section, another section, an option, empty, and a value operand
    # (the part after `=`, e.g. a harmless message-like operand) are not the protected key.
    assert shell_guard._hits_hooks_path("hooksPath") is False
    assert shell_guard._hits_hooks_path("core.autocrlf") is False
    assert shell_guard._hits_hooks_path("--message") is False
    assert shell_guard._hits_hooks_path("") is False
    assert _git_hooks_path_attached_value("core.autocrlf=core.hooksPath") is False


def _config_key_arg(sub_args: list[str], key: str = "core.hooksPath") -> bool:
    # Parameterizable classifier over the parsed `git config` grammar: `key` is a harmless
    # synthetic key (or the protected one) whose operand position is checked.
    verb, operands = shell_guard._parse_git_config_args(sub_args)
    if verb in shell_guard._GIT_CONFIG_READ_VERBS:
        return False
    if not operands:
        return False
    if verb in ("rename-section", "--rename-section") and len(operands) >= 2:
        return any(shell_guard._hits_hooks_path(o) if key == "core.hooksPath" else o.lower() == key
                   for o in operands[:2])
    first = operands[0]
    return first.lower() == key


def test_git_config_arg_parser_grammar() -> None:
    # Pure-token parser tests against the documented `git config -h` grammar (read-only help text).
    # Modern verbs are recognized by position; legacy verbs are option spellings.
    assert shell_guard._parse_git_config_args(["set", "user.email", "a@b.c"]) == ("set", ["user.email", "a@b.c"])
    assert shell_guard._parse_git_config_args(["get", "user.email"]) == ("get", ["user.email"])
    assert shell_guard._parse_git_config_args(["unset", "user.email"]) == ("unset", ["user.email"])
    assert shell_guard._parse_git_config_args(["rename-section", "a.b", "c.d"]) == ("rename-section", ["a.b", "c.d"])
    assert shell_guard._parse_git_config_args(["--local", "user.email", "a@b.c"]) == (None, ["user.email", "a@b.c"])
    assert shell_guard._parse_git_config_args(["--add", "user.email", "a@b.c"]) == ("--add", ["user.email", "a@b.c"])
    assert shell_guard._parse_git_config_args(["list"]) == ("list", [])
    assert shell_guard._parse_git_config_args(["--list"]) == ("--list", [])
    assert shell_guard._parse_git_config_args([]) == (None, [])
    # `--` ends option recognition only: later tokens stay operands, never options.
    assert shell_guard._parse_git_config_args(["--", "set"]) == (None, ["set"])
    assert shell_guard._parse_git_config_args(["set", "--", "-f"]) == ("set", ["-f"])
    # Explicitly valued options consume exactly one operand in detached spelling, none attached,
    # including the common short forms -f and -t.
    assert shell_guard._parse_git_config_args(["-f", "x", "get", "user.email"]) == ("get", ["user.email"])
    assert shell_guard._parse_git_config_args(["-f=x", "get", "user.email"]) == ("get", ["user.email"])
    assert shell_guard._parse_git_config_args(["--file=x", "get", "user.email"]) == ("get", ["user.email"])
    assert shell_guard._parse_git_config_args(["set", "-t", "bool", "a.b", "true"]) == ("set", ["a.b", "true"])
    assert shell_guard._parse_git_config_args(["set", "-t=bool", "a.b", "true"]) == ("set", ["a.b", "true"])
    assert shell_guard._parse_git_config_args(["set", "--type=bool", "a.b", "true"]) == ("set", ["a.b", "true"])
    assert shell_guard._parse_git_config_args(["set", "--type", "bool", "a.b", "true"]) == ("set", ["a.b", "true"])
    assert shell_guard._parse_git_config_args(["--file", "x", "user.email", "v"]) == (None, ["user.email", "v"])
    # After the positional key (legacy form, verb None), ordinary value words are operands:
    # a modern action name in a later VALUE position is never the verb.
    assert shell_guard._parse_git_config_args(["--local", "toy.color", "get"]) == (None, ["toy.color", "get"])
    assert shell_guard._parse_git_config_args(["--local", "toy.color", "list"]) == (None, ["toy.color", "list"])
    assert shell_guard._parse_git_config_args(["--file", "x", "toy.color", "get"]) == (None, ["toy.color", "get"])
    assert shell_guard._parse_git_config_args(["set", "toy.color", "get"]) == ("set", ["toy.color", "get"])


def test_hooks_path_config_arg_classifier() -> None:
    # One token list per call: the first operand is the key; read-only lookups are exempt;
    # prefix and differently dashed key spellings are distinct keys and stay benign.
    assert shell_guard._git_hooks_path_config_arg(["core.hooksPath", "x"]) is True
    assert shell_guard._git_hooks_path_config_arg(["--local", "core.hooksP", "x"]) is False
    assert shell_guard._git_hooks_path_config_arg(["--local", "core.hook", "x"]) is False
    assert shell_guard._git_hooks_path_config_arg(["toy.alphabet", "plain"]) is False
    assert shell_guard._git_hooks_path_config_arg(["--", "core.hooksPath"]) is True  # operand after `--`
    assert shell_guard._git_hooks_path_config_arg(["--get", "core.hooksPath"]) is False
    assert shell_guard._git_hooks_path_config_arg(["--get-all", "core.hooksPath"]) is False
    assert shell_guard._git_hooks_path_config_arg(["--get-regexp", "pattern"]) is False
    assert shell_guard._git_hooks_path_config_arg(["--file", "x", "core.hooksPath", "v"]) is True
    assert shell_guard._git_hooks_path_config_arg(["user.email", "a@b.c"]) is False
    assert shell_guard._git_hooks_path_config_arg([]) is False


def test_synthetic_key_never_taken_for_option_or_verb() -> None:
    # A harmless synthetic key through the parameterizable classifier: modern verbs are
    # recognized by position, a value is never the key, and operands after `--` are still keys.
    assert _config_key_arg(["set", "toy.alphabet", "plain"], "toy.alphabet") is True
    assert _config_key_arg(["set", "other.key", "toy.alphabet"], "toy.alphabet") is False
    assert _config_key_arg(["get", "toy.alphabet"], "toy.alphabet") is False
    assert _config_key_arg(["unset", "toy.alphabet"], "toy.alphabet") is True
    assert _config_key_arg(["--", "toy.alphabet"], "toy.alphabet") is True
    # After `--` the first operand is the key position, so "set" is the key there.
    assert _config_key_arg(["--", "set", "toy.alphabet"], "set") is True
    # An option value is consumed, so it is never the key.
    assert _config_key_arg(["set", "-t", "bool", "other.key", "toy.alphabet"], "toy.alphabet") is False
    assert _config_key_arg(["-f", "toy.alphabet", "get", "other.key"], "toy.alphabet") is False
    # With the verb fixed by position, a verb-named later token is an ordinary key operand.
    assert _config_key_arg(["set", "get"], "get") is True
    # rename-section checks both name operands.
    assert _config_key_arg(["rename-section", "a.b", "toy.alphabet"], "toy.alphabet") is True
    assert _config_key_arg(["rename-section", "toy.alphabet", "c.d"], "toy.alphabet") is True


def test_option_tokens_respect_end_of_options() -> None:
    # The commit/push protected-option boundary honors `--`: positional names after it are
    # never option tokens; option tokens before it are.
    assert shell_guard._git_option_tokens(["--no-verify", "-m", "x"]) == ["--no-verify", "-m"]
    assert shell_guard._git_option_tokens(["--", "--no-verify"]) == []
    assert shell_guard._git_option_tokens(["-m", "--", "--no-verif"]) == ["-m"]
    assert shell_guard._git_option_tokens([]) == []


def test_git_global_option_parser_carries_attached_values() -> None:
    # Parser structure only, with a fictional inert verb: the attached-value global options reach
    # global_opts with their value, and `--` ends option parsing.
    _c, global_opts, sub, rest = shell_guard._parse_git_invocation(
        ["git", "--config-env=core.autocrlf=VAR", "flurb"]
    )
    assert global_opts == [("--config-env", "core.autocrlf=VAR")]
    assert sub == "flurb"
    assert rest == []
    _c, global_opts, sub, rest = shell_guard._parse_git_invocation(
        ["git", "--config-env", "core.autocrlf=VAR", "flurb", "--", "-x"]
    )
    assert global_opts == [("--config-env", "core.autocrlf=VAR")]
    assert sub == "flurb"
    assert rest == ["--", "-x"]


def test_harmless_git_reads_stay_allowed(repo: Path) -> None:
    # Whole-command tests use ordinary harmless reads only; benign config and read-only lookups
    # of the protected key itself keep working.
    for line in (
        "git status && git log --oneline -3",
        "git -c core.autocrlf=false status",
        "git --config-env core.autocrlf=VAR status",
        "git --config-env=core.autocrlf=VAR status",
        "git config --get core.hooksPath",
        "git config --get-all core.hooksPath",
        "git config --get-regexp '^core\\.'",
        "git config list",
        "git config get core.hooksPath",
        "git config get --all core.hooksPath",
        "git config -f /dev/null get user.email",
        "git config user.email a@b.c",
        "cat .lcb/scope.json",
    ):
        assert _run(repo, line, SCOPE) is None, line


# --- F4: destination-directory operands, restoration operands, and lock overlap ------------------------


def test_copy_destination_dir_detached_and_attached_values() -> None:
    # Each spelling carries its value as its own classifier datum: one detached value, one
    # attached value, or a long-prefix detached value; the remaining operands stay operands.
    assert shell_guard._copy_destination_dir(["-t", "alpha", "beta"]) == ("alpha", ["beta"])
    assert shell_guard._copy_destination_dir(["--target-directory=alpha", "beta"]) == ("alpha", ["beta"])
    assert shell_guard._copy_destination_dir(["--target-directory", "alpha", "beta"]) == ("alpha", ["beta"])
    # Only a prefix of the long spelling counts: `--target-director=` is the documented
    # abbreviation, while a longer or differently spelled option is never a destination.
    assert shell_guard._copy_destination_dir(["--target-director=alpha", "beta"]) == ("alpha", ["beta"])
    assert shell_guard._copy_destination_dir(["--target-directoryx=alpha", "beta"]) == (None, ["beta"])
    assert shell_guard._copy_destination_dir(["--target-directoryx", "alpha"]) == (None, ["alpha"])


def test_copy_destination_dir_option_boundaries() -> None:
    # `--` ends option recognition: later words are operands even when they look like options.
    dest, operands = shell_guard._copy_destination_dir(["-t", "alpha", "--", "-t", "beta"])
    assert dest == "alpha"
    assert operands == ["-t", "beta"]
    # Valueless flags are skipped without consuming the next word; `-` is an operand; a detached
    # value missing at the end reads as the empty word, never the next operand.
    assert shell_guard._copy_destination_dir(["-r", "alpha", "beta"]) == (None, ["alpha", "beta"])
    assert shell_guard._copy_destination_dir(["-"]) == (None, ["-"])
    assert shell_guard._copy_destination_dir(["-t"]) == ("", [])
    assert shell_guard._copy_destination_dir([]) == (None, [])


def test_git_path_restore_operands_grammar() -> None:
    # `restore` takes pathspecs only; `checkout` reserves its first non-option for a tree-ish;
    # `switch` names only a branch, so its operation is disjoint from any path lock.
    assert shell_guard._git_path_restore_operands("restore", ["alpha", "beta"]) == ["alpha", "beta"]
    assert shell_guard._git_path_restore_operands("restore", ["-p", "alpha"]) == ["alpha"]
    assert shell_guard._git_path_restore_operands("checkout", ["alpha", "beta"]) == ["beta"]
    assert shell_guard._git_path_restore_operands("checkout", ["alpha"]) == []
    assert shell_guard._git_path_restore_operands("switch", ["alpha"]) == []
    assert shell_guard._git_path_restore_operands("switch", ["alpha", "beta"]) == []


def test_git_path_restore_operands_separator_bytes() -> None:
    # A `--` separator ends option recognition for every verb: the path bytes after it are
    # returned verbatim, option-shaped words included, and nothing before it is a path.
    assert shell_guard._git_path_restore_operands("restore", ["--", "-x", "alpha/beta"]) == ["-x", "alpha/beta"]
    assert shell_guard._git_path_restore_operands("checkout", ["alpha", "--", "beta"]) == ["beta"]
    assert shell_guard._git_path_restore_operands("switch", ["--", "alpha"]) == ["alpha"]


def _locked_scope(*locked: str) -> dict[str, Any]:
    return {**SCOPE, "locked_test_paths": list(locked)}


@pytest.fixture
def inert_repo(tmp_path: Path) -> Path:
    return init_git_repo(
        tmp_path / "inert",
        files={
            "alpha/one.py": "x = 1\n",
            "alpha/sub/two.py": "y = 2\n",
            "beta/three.py": "z = 3\n",
        },
    )


@pytest.fixture
def destructive_find(monkeypatch: pytest.MonkeyPatch) -> None:
    # The effect classifier is mocked to "modifies" so the harmless read-only traversal below is
    # analyzed as a modifying one; the traversal itself stays a plain inert read query.
    monkeypatch.setattr(shell_commands, "_find_is_destructive", lambda _args: True)


def test_lock_overlap_scoped_and_unscoped(inert_repo: Path, destructive_find: None) -> None:
    # A selected directory conservatively covers a locked file at, under, or above it, and a
    # locked glob may cover paths under the selected directory (fail closed under the lock).
    query = "find alpha -name 'one.py'"
    assert _run(inert_repo, query, _locked_scope("alpha/one.py")) is not None
    denial = _run(inert_repo, query, _locked_scope("alpha/sub/two.py"))
    assert denial is not None and "covers locked test" in denial
    assert _run(inert_repo, query, _locked_scope("alpha")) is not None
    assert _run(inert_repo, "find alpha", _locked_scope("alpha/**/t*.py")) is not None
    # Unscoped: with no scope lock the same traversal decision path has nothing to compare.
    assert _run(inert_repo, query, None, POLICY) is None


def test_lock_overlap_disjoint_and_missing(
    inert_repo: Path, tmp_path: Path, destructive_find: None
) -> None:
    # Disjoint literal lock: a selected directory that holds no locked path stays allowed, and a
    # differently spelled glob prefix names another tree, so it cannot cover anything selected.
    assert _run(inert_repo, "find alpha", _locked_scope("beta/three.py")) is None
    assert _run(inert_repo, "find alpha", _locked_scope("alphonse/**")) is None
    # Literal glob boundary: a sibling directory whose name shares a prefix stays disjoint.
    assert _run(inert_repo, "find alpha", _locked_scope("alpha2/**")) is None
    # Missing: a start point outside the repository root (and covering nothing in it) resolves
    # to no in-repo path, so the overlap decision has no rel to compare and stays allowed.
    (tmp_path / "outside").mkdir(exist_ok=True)
    assert _run(inert_repo, "find ../outside", _locked_scope("alpha/one.py")) is None
    # Without a lock list the decision is vacuous even for a wide traversal.
    assert _run(inert_repo, "find alpha", _locked_scope()) is None
