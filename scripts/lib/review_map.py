"""Map review areas and candidate dependencies from a single Git commit."""

from __future__ import annotations

import ast
import re
import sys
from collections import Counter, defaultdict
from pathlib import PurePosixPath

from .boundary_probe import direct_assertions
from .contract_probe import (
    _range_contract,
    _table,
    callable_export,
    direct_tables,
    duration_checks,
    empty_generator_checks,
    generator_checks,
    item_checks,
    saved_expected_checks,
    saved_list_checks,
    script_checks,
    surface,
    testcase_methods,
    text_checks,
    unittest_tables,
)
from .git_ops import EXIT_CLI_ERROR, EXIT_INTERNAL, LcbError, is_test_path, run_git
from .polyglot_graph import POLYGLOT_SUFFIXES, PolyglotIndex
from .review_imports import generated_js_imports, test_setup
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


def _module(importer, name, level, packages, files, test_roots=()):
    if level:
        parent = PurePosixPath(importer).parent
        if level > len(parent.parts) + 1:
            return None
        for _ in range(level - 1):
            parent = parent.parent
        stem = parent.joinpath(*filter(None, name.split(".")))
        return next((p for p in (f"{stem}.py", str(stem / "__init__.py")) if p in files), None)
    known = _resolve_py_module(name, packages, files)
    if known or not test_roots or not name:
        return known
    # Only fill gaps. Do not redirect a known package's missing child into a different tree.
    head = name.split(".", 1)[0]
    if head in sys.stdlib_module_names or ("." in name and _resolve_py_module(head, packages, files)):
        return None
    for root in test_roots:
        stem = root + "/" + name.replace(".", "/")
        for candidate in (stem + ".py", stem + "/__init__.py"):
            if candidate in files:
                return candidate
    return None


class _PythonMap(ast.NodeVisitor):
    """Keep file:line evidence for static candidates. Never load reviewed modules."""

    def __init__(self, path, module, files, packages, area, fixtures=()):
        self.path = path
        self.owner = path
        self.files = files
        self.packages = packages
        self.test_roots = ()
        self.test_paths = None
        self.conftest = fixtures[0]["file"] if fixtures else None
        if "test" in area["roles"] or PurePosixPath(path).name == "conftest.py":
            setup = test_setup(path, module, fixtures)
            if PurePosixPath(path).name == "conftest.py":
                area["_pytest_setup"] = setup
            self.test_paths = setup["paths"]
            self.test_roots = tuple(root for config in (setup, *fixtures) for root in config["roots"])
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
            paths = self.test_paths.copy() if self.test_paths else {}
            self.params = [a.arg for a in (*node.args.posonlyargs, *node.args.args)]
            for arg in ast.walk(node.args):
                if isinstance(arg, ast.arg):
                    self.names.pop(arg.arg, None)
                    paths.pop(arg.arg, None)
            # Local assignments shadow module bindings throughout this function.
            for child in ast.walk(node):
                if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store):
                    self.names.pop(child.id, None)
                    paths.pop(child.id, None)
            if paths:
                for expr, target in generated_js_imports(node, paths, self.files):
                    self.edge("imports", target, expr, name=target)
        self.generic_visit(node)
        self.owner, self.names, self.params = outer, bindings, params

    visit_FunctionDef = visit_AsyncFunctionDef = visit_ClassDef = definition

    def imports(self, node):
        for alias in node.names:
            source = (node.module or "") if isinstance(node, ast.ImportFrom) else alias.name
            level = getattr(node, "level", 0)
            target = _module(self.path, source, level, self.packages, self.files, self.test_roots)
            if not level and source == "conftest" and not target:
                target = self.conftest
            symbol = target
            if isinstance(node, ast.ImportFrom):
                submodule = ".".join(filter(None, (source, alias.name)))
                child = _module(self.path, submodule, level, self.packages, self.files, self.test_roots)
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


