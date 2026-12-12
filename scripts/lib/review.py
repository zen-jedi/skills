"""Map review areas and candidate dependencies from a single Git commit."""

from __future__ import annotations

import ast
import hashlib
import sys
from collections import Counter, defaultdict
from pathlib import PurePosixPath

from .git_ops import EXIT_CLI_ERROR, LcbError, is_test_path, json_emit, repo_root, run_git
from .polyglot_graph import POLYGLOT_SUFFIXES, PolyglotIndex
from .triage import (
    _PKG_MANIFESTS,
    _TS_COMMENT_BLOCK_RE,
    _TS_COMMENT_LINE_RE,
    _TS_IMPORT_RE,
    _TS_JS_EXTS,
    _collect_manifest_dirs,
    _find_package_root,
    _resolve_py_module,
    _resolve_ts_relative,
)

MAX_SOURCE_BYTES = 1024 * 1024
HISTORY_COMMITS = 64


def _snapshot(root, ref):
    resolved = run_git(root, ["rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}"])
    if resolved.returncode:
        raise LcbError(f"Cannot resolve commit {ref!r}", EXIT_CLI_ERROR, code="invalid_review_ref")
    sha = resolved.stdout.strip()
    entries = {}
    tree = run_git(root, ["ls-tree", "-r", "-l", "-z", sha], check=True).stdout
    for entry in tree.split("\0"):
        if entry:
            meta, path = entry.split("\t", 1)
            mode, _, oid, size = meta.split()
            if "\ufffd" in path:
                raise LcbError(
                    "Cannot represent path losslessly in review map", EXIT_CLI_ERROR, code="invalid_review_path"
                )
            entries[path] = (mode, oid, int(size) if size != "-" else 0)
    log = run_git(
        root,
        [
            "log",
            "--no-notes",
            "--no-show-signature",
            "--no-color",
            f"-{HISTORY_COMMITS}",
            "--first-parent",
            "--no-renames",
            "--name-only",
            "-z",
            "--format=",
            sha,
            "--",
        ],
        check=True,
    )
    return sha, entries, Counter(log.stdout.split("\0"))


def _module(importer, name, level, packages, files):
    if level:
        parent = PurePosixPath(importer).parent
        if level > len(parent.parts) + 1:
            return None
        for _ in range(level - 1):
            parent = parent.parent
        stem = parent.joinpath(*filter(None, name.split(".")))
        return next((p for p in (f"{stem}.py", str(stem / "__init__.py")) if p in files), None)
    return _resolve_py_module(name, packages, files)


