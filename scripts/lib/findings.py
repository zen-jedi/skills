"""Independently check proposed findings on an immutable copy of a Git snapshot."""

from __future__ import annotations

import ast
import errno
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

from .git_ops import EXIT_CLI_ERROR, EXIT_POLICY_FAIL, LcbError, json_emit, repo_root, run_git, system_binary
from .review_map import snapshot_map

MAX_OUTPUT = 1 << 20


def _write(path, document):
    path.write_text(json.dumps(document, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")


def _equal(left, right):
    # JSON booleans and numbers are distinct even though True == 1 in Python.
    return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(right, sort_keys=True, allow_nan=False)


def _contract(path):
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise LcbError(f"Invalid review contract: {exc}", EXIT_CLI_ERROR, code="invalid_review_contract") from exc
    return contract_from_bytes(raw)


def contract_from_bytes(raw):
    """The review contract in `raw` (bytes, or text already decoded), validated; `invalid_review_contract`
    otherwise."""
    try:
        data = json.loads(raw)
        json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
        cases = data["cases"]
        if not isinstance(data["sha"], str) or not isinstance(cases, list) or not cases:
            raise ValueError("expected SHA and nonempty cases")
        seen = set()
        for case in cases:
            if (
                not all(
                    isinstance(case[k], str) and case[k].strip()
                    for k in ("id", "contract", "cause", "component", "claim", "impact")
                )
                or case["id"] in seen
            ):
                raise ValueError("invalid or duplicate case")
            seen.add(case["id"])
            file, *symbols = case["component"].split("::")
            if not file or len(symbols) > 1 or (symbols and not symbols[0]):
                raise ValueError("component must be path or path::symbol")
            if "entry" in case and not (isinstance(case["entry"], str) and case["entry"]):
                raise ValueError("entry must be a non-empty string")
            if "forbid_edge" in case:
                if "argv" in case or not _valid_edge(case["forbid_edge"]):
                    raise ValueError("invalid forbidden dependency")
            else:
                if (
                    not isinstance(case["argv"], list)
                    or not case["argv"]
                    or not case["argv"][0]
                    or not all(isinstance(arg, str) and "\0" not in arg for arg in case["argv"])
                    or _equal(case["expected"], case["counterexample"])
                ):
                    raise ValueError("case needs argv and distinct expected and counterexample observations")
        return data
    except (KeyError, TypeError, ValueError) as exc:
        raise LcbError(f"Invalid review contract: {exc}", EXIT_CLI_ERROR, code="invalid_review_contract") from exc


def _valid_edge(edge):
    return isinstance(edge, dict) and all(
        isinstance(edge.get(k), str) and edge[k] for k in ("source", "target", "kind")
    )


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
    # before any reviewer, probe or host-side citation reader can follow it.
    for file, target in links:
        file.symlink_to(target)
    try:
        if any(not file.resolve().is_relative_to(dest) for file, _ in links):
            return "unsupported_snapshot_link"
    except (OSError, RuntimeError):
        return "unsupported_snapshot_link"
    return None


# The fixed environment of every reviewer and probe: nothing of lcb's own (LCB_CRASH_AT, LCB_TEST_HOOKS) leaks in.
_ENV = {"PATH": "/usr/bin:/bin", "HOME": "/tmp", "LC_ALL": "C.UTF-8"}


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
        probe = subprocess.run(
            [*command, "--", "true"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            # A no-op: a short --timeout meant for the reviewer must not turn a slow start into a false refusal.
            timeout=max(timeout, 10),
            env=_ENV,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return probe.returncode == 0


def _bwrap_command(source, reviewer=None, helper=None, sampler=None):
    bwrap = system_binary("bwrap")
    if not bwrap:
        return None
    command = [bwrap, "--unshare-all", "--die-with-parent", "--new-session"]
    for mount in ("/usr", "/bin", "/lib", "/lib64"):
        if Path(mount).exists():
            command.extend(["--ro-bind", mount, mount])
    command.extend(
        [
            "--dev",
            "/dev",
            "--proc",
            "/proc",
            "--tmpfs",
            "/tmp",
            "--ro-bind",
            str(source),
            "/snapshot",
            "--chdir",
            "/snapshot",
        ]
    )
    if sampler:
        command.extend(["--ro-bind", str(sampler), "/boundaries.py"])
    if helper:
        command.extend(["--ro-bind", str(helper), "/probe_helper.py"])
    if reviewer:
        command.extend(["--ro-bind", str(reviewer), "/reviewer.py"])
    return command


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


def _saved_response(path, sha, cases):
    digest = None
    try:
        if not path.is_file():
            raise ValueError("expected a regular response file")
        with path.open("rb") as f:
            raw = f.read(MAX_OUTPUT + 1)
        if len(raw) > MAX_OUTPUT:
            raise ValueError("oversized response")
        digest = hashlib.sha256(raw).hexdigest()
        envelope = decode_review_json(raw.decode("utf-8"))
        if envelope.get("sha") != sha or not isinstance(envelope.get("text"), str):
            raise ValueError("unbound response")
        answer = decode_review_json(envelope["text"])
        if "proposals" in answer and "sha" in answer:
            # Full reviewer protocol, including cross-component citations and traces.
            return {"response_sha256": digest, "output": answer}
        by_id = {case["id"]: case for case in cases}
        proposals = []
        for key, finding in answer.items():
            if key not in by_id or not isinstance(finding, dict) or finding.get("status") not in ("defect", "guarded"):
                raise ValueError("invalid review finding")
            line = finding.get("line")
            if type(line) is not int or line <= 0:
                raise ValueError("invalid source line")
            source = by_id[key]["component"].split("::")[0]
            proposals.append({"case": key, "citations": [f"{source}:{line}"]})
        return {"response_sha256": digest, "output": {"sha": sha, "proposals": proposals}}
    except (ValueError, OSError, RecursionError):
        return {"response_sha256": digest, "error": "invalid_saved_review"}


def merge_events(text, *, truncated=False):
    """Merge a line-oriented stream of JSON event records into one observation object.

    Isolated probes flush each completed observation record as soon as it is
    produced, so a slow or interrupted replay still leaves every finished record
    on disk. `ValueError` on malformation: a completed stream must be well formed
    everywhere, and only a writer killed mid-line (`truncated`) may leave one
    partial record at the very end. `ValueError` when no record parses at all.
    """
    lines = text.splitlines()
    examples, gaps, error, parsed = [], [], None, False
    for index, line in enumerate(lines):
        try:
            event = json.loads(line)
        except (ValueError, UnicodeDecodeError):
            # An interrupted writer may leave one unterminated partial record at
            # the very end; anything else is a malformed stream, not data.
            if truncated and index == len(lines) - 1 and not text.endswith(("\n", "\r")):
                continue
            raise ValueError("malformed observation event") from None
        if not isinstance(event, dict):
            raise ValueError("malformed observation event")
        parsed = True
        if isinstance(event.get("error"), str):
            error = error or {"error": event["error"], "detail": event.get("detail")}
            continue
        # An emitter may omit an empty container, but a present field of the
        # wrong type is a malformed record, never plausible data.
        rows, missing = event.get("examples", []), event.get("gaps", [])
        if not isinstance(rows, list) or not isinstance(missing, list):
            raise ValueError("malformed observation event")
        examples.extend(rows)
        gaps.extend(missing)
    if error:
        return error
    if not parsed:
        raise ValueError("no observation events")
    return {"examples": examples, "gaps": gaps}


def _isolated(
    source,
    argv,
    timeout,
    *,
    reviewer=None,
    helper=None,
    sampler=None,
    request=None,
    review_json=False,
    stream_events=False,
):
    from . import isolation

    env = dict(_ENV)
    if reviewer:
        # Set these before Python and optional numerical libraries initialize.
        env.update(PYTHONHASHSEED="0", OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1")
    launch, unavailable = isolation.snapshot_launch(
        source, argv, timeout, reviewer=reviewer, helper=helper, sampler=sampler
    )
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
            try:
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
                    result = subprocess.run(
                        [*launch, "--", *argv],
                        input=json.dumps(request).encode() if request else b"",
                        stdout=out,
                        stderr=err,
                        timeout=timeout,
                        preexec_fn=limit_output,
                        env=env,
                    )
            except subprocess.TimeoutExpired:
                # A killed event-streaming probe has already flushed its completed
                # observation records to disk. Merge them here, in the one place
                # that also merges a completed stream, and hand the caller the
                # same {"output": ...} shape plus `timed_out` so the interruption
                # stays visible. Without streamed events the timeout stays total.
                if stream_events:
                    out.seek(0)
                    try:
                        observation = merge_events(out.read().decode(errors="replace"), truncated=True)
                        json.dumps(observation, allow_nan=False)
                    except (ValueError, RecursionError):
                        return {"error": "timeout"}
                    return {"output": observation, "timed_out": True}
                raise
            out.seek(0)
            err.seek(0)
            output = out.read()
            record = {"exit_code": result.returncode, "stderr": err.read().decode(errors="replace")[-4096:]}
            if result.returncode or len(output) == MAX_OUTPUT:
                return {**record, "error": "process_failed", "stdout_tail": output[-4096:].decode(errors="replace")}
            try:
                if stream_events:
                    observation = merge_events(output.decode())
                else:
                    observation = decode_review_json(output.decode()) if review_json else json.loads(output)
                json.dumps(observation, allow_nan=False)
            except (ValueError, RecursionError):
                return {**record, "error": "invalid_json_output"}
            return {**record, "output": observation}
    except subprocess.TimeoutExpired:
        return {"error": "timeout"}
    except OSError as exc:
        return {"error": "process_unavailable", "detail": str(exc)}


def _support(proposal, case, source, files, edges):
    anchors = proposal.get("citations")
    trace = proposal.get("trace", [])
    if not isinstance(anchors, list) or not anchors or not isinstance(trace, list):
        return None
    cites = []
    for anchor in anchors:
        if not isinstance(anchor, str):
            return None
        path, _, line = anchor.rpartition(":")
        if path not in files or not line.isascii() or not line.isdigit() or len(line) > 9:
            return None
        if (source / path).is_symlink() or not (source / path).is_file():
            return None
        lines = (source / path).read_bytes().decode(errors="replace").splitlines()
        n = int(line)
        if not 1 <= n <= len(lines) or not lines[n - 1].strip():
            return None
        cites.append({"path": path, "line": n, "text": lines[n - 1]})
    cited_files = {c["path"] for c in cites}
    component, *symbols = case["component"].split("::")
    if component not in cited_files:
        return None
    if symbols:
        # A named symbol must be located; a file whose symbols lcb cannot find gives no support.
        if not component.endswith((".py", ".pyi")):
            return None
        try:
            node = ast.parse((source / component).read_bytes())
            for symbol in symbols:
                node = next(n for n in node.body if getattr(n, "name", None) == symbol)
        except (ValueError, SyntaxError, RecursionError, StopIteration):
            return None
        if not any(c["path"] == component and node.lineno <= c["line"] <= node.end_lineno for c in cites):
            return None
    resolved = []
    for item in trace:
        if not _valid_edge(item):
            return None
        matches = [
            e
            for e in edges[(item["source"], item["target"], item["kind"])]
            if all(e.get(k) == v for k, v in item.items())
        ]
        edge = matches[0] if len(matches) == 1 else None
        if not edge or (resolved and resolved[-1]["target"] != edge["source"]):
            return None
        resolved.append(edge)
    if "entry" in case and (not resolved or resolved[0]["source"] != case["entry"]):
        return None
    if resolved and resolved[-1]["target"] != case["component"]:
        return None
    if len(cited_files) > 1 and not resolved:
        return None
    if any(end.split("::")[0] not in cited_files for e in resolved for end in (e["source"], e["target"])):
        return None
    return {"citations": cites, "trace": resolved}


def _evaluate(case, supports, source, timeout):
    if not supports:
        return "hypothesis", {"error": "missing_grounded_review"}
    if "forbid_edge" in case:
        spec = case["forbid_edge"]
        edge = next(
            (e for support in supports for e in support["trace"] if all(e.get(k) == v for k, v in spec.items())), None
        )
        return ("defect" if edge else "hypothesis"), {"rule": case["contract"], "dependency": edge}
    return _probe(case, source, timeout)


def _probe(case, source, timeout):
    run = _isolated(source, case["argv"], timeout)
    evidence = {k: case[k] for k in ("argv", "expected", "counterexample")}
    evidence.update(run)
    if "output" in run:
        if _equal(run["output"], case["expected"]):
            return "guarded", evidence
        if _equal(run["output"], case["counterexample"]):
            return "defect", evidence
    return "hypothesis", evidence


def _report(args, root, dest, contract, *, response=None, review_json=False, reviewer_bytes=None):
    bundle = snapshot_map(root, args.ref)
    sha = bundle["sha"]
    _write(dest / "snapshot.json", bundle)
    _write(dest / "contract.json", contract)
    problems = []
    findings = {}
    files = {a["path"] for a in bundle["areas"]}
    edges = defaultdict(list)
    for e in bundle["edges"]:
        edges[(e["source"], e["target"], e["kind"])].append(e)
    with tempfile.TemporaryDirectory(prefix="lcb-review-snapshot-") as tmp:
        source = Path(tmp) / "snapshot"
        source.mkdir()
        adapter = Path(tmp) / "reviewer.py"
        adapter_digest = None
        reason = "stale_contract" if contract["sha"] != sha else None
        if not reason and response is None:
            if reviewer_bytes is not None:
                adapter.write_bytes(reviewer_bytes)
                adapter_digest = hashlib.sha256(reviewer_bytes).hexdigest()
            else:
                try:
                    if not args.reviewer.is_file():
                        raise FileNotFoundError(args.reviewer)
                    code = args.reviewer.read_bytes()
                    adapter.write_bytes(code)
                    adapter_digest = hashlib.sha256(code).hexdigest()
                except OSError:
                    reason = "reviewer_unavailable"
        if not reason:
            reason = _copy_snapshot(root, sha, source)
        if not reason and not _namespace_works(source, args.timeout):
            reason = "isolation_unavailable"
        if reason:
            review = {"error": reason}
        elif response is not None:
            review = _saved_response(response, sha, contract["cases"])
        else:
            review = _isolated(
                source,
                ["/usr/bin/python3", "-I", "-B", "/reviewer.py"],
                args.timeout,
                reviewer=adapter,
                review_json=review_json,
                request={
                    "snapshot": bundle,
                    "cases": [{k: c[k] for k in ("id", "component", "contract")} for c in contract["cases"]],
                },
            )
        review["adapter_sha256"] = adapter_digest
        _write(dest / "reviewer.json", review)
        output = review.get("output")
        proposals = []
        if "error" in review:
            problems.append(review["error"])
        elif not isinstance(output, dict) or output.get("sha") != sha:
            problems.append("stale_or_invalid_reviewer")
        elif not isinstance(output.get("proposals"), list):
            problems.append("invalid_reviewer_output")
        else:
            proposals = output["proposals"]
            case_ids = {case["id"] for case in contract["cases"]}
            if any(
                not isinstance(p, dict) or not isinstance(p.get("case"), str) or p["case"] not in case_ids
                for p in proposals
            ):
                problems.append("unmatched_reviewer_proposal")
        for case in contract["cases"]:
            matches = [p for p in proposals if isinstance(p, dict) and p.get("case") == case["id"]]
            supports = []
            for p in matches:
                support = _support(p, case, source, files, edges)
                if support and support not in supports:
                    supports.append(support)
            status, proof = _evaluate(case, supports, source, args.timeout)
            if status == "defect" and "argv" in case:
                proof["replay"] = [
                    "review",
                    "replay",
                    "--ref",
                    sha,
                    "--contract",
                    "contract.json",
                    "--case",
                    case["id"],
                ]
            key = (case["contract"], case["cause"])
            record = findings.setdefault(
                key,
                {
                    "schema_version": "1.0",
                    "sha": sha,
                    "contract": key[0],
                    "cause": key[1],
                    "status": status,
                    "cases": [],
                },
            )
            if status != record["status"]:
                record["status"] = "hypothesis"
                problems.append("conflicting_case_results")
            record["cases"].append(
                {k: case[k] for k in ("id", "component", "claim", "impact")}
                | {"status": status, "support": supports, "evidence": proof}
            )
            if status == "hypothesis":
                problems.append("unresolved_case:" + case["id"])
    current = run_git(root, ["rev-parse", "--verify", "--end-of-options", args.ref + "^{commit}"])
    if current.stdout.strip() != sha:
        problems.append("ref_moved")
    return {
        "schema_version": "1.0",
        "sha": sha,
        "status": "partial" if problems else "complete",
        "problems": sorted(set(problems)),
        "findings": list(findings.values()),
    }


_RESULT_FILES = ["contract.json", "report.json", "reviewer.json", "snapshot.json"]


def _invalid_options(message):
    return LcbError(message, EXIT_CLI_ERROR, code="invalid_review_options")


def _published(root, args, output, contract):
    """The saved report when `output` holds a complete published result for the same inputs, else None.

    A run that died after `review check` published its result retries the same argv; it must get that result
    back unchanged. A `partial` result, or one for other inputs, is neither reused nor replaced."""
    try:
        if output.is_symlink() or not output.is_dir():
            return None
        names = [p.name for p in output.iterdir()]
        reviewer = args.reviewer.read_bytes()
    except OSError:
        return None
    return published_report(root, args.ref, names, lambda name: (output / name).read_bytes(), contract, reviewer)


def published_report(root, ref, names, read, contract, reviewer):
    """Return only the report to an ordinary review check retry."""
    saved = published_review(root, ref, names, read, contract, reviewer)
    return saved[0] if saved is not None else None


def published_review(root, ref, names, read, contract, reviewer):
    """Read the report and reviewer record together so host replay can compare the same pinned bytes."""
    try:
        if sorted(names) != _RESULT_FILES:
            return None
        report = json.loads(read("report.json"))
        saved_contract = json.loads(read("contract.json"))
        saved_reviewer = json.loads(read("reviewer.json"))
        digest = hashlib.sha256(reviewer).hexdigest()
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(report, dict) or not isinstance(saved_reviewer, dict) or report.get("status") != "complete":
        return None
    current = run_git(root, ["rev-parse", "--verify", "--end-of-options", ref + "^{commit}"])
    if current.returncode or report.get("sha") != current.stdout.strip():
        return None
    if not _equal(saved_contract, contract) or saved_reviewer.get("adapter_sha256") != digest:
        return None
    return report, saved_reviewer


def output_location(args, root, cwd):
    """Where `review check` reads or publishes its result: `args.output` against `cwd`, its parent resolved, its
    last component kept; `invalid_review_options` when that is inside the checkout, or for a bad timeout."""
    # Resolve the parent only: a symlink (even a dangling one) at DIR itself must count as an existing DIR.
    # Never normalize `..` textually: `link/../x` names x next to link's target, as the kernel resolves it.
    given = args.output if args.output.is_absolute() else cwd / args.output
    if given.name in ("", ".", ".."):
        raise _invalid_options("Use an output directory path that ends in a new directory name")
    try:
        output = given.parent.resolve() / given.name
        inside = output.is_relative_to(root) or given.resolve().is_relative_to(root)
    except (OSError, RuntimeError):  # A symlink loop raises RuntimeError on Python < 3.13.
        raise _invalid_options("The output directory path cannot be resolved") from None
    if inside or not output.parent.is_dir() or not math.isfinite(args.timeout) or args.timeout <= 0:
        raise _invalid_options("Use an output directory outside the checkout and a positive finite timeout")
    return output


_AT_FDCWD = -100
_RENAME_NOREPLACE = 1
_SUPPORTS_DIR_FD = os.open in os.supports_dir_fd and os.rename in os.supports_dir_fd and hasattr(os, "O_NOFOLLOW")


def _publish_dir_fallback(src: Path, dst: Path) -> None:
    """Fallback non-replacing publication: atomic `os.mkdir(dst)` + `O_NOFOLLOW` dir-fd per-entry rename."""
    os.mkdir(dst)
    if not _SUPPORTS_DIR_FD:  # pragma: no cover - Windows
        try:
            for entry in sorted(src.iterdir()):
                entry.rename(dst / entry.name)
        except OSError:
            for entry in list(dst.iterdir()):
                entry.unlink(missing_ok=True)
            dst.rmdir()
            raise
        return

    dir_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
    dst_dir_fd = -1
    src_dir_fd = -1
    created: os.stat_result | None = None
    moved: list[str] = []
    try:
        dst_dir_fd = os.open(dst, dir_flags)
        created = os.fstat(dst_dir_fd)
        if os.listdir(dst_dir_fd):
            raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(dst))
        src_dir_fd = os.open(src, dir_flags)
        for name in sorted(os.listdir(src_dir_fd)):
            os.rename(name, name, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)
            moved.append(name)
    except OSError:
        if dst_dir_fd >= 0:
            for name in moved:
                try:
                    os.unlink(name, dir_fd=dst_dir_fd)
                except OSError:
                    pass
        try:
            current = os.lstat(dst)
            if created is not None and (current.st_dev, current.st_ino) == (created.st_dev, created.st_ino):
                os.rmdir(dst)  # only the directory this call made; a swapped-in entry is left alone
        except OSError:
            pass
        raise
    finally:
        if src_dir_fd >= 0:
            os.close(src_dir_fd)
        if dst_dir_fd >= 0:
            os.close(dst_dir_fd)


def _publish_dir(src: Path, dst: Path) -> None:
    """Atomically publish directory `src` at `dst` without replacing any existing entry (including an empty dir).

    On Linux, lazily imports stdlib `ctypes` and calls `renameat2(AT_FDCWD, src, AT_FDCWD, dst, RENAME_NOREPLACE)`
    so a racing empty directory, regular file, or symlink at `dst` fails atomically with `FileExistsError` while
    preserving `dst`'s inode and contents. Falls back to atomic `os.mkdir(dst)` plus `O_DIRECTORY | O_NOFOLLOW`
    dir-fd per-entry rename if `renameat2` is unavailable.
    """
    if sys.platform == "linux":
        import ctypes

        libc = ctypes.CDLL(None, use_errno=True)
        renameat2 = getattr(libc, "renameat2", None)
        if renameat2 is not None:
            renameat2.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
            renameat2.restype = ctypes.c_int
            ctypes.set_errno(0)
            rc = renameat2(_AT_FDCWD, os.fsencode(src), _AT_FDCWD, os.fsencode(dst), _RENAME_NOREPLACE)
            if rc == 0:
                return
            err = ctypes.get_errno()
            if err in (errno.EEXIST, errno.ENOTEMPTY, errno.EISDIR, errno.ENOTDIR):
                raise FileExistsError(err, os.strerror(err), str(dst))
            if err not in (errno.ENOSYS, errno.EINVAL):
                raise OSError(err, os.strerror(err), str(dst))
    # Non-Linux or filesystem without RENAME_NOREPLACE: os.mkdir never replaces an existing entry,
    # and pinning dst/src with O_DIRECTORY | O_NOFOLLOW prevents path-swap races during entry moves.
    _publish_dir_fallback(src, dst)


def _check(args):
    root = repo_root(args.repo)
    output = output_location(args, root, Path.cwd())
    contract = _contract(args.contract)
    if os.path.lexists(output):
        report = _published(root, args, output, contract)
        if report is None:
            raise _invalid_options(
                "The output directory exists and does not hold a complete result for this ref, contract and reviewer"
            )
        json_emit(report, pretty=args.pretty)
        return 0
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".lcb-review-") as tmp:
        dest = Path(tmp) / "result"
        dest.mkdir()
        report = _report(args, root, dest, contract)
        _write(dest / "report.json", report)
        try:
            _publish_dir(dest, output)
        except FileExistsError:
            raise _invalid_options("The output directory already exists and was not replaced") from None
    json_emit(report, pretty=args.pretty)
    return EXIT_POLICY_FAIL if report["status"] == "partial" else 0


def _replay(args):
    root = repo_root(args.repo)
    contract = _contract(args.contract)
    ref = run_git(root, ["rev-parse", "--verify", "--end-of-options", args.ref + "^{commit}"])
    case = next((c for c in contract["cases"] if c["id"] == args.case and "argv" in c), None)
    if not case or not math.isfinite(args.timeout) or args.timeout <= 0:
        raise LcbError("Expected a runtime case and positive timeout", EXIT_CLI_ERROR, code="invalid_replay")
    sha = ref.stdout.strip()
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp)
        error = "stale_contract" if ref.returncode or sha != contract["sha"] else _copy_snapshot(root, sha, source)
        if not error and not _namespace_works(source, args.timeout):
            error = "isolation_unavailable"
        status, evidence = ("hypothesis", {"error": error}) if error else _probe(case, source, args.timeout)
    json_emit({"sha": sha, "case": case["id"], "status": status, "evidence": evidence}, pretty=args.pretty)
    return {"guarded": 0, "defect": EXIT_POLICY_FAIL, "hypothesis": 4}[status]


def register_check(actions):
    replay = actions.add_parser("replay", help="Run a saved runtime contract example on its SHA")
    replay.add_argument("--ref", required=True)
    replay.add_argument("--contract", type=Path, required=True)
    replay.add_argument("--case", required=True)
    replay.add_argument("--timeout", type=float, default=30)
    replay.set_defaults(func=_replay)

    command = actions.add_parser("check", help="Independently adjudicate review hypotheses on a pinned snapshot")
    command.add_argument("--ref", required=True)
    command.add_argument("--contract", type=Path, required=True)
    command.add_argument("--reviewer", type=Path, required=True, help="Trusted standalone Python reviewer adapter")
    command.add_argument(
        "--output",
        type=Path,
        required=True,
        help="New evidence directory outside the checkout (a complete result for the same inputs is reused)",
    )
    command.add_argument("--timeout", type=float, default=30, help="Seconds per reviewer or probe")
    command.set_defaults(func=_check)