def spacing_comparison(tree):
    """Locate both sides of an ignore-whitespace comparison through one imported helper."""
    imports = [stmt for stmt in tree.body if isinstance(stmt, ast.ImportFrom) and stmt.level == 1
               and any(item.name == "remove_whitespace" and not item.asname for item in stmt.names)]
    if len(imports) != 1 or not imports[0].module:
        return
    name = "remove_whitespace"
    if any((alias.asname or alias.name) in (name, "*")
           for stmt in ast.walk(tree) if isinstance(stmt, (ast.ImportFrom, ast.Import)) and stmt is not imports[0]
           for alias in stmt.names):
        return
    if any(isinstance(n, ast.Name) and n.id == name and isinstance(n.ctx, ast.Store)
           or isinstance(n, ast.arg) and n.arg == name
           or isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.name == name for n in ast.walk(tree)):
        return
    for branch in ast.walk(tree):
        if not (isinstance(branch, ast.If) and isinstance(branch.test, ast.Name)
                and branch.test.id == "ignore_whitespace" and len(branch.body) == 1
                and isinstance(branch.body[0], ast.Return)):
            continue
        expr = branch.body[0].value
        if not (isinstance(expr, ast.Compare) and len(expr.ops) == 1 and isinstance(expr.ops[0], ast.NotEq)):
            continue
        args = []
        for side in (expr.left, expr.comparators[0]):
            if not (isinstance(side, ast.Call) and not side.args and not side.keywords
                    and isinstance(side.func, ast.Attribute) and side.func.attr == "strip"):
                break
            call = side.func.value
            if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == name
                    and len(call.args) == 1 and isinstance(call.args[0], ast.Name)
                    and all(k.arg == "line_separator" and isinstance(k.value, ast.Name)
                            and k.value.id == k.arg for k in call.keywords)):
                break
            args.append(call.args[0].id)
        if len(set(args)) == 2:
            return imports[0].module, branch.lineno, ast.unparse(expr)


def _inventory_contracts(module, source, public, test_module):
    if test_module:
        # Literal pytest tables can run without importing a broken test suite.
        for test in module.body:
            if not isinstance(test, ast.FunctionDef) or not test.name.startswith("test_") or not test.decorator_list:
                continue
            names = {ast.unparse(n.func): test.name for n in ast.walk(test)
                     if isinstance(n, ast.Call) and (isinstance(n.func, ast.Name) or
                     isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name))}
            if next(_table(test, names), None):
                yield "table"
                break
        return
    # The layout belongs to the module. A consumer need not repeat the formula.
    if _range_contract({n.name: n for n in module.body if n in public and not n.decorator_list}):
        yield "packed_range"
    for node in public:
        kind = surface(node, source)
        if kind:
            yield kind
    if "ignore_whitespace" in source and spacing_comparison(module):
        yield "caller"


def _standalone_unittest(module):
    """Recognise a dedicated suite with its own explicit unittest entry point."""
    if not module.body or not isinstance(module.body[-1], ast.If):
        return False
    guard = module.body[-1]
    if (guard.orelse or len(guard.body) != 1 or not isinstance(guard.body[0], ast.Expr)
            or ast.unparse(guard.test) != "__name__ == '__main__'"):
        return False
    launch = guard.body[0].value
    if not isinstance(launch, ast.Call) or launch.args or launch.keywords:
        return False

    # Restrict this fallback to unambiguous imports followed by test classes.
    # Ordinary application code or reassignment is not an entry-point hint.
    bases, runners, bound = set(), set(), {"__name__"}
    classes = False
    for index, node in enumerate(module.body[:-1]):
        if index == 0 and isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue
        if isinstance(node, ast.ClassDef):
            if (node.name in bound or node.decorator_list or node.keywords or len(node.bases) != 1
                    or ast.unparse(node.bases[0]) not in bases):
                return False
            bound.add(node.name)
            classes = True
            continue
        if classes or not isinstance(node, (ast.Import, ast.ImportFrom)):
            return False
        for alias in node.names:
            name = alias.asname or alias.name.split(".")[0]
            if name == "*" or name in bound:
                return False
            bound.add(name)
            if isinstance(node, ast.Import) and alias.name == "unittest":
                bases.add(f"{name}.TestCase")
                runners.add(f"{name}.main")
            elif isinstance(node, ast.ImportFrom) and not node.level and node.module == "unittest":
                if alias.name == "TestCase":
                    bases.add(name)
                elif alias.name == "main":
                    runners.add(name)
    return classes and ast.unparse(launch.func) in runners


