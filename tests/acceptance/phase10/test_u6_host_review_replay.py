"""P10.U6: atomic non-replacing publication of `review check` (L131).

The `L131` race test deterministically creates an empty directory / file / symlink between start-up preflight and
publication to prove `renameat2(RENAME_NOREPLACE)` never clobbers a racing target. The host replay of a review inside
`run resume` (L173) went with `run`.
"""

from __future__ import annotations

import ctypes
import errno
import io
import json
import os
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase6"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase3"))

import p3_helpers as p3  # noqa: E402
import p6_helpers as h  # noqa: E402

REVIEWER = r'''
import json, sys
from pathlib import Path

request = json.load(sys.stdin)
snap = request["snapshot"]
edges = snap["edges"]
areas = {a["path"]: a for a in snap["areas"]}


def handler_line(component):
    path, name = component.split("::")
    lines = Path(path).read_text().splitlines()
    start = next(i for i, l in enumerate(lines) if l.startswith(f"def {name}("))
    body = []
    for i in range(start + 1, len(lines)):
        if lines[i] and not lines[i].startswith(" "):
            break
        body.append(i)
    guard = [i for i in body if lines[i].strip().startswith("if ") and " in " in lines[i]]
    update = [i for i in body if "+=" in lines[i]]
    return path, (guard or update)[0] + 1


proposals = []
for case in request["cases"]:
    reg = [e for e in edges if e["kind"] == "registers" and e["key"] == case["id"]]
    if not reg:
        continue
    disp = [e for e in edges if e["kind"] == "dispatches" and e["target"] == reg[0]["source"]]
    hand = [e for e in edges if e["kind"] == "queue_handoff_candidate" and disp and e["target"] == disp[0]["source"]]
    if not (disp and hand):
        continue
    producer = hand[0]["source"].split("::")[0]
    send = next(e for e in areas[producer]["evidence"] if e["owner"] == hand[0]["source"] and e.get("direction") == "send")
    path, line = handler_line(case["component"])
    proposals.append({
        "case": case["id"],
        "citations": [f"{producer}:{send['line']}", f"{disp[0]['path']}:{disp[0]['line']}", f"{path}:{line}"],
        "trace": [hand[0], disp[0], reg[0]],
    })
print(json.dumps({"sha": snap["sha"], "proposals": proposals}))
'''


def _case(topic: str) -> dict[str, Any]:
    return {
        "id": topic,
        "contract": "Each distinct event ID changes its stream counter at most once",
        "cause": f"A redelivered {topic} event reaches its handler again",
        "component": f"worker.py::record_{topic[:-1]}",
        "claim": f"Losing one acknowledgement counts a {topic[:-1]} twice",
        "impact": "The counter overstates distinct events",
        "argv": ["python3", "-B", "api.py", topic, "evt-7", "2"],
        "expected": [1, 1],
        "counterexample": [1, 2],
        "entry": "api.py::submit",
    }


# --- L131: atomic non-replacing publication & lazy ctypes ----------------------------------------------------