class _PythonMap(ast.NodeVisitor):
    """Keep file:line evidence for static candidates. Never load reviewed modules."""

    def __init__(self, path, module, files, packages, area):
        self.path = path
        self.owner = path
        self.files = files
        self.packages = packages
        self.params = []
        self.area = area
        self.edges = []
        self.names = {
            n.name: f"{path}::{n.name}"
            for n in module.body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        }
        for n in module.body:
            if isinstance(n, ast.Assign) and isinstance(n.value, ast.Dict):
                for target in n.targets:
                    if isinstance(target, ast.Name):
                        self.names[target.id] = f"{path}::{target.id}"
        # A function may reference an import declared later in the module.
        imports = (ast.Import, ast.ImportFrom)
        for node in module.body:
            if isinstance(node, imports):
                self.visit(node)
        for node in module.body:
            if not isinstance(node, imports):
                self.visit(node)

    def evidence(self, kind, node, detail):
        self.area["evidence"].append(dict(kind=kind, owner=self.owner, line=node.lineno, detail=detail))

    def edge(self, kind, target, node, **extra):
        self.edges.append(dict(kind=kind, source=self.owner, target=target, path=self.path, line=node.lineno, **extra))

    def definition(self, node):
        outer, bindings, params = self.owner, self.names, self.params
        self.params = []
        self.owner = outer + "::" + node.name
        self.evidence("definition", node, node.name)
        self.names = bindings.copy()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            self.params = [a.arg for a in (*node.args.posonlyargs, *node.args.args)]
            for arg in ast.walk(node.args):
                if isinstance(arg, ast.arg):
                    self.names.pop(arg.arg, None)
            # Local assignments shadow module bindings throughout this function.
            for child in ast.walk(node):
                if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store):
                    self.names.pop(child.id, None)
        self.generic_visit(node)
        self.owner, self.names, self.params = outer, bindings, params

    visit_FunctionDef = visit_AsyncFunctionDef = visit_ClassDef = definition

    def imports(self, node):
        for alias in node.names:
            source = (node.module or "") if isinstance(node, ast.ImportFrom) else alias.name
            level = getattr(node, "level", 0)
            target = _module(self.path, source, level, self.packages, self.files)
            symbol = target
            if isinstance(node, ast.ImportFrom):
                submodule = ".".join(filter(None, (source, alias.name)))
                child = _module(self.path, submodule, level, self.packages, self.files)
                if child:
                    target = symbol = child
                elif target:
                    symbol = f"{target}::{alias.name}"
            if target:
                local = alias.asname or alias.name
                if local != "*" and (isinstance(node, ast.ImportFrom) or alias.asname or "." not in alias.name):
                    self.names[local] = symbol
                self.edge("imports", target, node, name=alias.name)
            elif level or source.split(".")[0] not in sys.stdlib_module_names:
                self.evidence("unresolved_import", node, "." * level + (source or alias.name))

    visit_Import = visit_ImportFrom = imports

    def visit_Assign(self, node):
        if self.owner == self.path and isinstance(node.value, ast.Call):
            self.evidence("module_initialization", node, ast.unparse(node.value.func))
        if isinstance(node.value, ast.Dict) and self.owner == self.path:
            for reg in node.targets:
                if not isinstance(reg, ast.Name):
                    continue
                for key, value in zip(node.value.keys, node.value.values, strict=True):
                    if isinstance(key, ast.Constant) and isinstance(key.value, str) and isinstance(value, ast.Name):
                        if value.id in self.names:
                            self.evidence("registry", key, reg.id)
                            self.edges.append(
                                dict(
                                    kind="registers",
                                    source=f"{self.path}::{reg.id}",
                                    target=self.names[value.id],
                                    path=self.path,
                                    line=key.lineno,
                                    key=key.value,
                                )
                            )
        self.generic_visit(node)

    def visit_If(self, node):
        test = node.test
        if isinstance(test, ast.Compare) and ast.unparse(test) == "__name__ == '__main__'":
            self.evidence("entrypoint", node, "__main__")
            self.evidence("external_consumers_unknown", node, "Callers outside this snapshot are unobserved")
        self.generic_visit(node)

    def visit_Call(self, node):
        func = node.func
        if isinstance(func, ast.Name) and func.id in self.names:
            self.edge(
                "calls", self.names[func.id], node, args=[a.id if isinstance(a, ast.Name) else None for a in node.args]
            )
        elif isinstance(func, ast.Subscript):
            binding = self.names.get(func.value.id) if isinstance(func.value, ast.Name) else None
            self.evidence("dynamic_dispatch", node, ast.unparse(func))
            if binding:
                self.edge("dispatches", binding, node, selector=ast.unparse(func.slice))
        elif isinstance(func, ast.Attribute):
            receiver = ast.unparse(func.value)
            if isinstance(func.value, ast.Name) and self.names.get(receiver) in self.files:
                self.edge("calls", self.names[receiver] + "::" + func.attr, node)
            if func.attr in {"put", "get_nowait", "publish", "consume", "ack", "enqueue", "dequeue"} or (
                "queue" in receiver.lower() and func.attr in {"append", "pop", "get"}
            ):
                self.evidence("queue", node, ast.unparse(func))
                if isinstance(func.value, ast.Name) and receiver in self.params:
                    direction = "send" if func.attr in {"append", "put", "publish", "enqueue"} else "receive"
                    self.area["evidence"][-1].update(direction=direction, parameter=self.params.index(receiver))
            if func.attr in {"connect", "execute", "commit", "write_text", "write_bytes"}:
                self.evidence("storage_candidate", node, ast.unparse(func))
            if func.attr in {"getenv", "add_argument"} or receiver == "os.environ":
                self.evidence("flag_candidate", node, ast.unparse(func))
        self.generic_visit(node)

    def visit_Yield(self, node):
        self.evidence("generator", node, self.owner)
        self.generic_visit(node)

    visit_YieldFrom = visit_Yield