def _root_unittest_lines(module, lines):
    """Collect direct checks from imported TestCase subclasses in a root suite."""
    for method in testcase_methods(module):
        yield from (call.lineno for call, _ in direct_assertions(method, lines))


def _boolean_defaults(function):
    """Keyword-addressable switches only. True and 1 are different contracts."""
    args = function.args
    positional = args.posonlyargs + args.args
    pairs = zip(positional[len(positional) - len(args.defaults):], args.defaults, strict=True)
    for param, value in (*pairs, *zip(args.kwonlyargs, args.kw_defaults, strict=True)):
        if param not in args.posonlyargs and isinstance(value, ast.Constant) and type(value.value) is bool:
            yield param.arg, value.value


def _switch_inputs(module, lines):
    """Static leads. A prior assertion in the same test can stop execution."""
    for method in testcase_methods(module):
        for stmt in method.body:
            if not isinstance(stmt, ast.Expr) or not isinstance(stmt.value, ast.Call):
                continue
            for call, expected in direct_assertions(stmt, lines):
                if (not isinstance(call.func, ast.Name) or call is not stmt.value.args[0]
                        or type(expected) not in (int, str, bool)
                        or not all(isinstance(arg, ast.Constant) for arg in call.args)
                        or not all(kw.arg and isinstance(kw.value, ast.Constant) for kw in call.keywords)):
                    continue
                for kw in call.keywords:
                    if type(kw.value.value) is bool:
                        signature = repr(([a.value for a in call.args],
                                          sorted((k.arg, k.value.value) for k in call.keywords)))
                        yield [call.func.id, kw.arg, kw.value.value, signature, call.lineno, stmt is method.body[0]]


def _example_inventory(module, source, area, *, contracts=False):
    """Find executable docs and static leads. Neither an unused input nor a no-op proves a defect."""
    lines = source.splitlines()
    documented = False
    leads = []
    public = {n for n in module.body if isinstance(n, ast.FunctionDef) and not n.name.startswith("_")}
    area["public_functions"] = sorted(n.name for n in public)
    area["example_owners"] = []
    area["assertion_lines"] = []
    test_module = "test" in area["roles"]
    if contracts and len(source) <= 512_000:
        area["contract_hints"] = sorted(set(_inventory_contracts(module, source, public, test_module)))
        if not test_module and public and area.get("path"):
            defaults = {n.name: dict(_boolean_defaults(n)) for n in sorted(public, key=lambda n: n.lineno)
                        if not n.decorator_list}
            if any(defaults.values()):
                area["boolean_defaults"] = {k: v for k, v in defaults.items() if v}
            export = callable_export(module, PurePosixPath(area["path"]).stem)
            if export:
                area["callable_export"] = export
    if test_module:
        area["direct_assertions"] = [call.lineno for call, _ in direct_assertions(module, lines)]
        if contracts and len(source) <= 512_000:
            switches = list(_switch_inputs(module, lines))
            if switches:
                area["switch_inputs"] = switches
            if len(source) <= 256_000 and area.get("path"):
                script = script_checks(module, area["path"])
                if script:
                    area["script_lines"] = [line for line, _, _ in script[1]]
            area["direct_assertions"].extend(call.lineno for call, _ in direct_tables(module))
            area["direct_assertions"].extend(call.lineno for call, *_ in generator_checks(module))
            area["direct_assertions"].extend(call.lineno for call, *_ in unittest_tables(module))
    elif contracts and area.get("path") == "test.py" and len(source) <= 512_000:
        # This v6 lead does not reclassify the file for guard or test locking.
        area["direct_assertions"] = list(_root_unittest_lines(module, lines))
    elif (contracts and len(source) <= 512_000 and area.get("path", "").endswith(".py")
          and "/" not in area["path"] and _standalone_unittest(module)):
        # Store separately. Only blind v6 may use this lead, even on a cache hit.
        area["runner_assertions"] = list(_root_unittest_lines(module, lines))
    if contracts and len(source) <= 512_000 and ("direct_assertions" in area or "runner_assertions" in area):
        for line, check in item_checks(module, lines):
            if check.identity:
                area.setdefault("boolean_assertions", []).append(line)
                continue
            key = "parameter_assertions" if check.parameter else "item_assertions"
            area.setdefault(key, []).append(line)
        text_calls = [check.call for check in text_checks(module, lines)]
        if text_calls:
            area["text_calls"] = text_calls
        generators = [spec.line for spec in empty_generator_checks(module, lines)]
        if generators:
            area["generator_assertions"] = generators
        saved = [line for line, _ in saved_expected_checks(module, lines)]
        if saved:
            area["saved_assertions"] = saved
    if contracts and len(source) <= 512_000 and (test_module or area.get("path") == "test.py"):
        area["direct_assertions"].extend(line for line, *_ in saved_list_checks(module))
        area["direct_assertions"].extend(line for line, _ in duration_checks(module))
    for node in ast.walk(module):
        if test_module and isinstance(node, ast.Assert):
            area["assertion_lines"].append(node.lineno)
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module)):
            continue
        doc = ast.get_docstring(node) or ""
        commands = [line for line in doc.splitlines() if line.lstrip().startswith(">>> ")]
        documented |= bool(commands)
        if node in public and any(re.search(rf"\b{node.name}\s*\(", line) for line in commands):
            area["example_owners"].append(node.name)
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


