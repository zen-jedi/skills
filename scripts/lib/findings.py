"""Copy a Git snapshot and run one trusted program over it in an isolated namespace."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile

from .git_ops import run_git
from .isolation import _ENV, _bwrap_command

MAX_OUTPUT = 1 << 20


def _equal(left, right):
    # JSON booleans and numbers are distinct even though True == 1 in Python.
    return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(right, sort_keys=True, allow_nan=False)


def _blob_batch(root, entries):
    query = "".join(blob.decode("ascii") + "\n" for _, _, blob, _ in entries)
    data = run_git(root, ["cat-file", "--batch"], stdin=query, binary_output=True, check=True).stdout
    offset = 0
    for file, mode, blob, size in entries:
        header = blob + b" blob " + str(size).encode() + b"\n"
        start = offset + len(header)
        end = start + size
        if not data.startswith(header, offset) or data[end : end + 1] != b"\n":
            raise ValueError("Git blob batch disagrees with the snapshot tree")
        yield file, mode, data[start:end]
        offset = end + 1


def _snapshot_blobs(root, entries):
    batch, total = [], 0
    for entry in entries:
        if batch and (len(batch) >= 64 or total + entry[3] > 4 << 20):
            yield from _blob_batch(root, batch)
            batch, total = [], 0
        batch.append(entry)
        total += entry[3]
    if batch:
        yield from _blob_batch(root, batch)


def _copy_snapshot(root, sha, dest):
    # Archive attributes can omit files or substitute their contents. Read the blobs directly.
    entries = run_git(root, ["ls-tree", "-rlz", sha], check=True, binary_output=True).stdout
    links = []
    blobs = []
    # Compare resolved links with the resolved copy: a temporary directory behind a symlink is still the copy.
    dest = dest.resolve()
    for entry in entries.split(b"\0"):
        if not entry:
            continue
        meta, raw = entry.split(b"\t", 1)
        mode, _, blob, size = meta.split()
        if any(part.lower() in (b"", b".", b"..", b".git") for part in raw.split(b"/")):
            return "invalid_snapshot_path"
        if mode not in (b"100644", b"100755", b"120000"):
            return "unsupported_snapshot_entry"
        blobs.append((dest / os.fsdecode(raw), mode, blob, int(size)))
    for file, mode, contents in _snapshot_blobs(root, blobs):
        file.parent.mkdir(parents=True, exist_ok=True)
        if mode == b"120000":
            target = os.fsdecode(contents)
            if not target or "\0" in target or os.path.isabs(target):
                return "unsupported_snapshot_link"
            links.append((file, target))
            continue
        file.write_bytes(contents)
        file.chmod(0o755 if mode == b"100755" else 0o644)
    # Create links only after all regular files. Validate the entire link chain
    # before the isolated program or a host-side reader can follow it.
    for file, target in links:
        file.symlink_to(target)
    try:
        if any(not file.resolve().is_relative_to(dest) for file, _ in links):
            return "unsupported_snapshot_link"
    except (OSError, RuntimeError):
        return "unsupported_snapshot_link"
    return None


def _namespace_works(source, timeout):
    """Start a no-op in the same kind of namespace. A missing bwrap and one that cannot create the namespace
    (for example inside an outer sandbox that forbids nesting) both mean `isolation_unavailable`.
    With the operator-selected `podman` backend the pinned in-image interpreter is probed
    harmlessly (`-I -S -c pass`) in the fully restricted container instead
    (`scripts/lib/isolation.py`); a missing runtime, image, rootless capability or a failing
    probe is the same refusal."""
    from . import isolation

    if isolation.selected_backend() == isolation.PODMAN:
        return isolation.snapshot_launch(source, ["/usr/bin/python3"], timeout)[1] is None
    command = _bwrap_command(source)
    if command is None:
        return False
    try:
        probe = isolation.run_bwrap(
            [*command, "--", "true"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            # A no-op: a short timeout meant for the program must not turn a slow start into a false refusal.
            timeout=max(timeout, 10),
            env=_ENV,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return probe.returncode == 0


def decode_review_json(text):
    """Read one JSON object, optionally surrounded by prose and a single Markdown fence."""

    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("duplicate review key")
        return obj

    text = text.strip()
    fences = list(re.finditer(r"(?m)^[ \t]*`{3}([^\r\n]*)\r?$", text))
    if fences:
        if len(fences) != 2 or fences[0][1].strip().lower() not in ("", "json") or fences[1][1].strip():
            raise ValueError("ambiguous review payload")
        for outside in (text[: fences[0].start()], text[fences[1].end() :]):
            if any(line.lstrip().startswith(("{", "[")) for line in outside.splitlines()):
                raise ValueError("multiple review payloads")
        text = text[fences[0].end() : fences[1].start()]
    value = json.loads(text, object_pairs_hook=unique)
    if not isinstance(value, dict):
        raise ValueError("expected a review object")
    json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
    return value


def _isolated(source, argv, timeout, *, reviewer=None, request=None):
    from . import isolation

    env = dict(_ENV)
    if reviewer:
        # Set these before Python and optional numerical libraries initialize.
        env.update(PYTHONHASHSEED="0", OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1")
    launch, unavailable = isolation.snapshot_launch(source, argv, timeout, reviewer=reviewer)
    if unavailable is not None:
        return {"error": unavailable}
    if launch is None:
        return {"error": "isolation_unavailable"}

    # Limit both output streams on disk. The PID namespace disappears with bwrap on timeout.
    def limit_output():
        import resource

        resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_OUTPUT, MAX_OUTPUT))

    try:
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            # bwrap keeps its existing `-- <argv>` separator and full argv, run with the fixed
            # reviewer env and the RLIMIT_FSIZE cap. The OCI launch is a complete argv (the
            # image's pinned interpreter is the entrypoint; the subject's arguments follow the
            # image verbatim, its first token dropped, no separator, no second interpreter),
            # run with the podman client env and exact-CID cleanup in `finally`.
            oci = not isinstance(launch, list)
            if oci:
                with launch:
                    result = subprocess.run(
                        launch.argv(launch.cidfile),
                        input=json.dumps(request).encode() if request else b"",
                        stdout=out,
                        stderr=err,
                        timeout=timeout,
                        env=isolation._client_env(),
                    )
            else:
                result = isolation.run_bwrap(
                    [*launch, "--", *argv],
                    input=json.dumps(request).encode() if request else b"",
                    stdout=out,
                    stderr=err,
                    timeout=timeout,
                    preexec_fn=limit_output,
                    env=env,
                )
            out.seek(0)
            err.seek(0)
            output = out.read()
            record = {"exit_code": result.returncode, "stderr": err.read().decode(errors="replace")[-4096:]}
            if result.returncode or len(output) == MAX_OUTPUT:
                return {**record, "error": "process_failed", "stdout_tail": output[-4096:].decode(errors="replace")}
            try:
                observation = json.loads(output)
                json.dumps(observation, allow_nan=False)
            except (ValueError, RecursionError):
                return {**record, "error": "invalid_json_output"}
            return {**record, "output": observation}
    except subprocess.TimeoutExpired:
        return {"error": "timeout"}
    except OSError as exc:
        return {"error": "process_unavailable", "detail": str(exc)}
