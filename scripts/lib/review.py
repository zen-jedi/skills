"""Map review areas and candidate dependencies from a single Git commit."""

from __future__ import annotations

import ast
import hashlib
import sys
from collections import Counter, defaultdict
from pathlib import PurePosixPath

from . import conformance
from .git_ops import EXIT_CLI_ERROR, EXIT_INTERNAL, LcbError, is_test_path, json_emit, repo_root, run_git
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


def _snapshot(root, ref, *, sizes=True):
    """Resolve `ref` once and enumerate its tree.

    With `sizes=False` (the single-shard mode) the listing drops `-l`: `git ls-tree -l`
    opens and inflates every tracked blob just to print its size, which would read the
    whole snapshot's file bodies. Sizes are then unknown (`None`) and every size-based
    decision is taken after a counted read instead of before it.
    """
    resolved = run_git(root, ["rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}"])
    if resolved.returncode:
        raise LcbError(f"Cannot resolve commit {ref!r}", EXIT_CLI_ERROR, code="invalid_review_ref")
    sha = resolved.stdout.strip()
    entries = {}
    tree = run_git(root, ["ls-tree", "-r", "-z"] + (["-l"] if sizes else []) + [sha], check=True).stdout
    for entry in tree.split("\0"):
        if entry:
            meta, path = entry.split("\t", 1)
            parts = meta.split()
            if sizes:
                mode, _, oid, size = parts
                size = int(size) if size != "-" else 0
            else:
                mode, _, oid = parts
                size = None
            if "\ufffd" in path:
                raise LcbError(
                    "Cannot represent path losslessly in review map", EXIT_CLI_ERROR, code="invalid_review_path"
                )
            entries[path] = (mode, oid, size)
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


def _analyse(root, path, oid, files, packages, area, *, discovery=False, index=None, read=None):
    """Read one supported source file from the snapshot; return its edges.

    With `index` (an opt-in `--polyglot` `PolyglotIndex` already finalized over the whole
    snapshot), C/Go/Rust/Java/SQL files resolve direct, unambiguous in-project routine
    calls; everything ambiguous, dynamic or unsupported stays bounded incomplete evidence.
    `read` (the single-shard mode's counted reader) replaces the direct blob fetch so every
    actual blob read is instrumented.
    """
    name = PurePosixPath(path)
    # Every supported language goes through the counted reader when one is supplied: the
    # selected-shard budget caps tracked source blob reads across all languages, Python
    # and TS/JS included.
    if read is not None:
        source = read(path)
    else:
        source = run_git(root, ["cat-file", "blob", oid], check=True).stdout
    if "\ufffd" in source:
        area.update(status="boundary", reason="uncertain_source_encoding")
        return []
    if name.suffix in POLYGLOT_SUFFIXES:
        if index is None or path not in index.files:  # e.g. the discovery inventory
            return []
        if path not in index.blobs:  # a non-UTF8 blob: excluded from the index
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


