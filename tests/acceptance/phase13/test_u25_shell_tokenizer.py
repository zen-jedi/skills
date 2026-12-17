"""P13.U25 draft. Only the real pretool receives the command text, as JSON data."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "scripts/lcb.py").is_file())
sys.path.insert(0, str(ROOT / "tests/acceptance/phase13"))
from p13_helpers import LCB, PY, clean_env, lcb, new_repo  # noqa: E402

POLICY = {
    "schema_version": "1.0",
    "verify_commands": [[PY, "-c"]],
    "ci_commands": [[PY, "-c", "pass"]],
    "protected_paths": ["migrations/**"],
    "approvers": [],
    "locked_tests": [],
}
FILES = {
    ".gitignore": ".lcb/\n__pycache__/\n",
    "src/a.py": "a = 1\n",
    "docs/readme": "docs\n",
    "migrations/001.sql": "select 1;\n",
}
BOTH = ("policy", "scope")


def make_repo(parent: Path, mode: str) -> Path:
    files = dict(FILES)
    if mode not in ("none", "scope-only"):
        files[".lcb-policy.json"] = json.dumps(POLICY) + "\n"
    repo = new_repo(parent / "repo", files)
    if mode in ("scope", "scope-only", "stop"):
        stop = mode == "stop"
        _, res = lcb(
            repo, "triage", "--targets", "migrations/001.sql" if stop else "src/a.py",
            "--verification-cmd", f"{PY} -c pass", "--allowed-paths", "src/**", "tests/**",
            rc=4 if stop else 0,
        )
        assert res["scope"]["lane"] == ("stop_for_human" if stop else "direct"), res
    return repo


@pytest.fixture(scope="module")
def repos(tmp_path_factory):
    return {m: make_repo(tmp_path_factory.mktemp("u25_" + m), m) for m in (*BOTH, "stop", "none", "scope-only")}


def decide(repo: Path, command: str) -> str:
    data = {"cwd": str(repo), "tool_name": "Bash", "tool_input": {"command": command}}
    proc = subprocess.run(
        [PY, str(LCB), "--repo", str(repo), "guard", "--mode", "hook-zcode-pretool"],
        input=json.dumps(data), cwd=repo, env=clean_env(repo.parent / ".p13-home"),
        text=True, capture_output=True, timeout=30, check=True,
    )
    result = json.loads(proc.stdout)
    hook = result["hookSpecificOutput"]
    assert hook["hookEventName"] == "PreToolUse", result
    decision = hook["permissionDecision"]
    assert decision in ("allow", "deny"), result
    if decision == "deny":
        assert result["continue"] is False, result
        reason = hook["permissionDecisionReason"]
        assert reason == result["reason"] and "Next:" in reason, result
        assert not reason.startswith("LCB guard failed:"), result
    else:
        assert result.get("continue", True) is True, result
    return decision


# Labels are stable test ids. The W18 six are kept in the order recorded in FOLLOWUPS.
W18 = {
    "later-write": """bash -c 'echo >/dev/null; for f do rm "$f"; done' x migrations/001.sql""",
    "comment-quote": """bash -c 'rm "$1"' x migrations/001.sql # it's""",
    "quoted-operator": """bash -c 'rm "$2"' x '>' migrations/001.sql""",
    "parallel-jobs": """parallel -j 4 bash -c 'rm "$1"' x ::: migrations/001.sql""",
    "fish-argv": "fish -c 'rm $argv' migrations/001.sql",
    "subshell-cwd": """bash -c '(cd migrations && rm "$1")' x 001.sql""",
}
W19 = {
    "loop": 'for f in migrations/001.sql; do rm "$f"; done',
    "after-comment": '# x\nfor f in migrations/001.sql; do rm "$f"; done',
    "continued-line": "for f in migrations/001.sql; do rm \\\n\"$f\"; done",
    "while-input": "while read f; do nice rm \"$f\"; done <<< migrations/001.sql",
    "conditional": "for f in migrations/001.sql; do if true; then rm \"$f\"; fi; done",
    "body-cwd": "for f in 001.sql; do cd migrations; rm \"$f\"; done",
    "function": 'f(){ rm "$1"; }; f migrations/001.sql',
    "keyword-function": 'function g { rm "$1"; }; g migrations/001.sql',
    "case-subshell": 'f() ( case x in *) rm "$1";; esac ); f migrations/001.sql',
    "ansi-command": "$'rm' migrations/001.sql",
    "ansi-script": "bash -c $'rm migrations/001.sql'",
    "locale-command": '$"rm" migrations/001.sql',
    "ansi-zero-prefix": r"$'\0'rm migrations/001.sql",
    "ansi-zero-part": r"$'r\0'm migrations/001.sql",
    "arithmetic-shift": "echo $((1<<true))\nfor f in migrations/001.sql; do rm \"$f\"; done\ntrue",
    "quoted-delimiter": "cat <<E\"O\"F\nx\nEOF\nfor f in migrations/001.sql; do rm \"$f\"; done\nE",
    "heredoc-function": "g ( ) { rm \"$1\"; }; g migrations/001.sql << EOF\nx\nEOF",
    "background-redirect": """bash -c 'echo >/dev/null & nice truncate -s0 "$1"' x migrations/001.sql""",
    "apostrophe-arg": "bash -c 'true & rm $1' x migrations/001.sql \"'\"",
    "redirect-arg": """bash -c 'true & rm "$2"' x '<' migrations/001.sql""",
    "builtin-cwd": """bash -c 'builtin cd migrations && rm "$1"' x 001.sql""",
    "indirect-zero": """bash -c 'for f in "${!#}"; do rm "$f"; done' migrations/001.sql""",
    "slice-zero": """bash -c 'for f in "${@:0}"; do rm "$f"; done' migrations/001.sql""",
}
OCCURRENCES = {
    "decoy": "echo 'p;q & rm 001.sql & r'; cd migrations; echo 'a;b' & rm 001.sql",
    "middle-cwd": "cd docs; echo 'a;b' & touch src/x.py; cd ..",
    "pipe-both": "true |& rm migrations/001.sql",
}
READS = {
    "reserved-as-argument": "grep -w for src/a.py",
    "quoted-list": 'for f in "$@"; do echo "$f"; done',
    "command-substitution": 'for f in $(ls src); do cat "src/$f"; done',
    "quoted-pipe": 'for f in src/*.py; do grep -E "a|b" "$f"; done',
    "if-body": 'for f in src/*.py; do if test -f "$f"; then cat "$f"; fi; done',
    "subshell-read": 'for d in src; do (cd "$d" && ls); done',
    "implicit-list": 'for f do echo "$f"; done',
    "read-function": 'greet(){ echo "hi $1"; }; greet x',
    "heredoc-data": "cat << EOF\nformat before\nEOF",
    "tab-heredocs": "cat <<-'A' <<B\n\tfor\n\tA\nhello\nB",
    "ansi-data": r"printf $'a\tb'",
    "nested-read": "bash -c \"bash -c \\\"bash -c 'bash -c ls'\\\"\"",
    "fd-dup": """bash -c 'grep foo "$1" 2>&1' x migrations/001.sql""",
    "literal-hash": "printf '%s' src/a#b",
    "trace-read": """echo 'x;y' & bash -c 'cat "$1"' x src/a.py""",
    "amp-data": "echo 'a;b & c' && ls src",
    "four-operators": "true && ls src || ls docs | cat",
    "read-while": 'while read l; do echo "$l"; done < src/a.py',
}
PINS = {
    "file-after-cd": "cd src; true & touch new.py",
    "nested-fish": r"""cd "$D"; fish -c 'bash -c "rm \"\$1\"" x 001.sql'""",
    "positional": """bash -c 'rm "$1"' x migrations/001.sql""",
    "background": "true & rm migrations/001.sql",
    "repeated-text": "true & rm 001.sql; cd migrations; true & rm 001.sql",
    "repeated-cwd": "cd src; true & rm 001.sql; cd ../migrations; true & rm 001.sql",
    "after-fd": "true 2>&1& rm migrations/001.sql",
    "comment-policy": "ls # x & rm migrations/001.sql",
    "direct-deny": "rm migrations/001.sql",
    "direct-allow": "touch src/new.py",
    "outside-src": "touch docs/new.txt",
    "dynamic-loop": 'for f in src/a.py; do rm "$f"; done',
    "static-loop": "for i in 1; do touch src/new.py; done",
    "safe-comment": "ls # it's fine",
    "malformed-script": """bash -c 'for f in migrations/001.sql; do rm "$f"; done\necho "'""",
    "unfinished": "for f in src; do rm \"$f\"",
    "missing-terminator": "cat <<EOF\nhello",
    "malformed-quote": "echo 'open",
    "segment-max": " & ".join(["true"] * 256),
    "segment-over": " & ".join(["true"] * 257),
}