def _queue_handoffs(areas, edges):
    """Candidate handoffs need two call sites in one scope passing the same named queue."""
    operations = defaultdict(list)
    for area in areas.values():
        for evidence in area["evidence"]:
            if evidence["kind"] == "queue" and "parameter" in evidence:
                operations[evidence["owner"]].append(evidence)
    sends = defaultdict(set)
    handoffs = []
    for call in sorted(edges, key=lambda e: (e["path"], e["line"])):
        if call["kind"] != "calls":
            continue
        args = call.get("args", [])
        for operation in operations.get(call["target"], []):
            pos = operation["parameter"]
            if pos >= len(args) or args[pos] is None:
                continue
            key = (call["source"], args[pos])
            if operation["direction"] == "send":
                sends[key].add((call["target"], call["line"]))
            else:
                for producer, line in sorted(sends[key]):
                    handoffs.append(
                        dict(
                            kind="queue_handoff_candidate",
                            source=producer,
                            target=call["target"],
                            path=call["path"],
                            line=call["line"],
                            producer_call_line=line,
                            caller=call["source"],
                            argument=args[pos],
                        )
                    )
    return handoffs


def _js_imports(path, source, files, area):
    area.update(status="limited", reason="imports_only")
    source = _TS_COMMENT_BLOCK_RE.sub(lambda m: " " + "\n" * m[0].count("\n"), source)
    source = _TS_COMMENT_LINE_RE.sub("", source)
    line, offset = 1, 0
    for match in _TS_IMPORT_RE.finditer(source):
        line += source.count("\n", offset, match.start())
        offset = match.start()
        spec = match[1] or match[2]
        target = _resolve_ts_relative(None, path, spec, files) if spec.startswith(".") else None
        if target:
            yield dict(kind="imports", source=path, target=target, path=path, line=line, name=spec)
        else:
            area["evidence"].append(dict(kind="unresolved_import", owner=path, line=line, detail=spec))


def _example_inventory(module, source):
    """Find executable docs and static leads. Neither an unused input nor a no-op proves a defect."""
    lines = source.splitlines()
    documented = False
    leads = []
    for node in ast.walk(module):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module)):
            continue
        doc = ast.get_docstring(node) or ""
        documented |= any(line.lstrip().startswith(">>> ") for line in doc.splitlines())
        if not doc or not isinstance(node, ast.FunctionDef) or node.name.startswith("_"):
            continue
        body = [stmt for stmt in node.body if not isinstance(stmt, ast.Expr)]
        if not body or not any(isinstance(stmt, (ast.Return, ast.Yield, ast.YieldFrom)) for stmt in ast.walk(node)):
            continue
        # A parameter checked solely by an early error guard does not influence the successful result.
        work = [
            stmt
            for stmt in body
            if not (
                isinstance(stmt, ast.If)
                and not stmt.orelse
                and all(isinstance(child, ast.Raise) for child in stmt.body)
            )
        ]
        refs = {item.id for stmt in work for item in ast.walk(stmt) if isinstance(item, ast.Name)}
        args = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
        unused = [
            a.arg for a in args if a.arg not in refs and a.arg not in ("self", "cls") and not a.arg.startswith("_")
        ]
        identities = [
            item
            for stmt in work
            for item in ast.walk(stmt)
            if isinstance(item, ast.AugAssign)
            and isinstance(item.value, ast.Constant)
            and (
                (isinstance(item.op, ast.Mult) and item.value.value == 1)
                or (isinstance(item.op, (ast.Add, ast.Sub)) and item.value.value == 0)
            )
        ]
        if not identities and not unused:
            continue
        line = identities[0].lineno if identities else node.lineno
        rank = 3 if identities else 2 if len(work) <= 5 else 1
        leads.append(
            {
                "rank": rank,
                "name": node.name,
                "line": line,
                "contract": doc[:320],
                "inspect": "identity update" if identities else "unused on success: " + ", ".join(unused),
                "source": "\n".join(lines[work[0].lineno - 1 : node.end_lineno])[:750] if work else "",
            }
        )
    return documented, sorted(leads, key=lambda lead: -lead["rank"])[:4]


