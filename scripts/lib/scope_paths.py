"""Paths and glob semantics shared by scope, repository policy and CLI consumers."""

from __future__ import annotations

import functools
import re
import warnings

SCOPE_REL = ".lcb/scope.json"


def _normalize_rel(rel: str) -> str:
    cleaned = rel.replace("\\", "/").strip()
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.rstrip("/")


def _glob_class(members: str) -> str:
    """Regex body of a glob class: every member escaped, `-` raw only between two members (a range)."""
    out: list[str] = []
    i = 0
    while i < len(members):
        out.append(re.escape(members[i]))
        if i + 2 < len(members) and members[i + 1] == "-":
            out.append("-" + re.escape(members[i + 2]))
            i += 3
        else:
            i += 1
    return "".join(out)


@functools.lru_cache(maxsize=512)
def _glob_to_regex(pattern: str, legacy: bool = False) -> re.Pattern[str]:
    norm = _normalize_rel(pattern)
    if pattern.replace("\\", "/").endswith("/"):
        norm = f"{norm}/**" if norm else "**"
    parts: list[str] = ["^"]
    i = 0
    n = len(norm)
    while i < n:
        ch = norm[i]
        if ch == "*":
            if i + 1 < n and norm[i + 1] == "*":
                if i + 2 < n and norm[i + 2] == "/":
                    parts.append("(?:.+/)?")
                    i += 3
                    continue
                if i > 0 and norm[i - 1] == "/":
                    parts.append(".*")
                else:
                    parts.append(".*")
                i += 2
                continue
            parts.append("[^/]*")
        elif ch == "?":
            parts.append("[^/]")
        elif ch == "[" and legacy:
            # The class-only translation before P11.U2, kept so a pattern never matches less than it did.
            end = norm.find("]", i + 1)
            if end == -1:
                parts.append(re.escape(ch))
            else:
                body = norm[i + 1 : end]
                if body.startswith("!"):
                    body = "^" + body[1:]
                parts.append(f"[{body}]")
                i = end
        elif ch == "[":
            end = norm.find("]", i + 1)
            body = norm[i + 1 : end] if end != -1 else ""
            negate = body[:1] in ("!", "^")
            members = body[1:] if negate else body
            if not members:
                # An unclosed `[`, or `[]`, `[!]`, `[^]` with no class member, is literal text.
                stop = i if end == -1 else end
                parts.append(re.escape(norm[i : stop + 1]))
                i = stop
            else:
                # A bracket expression matches one character of its class, or its own literal text
                # (`app/users/[id]/page.tsx` names a Next.js dynamic segment).
                parts.append(f"(?:{re.escape(norm[i : end + 1])}|[{'^' if negate else ''}{_glob_class(members)}])")
                i = end
        else:
            parts.append(re.escape(ch))
        i += 1
    parts.append("$")
    return re.compile("".join(parts))


@functools.lru_cache(maxsize=512)
def _legacy_glob_regex(pattern: str) -> re.Pattern[str] | None:
    """The pre-P11.U2 translation of a bracket pattern, or None where it did not compile."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", FutureWarning)
        try:
            return _glob_to_regex(pattern, legacy=True)
        except re.error:
            return None


def _glob_syntax_problem(pattern: str) -> str | None:
    """Why `pattern` cannot compile as a glob (a reversed bracket range such as `[z-a]`), or None.

    The shared boundary check for a user-supplied glob: `policy.validate_policy`, `scope_rules.validate_scope`
    and triage's own target / allowed-path / locked-test inputs refuse it here with an exact code, so no
    later `_matches_glob` call dies on a runtime `re.error` that denies the whole call unstructured. Only a
    pattern the matcher cannot compile is refused; valid classes, wildcards and literals are untouched.
    """
    try:
        _glob_to_regex(pattern)
    except re.error as exc:
        return str(exc)
    return None


def _matches_glob(relpath: str, pattern: str) -> bool:
    norm_path = _normalize_rel(relpath)
    norm_pat = _normalize_rel(pattern)
    if not norm_pat:
        return False
    if norm_path == norm_pat:
        return True
    if not any(ch in norm_pat for ch in "*?[") and not pattern.replace("\\", "/").endswith("/"):
        return norm_path == norm_pat or norm_path.startswith(f"{norm_pat}/")
    if _glob_to_regex(pattern).match(norm_path):
        return True
    # A protected, locked or allowed bracket pattern never covers less than before P11.U2.
    legacy = _legacy_glob_regex(pattern) if "[" in norm_pat else None
    return bool(legacy and legacy.match(norm_path))
