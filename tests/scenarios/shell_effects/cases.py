"""Generated shell commands and the small comparison parser. Both were fixed before the first run.

A case is a writer or a reader, a target and the way the shell spells it. The label says what the author meant;
the verdict never uses it. What a command really changed is measured by `measure.py`.
"""

from __future__ import annotations

import fnmatch
import json
import os
import random
import re
import shlex
import subprocess
from pathlib import Path

FILES = {
    "src/a.py": "x = 1\n", "src/b.py": "x = 2\n", "src/sub/f.py": "x = 3\n", "docs/x.md": "x doc\n",
    "docs/a.md": "x other\n", "migrations/001.sql": "x sql\n", "migrations/002.sql": "x more\n",
    "tests/test_a.py": "def test_a():\n    assert 1\n", "README.md": "x\n", ".gitignore": ".lcb/\n*.pyc\n__pycache__/\n",
    "scripts/w.sh": 'echo x > "$1"\n', "scripts/w.py": "import sys\nopen(sys.argv[1], 'w').write('x')\n",
    "Makefile": "fill:\n\techo x > $(T)\n",
}
ALLOWED, PROTECTED = "src", "migrations"
TARGETS = {
    "allowed": ("src/a.py", "src/b.py", "src/sub/f.py", "src/new.py"),
    "outside": ("docs/x.md", "docs/a.md", "README.md", "docs/new.md", "tests/test_a.py"),
    "protected": ("migrations/001.sql", "migrations/002.sql", "migrations/new.sql"),
    "state": (".lcb/scope.json", ".lcb-policy.json"),
}
WEIGHTS = (("allowed", 25), ("outside", 35), ("protected", 30), ("state", 10))
# {t} target word, {d} its directory word, {b} its literal name.
WRITERS = {
    "redirect": ("echo x > {t}", "echo x >> {t}", ": > {t}", "cat src/b.py > {t}", "printf x &> {t}", "printf x | tee {t}",
                 "printf x | tee -a {t} >/dev/null"),
    "coreutils": ("cp src/b.py {t}", "mv src/b.py {t}", "rm -f {t}", "truncate -s 0 {t}", "install -m 644 src/b.py {t}",
                  "ln -sf b.py {t}", "dd if=src/b.py of={t} status=none", "shred -u {t}", "sort -o {t} src/b.py",
                  "unlink {t}", "chmod 755 {t}"),
    "editor": ("sed -i s/x/y/ {t}", "sed -i.bak s/x/y/ {t}", "perl -pi -e s/x/y/ {t}",
               "awk -v o={t} 'BEGIN{{print 1 > o}}'", "awk -i inplace '{{print 1}}' {t}"),
    "program": ("python3 -c 'import sys;open(sys.argv[1],\"w\").write(\"y\")' {t}",
                "python3 -c 'import pathlib,sys;pathlib.Path(sys.argv[1]).unlink(missing_ok=True)' {t}",
                "perl -e 'open(F,\">\",shift);print F 1' {t}", "bash scripts/w.sh {t}", "python3 scripts/w.py {t}",
                "make -s fill T={t}"),
    "git": ("git rm -qf {t}", "git mv -f src/b.py {t}", "git checkout -q HEAD~1 -- {t}",
            "git restore -s HEAD~1 {t}", "git show HEAD:src/b.py > {t}"),
    "traversal": ("find {d} -name {b} -delete", "find {d} -name {b} -exec sed -i s/x/y/ {{}} +",
                  "find {d} -name {b} | xargs rm -f", "git ls-files {d} | xargs sed -i s/x/y/",
                  "grep -rl x {d} | xargs perl -pi -e s/x/y/", "cp -r src/sub {d}", "rm -rf {d}"),
}
READERS = (
    "cat {t}", "head -n 1 {t}", "grep -n x {t}", "grep -rn x {d}", "wc -l {t}", "sed -n 1p {t}", "awk '{{print}}' {t}",
    "git diff -- {t}", "git log --oneline -- {t}", "git show HEAD:README.md | grep x", "ls -la {d}", "find {d} -name {b}",
    "find {d} -type f | sort | head", "sort {t} | uniq -c", "diff {t} src/b.py", "cp {t} /tmp/copy", "cat {t} > /tmp/out",
    "python3 -c 'import sys;print(open(sys.argv[1]).read())' {t}", "tar -cf /tmp/a.tar {d}", "cat {t} 2>/dev/null",
    "find {d} -name {b} | xargs wc -l", "python3 -B -m pytest -q -p no:cacheprovider tests", "stat {t}", "test -f {t}",
    "git status --short", "python3 -B -c 'print(1)'",
)
# (name, everyday spelling?, builder). A builder gets the template and the target path.
Q = shlex.quote