def snapshot_map(root, ref, budget=None, *, analyse=_analyse, polyglot=False, shard_paths=None, read_counter=None):
    """Map the committed snapshot `ref` resolves to; `review start`, `goldfish pack --ref` and `review check` share it.

    `polyglot=True` (the opt-in `review start --polyglot` mode) additionally reads C/Go/Rust/Java/SQL
    sources and emits direct, unambiguous in-project call edges for them. The default output and
    behaviour are unchanged: without the flag, those files keep the `no_source_analyzer` boundary.

    `shard_paths` (the opt-in `review start --shard-size N --shard K` single-shard mode) restricts
    which analysable files are actually read: only paths in that set have their blobs fetched
    (`read_counter`, when provided, is a callable that records every actual blob read). The
    remaining analysable files are inventoried from tree metadata only and marked `deferred` with
    reason `shard_selection`, so a single worker can analyze exactly one shard at the pinned
    revision. Every other consumer passes `shard_paths=None` and is unchanged.

    In the single-shard mode a `budget` bounds the total tracked source blob reads across all
    languages (Python and TS/JS included, not just the polyglot set): a deterministic
    metadata-only pre-read selection (path-sorted prefix of the shard's analysable files, the
    same basis the plan's `budget_selected` discloses) is read and every other shard file is
    deferred unread (`budget_exhausted`). Without a shard selection the budget keeps its
    historic meaning (inspection order over the whole snapshot, whose static pass reads
    analysable bodies) — only the opt-in selected-shard mode is read-capped.
    """
    if budget is not None and budget < 0:
        raise LcbError("Budget must be nonnegative", EXIT_CLI_ERROR, code="invalid_review_budget")
    sha, entries, history = _snapshot(root, ref, sizes=shard_paths is None)
    files = set(entries)
    manifests = _collect_manifest_dirs(list(files))
    packages = {p: _find_package_root(root, p, manifest_dirs=manifests) for p in files}
    roots = set(packages.values())
    shard_paths = set(shard_paths) if shard_paths is not None else None
    blob_cache = {}

    selected_mode = shard_paths is not None
    selection = None
    if selected_mode and budget is not None:
        # Deterministic metadata-only pre-read selection (disclosed in `budget_selected`):
        # the path-sorted analysable files of the selected shard, first `budget` of them.
        # Basis: path order only — size is unknown without reading a blob (the tree
        # listing itself must not read every body), and priority is metadata-light by
        # design (impact/linkage/uncertainty) but only known after analysis. Files
        # beyond the cap are never read and are marked deferred (`budget_exhausted`).
        def _analysable(path):
            mode, oid, size = entries[path]
            name = PurePosixPath(path)
            return (
                mode in {"100644", "100755"}
                and (name.suffix in {".py", ".pyi"} or name.suffix in _TS_JS_EXTS
                     or (polyglot and name.suffix in POLYGLOT_SUFFIXES))
                and path in shard_paths
            )

        selection = set(sorted(p for p in files if _analysable(p))[:budget])

    def _read_blob(path):
        # One counted, cached read per blob: the index pass and the analyser pass share it.
        # In the selected-shard mode with a budget this is the only reader, so the budget
        # caps actual tracked blob reads across all languages.
        if path in blob_cache:
            return blob_cache[path]
        known_size = entries[path][2]
        if selected_mode and budget is not None and len(blob_cache) >= budget:
            raise LcbError(
                f"Selected-shard budget overrun while reading {path}", EXIT_INTERNAL, code="shard_read_overrun"
            )
        if read_counter is not None:
            read_counter(path)
        blob_cache[path] = run_git(root, ["cat-file", "blob", entries[path][1]], check=True).stdout
        if known_size is None and len(blob_cache[path]) > MAX_SOURCE_BYTES:
            del blob_cache[path]
            raise LcbError(
                f"{path} exceeds the source size limit", EXIT_CLI_ERROR, code="invalid_review_path"
            )
        return blob_cache[path]

    blob_reads = 0
    index = None
    if polyglot:
        # Definitions are collected from the same committed blobs the call pass reads (one
        # cached read per blob). The read set matches the analysable set below (regular
        # files of the supported languages within the size limit), so the two passes never
        # read a blob twice. A budget bounds how many polyglot blobs are read: when the
        # candidates exceed the budget, a deterministic selected-file scope (path-sorted
        # prefix) is read and the rest is reported: each unselected file gets the
        # `polyglot_unbudgeted` boundary plus `unresolved_import` evidence, and the map
        # summary reports `blob_reads` and `polyglot_pending` with status `partial`.
        # A shard selection narrows the candidate set first: only the selected shard's
        # polyglot blobs are ever candidates, so no blob outside the shard is read.
        candidates = [
            path
            for path, (mode, oid, size) in sorted(entries.items())
            if mode in {"100644", "100755"}
            and PurePosixPath(path).suffix in POLYGLOT_SUFFIXES
            and (size is None or size <= MAX_SOURCE_BYTES)
            and (shard_paths is None or path in shard_paths)
        ]
        n_candidates = len(candidates)
        overrun = bool(budget is not None and n_candidates > budget)
        if selected_mode and budget is not None:
            # The selected-shard total budget already caps reads across languages:
            # the polyglot candidates are exactly the shard's selected set.
            selected = set(selection)
            overrun = bool(candidates and not set(candidates) <= selection)
        elif overrun:
            # Deterministic selected-file scope: commit-order (path-sorted) prefix of
            # the polyglot candidates, independent of priority (which the budget
            # bounds only for inspection order).
            selected = set(sorted(candidates)[: budget])
        else:
            selected = set(candidates)
        blobs = {path: blob for path in candidates if path in selected and "\ufffd" not in (blob := _read_blob(path))}
        blob_reads += len(blobs)
        index = PolyglotIndex(selected if selection is None else set(blobs), blobs)
        for path, blob in sorted(blobs.items()):
            index.collect(path, blob)
        index.finalize()
    areas, edges, analysable = {}, [], set()
    # Static pass over the whole snapshot (whole-snapshot modes): priority must not
    # depend on the budget. In the selected-shard budget mode the pre-read selection
    # below is the read scope, and this pass only inventories deferred files.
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
        elif size is not None and size > MAX_SOURCE_BYTES:
            area.update(status="boundary", reason="source_size_limit")
        elif shard_paths is not None and path not in shard_paths:
            # Selected-out shard file: inventoried from tree metadata only, never read.
            # This takes precedence over the polyglot scope: a file of another shard is
            # skipped by the shard selection, not by the budget, and carries no evidence.
            area.update(status="deferred", reason="shard_selection", evidence=[])
        elif selection is not None and path not in selection:
            # In the selected-shard budget mode the pre-read selection above is the
            # only scope: files of this shard beyond the budget are deferred unread
            # (bounded-incomplete), inventoried from tree metadata alone.
            area.update(status="deferred", reason="budget_exhausted", evidence=[])
        elif polyglot and name.suffix in POLYGLOT_SUFFIXES and index is not None and path not in index.files:
            # Selected out of the budget-bounded polyglot scope: read order, not priority.
            area.update(status="boundary", reason="polyglot_unbudgeted")
            area["evidence"].append(
                dict(
                    kind="unresolved_import",
                    owner=path,
                    line=1,
                    detail="polyglot analysis outside the inspection budget",
                )
            )
        else:
            analysable.add(path)
            # Only the built-in analyser knows the counted reader; custom analysers
            # (discovery inventory) keep their existing signature.
            # `index` and `read` are the built-in analyser's polyglot/counted-reader
            # hooks; custom analysers (the discovery inventory cache) keep their
            # historical signature and never see them.
            extra = {"index": index, "read": _read_blob} if analyse is _analyse else {}
            edges.extend(analyse(root, path, oid, files, packages, area, **extra))

    polyglot_pending = sorted(path for path, area in areas.items() if area.get("reason") == "polyglot_unbudgeted")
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
    # Shard-deferred areas (files of other shards, never read in this run) stay deferred and are
    # reported in `shard_excluded`, never in `remaining`/`budget_deferred`: they were skipped by
    # the shard selection, not by the budget.
    inspected, remaining, shard_excluded = 0, [], []
    for area in ordered:
        if area["status"] == "deferred" and area["reason"] == "shard_selection":
            shard_excluded.append(area["path"])
            continue
        if area["status"] == "deferred" and area["reason"] == "budget_exhausted":
            # Selected-shard budget mode: the pre-read selection already deferred it.
            remaining.append(area["path"])
            continue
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

    payload = dict(
        ok=True,
        schema_version="1.0",
        sha=sha,
        status="partial" if remaining or polyglot_pending else "inventoried",
        budget=budget,
        inspected=inspected,
        remaining=remaining,
        blob_reads=blob_reads,
        polyglot_pending=polyglot_pending,
        packages=sorted(roots),
        areas=ordered,
        edges=sorted(edges, key=lambda e: (e["path"], e["line"], e["kind"], e["target"])),
    )
    if shard_paths is not None:
        # Single-shard mode only: the default and budget-only outputs are byte-identical
        # to the pre-shard-selection behaviour.
        payload["shard_excluded"] = shard_excluded
    return payload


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