def _analyse(root, path, oid, files, packages, area, *, discovery=False, index=None):
    """Read one supported source file from the snapshot; return its edges.

    With `index` (an opt-in `--polyglot` `PolyglotIndex` already finalized over the whole
    snapshot), Go/Rust/Java/SQL files resolve direct, unambiguous in-project routine
    calls; everything ambiguous, dynamic or unsupported stays bounded incomplete evidence.
    """
    name = PurePosixPath(path)
    source = run_git(root, ["cat-file", "blob", oid], check=True).stdout
    if "\ufffd" in source:
        area.update(status="boundary", reason="uncertain_source_encoding")
        return []
    if name.suffix in POLYGLOT_SUFFIXES:
        if index is None or path not in index.blobs:  # e.g. the discovery inventory
            return []
        return index.analyse(path, index.blobs[path], area)
    if name.suffix in _TS_JS_EXTS:
        return list(_js_imports(path, source, files, area))
    try:
        module = ast.parse(source, filename=path)
        if discovery:
            area["documented_examples"], area["example_leads"] = _example_inventory(module, source)
        # Search this package and the directory of a directly invoked script.
        search_roots = {packages[path]}
        if str(name.parent / "__init__.py") not in files:
            search_roots.add(str(name.parent))
        scan = _PythonMap(path, module, files, search_roots, area)
    except (SyntaxError, ValueError, RecursionError):
        area.update(status="boundary", reason="unparseable_python", evidence=[])
        return []
    for node in module.body:
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            scan.evidence("module_initialization", node, ast.unparse(node.value.func))
    return scan.edges