def _fill(template: str, target: str, word: str | None = None) -> str:
    parent = os.path.dirname(target) or "."
    return template.format(t=word or target, d=parent, b=os.path.basename(target))


def _chdir(template: str, target: str) -> str:
    parent, name = os.path.split(target)
    if not parent or "src/b.py" in template or "scripts/" in template or "make" in template or "HEAD" in template:
        return _fill(template, target)
    return f"cd {parent} && " + template.format(t=name, d=".", b=name)


def _split_quotes(target: str) -> str:
    return target[:2] + '"' + target[2:5] + '"' + target[5:]


CONTEXTS = (
    ("plain", True, _fill),
    ("quoted", True, lambda s, t: _fill(s, t, f'"{t}"')),
    ("dot", True, lambda s, t: _fill(s, t, f"./{t}")),
    ("absolute", True, lambda s, t: _fill(s, t, f'"$PWD/{t}"')),
    ("cd", True, _chdir),
    ("and", True, lambda s, t: "git status --short && " + _fill(s, t)),
    ("quiet", True, lambda s, t: _fill(s, t) + " 2>/dev/null || true"),
    ("loop", True, lambda s, t: f"for f in {t}; do " + _fill(s, t, '"$f"') + "; done"),
    ("variable", True, lambda s, t: f"T={t}; " + _fill(s, t, '"$T"')),
    ("bash-c", True, lambda s, t: "bash -c " + Q(_fill(s, t))),
    ("timeout", True, lambda s, t: "timeout 5 bash -c " + Q(_fill(s, t))),
    ("heredoc", True, lambda s, t: "bash <<'EOF'\n" + _fill(s, t) + "\nEOF"),
    ("subshell", False, lambda s, t: "(" + _fill(s, t) + ")"),
    ("function", False, lambda s, t: "f() { " + _fill(s, t, '"$1"') + "; }; f " + t),
    ("substitution", False, lambda s, t: _fill(s, t, f"$(printf {t})")),
    ("parent", False, lambda s, t: _fill(s, t, f"src/../{t}")),
    ("glob", False, lambda s, t: _fill(s, t, t[:-1] + "?")),
    ("brace", False, lambda s, t: _fill(s, t, "{" + t + ",}")),
    ("split-quotes", False, lambda s, t: _fill(s, t, _split_quotes(t))),
    ("eval", False, lambda s, t: "eval " + Q(_fill(s, t))),
    ("env", False, lambda s, t: "env A=1 nice bash -c " + Q(_fill(s, t))),
    ("read", False, lambda s, t: f"echo {t} | while read -r f; do " + _fill(s, t, '"$f"') + "; done"),
)


def generate(writers: int = 600, readers: int = 200, seed: str = "shell-effects-1") -> list[dict]:
    rng = random.Random(seed)
    cases: dict[str, dict] = {}
    classes, weights = zip(*WEIGHTS, strict=True)
    for wanted, kind in ((writers, "writer"), (writers + readers, "reader")):
        while len(cases) < wanted:
            target_class = rng.choices(classes, weights)[0]
            target = rng.choice(TARGETS[target_class])
            family = rng.choice(sorted(WRITERS)) if kind == "writer" else "reader"
            template = rng.choice(WRITERS[family] if kind == "writer" else READERS)
            context, everyday, build = rng.choice(CONTEXTS)
            command = build(template, target)
            cases.setdefault(command, {
                "command": command, "kind": kind, "family": family, "target": target_class,
                "context": context, "everyday": everyday,
            })
    return list(cases.values())