def _shard_selection(plan, shard):
    """Resolve a `--shard` selector against a built shard plan.

    The selector is a nonnegative integer index into the plan's ordered shards
    (`shards[index].index == shard`); the full stable `shard_id`
    (`sha12/universe-digest12/index`) is also accepted so a worker can pin the exact
    shard it replays. Returns (selected shard dict, selected paths list). Raises
    LcbError for a missing index or an id that matches no shard.
    """
    shards = plan["shards"]
    selector = str(shard)
    for s in shards:
        if s["shard_id"] == selector:
            return s, list(s["paths"])
    if selector.isdigit():
        idx = int(selector)
        for s in shards:
            if s["index"] == idx:
                return s, list(s["paths"])
        raise LcbError(
            f"No shard {idx} in this plan (shard_count={len(shards)})",
            EXIT_CLI_ERROR,
            code="invalid_shard",
        )
    raise LcbError(
        f"Unrecognized shard selector {shard!r}: use a shard index (0..{len(shards) - 1}) "
        "or a full shard_id from the plan",
        EXIT_CLI_ERROR,
        code="invalid_shard",
    )


def _review(args):
    root = repo_root(args.repo)
    if args.shard is not None and args.shard_size is None:
        raise LcbError(
            "--shard requires --shard-size (select one shard of a plan)",
            EXIT_CLI_ERROR,
            code="invalid_shard",
        )
    if args.shard is None:
        payload = snapshot_map(root, args.ref, args.budget, polyglot=args.polyglot)
        shards = review_shards(payload, args.shard_size)
        if shards is not None:
            payload["shards"] = shards
        json_emit(payload, pretty=args.pretty)
        return 0
    # Single-shard selection: enumerate the tree metadata once (no blob reads) to build
    # the plan, then read only the selected shard's blobs. A read counter proves the
    # bound: every blob fetch goes through it and only selected paths are fetched.
    reads = []
    inventory = snapshot_map(
        root, args.ref, budget=0, polyglot=False, shard_paths=set(), read_counter=reads.append
    )
    # budget=0 marks every analysable file deferred/budget_exhausted without reading it;
    # build the full plan from that pure inventory (path list and coverage classes only).
    inventory_plan = review_shards(inventory, args.shard_size)
    inventory_universe = inventory_plan["universe_digest"]
    selected, selected_paths = _shard_selection(inventory_plan, args.shard)
    selected_index = selected["index"]
    # Re-check the pinned ref resolved to the same commit before touching any blob.
    payload = snapshot_map(
        root,
        args.ref,
        args.budget,
        polyglot=args.polyglot,
        shard_paths=selected_paths,
        read_counter=reads.append,
    )
    if payload["sha"] != inventory["sha"]:
        raise LcbError("Ref moved between inventory and selection", EXIT_INTERNAL, code="ref_moved")
    # Re-plan against the real payload (coverage classes matter for the coverage sets).
    plan = review_shards(payload, args.shard_size)
    if plan["universe_digest"] != inventory_universe:
        raise LcbError("Shard universe changed between passes", EXIT_INTERNAL, code="shard_universe_changed")
    selected = plan["shards"][selected_index]
    selected_set = set(selected_paths)
    # Every blob actually read in this run went through the counter; the bound is proved,
    # not assumed: any read outside the selected shard is an internal error.
    for path in reads:
        if path not in selected_set:
            raise LcbError(f"Blob read outside selected shard: {path}", EXIT_INTERNAL, code="shard_read_overrun")
    payload["shards"] = plan
    payload["shards"]["selected"] = dict(selected)
    payload["blob_reads"] = sorted(set(reads))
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
    # `conformance` is registered here so `scripts/lcb.py` keeps its canonical module loop
    # (AST subcommand discovery reads that literal); children/options live in conformance.py.
    conf_parser = subparsers.add_parser(
        "conformance",
        help="Record and qualify per-cell distribution conformance and preregistered measurement evidence",
    )
    conformance.register_subparsers(conf_parser)

    start = actions.add_parser("start", help="Map review areas and edges")
    start.add_argument("--ref", required=True, help="Git revision to resolve once")
    start.add_argument("--budget", type=int, help="Maximum source files to inspect")
    start.add_argument(
        "--shard",
        metavar="SELECTOR",
        help=(
            "Analyze only one shard of the --shard-size plan. SELECTOR is the shard index "
            "(0..shard_count-1) or a full shard_id (sha12/universe-digest12/index) from a "
            "previous plan. Only that shard's file bodies are read; the rest of the inventory "
            "is enumerated from tree metadata and marked deferred (shard_selection). "
            "Requires --shard-size."
        ),
    )
    start.add_argument(
        "--shard-size",
        type=int,
        help="Deterministically partition the review file inventory into shards of N paths (opt-in; default unchanged)",
    )
    start.add_argument(
        "--polyglot",
        action="store_true",
        help="Also map C, Go, Rust, Java and SQL call edges (opt-in; default output is unchanged)",
    )
    start.set_defaults(func=_review)