def snapshot_map(root, ref, budget=None, *, analyse=_analyse, polyglot=False):
    """Map the committed snapshot `ref` resolves to; `review start`, `goldfish pack --ref` and `review check` share it.

    `polyglot=True` (the opt-in `review start --polyglot` mode) additionally reads Go/Rust/Java/SQL
    sources and emits direct, unambiguous in-project call edges for them. The default output and
    behaviour are unchanged: without the flag, those files keep the `no_source_analyzer` boundary.
    """
    if budget is not None and budget < 0:
        raise LcbError("Budget must be nonnegative", EXIT_CLI_ERROR, code="invalid_review_budget")
    sha, entries, history = _snapshot(root, ref)
    files = set(entries)
    manifests = _collect_manifest_dirs(list(files))
    packages = {p: _find_package_root(root, p, manifest_dirs=manifests) for p in files}
    roots = set(packages.values())
    index = None
    if polyglot:
        # Definitions are collected from the same committed blobs the call pass reads. The
        # read set matches the analysable set below (regular files of the supported
        # languages within the size limit), so a budget can never force extra blob reads:
        # only files the ordered budget will inspect are collected at all.
        candidates = [
            path
            for path, (mode, oid, size) in sorted(entries.items())
            if mode in {"100644", "100755"}
            and PurePosixPath(path).suffix in POLYGLOT_SUFFIXES
            and size <= MAX_SOURCE_BYTES
        ]
        blobs = {
            path: blob
            for path in candidates
            if "\ufffd" not in (blob := run_git(root, ["cat-file", "blob", entries[path][1]], check=True).stdout)
        }
        index = PolyglotIndex(candidates, blobs)
        for path, blob in sorted(blobs.items()):
            index.collect(path, blob)
        index.finalize()
    areas, edges, analysable = {}, [], set()
    # Static pass over the whole snapshot, whatever the budget: priority must not depend on it.
    for path in sorted(files):
        mode, oid, size = entries[path]
        name = PurePosixPath(path)
        area = dict(
            path=path,
            blob=oid,
            package=packages[path],
            status="mapped",
            reason=None,
            history_touches=history[path],
            roles=[],
            evidence=[],
            consumers=[],
            priority=0,
        )
        areas[path] = area
        if is_test_path(path):
            area["roles"].append("test")
        if name.name in _PKG_MANIFESTS:
            area["roles"].append("manifest")
        if name.suffix.lower() in {".sql", ".sqlite", ".db"}:
            area["roles"].append("storage")
        if mode not in {"100644", "100755"}:
            area.update(status="boundary", reason="submodule" if mode == "160000" else "symlink")
        elif (
            name.suffix not in {".py", ".pyi"}
            and name.suffix not in _TS_JS_EXTS
            and not (polyglot and name.suffix in POLYGLOT_SUFFIXES)
        ):
            area.update(status="boundary", reason="no_source_analyzer")
        elif size > MAX_SOURCE_BYTES:
            area.update(status="boundary", reason="source_size_limit")
        else:
            analysable.add(path)
            edges.extend(analyse(root, path, oid, files, packages, area, index=index))

    edges.extend(_queue_handoffs(areas, edges))
    adjacent = defaultdict(set)
    for edge in edges:
        source, target = edge["source"].split("::")[0], edge["target"].split("::")[0]
        if source != target:
            adjacent[source].add(target)
            adjacent[target].add(source)
    for path, area in areas.items():
        signals = {e["kind"] for e in area["evidence"]}
        impact = len(signals & {"entrypoint", "queue", "dynamic_dispatch", "registry", "storage_candidate"})
        uncertainty = int(
            area["status"] != "mapped"
            or bool(signals & {"unresolved_import", "dynamic_dispatch", "external_consumers_unknown"})
        )
        # Impact and linkage only; churn (history_touches) breaks ties in the sort below.
        area["priority"] = 3 * impact + len(adjacent[path]) + uncertainty
    ordered = sorted(areas.values(), key=lambda a: (-a["priority"], -a["history_touches"], a["path"]))

    # The budget reads the first N analysable areas in that order; the rest are deferred unread.
    inspected, remaining = 0, []
    for area in ordered:
        if area["path"] not in analysable:
            continue
        if budget is None or inspected < budget:
            inspected += 1
        else:
            area.update(status="deferred", reason="budget_exhausted", evidence=[])
            remaining.append(area["path"])
    deferred = set(remaining)
    edges = [e for e in edges if e["path"] not in deferred]
    consumers = defaultdict(set)
    for edge in edges:
        source, target = edge["source"].split("::")[0], edge["target"].split("::")[0]
        if source != target:
            consumers[target].add(source)
    for area in ordered:
        area["consumers"] = sorted(consumers[area["path"]])

    return dict(
        ok=True,
        schema_version="1.0",
        sha=sha,
        status="partial" if remaining else "inventoried",
        budget=budget,
        inspected=inspected,
        remaining=remaining,
        packages=sorted(roots),
        areas=ordered,
        edges=sorted(edges, key=lambda e: (e["path"], e["line"], e["kind"], e["target"])),
    )


SHARD_UNION_PATH_LIMIT = 5000
"""Maximum number of paths echoed in the plan-level union listing; larger unions report
count and digest only, with `truncated: true`. Per-shard path lists are never truncated:
downstream replay of a single shard needs every path."""


def _digest_paths(paths):
    """Stable digest of an ordered path list (newline-joined; NUL cannot appear in a path)."""
    h = hashlib.sha256()
    for p in paths:
        h.update(p.encode("utf-8", "surrogatepass"))
        h.update(b"\n")
    return h.hexdigest()


def _coverage_class(area):
    """Classify one mapped area into the shard coverage sets.

    `inspected` files were actually read at this commit (the shard never advertises an
    uninspected file as reviewed); `deferred` files were analysable but skipped by the
    budget; `omitted` files are non-reviewable in this milestone (boundary status such as
    `no_source_analyzer`, `submodule`, `symlink`, `source_size_limit`, ...).
    """
    if area["status"] in {"mapped", "limited"}:
        return "inspected"
    if area["status"] == "deferred":
        return "deferred"
    return "omitted"