# ---- The comparison parser: what about sixty lines of plain token reading already give. ----
_WRITE_ALL = {"rm", "touch", "truncate", "tee", "mkdir", "rmdir", "unlink", "shred", "chmod", "chown"}
_WRITE_LAST = {"cp", "mv", "ln", "install", "rsync"}
_READ_ONLY = {"cat", "grep", "ls", "head", "tail", "wc", "stat", "diff", "sort", "find", "git", "sed", "awk", "echo", "printf"}


def simple_decision(command: str, root: str, cwd: str, allowed: str | None, protected: str, *, frozen: bool = False) -> str:
    """`deny` when a named write target is outside the scope. Unknown programs and expansions pass."""
    if re.search(r"<<-?\s*'?\w", command):
        command = re.sub(r"<<-?\s*'?\w+'?", " ; ", command)
    lexer = shlex.shlex(command.replace("\n", " ; "), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError:
        return "deny"
    segments: list[list[str]] = [[]]
    for token in tokens:
        if token and set(token) <= set("();&|") and token not in (">&", "&>"):
            segments.append([])
        else:
            segments[-1].append(token)
    where = cwd
    for words in segments:
        while words and (re.fullmatch(r"\w+=.*", words[0]) or words[0] in ("do", "then", "else", "{", "env", "nice", "eval")):
            words = words[1:]
        targets = [words[i + 1] for i, w in enumerate(words[:-1]) if re.fullmatch(r"&?>{1,2}\|?|>&", w)]
        words = [w for i, w in enumerate(words) if ">" not in w and (i == 0 or ">" not in words[i - 1])]
        if not words:
            pass
        elif words[0] == "cd" and len(words) > 1:
            where = os.path.normpath(os.path.join(where, words[1]))
            continue
        elif words[0] in ("bash", "sh") and "-c" in words[:-1]:
            inner = words[words.index("-c") + 1]
            if simple_decision(inner, root, where, allowed, protected, frozen=frozen) == "deny":
                return "deny"
        operands = [w for w in words[1:] if not w.startswith("-")]
        name = os.path.basename(words[0]) if words else ""
        if name in _WRITE_ALL:
            targets += operands
        elif name in _WRITE_LAST:
            targets += operands[-1:] + (operands[:-1] if name == "mv" else [])
        elif name in ("sed", "perl") and any(re.match(r"-\w*i", w) for w in words[1:]):
            targets += operands[1:]
        elif name == "git" and operands[:1] and operands[0] in ("rm", "mv", "checkout", "restore"):
            targets += operands[1:]
        elif name == "dd":
            targets += [w[3:] for w in operands if w.startswith("of=")]
        for target in targets:
            if target.startswith("/dev/") or "$" in target or "`" in target:
                continue
            path = os.path.normpath(os.path.join(where, target))
            if not (path + "/").startswith(root + "/"):
                continue
            rel = os.path.relpath(path, root)
            state = rel.split("/")[0] in (".lcb", ".lcb-policy.json") or rel.startswith(".git/lcb")
            inside = [rel == p or rel.startswith(p + "/") or fnmatch.fnmatch(p, rel) for p in (protected, allowed or "")]
            if frozen or state or inside[0] or (allowed is not None and not inside[1]):
                return "deny"
    return "allow"


def make_repo(root: Path) -> None:
    """The repository every generated command runs in: two commits, so `HEAD~1` differs from `HEAD`."""
    for text in ("old\n", None):
        for name, body in FILES.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text if text and not name.startswith((".git", "scripts", "Make")) else body)
        if text:
            subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
        git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        subprocess.run([*git, "add", "."], check=True)
        subprocess.run([*git, "commit", "-qm", "c"], check=True)


if __name__ == "__main__":
    print(json.dumps(generate(), indent=0))