# Keep security cases, harmless reads and legacy decisions independently selectable.
@pytest.mark.parametrize("mode", BOTH)
@pytest.mark.parametrize("case", W18)
def test_w18(repos, case, mode):
    assert decide(repos[mode], W18[case]) == "deny", (mode, case)


@pytest.mark.parametrize("mode", BOTH)
@pytest.mark.parametrize("case", W19)
def test_w19(repos, case, mode):
    assert decide(repos[mode], W19[case]) == "deny", (mode, case)


@pytest.mark.parametrize("mode", BOTH)
@pytest.mark.parametrize("case", READS)
def test_read(repos, case, mode):
    assert decide(repos[mode], READS[case]) == "allow", (mode, case)


@pytest.mark.parametrize("mode", BOTH)
@pytest.mark.parametrize("case", OCCURRENCES)
def test_occurrence(repos, case, mode):
    want = "allow" if (case, mode) == ("middle-cwd", "policy") else "deny"
    assert decide(repos[mode], OCCURRENCES[case]) == want, (mode, case)


def expectations():
    allowed = {"file-after-cd", "direct-allow", "safe-comment", "static-loop", "segment-max", "malformed-quote"}
    for case, command in PINS.items():
        for mode in BOTH:
            allow = case in allowed or (case, mode) == ("outside-src", "policy")
            yield pytest.param(command, mode, "allow" if allow else "deny", id=f"{case}-{mode}")
    cases = W18 | W19 | READS | PINS
    for case in (
        "loop", "function", "ansi-command", "quoted-operator", "quoted-list", "direct-allow",
        "direct-deny", "positional", "nested-fish", "segment-over", "unfinished", "malformed-quote",
    ):
        command = cases[case]
        for mode in ("none", "stop", "scope-only"):
            allow = (
                mode == "none" or case in ("quoted-list", "malformed-quote")
                or (case, mode) == ("direct-allow", "scope-only")
            )
            yield pytest.param(command, mode, "allow" if allow else "deny", id=f"{case}-{mode}")


