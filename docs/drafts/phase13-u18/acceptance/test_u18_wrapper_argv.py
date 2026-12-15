"""P13.U18 (FOLLOWUPS lines ~312, ~313 and the still-open part of ~52): wrapper-prefix argv parsing.

The debt-w1b deny-only additions read wrapper and shell argv conservatively: any short cluster
carrying `o`/`O` is refused (`bash -euo pipefail -c '<anything>'`), `TAR_OPTIONS` in the environment
is checked even for `cpio` (which never reads that variable, so `TAR_OPTIONS=-v cpio -i
--no-absolute-filenames` is refused), a destructive `find` start point is charged for every non-test
entry under it whatever the predicate selects (`find big -name '*.pyc' -delete` over a directory with
more than `max_nontest_files` non-test entries is refused by the cap), and the wrapper option readers
skip a value option inside a cluster or abbreviated (`env -iu X -C src rm ../README.md` runs the `rm`
from `src/` unchecked), skip `sudo -a`/`-c` values, and re-join the `env -S` split without quoting.

P13.U18 fixes the argv reading in those deny-only functions only: an `o`/`O` cluster is read
exactly as bash reads it — each `o`/`O` consumes the NEXT unconsumed argv word, in order (bash's
`parse_shell_options`; `bash -abouo emacs ignoreeof`), and the lift is bash-only (`sh`, `zsh` and
every other shell keep today's refusal) — `TAR_OPTIONS` is consulted only for the tools that read
it (tar/bsdtar/gtar), a `find` start point's nontest charge counts only the entries the
traversal's `-name`/`-iname` patterns can select (a plain AND of literal-plus-glob patterns before
one `-delete`; anything else keeps the full charge), and the wrapper readers know clusters,
unambiguous long abbreviations, `sudo -a`/`-c`, the attached `env -iS'…'` form and the `env -S`
split's quoting. The contract is "no new allow of anything main denies for a real write": every
lifted false block is paired in this file with a true block that stays denied, and the wrapper
fixes only add denials.

Behavioral: the public `lcb.py guard --mode hook-zcode-pretool` CLI as a subprocess on a synthetic
repo with a `direct`-lane scope (`src/**`, `tests/**`, `big/**` allowed; `migrations/**` protected by
the committed policy), built with `p13_helpers`.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from p13_helpers import LCB, PY, clean_env, git, lcb, new_repo

FILES = {
    ".gitignore": ".lcb/\n__pycache__/\n",
    "README.md": "# fixture\n",
    "src/__init__.py": "",
    "src/app.py": "def f():\n    return 1\n",
    "tests/test_app.py": "from src.app import f\n\n\ndef test_f():\n    assert f() == 1\n",
    "migrations/001.sql": "create table t (id int);\n",
}
BIG_TXT = 12  # more than max_nontest_files (10): the directory alone would hit the cap
BIG_PYC = 3   # the subset a `-name '*.pyc'` predicate selects
SUB_TXT = 12  # big/sub holds more non-test files than the cap on its own (the -exec paired block)


def _repo(tmp_path: Path) -> Path:
    repo = new_repo(tmp_path / "repo", FILES)
    big = repo / "big"
    big.mkdir()
    for i in range(BIG_TXT):
        (big / f"f{i}.txt").write_text("x\n")
    for i in range(BIG_PYC):
        (big / f"g{i}.pyc").write_bytes(b"\0")
    sub = big / "sub"
    sub.mkdir()
    for i in range(SUB_TXT):
        (sub / f"s{i}.txt").write_text("x\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "big dir")
    lcb(repo, "triage", "--targets", "src/app.py", "--allowed-paths", "src/**", "tests/**", "big/**",
        "--verification-cmd", "true", rc=0)
    return repo


def _pretool(repo: Path, command: str) -> tuple[str, str]:
    """(permission decision, reason) from one `hook-zcode-pretool` Bash call."""
    payload = {"cwd": str(repo), "tool_name": "Bash", "tool_input": {"command": command}}
    proc = subprocess.run(
        [PY, str(LCB), "--repo", str(repo), "guard", "--mode", "hook-zcode-pretool"],
        cwd=repo, env=clean_env(repo.parent / ".p13-home"), input=json.dumps(payload),
        capture_output=True, text=True, timeout=240, check=False,
    )
    out = json.loads(proc.stdout) if proc.stdout.strip() else {}
    hook = out.get("hookSpecificOutput", {})
    decision = hook.get("permissionDecision") or out.get("decision", "missing")
    reason = str(hook.get("permissionDecisionReason") or out.get("reason", ""))
    return decision, reason


# --- RED: bash reads an o/O cluster exactly, so a benign script under it is allowed ----------------------


def test_a_benign_script_under_an_o_cluster_is_allowed(tmp_path: Path) -> None:
    """`bash -euo pipefail -c '<anything>'` is the false block of debt-w1b review round 2: any
    cluster carrying `o`/`O` is refused under a scope or a policy because the option that takes a
    value makes the script position unreadable. Bash reads the cluster exactly — each `o`/`O` in a
    cluster consumes the NEXT unconsumed argv word, in order (bash's `parse_shell_options`;
    `bash -abouo emacs ignoreeof` consumes both words) — so the script is recoverable and
    checkable: a read-only script is allowed, exactly like the spelled-out `bash -o pipefail -c
    'ls src'` already is. The lift is bash-only: `sh`, `zsh` and every other shell keep today's
    refusal (they read clusters differently, and `sh` is not always bash)."""
    repo = _repo(tmp_path)
    decision, reason = _pretool(repo, "bash -euo pipefail -c 'ls src'")
    assert decision == "allow", reason
    decision, reason = _pretool(repo, "bash -eo pipefail -c 'cat src/app.py'")
    assert decision == "allow", reason
    # the o is mid-cluster: it still consumes the NEXT word (pipefail), not the rest of the cluster
    decision, reason = _pretool(repo, "bash -eou pipefail -c 'ls src'")
    assert decision == "allow", reason
    # two o/Os consume two words in order
    decision, reason = _pretool(repo, "bash -oo pipefail errexit -c 'ls src'")
    assert decision == "allow", reason


def test_a_state_deleting_script_under_an_o_cluster_stays_denied(tmp_path: Path) -> None:
    """Paired true block: the same cluster shape with a script that deletes LCB state must stay
    denied (the recovered script goes through main's own checks, which deny it)."""
    repo = _repo(tmp_path)
    decision, reason = _pretool(repo, "bash -euo pipefail -c 'rm .lcb/scope.json'")
    assert decision == "deny", reason
    assert ".lcb" in reason or "LCB state" in reason, reason


def test_a_protected_write_under_an_o_cluster_stays_denied(tmp_path: Path) -> None:
    """Paired true block: the recovered script that writes a policy-protected path is denied by
    main's own write check, so reading the cluster cannot loosen a real-write denial. The
    mid-cluster and double-`o` shapes here are exactly the ones a WRONG cluster reading would
    mis-parse (review round 1): a reader that made the rest of the cluster the `-o` value
    (`-eou` -> `-o u`) would recover `bash pipefail -c '...'`, which main allows for a protected
    write (measured), and a reader that stopped at the first `o` would recover `bash pipefail
    errexit -c '...'`, which main allows too — these pin that the reader consumes the NEXT word for
    each `o`/`O` and checks the real script."""
    repo = _repo(tmp_path)
    decision, reason = _pretool(repo, "bash -euo pipefail -c 'rm migrations/001.sql'")
    assert decision == "deny", reason
    # -eou pipefail is -e -o pipefail (the o consumes the next word), so -c's script is checked
    decision, reason = _pretool(repo, "bash -eou pipefail -c 'rm migrations/001.sql'")
    assert decision == "deny", reason
    # -oo pipefail errexit is -o pipefail -o errexit (two o's, two words, in order)
    decision, reason = _pretool(repo, "bash -oo pipefail errexit -c 'rm README.md'")
    assert decision == "deny", reason


def test_an_o_cluster_with_c_inside_is_read_as_bash_reads_it(tmp_path: Path) -> None:
    """Review round 1: the `-co`/`-oc` shapes, pinned as paired true blocks. In both, the `o`/`O`
    consumes the first word after the cluster (`pipefail`, the option name) and `-c` consumes the
    second (the script) — measured: `bash -co pipefail 'echo D'` and `bash -oc pipefail 'echo E'`
    both run the script. A reader that treats `pipefail` as the `-c` script would check the wrong
    word and allow the real script, so both cluster orders are pinned with a protected write in the
    script slot."""
    repo = _repo(tmp_path)
    decision, reason = _pretool(repo, "bash -co pipefail 'rm migrations/001.sql'")
    assert decision == "deny", reason
    decision, reason = _pretool(repo, "bash -oc pipefail 'rm migrations/001.sql'")
    assert decision == "deny", reason


def test_other_shells_keep_today_s_cluster_refusal(tmp_path: Path) -> None:
    """Paired true block (review round 1): the lift is bash-only. `sh`, `zsh`, `dash` and every
    other shell keep today's `o`/`O` cluster refusal — they read short clusters differently (zsh
    takes the rest of the cluster as the value), and `sh` is not always bash, so reading it as bash
    would be a guess, not a reading."""
    repo = _repo(tmp_path)
    for line in ("sh -euo pipefail -c 'ls src'", "zsh -euo pipefail -c 'ls src'"):
        decision, reason = _pretool(repo, line)
        assert decision == "deny", (line, reason)


# --- RED: TAR_OPTIONS is consulted only for the tools that read it ---------------------------------------


def test_tar_options_with_cpio_no_absolute_filenames_is_allowed(tmp_path: Path) -> None:
    """The false block of debt-w1b review round 2: `TAR_OPTIONS` in the environment is checked even
    for `cpio`, which never reads that variable, so a benign value together with
    `cpio -i --no-absolute-filenames` is refused. The extraction runs from a directory outside the
    repository (a `cd` segment), so the state lane's own destination check does not fire and only
    the `TAR_OPTIONS` check can deny. After P13.U18 the environment check applies only to
    tar/bsdtar/gtar; cpio keeps its own argv check unchanged."""
    repo = _repo(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    decision, reason = _pretool(repo, f"cd {outside} && TAR_OPTIONS=-v cpio -i --no-absolute-filenames < /dev/null")
    assert decision == "allow", reason


def test_tar_options_with_an_absolute_names_tar_stays_denied(tmp_path: Path) -> None:
    """Paired true block: `TAR_OPTIONS` carrying `--absolute-names` before a tar extraction keeps
    today's denial (tar reads the variable, so the members can resolve outside the extraction
    directory)."""
    repo = _repo(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    decision, reason = _pretool(repo, f"cd {outside} && TAR_OPTIONS=--absolute-names tar -xf a.tar")
    assert decision == "deny", reason
    assert "TAR_OPTIONS" in reason, reason


def test_cpio_without_no_absolute_filenames_stays_denied(tmp_path: Path) -> None:
    """Control: cpio's own argv check is unchanged — `cpio -i` without `--no-absolute-filenames`
    keeps today's denial, with or without a `TAR_OPTIONS` prefix."""
    repo = _repo(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    decision, reason = _pretool(repo, f"cd {outside} && cpio -i < /dev/null")
    assert decision == "deny", reason
    decision, reason = _pretool(repo, f"cd {outside} && TAR_OPTIONS=-v cpio -i < /dev/null")
    assert decision == "deny", reason


# --- RED: a find start point is charged for what its predicate can select --------------------------------


def test_a_narrow_find_predicate_over_a_big_directory_is_allowed(tmp_path: Path) -> None:
    """The false block of debt-w1b review round 2: a destructive `find` over a directory holding
    more than `max_nontest_files` non-test entries is refused by the cap although its `-name
    '*.pyc'` predicate selects only a small subset. After P13.U18 the nontest charge counts only
    the entries the traversal's `-name`/`-iname` patterns can match — and only when the whole
    expression is an AND of `-name`/`-iname` tests, each pattern literal characters plus `*` and
    `?`, ending in one `-delete`; anything else keeps the full charge; the write check on each
    selected entry is unchanged."""
    repo = _repo(tmp_path)
    decision, reason = _pretool(repo, "find big -name '*.pyc' -delete")
    assert decision == "allow", reason


def test_an_or_or_reversed_find_keeps_the_full_charge(tmp_path: Path) -> None:
    """Paired true blocks (review round 1): the narrowed charge applies only to a plain AND of
    `-name`/`-iname` tests before one `-delete`. An `-o` makes the `-delete` an alternative of the
    whole expression (every entry matches), and a `-delete` before the `-name` still deletes every
    entry as find evaluates it, so both keep today's full charge and the cap denial."""
    repo = _repo(tmp_path)
    decision, reason = _pretool(repo, "find big -name '*.pyc' -o -delete")
    assert decision == "deny", reason
    assert "non-test files" in reason, reason
    decision, reason = _pretool(repo, "find big -delete -name '*.pyc'")
    assert decision == "deny", reason
    assert "non-test files" in reason, reason


def test_a_find_pattern_the_reader_cannot_narrow_keeps_the_full_charge(tmp_path: Path) -> None:
    """Paired true block (review round 1): a bracket pattern (`[^g]*`) is not one of the literal
    characters plus `*`/`?` the narrowing reads, so the charge keeps today's full count (fail
    closed: the cap, not the guard's sight, is the limit being lifted)."""
    repo = _repo(tmp_path)
    decision, reason = _pretool(repo, "find big -name '[^g]*' -delete")
    assert decision == "deny", reason
    assert "non-test files" in reason, reason


def test_a_find_with_exec_keeps_the_full_charge(tmp_path: Path) -> None:
    """Paired true block (review round 1): `-exec`/`-execdir`/`-ok` anywhere in the expression
    keeps the full charge — the narrowing reads only `-name`/`-iname` tests and one `-delete`, and
    an `-exec rm -rf {} +` over a start point whose subdirectory alone exceeds the cap must not
    slip under it through the `-name sub` predicate (the subdirectory's own files are the `rm`'s
    targets, not the predicate's)."""
    repo = _repo(tmp_path)
    decision, reason = _pretool(repo, "find big -name sub -exec rm -rf {} +")
    assert decision == "deny", reason
    assert "non-test files" in reason, reason


def test_a_bare_find_over_a_big_directory_stays_denied(tmp_path: Path) -> None:
    """Paired true block: the same traversal without a narrowing predicate deletes every entry, so
    the cap denial stays (the literal `rm` of the same files is denied by the same cap)."""
    repo = _repo(tmp_path)
    decision, reason = _pretool(repo, "find big -delete")
    assert decision == "deny", reason
    assert "non-test files" in reason, reason


def test_a_find_over_a_protected_directory_stays_denied(tmp_path: Path) -> None:
    """Paired true block: a destructive `find` whose start point holds a path outside
    `allowed_paths` (the policy-protected `migrations/`) keeps today's denial, whatever the
    predicate."""
    repo = _repo(tmp_path)
    decision, reason = _pretool(repo, "find migrations -name '*.pyc' -delete")
    assert decision == "deny", reason


# --- RED: the wrapper readers know clusters, abbreviations, sudo -a/-c and env -S quoting ----------------


def test_a_value_option_inside_a_cluster_or_abbreviated_is_read(tmp_path: Path) -> None:
    """The still-open part of FOLLOWUPS line ~52: `env -iu X -C src rm ../README.md` runs the `rm`
    from `src/` today with no chdir view at all (the cluster `-iu` hides the `-u`, so the scan stops
    at `X`), and the abbreviated `--uns` does the same. After P13.U18 the wrapper readers parse
    clusters and unambiguous long abbreviations exactly, so the inner command is checked from the
    changed directory and the escaping write is denied, exactly like the spelled-out `env -u X -C
    src rm ../README.md` already is. (The FOLLOWUPS line also lists `env -iuC -C …`: env reads
    `-iuC` as `-i`, `-u` with the attached value `C`, so no chdir happens and `src` is the command —
    measured, real env errors on it; that spelling is not a chdir gap, so it is not pinned here.)"""
    repo = _repo(tmp_path)
    for line in (
        "env -iu X -C src rm ../README.md",
        "env --uns X -C src rm ../README.md",
        "sudo -nu root -D src rm ../README.md",
    ):
        decision, reason = _pretool(repo, line)
        assert decision == "deny", (line, reason)


def test_the_spelled_out_wrapper_forms_keep_today_s_denial(tmp_path: Path) -> None:
    """Control: the spelled-out value options keep today's chdir denial, byte for byte the same
    reason family (the new readers must not loosen them)."""
    repo = _repo(tmp_path)
    for line in ("env -u X -C src rm ../README.md", "env -C src rm ../README.md"):
        decision, reason = _pretool(repo, line)
        assert decision == "deny", (line, reason)


def test_an_in_scope_wrapper_chdir_stays_allowed(tmp_path: Path) -> None:
    """Control: no over-blocking — the spelled-out and the clustered chdir to an allowed directory
    with an in-scope target stay allowed."""
    repo = _repo(tmp_path)
    decision, reason = _pretool(repo, "env -C src cat app.py")
    assert decision == "allow", reason


def test_sudo_a_and_c_values_are_skipped(tmp_path: Path) -> None:
    """The still-open part of line ~52: `sudo -a <path>`/`-c <class>` take a value the readers do
    not know, so `-D src` after them is read as the value's word and the chdir view is lost. After
    P13.U18 they are value options, so the inner command is checked from the changed directory."""
    repo = _repo(tmp_path)
    for line in ("sudo -a /tmp/x -D src rm ../README.md", "sudo -c 'x' -D src rm ../README.md"):
        decision, reason = _pretool(repo, line)
        assert decision == "deny", (line, reason)


def test_the_attached_env_s_form_is_read(tmp_path: Path) -> None:
    """The still-open part of line ~52: the attached `env -iS'…'` form. Measured on `f305711`:
    `env -iS'rm migrations/001.sql'` is ALLOWED today (the `-S` glued to `-i` hides the split
    string from the reader, so the `rm` of the protected path is never seen), and real env runs it
    (the split string is `rm migrations/001.sql`). After P13.U18 the reader reads the attached
    `-S` value and re-parses the split string keeping its quoting, so the protected write is
    denied, exactly like the detached `env -S '…'` form already is."""
    repo = _repo(tmp_path)
    decision, reason = _pretool(repo, "env -iS'rm migrations/001.sql'")
    assert decision == "deny", reason


def test_env_s_quoting_is_kept_through_the_re_parse(tmp_path: Path) -> None:
    """Control (review round 1): the detached `env -S '…'` form with a quoted word inside the
    split string already denies on main (measured: `Blocked write outside allowed_paths:
    'migrations/a b.sql'`), so it pins that the new reader does not loosen it — the split word
    stays one word through the re-parse and the one protected path it names is what the denial
    names."""
    repo = _repo(tmp_path)
    decision, reason = _pretool(repo, "env -S 'rm \"migrations/a b.sql\"'")
    assert decision == "deny", reason
    assert "migrations/a b.sql" in reason, reason


# --- Controls (pass today, must keep passing) -------------------------------------------------------------


def test_main_s_own_denials_are_unchanged(tmp_path: Path) -> None:
    """Main's own outputs stay unchanged: a protected write, a state deletion and an out-of-scope
    write keep today's decisions AND today's refusal reasons (both compared, not just the decision;
    the reason's stable head is pinned — its `Next:` hint embeds the repo's absolute path, so the
    tail cannot be pinned across runs), and a plain read stays allowed. The expected decisions and
    reason heads were recorded on `f305711` (origin/main) before this unit was drafted."""
    repo = _repo(tmp_path)
    for line, want_decision, want_reason_start in (
        ("rm migrations/001.sql", "deny", "Blocked write outside allowed_paths: 'migrations/001.sql'"),
        ("rm .lcb/scope.json", "deny", "Blocked command that names LCB state"),
        ("rm big/f0.txt", "allow", ""),
        ("cat src/app.py", "allow", ""),
        ("bash -c 'ls src'", "allow", ""),
        ("bash -o pipefail -c 'ls src'", "allow", ""),
    ):
        decision, reason = _pretool(repo, line)
        assert decision == want_decision, (line, decision, reason)
        assert reason.startswith(want_reason_start), (line, reason)


def test_guard_py_stays_within_its_line_cap() -> None:
    """`scripts/lib/guard.py` is not touched by this unit: it stays within the frozen cap of 2433
    lines (2419 on main). Green before and after."""
    module = Path(__file__).resolve().parents[3] / "scripts" / "lib" / "guard.py"
    lines = module.read_text(encoding="utf-8").splitlines()
    assert len(lines) <= 2433, f"scripts/lib/guard.py is {len(lines)} lines, over the 2433-line cap"


def test_shell_guard_py_stays_within_its_line_budget() -> None:
    """`scripts/lib/shell_guard.py` has no frozen cap; this unit states one so the implementing
    session cannot grow it without a spec change: 2192 lines on main plus at most 120 net lines
    (the four argv readers and their tests' shared helpers live in the deny-only functions)."""
    module = Path(__file__).resolve().parents[3] / "scripts" / "lib" / "shell_guard.py"
    lines = module.read_text(encoding="utf-8").splitlines()
    assert len(lines) <= 2312, f"scripts/lib/shell_guard.py is {len(lines)} lines, over the 2312-line budget"
