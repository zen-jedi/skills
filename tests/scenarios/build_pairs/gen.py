"""Stub documented functions of public libraries; the authors' own tests decide."""

import ast
import hashlib
import json
import random
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import box

PER_REPO = 3
W = box.W
SKIP = re.compile(
    r"(^|/)(tests?|testing|docs?|examples?|benchmarks?|_vendor|vendor|\.git|build|scripts?|tools?)(/|$)|(^|/)(setup|conftest|test_[^/]*|[^/]*_test|noxfile|__main__)\.py$"
)


def testfile(rel):
    return bool(re.search(r"(^|/)(test_[^/]*|[^/]*_tests?|tests?)\.py$", rel))


def functions(src):
    tree = ast.parse(src)
    out = []

    def add(node, prefix):
        doc = ast.get_docstring(node)
        body = node.body[1:]
        if doc and len(doc) >= 80 and body:
            n = body[-1].end_lineno - body[0].lineno + 1
            if n >= 3 and not any(isinstance(d, ast.Name) and d.id == "overload" for d in node.decorator_list):
                out.append(
                    (
                        prefix + node.name,
                        body[0].lineno,
                        body[-1].end_lineno,
                        n,
                        body[0].col_offset,
                        node.body[0].end_lineno,
                    )
                )

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            add(node, "")
        elif isinstance(node, ast.ClassDef):
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    add(sub, node.name + ".")
    return out


def stub(src, chosen):
    lines = src.split("\n")
    removed = []
    for _name, _a, b, _n, col, docend in sorted(chosen, key=lambda f: -f[1]):
        # keep comments out as well: everything between docstring end and the last body line goes
        removed += lines[docend:b]
        lines[docend:b] = [" " * col + "raise NotImplementedError"]
    return "\n".join(lines), [x.strip() for x in removed if x.strip()]


def one(repo_dir):
    slug = repo_dir.name
    rng = random.Random("step4-" + slug)
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo_dir, text=True).strip()
    url = "https://github.com/" + slug.replace("+", "/")
    files = subprocess.check_output(["git", "ls-files"], cwd=repo_dir, text=True).splitlines()
    py = [f for f in files if f.endswith(".py") and (repo_dir / f).is_file() and not (repo_dir / f).is_symlink()]
    tests = [f for f in py if testfile(f)]
    texts = {}
    for f in py:
        try:
            texts[f] = (repo_dir / f).read_text(encoding="utf-8")
        except Exception:
            pass
    mods = [f for f in texts if not SKIP.search(f) and not testfile(f)]
    rng.shuffle(mods)
    done = []
    why = []
    for mod in mods[:60]:
        if len(why) >= 6 and not done:
            break
        if len(done) >= PER_REPO:
            break
        try:
            fns = functions(texts[mod])
        except SyntaxError:
            continue
        if len(fns) < 2 or sum(f[3] for f in fns) < 40:
            continue
        target = rng.randint(40, 140)
        start = rng.randrange(len(fns))
        chosen = []
        for f in fns[start:] + fns[:start]:
            if sum(c[3] for c in chosen) >= target:
                break
            if f[3] <= 90:
                chosen.append(f)
        size = sum(c[3] for c in chosen)
        if len(chosen) < 2 or not 40 <= size <= 200:
            continue
        new, removed = stub(texts[mod], chosen)
        try:
            ast.parse(new)
        except SyntaxError:
            why.append((mod, "stub syntax"))
            continue
        stem = Path(mod).stem if Path(mod).stem != "__init__" else Path(mod).parent.name
        names = {c[0].split(".")[-1] for c in chosen}
        rel = [
            t
            for t in tests
            if t in texts
            and (
                re.search(rf"\b{re.escape(stem)}\b", texts[t])
                or any(re.search(rf"\b{re.escape(n)}\b", texts[t]) for n in names)
            )
        ][:40]
        if not rel:
            why.append((mod, "no tests"))
            continue
        longest = sorted(set(removed), key=len)[-6:]
        if any(sum(line in t for line in longest) >= 3 for f, t in texts.items() if f != mod):
            why.append((mod, "copy elsewhere"))
            continue
        with tempfile.TemporaryDirectory(dir=W / "tmp") as tmp:
            work = Path(tmp) / "r"
            shutil.copytree(repo_dir, work, symlinks=True, ignore=shutil.ignore_patterns(".git"))
            good = box.tests(work, rel, 25)
            passed = {k for k, v in good.items() if v == "passed"}
            if len(passed) < 4:
                why.append((mod, "base", str(good)[:160]))
                continue
            (work / mod).write_text(new, encoding="utf-8")
            bad = box.tests(work, rel, 25)
            if "HARNESS" in bad:
                why.append((mod, "stub run", bad["HARNESS"][:100]))
                continue
            f2p = sorted(k for k in passed if bad.get(k) != "passed")
            hidden = sorted(
                {k.split("::")[0] for k in f2p} | {k[8:] for k in bad if k.startswith("COLLECT:") and k not in good}
            )
            hidden = [h for h in hidden if h in texts]
            if len(f2p) < 4 or not hidden:
                why.append((mod, "f2p", len(f2p)))
                continue
            (work / mod).write_text(texts[mod], encoding="utf-8")
            again = box.tests(work, rel, 25)
            flaky = {k for k in passed if again.get(k) != "passed"}
            f2p = [k for k in f2p if k not in flaky]
            p2p = sorted(passed - set(f2p) - flaky)
            if len(f2p) < 4:
                continue
        ident = slug.split("+")[1].lower() + "-" + hashlib.sha256((sha + mod).encode()).hexdigest()[:6]
        done.append(
            {
                "id": ident,
                "repo": url,
                "sha": sha,
                "module": mod,
                "functions": [c[0] for c in chosen],
                "removed_lines": len(removed),
                "hidden": hidden,
                "run": rel,
                "f2p": f2p,
                "p2p": p2p,
                "stub_sha256": hashlib.sha256(new.encode()).hexdigest(),
            }
        )
    return done, why


if __name__ == "__main__":
    from concurrent.futures import ProcessPoolExecutor

    PER_REPO = 3
    (W / "tmp").mkdir(exist_ok=True)
    (W / "cand").mkdir(exist_ok=True)
    dirs = [d for d in sorted((W / "src").iterdir()) if not sys.argv[1:] or d.name in sys.argv[1:]]
    with ProcessPoolExecutor(6) as ex:
        for d, r in zip(dirs, ex.map(one, dirs), strict=False):
            done, why = r
            (W / "cand" / (d.name + ".json")).write_text(json.dumps(done, indent=1))
            print(
                d.name,
                [(t["module"], t["removed_lines"], len(t["f2p"]), len(t["p2p"])) for t in done]
                if done
                else "NONE " + str([w[:2] + (str(w[2])[:60],) if len(w) > 2 else w for w in why[:3]])[:200],
                flush=True,
            )