@pytest.mark.parametrize(("command", "mode", "expected"), list(expectations()))
def test_boundary(repos, command, mode, expected):
    assert decide(repos[mode], command) == expected, (mode, command)


# The lexer boundary is deliberately small. Keep these checks separate from the hook
# matrix so a missing implementation never prevents collection or hides working controls.
def scanner(monkeypatch):
    path = ROOT / "scripts/lib/shell_tokens.py"
    assert path.is_file(), "P13.U25 requires the shared shell_tokens module"
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    from lib import shell_tokens

    assert Path(shell_tokens.__file__).resolve() == path.resolve()
    return shell_tokens


def stream(module, source):
    tokens = module.tokenize(source)
    assert isinstance(tokens, tuple) and tokens
    end = 0
    for token in tokens:
        assert end <= token.start < token.end <= len(source)
        assert not source[end:token.start].strip(" \t"), "unaccounted source span"
        end = token.end
    assert not source[end:].strip(" \t")
    return tokens


def test_typed_words_operators_and_occurrences(monkeypatch):
    module = scanner(monkeypatch)
    source = """echo λ '>' "a;b" 2>&1& echo λ |& cat # it's\nls"""
    tokens = stream(module, source)
    assert [(t.kind, source[t.start:t.end]) for t in tokens] == [
        ("WORD", "echo"), ("WORD", "λ"), ("WORD", "'>'"), ("WORD", '"a;b"'),
        ("REDIR", "2>&"), ("WORD", "1"), ("OP", "&"), ("WORD", "echo"), ("WORD", "λ"),
        ("OP", "|&"), ("WORD", "cat"), ("COMMENT", "# it's"), ("OP", "\n"), ("WORD", "ls"),
    ]
    assert [(t.value, t.quoted) for t in tokens[1:4]] == [("λ", False), (">", True), ("a;b", True)]
    assert tokens[0].start != tokens[7].start
    words = stream(module, """for f in src; do echo 'for' done; done""")
    assert [t.value for t in words if t.kind == "RESERVED"] == ["for", "in", "do", "done"]
    assert [t.value for t in words if t.kind == "WORD"] == ["f", "src", "echo", "for", "done"]


def test_heredocs_have_boundaries_and_expansion_modes(monkeypatch):
    module = scanner(monkeypatch)
    source = 'cat <<-E"O"F <<B\n\tfor & x\n\tEOF\n$(ls src)\nB\necho $((1<<x))'
    tokens = stream(module, source)
    assert [t.value for t in tokens if t.kind == "REDIR"] == ["<<-", "<<"]
    bodies = [t for t in tokens if t.kind == "HEREDOC"]
    assert [(source[t.start:t.end], t.quoted) for t in bodies] == [
        ("\tfor & x\n\tEOF\n", True), ("$(ls src)\nB\n", False),
    ]
    assert [t.value for t in tokens if t.kind == "OP"] == ["\n"]
    assert source[tokens[-1].start:tokens[-1].end] == "$((1<<x))"
    assert tokens[-1].kind == "WORD"


def test_one_reader_serves_the_live_guard(monkeypatch, repos):
    module = scanner(monkeypatch)
    from lib import guard, positional_params, shell_guard

    def retired(*args, **kwargs):
        pytest.fail("the live guard re-entered an independent segment reader")

    class OldSplitter:
        split = staticmethod(retired)

    monkeypatch.setattr(shell_guard, "_SHELL_SPLIT_RE", OldSplitter(), raising=False)
    monkeypatch.setattr(positional_params, "_scan_segments", retired, raising=False)
    real = module.tokenize
    seen = []

    def traced(source, *args, **kwargs):
        seen.append(source)
        return real(source, *args, **kwargs)

    monkeypatch.setattr(module, "tokenize", traced)
    repo = repos["policy"]

    def check(source):
        return shell_guard._check_run_command(
            repo, repo, None, source, set(), POLICY, check_write=guard._check_proposed_write,
        )

    line = READS["trace-read"]
    assert check(line) is None
    assert seen == [line, 'cat "$1"']
    seen.clear()
    assert check(W18["quoted-operator"]) is not None
    assert seen.count(W18["quoted-operator"]) == 1

    def incomplete(*args, **kwargs):
        raise module.ShellSyntaxError("incomplete shell input")

    monkeypatch.setattr(module, "tokenize", incomplete)
    reason = check("ls src")
    assert reason and "Next:" in reason, "a failed scan must never fall back to a partial allow"