def review_shards(review_map, size):
    """Deterministic F2 shard plan over the review inventory of an already-built map.

    Membership is the ordered set of inventory paths of the pinned commit's map (the same
    inventory `review start --ref` declares). Sharding is a pure partition computed from
    that ordered list plus the map's per-path coverage classes; it reads no file bodies
    and changes nothing about which files are inspected. A dirty working tree or
    untracked files change nothing (the map is commit-pinned). Each shard is
    self-describing (pinned ref/sha, universe digest, index, path list) so a single shard
    can be selected and replayed downstream without rescanning unrelated file bodies.
    """
    if size is None:
        return None
    if size <= 0:
        raise LcbError("Shard size must be a positive integer", EXIT_CLI_ERROR, code="invalid_shard_size")
    areas = sorted(review_map["areas"], key=lambda a: a["path"])
    paths = [a["path"] for a in areas]
    coverage = {a["path"]: _coverage_class(a) for a in areas}
    universe_digest = _digest_paths(paths)
    chunks = [paths[i : i + size] for i in range(0, len(paths), size)] or [[]]
    shards = []
    for i, chunk in enumerate(chunks):
        counts = Counter(coverage[p] for p in chunk)
        shards.append(
            {
                "shard_id": f"{review_map['sha'][:12]}/{universe_digest[:12]}/{i:04d}",
                "index": i,
                "count": len(chunk),
                "digest": _digest_paths(chunk),
                "coverage": {kind: counts.get(kind, 0) for kind in ("inspected", "deferred", "omitted")},
                "paths": chunk,
            }
        )
    union_paths = [p for chunk in chunks for p in chunk]
    truncated = len(union_paths) > SHARD_UNION_PATH_LIMIT
    return {
        "sha": review_map["sha"],
        "shard_size": size,
        "file_count": len(paths),
        "universe_digest": universe_digest,
        "shard_count": len(shards),
        "shards": shards,
        "coverage": {
            kind: sum(1 for p in paths if coverage[p] == kind) for kind in ("inspected", "deferred", "omitted")
        },
        "budget": review_map["budget"],
        "budget_selected": [p for p in paths if coverage[p] == "inspected"],
        "budget_deferred": review_map["remaining"],
        "union": {
            "count": len(union_paths),
            "digest": _digest_paths(union_paths),
            "truncated": truncated,
            "paths": union_paths[:SHARD_UNION_PATH_LIMIT],
            **(
                {"truncated_note": f"{len(union_paths) - SHARD_UNION_PATH_LIMIT} paths omitted from this listing only"}
                if truncated
                else {}
            ),
        },
    }


def _review(args):
    payload = snapshot_map(repo_root(args.repo), args.ref, args.budget, polyglot=args.polyglot)
    shards = review_shards(payload, args.shard_size)
    if shards is not None:
        payload["shards"] = shards
    json_emit(payload, pretty=args.pretty)
    return 0


def register_subparsers(subparsers):
    parser = subparsers.add_parser("review", help="Survey a committed snapshot")
    actions = parser.add_subparsers(dest="operation", required=True)
    from .discovery import register_discover
    from .findings import register_check
    from .release import register_report
    from .review_packet import register as register_packet

    register_packet(actions)
    register_discover(actions)
    register_check(actions)
    register_report(actions)
    start = actions.add_parser("start", help="Map review areas and edges")
    start.add_argument("--ref", required=True, help="Git revision to resolve once")
    start.add_argument("--budget", type=int, help="Maximum source files to inspect")
    start.add_argument(
        "--shard-size",
        type=int,
        help="Deterministically partition the review file inventory into shards of N paths (opt-in; default unchanged)",
    )
    start.add_argument(
        "--polyglot",
        action="store_true",
        help="Also map Go, Rust, Java and SQL call edges (opt-in; default output is unchanged)",
    )
    start.set_defaults(func=_review)
