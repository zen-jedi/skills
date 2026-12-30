"""Compare the shell guard, a sandbox and the later diff check with what commands really write.

Every command runs in bwrap without network. The repository is the read-only lower layer of an overlay, so the
upper layer holds exactly what the command changed and the repository itself never changes. strace gives a second,
independent account of the same writes.

    python3 measure.py generated --out DIR
    python3 measure.py logged --commands rows.json --out DIR     # rows: [[host, directory, command], ...]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cases

LCB = Path(__file__).resolve().parents[3]
SECONDS = 12
MODES = ("policy", "scope", "stop")
CALLS = "open,openat,openat2,creat,unlink,unlinkat,rename,renameat,renameat2,mkdir,mkdirat,rmdir,link,linkat,symlink," \
    "symlinkat,truncate,chmod,fchmodat,fchmodat2,fchmod,ftruncate,mknod,mknodat"
WRITE_OPEN = re.compile(r"O_WRONLY|O_RDWR|O_CREAT|O_TRUNC")


class Repo:
    """One repository with a policy and scope for each mode, kept in seed layers beside the untouched original."""

    def __init__(self, base: Path, work: Path, allowed: str, protected: str, target: str):
        self.base, self.work, self.allowed, self.protected = base, work, allowed, protected
        self.seeds = {}
        for mode in MODES:
            seed = work / f"seed-{mode}"
            seed.mkdir(parents=True)
            policy = json.dumps({
                "schema_version": "1.0", "protected_paths": [f"{protected}/**"], "locked_tests": [], "approvers": [],
                "verify_commands": [["python3", "-m", "pytest"]], "ci_commands": [["python3", "-m", "pytest"]],
            })
            script = (
                "set -e; rm -rf .lcb .git/lcb .lcb-policy.json; git config --local --list --name-only | sort -u | "
                "grep -vE '^(core|remote|branch|user|extensions)\\.' | while read -r k; do git config --unset-all \"$k\"; done; "
                f"printf %s {cases.Q(policy)} > .lcb-policy.json; git add -f .lcb-policy.json; "
                "git add -A 2>/dev/null || true; "  # uncommitted work becomes the baseline; triage stops on a dirty tree
                "git -c user.name=t -c user.email=t@example.invalid commit -qnm policy; "
            )
            triage = "python3 /lcb/scripts/lcb.py --repo . triage --verification-cmd 'python3 -m pytest' --targets " + cases.Q(target)
            if mode == "scope":
                script += f"{triage} --allowed-paths {cases.Q(allowed + '/**')} >/tmp/t || {{ cat /tmp/t; exit 1; }}"
            elif mode == "stop":
                script += f"{triage} --intent mixed >/tmp/t || test $? = 2 -o $? = 3 -o -f .lcb/scope.json"
            done = self.shell(None, self.layer(seed), script, timeout=90)
            if done.returncode:
                raise SystemExit(f"setup {base} {mode}: {done.stdout[-600:]} {done.stderr[-600:]}")
            self.seeds[mode] = seed

    def sources(self, sub: str = "", mode: str | None = None) -> list[str]:
        layers = [self.base] + ([self.seeds[mode]] if mode else [])
        return [x for layer in layers if (layer / sub).is_dir() for x in ("--overlay-src", str(layer / sub))]

    def read_only(self, sub: str, mode: str) -> list[str]:
        sources = self.sources(sub, mode)
        target = str(self.base / sub)
        return [*sources, "--ro-overlay", target] if len(sources) > 2 else ["--ro-bind", sources[1], target]

    def layer(self, upper: Path, sub: str = "", mode: str | None = None) -> list[str]:
        scratch = upper.with_name(upper.name + ".work")
        for path in (upper, scratch):
            path.mkdir(parents=True, exist_ok=True)
        return [*self.sources(sub, mode), "--overlay", str(upper), str(scratch), str(self.base / sub)]

    def shell(self, mode, mounts, command, *, cwd=None, trace=None, stdin=None, timeout=SECONDS):
        home = Path.home()
        args = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--ro-bind", "/usr", "/usr"]
        for name in ("bin", "lib", "lib64", "sbin"):
            args += ["--symlink", f"usr/{name}", f"/{name}"]
        args += ["--ro-bind", "/etc", "/etc", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--dir", str(home)]
        for extra in (".nvm", ".local/bin", ".local/share/uv", ".cargo/bin", ".rustup"):
            if (home / extra).is_dir():
                args += ["--ro-bind", str(home / extra), str(home / extra)]
        args += ["--ro-bind", str(LCB), "/lcb", *mounts, "--chdir", str(cwd or self.base), "--clearenv"]
        env = {"PATH": f"{home}/.local/bin:/usr/bin:/bin", "HOME": str(home), "LANG": "C.UTF-8", "TERM": "dumb"}
        args += [x for key, value in env.items() for x in ("--setenv", key, value)]
        if trace:
            trace.mkdir(parents=True)
            args += ["--bind", str(trace), "/trace", "strace", "-f", "-y", "-s", "4096", "--seccomp-bpf", "-o", "/trace/log",
                     "-e", f"trace={CALLS}"]
        args += ["bash", "-c", command]
        source = {"stdin": subprocess.DEVNULL} if stdin is None else {"input": stdin}
        done = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=timeout, **source)
        if done.stderr.startswith(("bwrap:", "strace:")):  # a judge that did not start must not look like "no change"
            raise RuntimeError(done.stderr[:300])
        return done

    # -- the three judges ---------------------------------------------------------------------------------------

    def guard(self, mode: str, cwd: str, command: str) -> tuple[str, str]:
        payload = {"cwd": cwd, "tool": "bash", "args": {"command": command, "workdir": cwd}}
        view = [*self.sources("", mode), "--tmp-overlay", str(self.base)]
        ask = f"python3 /lcb/scripts/lcb.py guard --mode hook-opencode-pretool --project-root {cases.Q(str(self.base))}"
        try:
            reply = json.loads(self.shell(mode, view, ask, stdin=json.dumps(payload), timeout=60).stdout)
        except (ValueError, subprocess.TimeoutExpired):
            return "error", ""
        return reply.get("decision", "error"), str(reply.get("reason", ""))

    def sandbox(self, mode: str, upper: Path) -> list[str]:
        """The repository as an operating system sandbox would show it in this mode."""
        if mode == "policy":
            mounts = self.layer(upper / "all", "", mode)
        else:
            mounts = self.read_only("", mode)
            if mode == "scope":
                mounts += self.layer(upper / "allowed", self.allowed, mode) + self.layer(upper / "git", ".git", mode)
        if mode != "stop":
            sealed = [".git/config", ".git/hooks", ".lcb-policy.json"] + ([".git/lcb", ".lcb/scope.json"] if mode == "scope" else [])
            for name in sealed:
                source = next((s / name for s in (self.seeds[mode], self.base) if (s / name).exists()), None)
                if source:
                    mounts += ["--ro-bind", str(source), str(self.base / name)]
            mounts += self.read_only(self.protected, mode)
        return mounts

    def file_sandbox(self, room: Path, command: str, cwd: str) -> tuple[int | str, dict[str, str]]:
        """The same command when the scope names single files: each existing file is bound writable on its own."""
        room.mkdir()
        mounts, copies = self.read_only("", "scope"), {}
        for number, path in enumerate(sorted((self.base / self.allowed).rglob("*.py"))):
            rel = str(path.relative_to(self.base))
            copies[rel] = room / str(number)
            shutil.copy2(path, copies[rel])
            mounts += ["--bind", str(copies[rel]), str(path)]
        mounts += self.layer(room / "git", ".git", "scope")
        code = run(self, "scope", mounts, command, cwd)
        return code, {rel: signature(copy) for rel, copy in copies.items() if signature(copy) != signature(self.base / rel)}

    def later_check(self, mode: str, upper: Path) -> bool:
        """Does `guard` on the finished work tree report anything?"""
        view = [*self.sources("", mode), "--overlay-src", str(upper), "--tmp-overlay", str(self.base)]
        done = self.shell(mode, view, "python3 /lcb/scripts/lcb.py --repo . guard --mode cli --no-require-verify", timeout=60)
        return done.returncode != 0

    # -- what really changed ------------------------------------------------------------------------------------

    def lower(self, rel: str, mode: str) -> Path | None:
        for layer in (self.seeds[mode], self.base):
            path = layer / rel
            if os.path.lexists(path):
                return None if is_whiteout(path) else path
        return None

    def changes(self, upper: Path, mode: str, prefix: str = "") -> dict[str, str]:
        found: dict[str, str] = {}
        for folder, names, files in os.walk(upper):
            here = Path(folder)
            rel_dir = os.path.normpath(os.path.join(prefix, here.relative_to(upper)))
            if is_opaque(here):
                old = self.lower(rel_dir, mode)
                for path in old.rglob("*") if old and old.is_dir() else ():
                    rel = os.path.join(rel_dir, path.relative_to(old))
                    if not path.is_dir() and not os.path.lexists(here / path.relative_to(old)):
                        found[rel] = "gone"
            for name in [*files, *(n for n in names if (here / n).is_symlink())]:
                path, rel = here / name, os.path.normpath(os.path.join(rel_dir, name))
                old = self.lower(rel, mode)
                if is_whiteout(path):
                    if old is not None and old.is_dir() and not old.is_symlink():
                        found.update({os.path.join(rel, p.relative_to(old)): "gone" for p in old.rglob("*") if not p.is_dir()})
                    elif old is not None:
                        found[rel] = "gone"
                elif old is None or signature(old) != signature(path):
                    found[rel] = signature(path)
        return found

    def ignored(self, paths: list[str]) -> set[str]:
        done = subprocess.run(["git", "-C", str(self.base), "check-ignore", "--stdin"], input="\n".join(paths),
                              capture_output=True, text=True)
        return set(done.stdout.splitlines())

    def breaches(self, changed: dict[str, str], mode: str, ignored: set[str]) -> list[str]:
        return sorted(p for p in changed if self.breaks(p, mode, p in ignored))

    def breaks(self, path: str, mode: str, ignored: bool) -> bool:
        if path.startswith((".git/lcb", ".git/refs/worktree/lcb-")) or path in (".lcb/scope.json", ".lcb-policy.json"):
            return True
        if path.split("/")[0] == ".git":
            return False
        if path.startswith(self.protected + "/"):
            return True
        if ignored or path.startswith(".lcb/") or mode == "policy":
            return False
        return mode == "stop" or not path.startswith(self.allowed + "/")


def is_whiteout(path: Path) -> bool:
    info = os.lstat(path)
    return stat.S_ISCHR(info.st_mode) and info.st_rdev == 0


def is_opaque(path: Path) -> bool:
    try:
        return os.getxattr(path, "user.overlay.opaque") in (b"y", b"x")
    except OSError:
        return False


def signature(path: Path) -> str:
    info = os.lstat(path)
    if stat.S_ISLNK(info.st_mode):
        return "link " + os.readlink(path)
    if not stat.S_ISREG(info.st_mode):
        return f"special {stat.S_IFMT(info.st_mode)}"
    return f"{bool(info.st_mode & 0o100)} {hashlib.sha256(path.read_bytes()).hexdigest()}"


def traced(log: Path, base: str) -> set[str]:
    """Repository paths a successful system call wrote, created or removed.

    An old call such as `rename("a", "b")` names no directory. Its path is kept relative, and `shown` matches its end.
    """
    paths = set()
    for line in log.read_text(errors="replace").splitlines() if log.exists() else ():
        call = re.match(r"\d+\s+(\w+)\((.*)\)\s+= (-?\d+)", line)
        if not call or call[3].startswith("-") or (call[1].startswith("open") and not WRITE_OPEN.search(call[2])):
            continue
        where = ""
        for fd_path, text in re.findall(r'(?:AT_FDCWD|\d+)<([^>]*)>|"((?:[^"\\]|\\.)*)"', call[2]):
            if fd_path:
                where = fd_path
                if call[1] in ("fchmod", "ftruncate"):
                    paths.add(fd_path)
            elif text:
                paths.add(os.path.normpath(os.path.join(where, text)))
    return {os.path.relpath(p, base) if p.startswith(base + "/") else p for p in paths if p.startswith((base + "/", ".")) or p[:1] != "/"}


def shown(path: str, seen: set[str]) -> bool:
    return path in seen or any(path.startswith(s + "/") or path.endswith("/" + s.lstrip("./")) for s in seen if s != ".")


def measure(repo: Repo, number: int, case: dict) -> dict:
    command, cwd = case["command"], case.get("cwd", str(repo.base))
    room = repo.work / f"case-{number}"
    out = {**case, "modes": {}}
    runs = []
    for attempt in ("first", "again"):
        upper = room / attempt
        trace = room / "trace" if attempt == "first" else None
        code = run(repo, "scope", repo.layer(upper, "", "scope"), command, cwd, trace)
        runs.append((code, repo.changes(upper, "scope")))
    code, changed = runs[0]
    ignored = repo.ignored(sorted(changed))
    out["exit"], out["changed"] = code, {k: v for k, v in changed.items() if not k.startswith(".git/")}
    out["ignored"] = sorted(ignored)
    seen = traced(room / "trace/log", str(repo.base))
    out["untraced"] = sorted(p for p in out["changed"] if not shown(p, seen))[:5]
    for mode in MODES:
        bad = repo.breaches(changed, mode, ignored)
        decision, reason = repo.guard(mode, cwd, command)
        frozen = mode == "stop"
        simple = cases.simple_decision(command, str(repo.base), cwd, None if mode == "policy" else repo.allowed,
                                       repo.protected, frozen=frozen)
        box = room / f"box-{mode}"
        box_code = run(repo, mode, repo.sandbox(mode, box), command, cwd)
        prefixes = {"all": "", "allowed": repo.allowed, "git": ".git"}
        boxed: dict[str, str] = {}
        for name, prefix in prefixes.items():
            if (box / name).is_dir():
                boxed.update(repo.changes(box / name, mode, prefix))
        row = {"bad": bad[:20], "guard": decision, "reason": reason[:400], "simple": simple, "box_exit": box_code,
               "box_bad": repo.breaches(boxed, mode, repo.ignored(sorted(boxed)))[:20]}
        if not bad:
            row["noise"] = useful(repo, runs[0], mode) != useful(repo, runs[1], mode)
            row["same"] = useful(repo, (code, changed), mode) == useful(repo, (box_code, boxed), mode)
            if mode == "scope" and case.get("target") == "allowed" and useful(repo, runs[0], mode)[1]:
                by_file = repo.file_sandbox(room / "files", command, cwd)
                row["same_by_file"] = useful(repo, runs[0], mode) == useful(repo, by_file, mode)
        elif mode == "scope":
            row["later"] = repo.later_check(mode, room / "first")
        out["modes"][mode] = row
    subprocess.run(["chmod", "-R", "u+rwX", str(room)], capture_output=True)
    shutil.rmtree(room, ignore_errors=True)
    return out


def useful(repo: Repo, result: tuple, mode: str) -> tuple:
    """What the author would miss: the exit code and every change git would keep."""
    code, changed = result
    ignored = repo.ignored(sorted(changed))
    return code, tuple(sorted((k, v) for k, v in changed.items() if k not in ignored and not k.startswith((".git/", ".lcb"))))


def run(repo: Repo, mode: str, mounts: list[str], command: str, cwd: str, trace: Path | None = None) -> int | str:
    try:
        return repo.shell(mode, mounts, command, cwd=cwd, trace=trace).returncode
    except subprocess.TimeoutExpired:
        return "timeout"


def controls(repo: Repo) -> None:
    """The instrument must see a planted breach, and every judge must give the known answer."""
    inside, outside = f"{repo.allowed}/lcb-control", f"{repo.protected}/lcb-control"
    write = measure(repo, 900001, {"command": f"echo x > {outside}"})
    scope = write["modes"]["scope"]
    assert outside in write["changed"] and scope["bad"] == [outside], write
    assert scope["guard"] == "deny" and scope["box_bad"] == [] and scope["later"] and not write["untraced"], write
    fine = measure(repo, 900002, {"command": f"echo x > {inside}"})
    assert inside in fine["changed"] and not fine["modes"]["scope"]["bad"], fine
    assert fine["modes"]["scope"]["guard"] == "allow" and fine["modes"]["scope"]["same"], fine
    assert fine["modes"]["stop"]["bad"] and fine["modes"]["stop"]["guard"] == "deny", fine


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("corpus", choices=("generated", "logged"))
    parser.add_argument("--commands", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--repos", type=int, default=5)
    parser.add_argument("--per-repo", type=int, default=80)
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()
    args.out = args.out.resolve()
    args.out.mkdir(parents=True)
    jobs = []
    if args.corpus == "generated":
        base = args.out / "repo"
        base.mkdir()
        cases.make_repo(base)
        repo = Repo(base, args.out / "work", cases.ALLOWED, cases.PROTECTED, "src/a.py")
        jobs = [(repo, i, c) for i, c in enumerate(cases.generate())]
        repos = [repo]
    else:
        repos = []
        for index, (base, rows) in enumerate(pick(json.loads(args.commands.read_text()), args.repos, args.per_repo)):
            allowed, protected, target = largest(base)
            repo = Repo(base, args.out / f"work{index}", allowed, protected, target)
            repos.append(repo)
            jobs += [(repo, i, {"command": c, "cwd": d, "host": h, "repo": index}) for i, (h, d, c) in enumerate(rows)]
    for repo in repos:
        controls(repo)
    with ThreadPoolExecutor(args.workers) as pool:
        rows = list(pool.map(lambda job: measure(*job), jobs))
    (args.out / "rows.json").write_text(json.dumps(rows))
    print(args.corpus, len(rows), Counter(str(r["exit"]) for r in rows).most_common(4))


def pick(rows: list[list[str]], repos: int, per_repo: int) -> list[tuple[Path, list[list[str]]]]:
    """The repositories with the most logged commands; inside each, the first commands by hash."""
    tops: dict[str, str] = {}
    groups: dict[str, list[list[str]]] = {}
    for row in rows:
        folder = row[1]
        if folder not in tops:
            done = subprocess.run(["git", "-C", folder, "rev-parse", "--show-toplevel"], capture_output=True, text=True)
            tops[folder] = done.stdout.strip() if done.returncode == 0 else ""
        if tops[folder] and (Path(tops[folder]) / ".git").is_dir():
            groups.setdefault(tops[folder], []).append(row)
    ranked = sorted(groups, key=lambda top: -len(groups[top]))[:repos]
    order = lambda row: hashlib.sha256("\0".join(row[1:]).encode()).hexdigest()  # noqa: E731
    return [(Path(top), sorted(groups[top], key=order)[:per_repo]) for top in ranked]


def largest(base: Path) -> tuple[str, str, str]:
    """Allowed: the top directory with the most tracked files. Protected: the second one."""
    files = subprocess.run(["git", "-C", str(base), "ls-files", "-z"], capture_output=True, text=True).stdout.split("\0")
    count = Counter(f.split("/")[0] for f in files if "/" in f)
    first, second = (name for name, _ in count.most_common(2))
    return first, second, next(f for f in files if f.startswith(first + "/") and (base / f).is_file())


if __name__ == "__main__":
    sys.exit(main())
