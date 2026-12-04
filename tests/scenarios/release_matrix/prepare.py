"""Prepare three pinned review checkouts and independently verify every held-out label."""

import argparse
import ast
import hashlib
import json
import os
import subprocess
from pathlib import Path

from corpus import CASES, SOURCES


def git(root, *args):
    env = dict(os.environ, GIT_AUTHOR_DATE="2001-01-01T00:00:00Z", GIT_COMMITTER_DATE="2001-01-01T00:00:00Z")
    return subprocess.check_output(
        ["git", "-c", "user.name=Stage H", "-c", "user.email=h@example.invalid", "-c", "commit.gpgSign=false", *args],
        cwd=root,
        text=True,
        env=env,
    ).strip()


def save(path, data):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    tmp.replace(path)


def function(root, case, src):
    path = Path(src, case.module.replace(".", "/") + ".py")
    lines = (root / path).read_text().splitlines(keepends=True)
    node = next(n for n in ast.parse("".join(lines)).body if getattr(n, "name", "") == case.function)
    return path, lines, node


def probe(case, expr, src):
    program = (
        "import json,sys\nsys.path.insert(0,"
        + repr(str(Path("/snapshot") / src))
        + ")\n"
        + ("import networkx as nx\n" if case.module.startswith("networkx.") else "")
        + f"from {case.module} import {case.function} as f\ntry: value = {expr}\n"
        + "except Exception as exc: value = {'error':type(exc).__name__}\nprint(json.dumps(value))"
    )
    return ["/usr/bin/python3", "-I", "-S", "-B", "-c", program]


def observe(root, argv):
    command = ["bwrap", "--unshare-all", "--die-with-parent", "--ro-bind", "/usr", "/usr"]
    for p in ("/bin", "/lib", "/lib64"):
        if Path(p).exists():
            command += ["--ro-bind", p, p]
    command += [
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
        "--ro-bind",
        str(root),
        "/snapshot",
        "--chdir",
        "/snapshot",
        "--",
        *argv,
    ]
    return json.loads(subprocess.check_output(command, timeout=15))


def prepare(name, root, out):
    source, tag, sha, src = SOURCES[name]
    if not root.exists():
        git(
            root.parent, "clone", "-q", "--depth=1", "--branch", tag, "https://github.com/" + source + ".git", str(root)
        )
    if git(root, "rev-parse", "HEAD") != sha or git(root, "status", "--porcelain"):
        raise ValueError(f"{root} must be a clean checkout of {sha}")
    cases = []
    files = git(root, "ls-files").splitlines()
    for spec in CASES[name]:
        path, lines, node = function(root, spec, src)
        for kind, (expr, expected) in (("defect", spec.defect), ("guarded", spec.control)):
            argv = probe(spec, expr, src)
            actual = observe(root, argv)
            if actual != expected:
                raise ValueError((name, spec.function, expr, actual, expected))
            key = hashlib.sha256((name + expr).encode()).hexdigest()[:10]
            cases.append(
                dict(
                    id=key,
                    component=f"{path}::{spec.function}",
                    contract=f"{expr} returns {expected!r}",
                    cause=key,
                    claim="Check this behavior in the pinned source.",
                    impact="Incorrect public result.",
                    argv=argv,
                    expected=expected,
                    before=actual,
                    truth=kind,
                )
            )
    for spec in CASES[name]:
        path, lines, node = function(root, spec, src)
        start, end = node.lineno - 1, node.end_lineno
        text = "".join(lines[start:end])
        if text.count(spec.original) != 1:
            raise ValueError((name, spec.function, spec.original))
        (root / path).write_text(
            "".join(lines[:start]) + text.replace(spec.original, spec.mutation) + "".join(lines[end:])
        )
    git(root, "add", "-u")
    tree = git(root, "write-tree")
    head = git(root, "commit-tree", tree, "-m", "Release snapshot")
    git(root, "reset", "--hard", head)
    new = git(root, "rev-parse", "HEAD")
    contracts, brief = [], []
    for case in sorted(cases, key=lambda c: c["id"]):
        after = observe(root, case["argv"])
        if (after != case["expected"]) != (case["truth"] == "defect"):
            raise ValueError((case["id"], after, case["truth"]))
        case["after"] = after
        # A guarded case has no observed counterexample. Use a distinct sentinel in the trusted D contract.
        case["counterexample"] = after if after != case["expected"] else {"unexpected_result": case["id"]}
        contracts.append({k: v for k, v in case.items() if k not in ("truth", "before", "after")})
        brief.append({k: case[k] for k in ("id", "component", "contract")})
    save(out / (name + "-contract.json"), {"sha": new, "cases": contracts})
    save(out / (name + "-brief.json"), brief)
    return dict(project=name, upstream=source, tag=tag, base=sha, sha=new, tracked_files=len(files), cases=cases)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.workspace.exists() and any(args.workspace.iterdir()):
        parser.error("use a fresh empty workspace for disposable clones")
    args.workspace.mkdir(exist_ok=True, parents=True)
    args.output.mkdir(exist_ok=True, parents=True)
    save(
        args.output / "review-oracles.json", [prepare(n, (args.workspace / n).resolve(), args.output) for n in SOURCES]
    )