def test_importing_findings_does_not_load_ctypes() -> None:
    """`findings.py` must import `ctypes` lazily inside publication, never at module import time."""
    probe = (
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "import lib.findings, lib.project; "
        "assert 'ctypes' not in sys.modules, 'ctypes was imported eagerly'"
    )
    proc = subprocess.run(
        [h.PY, "-B", "-c", probe, str(h.LCB.parent)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, (proc.stdout, proc.stderr)


@pytest.mark.parametrize("race_kind", ["empty_dir", "non_empty_dir", "regular_file", "dangling_symlink"])
def test_review_check_never_replaces_racing_destination_preserving_inode_and_contents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, race_kind: str
) -> None:
    """Create a destination at `--output` AFTER start-up lexists() preflight and BEFORE publication.
    POSIX `rename()` would silently replace an empty directory; atomic `RENAME_NOREPLACE` must refuse."""
    repo, sha = p3.queue_repo(tmp_path)
    contract = tmp_path / "contract.json"
    contract.write_text(json.dumps({"sha": sha, "cases": [_case("reads"), _case("stars")]}), encoding="utf-8")
    reviewer = tmp_path / "reviewer.py"
    reviewer.write_text(REVIEWER, encoding="utf-8")
    dest = tmp_path / "raced-output"

    monkeypatch.syspath_prepend(str(h.LCB.parent))
    import lcb
    from lib import findings

    real_report = findings._report
    raced_ino: list[int] = []

    def report_with_race(*args: Any, **kwargs: Any) -> dict[str, Any]:
        result = real_report(*args, **kwargs)
        assert not os.path.lexists(dest)
        if race_kind == "empty_dir":
            dest.mkdir()
        elif race_kind == "non_empty_dir":
            dest.mkdir()
            (dest / "keep.txt").write_text("owner-data", encoding="utf-8")
        elif race_kind == "regular_file":
            dest.write_text("owner-file", encoding="utf-8")
        else:
            dest.symlink_to(tmp_path / "dangling-target")
        raced_ino.append(os.lstat(dest).st_ino)
        return result

    monkeypatch.setattr(findings, "_report", report_with_race)
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = lcb.main([
            "--repo",
            str(repo),
            "review",
            "check",
            "--ref",
            sha,
            "--contract",
            str(contract),
            "--reviewer",
            str(reviewer),
            "--output",
            str(dest),
        ])
    out = json.loads(buf.getvalue())
    assert len(raced_ino) == 1, "race hook must have fired"
    assert rc == 2 and out["code"] == "invalid_review_options", (race_kind, rc, out)
    assert os.lstat(dest).st_ino == raced_ino[0], f"{race_kind} inode was replaced!"
    if race_kind == "empty_dir":
        assert dest.is_dir() and list(dest.iterdir()) == []
    elif race_kind == "non_empty_dir":
        assert (dest / "keep.txt").read_text(encoding="utf-8") == "owner-data"
        assert sorted(p.name for p in dest.iterdir()) == ["keep.txt"]
    elif race_kind == "regular_file":
        assert dest.is_file() and dest.read_text(encoding="utf-8") == "owner-file"
    else:
        assert dest.is_symlink() and not (tmp_path / "dangling-target").exists()
    leftovers = [p.name for p in tmp_path.iterdir() if p.name.startswith(".lcb-review-")]
    assert leftovers == [], f"staging tempdir leaked: {leftovers}"


def test_review_check_toctou_empty_dir_defeats_check_then_rename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Simulate a TOCTOU window where `lexists`/`exists`/`lstat` report `dest` absent during publication,
    and spy on `os.rename`, `os.replace`, and `Path.rename` across raced and clean publication.

    A check-then-rename (`if lexists/lstat(dst): raise; rename(src, dst)`) calls a replacing rename with
    `dst` as target (and overwrites a racing empty directory); atomic `renameat2(RENAME_NOREPLACE)` never
    calls `os.rename`/`os.replace`/`Path.rename` with `dst` as target, fails with `FileExistsError`, and
    preserves the racing directory's inode.
    """
    repo, sha = p3.queue_repo(tmp_path)
    contract = tmp_path / "contract.json"
    contract.write_text(json.dumps({"sha": sha, "cases": [_case("reads"), _case("stars")]}), encoding="utf-8")
    reviewer = tmp_path / "reviewer.py"
    reviewer.write_text(REVIEWER, encoding="utf-8")
    dest = tmp_path / "toctou-empty-dir"
    clean_dest = tmp_path / "toctou-clean-publish"

    monkeypatch.syspath_prepend(str(h.LCB.parent))
    import lcb
    from lib import findings

    real_report = findings._report
    real_lexists = os.path.lexists
    real_exists = os.path.exists
    real_lstat = os.lstat
    real_os_rename = os.rename
    real_os_replace = os.replace
    real_path_rename = Path.rename
    raced_ino: list[int] = []
    replacing_rename_calls: list[tuple[str, str]] = []
    hide_dest = False
    watched_targets = {os.path.abspath(dest), os.path.abspath(clean_dest)}

    def _path_str(path: Any) -> str | None:
        try:
            return os.fsdecode(os.fspath(path))
        except TypeError:
            return None

    def _is_dest(path: Any) -> bool:
        decoded = _path_str(path)
        return decoded is not None and os.path.abspath(decoded) == os.path.abspath(dest)

    def _record_if_target(fn_name: str, target: Any, kwargs: dict[str, Any]) -> None:
        if kwargs.get("dst_dir_fd") is not None:
            return
        decoded = _path_str(target)
        if decoded is not None and os.path.abspath(decoded) in watched_targets:
            replacing_rename_calls.append((fn_name, decoded))

    def spy_os_rename(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        _record_if_target("os.rename", dst, kwargs)
        real_os_rename(src, dst, *args, **kwargs)

    def spy_os_replace(src: Any, dst: Any, *args: Any, **kwargs: Any) -> None:
        _record_if_target("os.replace", dst, kwargs)
        real_os_replace(src, dst, *args, **kwargs)

    def spy_path_rename(self: Path, target: Any) -> Path:
        _record_if_target("Path.rename", target, {})
        return real_path_rename(self, target)

    def spy_lstat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        if hide_dest and kwargs.get("dir_fd") is None and _is_dest(path):
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), _path_str(path))
        return real_lstat(path, *args, **kwargs)

    def report_with_race(*args: Any, **kwargs: Any) -> dict[str, Any]:
        nonlocal hide_dest
        result = real_report(*args, **kwargs)
        dest.mkdir()
        raced_ino.append(real_lstat(dest).st_ino)
        hide_dest = True
        return result

    monkeypatch.setattr(findings, "_report", report_with_race)
    monkeypatch.setattr(os.path, "lexists", lambda p: False if (hide_dest and _is_dest(p)) else real_lexists(p))
    monkeypatch.setattr(os.path, "exists", lambda p: False if (hide_dest and _is_dest(p)) else real_exists(p))
    monkeypatch.setattr(os, "lstat", spy_lstat)
    monkeypatch.setattr(os, "rename", spy_os_rename)
    monkeypatch.setattr(os, "replace", spy_os_replace)
    monkeypatch.setattr(Path, "rename", spy_path_rename)
    extra_dir_fd = {spy_os_rename, spy_os_replace}
    if real_lstat in os.supports_dir_fd:
        extra_dir_fd.add(spy_lstat)
    monkeypatch.setattr(os, "supports_dir_fd", set(os.supports_dir_fd) | extra_dir_fd)

    buf = io.StringIO()
    try:
        with redirect_stdout(buf):
            rc = lcb.main([
                "--repo",
                str(repo),
                "review",
                "check",
                "--ref",
                sha,
                "--contract",
                str(contract),
                "--reviewer",
                str(reviewer),
                "--output",
                str(dest),
            ])
    finally:
        hide_dest = False

    out = json.loads(buf.getvalue())
    assert len(raced_ino) == 1, "race hook must have fired"
    assert replacing_rename_calls == [], f"must not call replacing rename targeting dst: {replacing_rename_calls}"
    assert rc == 2 and out["code"] == "invalid_review_options", (rc, out)
    assert real_lstat(dest).st_ino == raced_ino[0], "TOCTOU check-then-rename overwrote the empty directory inode!"
    assert dest.is_dir() and list(dest.iterdir()) == [], "racing empty directory contents were altered"
    leftovers = [p.name for p in tmp_path.iterdir() if p.name.startswith(".lcb-review-")]
    assert leftovers == [], f"staging tempdir leaked: {leftovers}"

    # Clean publication must also never call os.rename / os.replace / Path.rename targeting dst,
    # catching check-then-rename regardless of which existence check precedes the rename.
    monkeypatch.setattr(findings, "_report", real_report)
    clean_buf = io.StringIO()
    with redirect_stdout(clean_buf):
        clean_rc = lcb.main([
            "--repo",
            str(repo),
            "review",
            "check",
            "--ref",
            sha,
            "--contract",
            str(contract),
            "--reviewer",
            str(reviewer),
            "--output",
            str(clean_dest),
        ])
    clean_out = json.loads(clean_buf.getvalue())
    assert clean_rc == 0 and clean_out["status"] == "complete", (clean_rc, clean_out)
    assert replacing_rename_calls == [], f"must not call replacing rename targeting dst: {replacing_rename_calls}"


@pytest.mark.parametrize("mode", ["clean_target", "racing_empty_dir"])
def test_review_check_fallback_publish_uses_dir_fd_and_refuses_racing_empty_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    """Force `_publish_dir` onto its fallback when `renameat2` returns `ENOSYS`.

    Clean publication must succeed using `O_DIRECTORY | O_NOFOLLOW` on `dst` and `dst_dir_fd` renames;
    a racing empty directory must still be refused (`invalid_review_options`) preserving its inode.
    """
    repo, sha = p3.queue_repo(tmp_path)
    contract = tmp_path / "contract.json"
    contract.write_text(json.dumps({"sha": sha, "cases": [_case("reads"), _case("stars")]}), encoding="utf-8")
    reviewer = tmp_path / "reviewer.py"
    reviewer.write_text(REVIEWER, encoding="utf-8")
    dest = tmp_path / f"fallback-{mode}"

    monkeypatch.syspath_prepend(str(h.LCB.parent))
    import lcb
    from lib import findings

    cdll_calls: list[int] = []

    def _enosys(*_args: Any) -> int:
        ctypes.set_errno(errno.ENOSYS)
        return -1

    class _NoRenameat2Libc:
        renameat2 = staticmethod(_enosys)
        syscall = staticmethod(_enosys)

    def fake_cdll(*_args: Any, **_kwargs: Any) -> _NoRenameat2Libc:
        cdll_calls.append(1)
        return _NoRenameat2Libc()

    monkeypatch.setattr(ctypes, "CDLL", fake_cdll)

    real_open = os.open
    real_rename = os.rename
    dst_open_flags: list[int] = []
    fd_renames: list[tuple[Any, Any]] = []

    def spy_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        try:
            if os.fspath(path) == str(dest):
                dst_open_flags.append(flags)
        except TypeError:
            pass
        return real_open(path, flags, *args, **kwargs)

    def spy_rename(src: Any, dst_name: Any, *args: Any, **kwargs: Any) -> None:
        if kwargs.get("dst_dir_fd") is not None:
            fd_renames.append((kwargs.get("src_dir_fd"), kwargs.get("dst_dir_fd")))
        return real_rename(src, dst_name, *args, **kwargs)

    monkeypatch.setattr(os, "open", spy_open)
    monkeypatch.setattr(os, "rename", spy_rename)
    monkeypatch.setattr(os, "supports_dir_fd", set(os.supports_dir_fd) | {spy_open, spy_rename})

    raced_ino: list[int] = []
    if mode == "racing_empty_dir":
        real_report = findings._report

        def report_with_race(*args: Any, **kwargs: Any) -> dict[str, Any]:
            result = real_report(*args, **kwargs)
            dest.mkdir()
            raced_ino.append(os.lstat(dest).st_ino)
            return result

        monkeypatch.setattr(findings, "_report", report_with_race)

    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = lcb.main([
            "--repo",
            str(repo),
            "review",
            "check",
            "--ref",
            sha,
            "--contract",
            str(contract),
            "--reviewer",
            str(reviewer),
            "--output",
            str(dest),
        ])
    out = json.loads(buf.getvalue())
    if sys.platform == "linux":
        assert len(cdll_calls) >= 1, "expected renameat2 probe before fallback"

    if mode == "clean_target":
        assert rc == 0 and out["status"] == "complete", (rc, out)
        assert sorted(p.name for p in dest.iterdir()) == [
            "contract.json",
            "report.json",
            "reviewer.json",
            "snapshot.json",
        ]
        assert len(dst_open_flags) >= 1, "fallback must open dst as a pinned directory fd"
        assert dst_open_flags[0] & os.O_DIRECTORY, "fallback must pass O_DIRECTORY"
        assert dst_open_flags[0] & os.O_NOFOLLOW, "fallback must pass O_NOFOLLOW"
        assert len(fd_renames) == 4, f"expected 4 dir_fd renames, got {fd_renames}"
        assert all(src_fd is not None and dst_fd is not None for src_fd, dst_fd in fd_renames)
    else:
        assert len(raced_ino) == 1
        assert rc == 2 and out["code"] == "invalid_review_options", (rc, out)
        assert os.lstat(dest).st_ino == raced_ino[0], "fallback replaced racing empty directory inode"
        assert dest.is_dir() and list(dest.iterdir()) == []

    leftovers = [p.name for p in tmp_path.iterdir() if p.name.startswith(".lcb-review-")]
    assert leftovers == [], f"staging tempdir leaked: {leftovers}"