def _package_exports(module, names, package, files):
    """Follow explicit imports only within the same regular Python package."""
    if not package.parts:
        return {}
    while package.parent.parts and str(package.parent / "__init__.py") in files:
        package = package.parent
    bindings = Counter()
    for node in ast.walk(module):
        if isinstance(node, ast.alias):
            if node.name == "*":
                return {}
            bindings[node.asname or node.name.split(".")[0]] += 1
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            bindings[node.id] += 1
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bindings[node.name] += 1
    exports = {}
    for stmt in module.body:
        if not isinstance(stmt, ast.ImportFrom):
            continue
        for alias in stmt.names:
            name = alias.name
            if alias.asname not in (None, name) or bindings[name] != 1:
                continue
            path, _, member = names.get(name, "").partition("::")
            if member == name and package in PurePosixPath(path).parents:
                exports[name] = path
    return exports


def _analyse(root, path, oid, files, packages, area, *, discovery=False, index=None, read=None, fixtures=(), contracts=False):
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
            area["documented_examples"], area["example_leads"] = _example_inventory(
                module, source, area, contracts=contracts
            )
        # Search this package and the directory of a directly invoked script.
        search_roots = {packages[path]}
        if str(name.parent / "__init__.py") not in files:
            search_roots.add(str(name.parent))
        scan = _PythonMap(path, module, files, search_roots, area, fixtures)
        if discovery and contracts and name.name == "__init__.py":
            area["package_exports"] = _package_exports(module, scan.names, name.parent, files)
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
    # Process visible pytest setup first, even when a test sorts before its conftest.
    # The ordinary shard and budget checks below still gate every blob read.
    fixtures = {}

    def setup_order(path):
        if PurePosixPath(path).name == "conftest.py":
            return (0, path.count("/"), path)
        return (1, 0, path)

    for path in sorted(files, key=setup_order):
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
            extra = {"index": index, "read": _read_blob} if analyse is _analyse else {}
            if fixtures and name.suffix == ".py" and ("test" in area["roles"] or name.name == "conftest.py"):
                extra["fixtures"] = tuple(fixtures[parent] for parent in name.parents if parent in fixtures)
            edges.extend(analyse(root, path, oid, files, packages, area, **extra))
            # Internal static facts also travel through the discovery cache, never the public map.
            if setup := area.pop("_pytest_setup", None):
                fixtures[name.parent] = setup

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
