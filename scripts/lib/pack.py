"""LCB validate and pack subsystems (Python 3 stdlib only)."""

from __future__ import annotations

import argparse
import ast
import gzip
import hashlib
import io
import json
import os
import re
import stat
import sys
import tarfile
import zipfile
from pathlib import Path
from typing import Any

from . import schema_check
from .git_ops import (
    EXIT_CLI_ERROR,
    EXIT_OK,
    EXIT_POLICY_FAIL,
    LcbError,
    json_emit,
    realpath_in_repo,
    repo_root,
)

_KEBAB_RE = re.compile(r"^[a-z0-9-]+$")
_MAX_SKILL_NAME_LEN = 64
_DESC_STRICT_LEN = 500
_DESC_HARD_LEN = 1024
_BODY_MAX_BYTES = 24_000
_WORD_TARGET = 400
_WORD_STRICT_MAX = 450
LIB_README_REL = "scripts/lib/README.md"
LIB_README_WORD_CEILING = 8700

_README_SCHEMA_COUNT_RE = re.compile(r"(?<!\w)`?(\d+)`?\s+JSON\s+schemas?\b")
_SUPPORT_SCHEMA_COUNT_RE = re.compile(r"JSON\s+Schema\s+drafts\s*\(\s*`?(\d+)`?\s+files?\s*\)", re.IGNORECASE)
_SUPPORT_SUBCOMMANDS_RE = re.compile(r"`?(\d+)`?\s+subcommands?\s*\(([^)]+)\)")
_README_SKILL_ROW_RE = re.compile(r"skills/([a-z0-9-]+)/SKILL\.md")
_README_SKILL_COUNT_RE = re.compile(r"(?<!\w)`?(\d+)`?\s+(?:canonical\s+)?skills?\b", re.IGNORECASE)
_VOLATILE_SKILL_HEADER_RE = re.compile(r"\b(?:body\s+(?:words|bytes)|sha-?256)\b", re.IGNORECASE)
_SHA256_CELL_RE = re.compile(r"`[0-9a-f]{64}`")
_README_BRACKET_CITE_RE = re.compile(
    r"\[((?:scripts|adapters)/[A-Za-z0-9_./-]+\.[A-Za-z0-9]+:[A-Za-z_][A-Za-z0-9_.]*)\](?!\()"
)

_FIRST_PERSON_RE = re.compile(
    r"\b(?:i|i'm|i've|i'll|i'd|me|my|mine|myself|we|we're|we've|we'll|we'd|us|our|ours|ourselves)\b",
    re.IGNORECASE,
)
_WORKFLOW_LEAK_RE = re.compile(
    r"(?:"
    r"\bstep\s+\d+\b"
    r"|\bphase\s+\d+\b"
    r"|\bworkflow\s*:"
    r"|(?:^|\s)1\.\s+.*\b2\.\s+"
    r"|\bthen\s+(?:run|execute|call|edit|commit|write|create|delete|dispatch|invoke|check|verify|apply|output)\b"
    r"|\bfirst\b[^.]{0,60}\bthen\b"
    r"|\bfollowed\s+by\b"
    r"|\bafter\s+(?:running|executing|completing)\b"
    r")",
    re.IGNORECASE,
)

# Check @-force-loads outside code blocks and email addresses.
_AT_LOAD_RE = re.compile(
    r"(?:^|[\s(\['\"])@"
    r"(?:\[[^\]]*\]\([^)]+\)"
    r"|\.?\.?/"
    r"|[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]*"
    r"|[A-Za-z0-9_-]+\.(?:md|py|ts|tsx|js|jsx|json|yaml|yml|sh|txt)\b)"
)
_MD_LINK_RE = re.compile(r"!?\[([^\]]*)\]\(([^)]+)\)")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$", re.MULTILINE)
_FENCED_CODE_RE = re.compile(r"(^```[^\n]*\n.*?^```[ \t]*$|^~~~[^\n]*\n.*?^~~~[ \t]*$)", re.MULTILINE | re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")

_IGNORED_WALK_DIRS = frozenset(
    {".git", ".lcb", "dist", "__pycache__", ".pytest_cache", ".venv", "node_modules"}
)
_FORBIDDEN_ROOT_PATHS = ("AGENTS.md", "GEMINI.md", "hooks/hooks.json")
_EXCLUDED_BUNDLE_SEGMENTS = frozenset(
    {"tests", "dist", ".lcb", ".git", "__pycache__", ".pytest_cache", ".venv", "node_modules"}
)

_PROBED_TARGETS = frozenset({"bare", "antigravity", "gemini", "opencode", "zcode", "claude"})
_UNVERIFIED_TARGETS = frozenset({"codex", "all"})

# Known installed skill names across local host plugins/builtins for optional collision guard.
BUILTIN_COLLISION_SKILLS = frozenset(
    {
        "agy-customizations",
        "antigravity-guide",
        "automation",
        "conversations",
        "generative_ui",
        "mcp-app-development",
        "migrate-agent-settings",
        "migrate-workflows",
        "permissioned-github",
        "plugin",
        "run-workflow",
        "swarm",
        "swarm_monitor",
        "swarm_narrator",
        "swarm_pane",
        "ui-plugin-navigation",
        "ub-mode",
        "egm-bootstrap",
        "egm-brainstorm",
        "egm-draft",
        "egm-drift-report",
        "egm-resolve",
        "egm-review",
        "egm-review-loop",
        "brainstorming",
        "diagnosing-superpowers",
        "dispatching-parallel-agents",
        "executing-plans",
        "finishing-a-development-branch",
        "receiving-code-review",
        "requesting-code-review",
        "subagent-driven-development",
        "systematic-debugging",
        "test-driven-development",
        "using-git-worktrees",
        "using-superpowers",
        "verification-before-completion",
        "writing-plans",
        "writing-skills",
        "browse",
        "google-antigravity-sdk",
        "android-cli",
        "android-device-hub",
        "compose-preview",
        "a11y-debugging",
        "chrome-devtools",
        "cookie-debugging",
        "debug-optimize-lcp",
        "memory-leak-debugging",
        "troubleshooting",
        "chrome-extensions",
        "modern-web-guidance",
        "context7-mcp",
        "credentials",
        "uv",
        "workflow-skill-creator",
        "literature-search-openalex",
        "pubmed-database",
    }
)


def _issue(code: str, message: str, path: str | None = None, **extra: Any) -> dict[str, Any]:
    item: dict[str, Any] = {"code": code, "message": message}
    if path is not None:
        item["path"] = path
    item.update(extra)
    return item


def _rel_posix(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def _strip_fenced_code(text: str) -> str:
    """Replace fenced code blocks with spaces while keeping newlines."""

    def _mask(match: re.Match[str]) -> str:
        return "".join("\n" if ch == "\n" else " " for ch in match.group(0))

    return _FENCED_CODE_RE.sub(_mask, text)


def _strip_code_preserving_lines(text: str) -> str:
    """Replace fenced and inline code spans with spaces while keeping newlines."""

    def _mask(match: re.Match[str]) -> str:
        return "".join("\n" if ch == "\n" else " " for ch in match.group(0))

    masked = _strip_fenced_code(text)
    return _INLINE_CODE_RE.sub(_mask, masked)


def _slugify_heading(title: str) -> str:
    cleaned = re.sub(r"`([^`]*)`", r"\1", title).strip()
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", cleaned)
    cleaned = cleaned.rstrip("#").strip().lower()
    out: list[str] = []
    for ch in cleaned:
        if ch.isalnum() or ch in ("_", "-"):
            out.append(ch)
        elif ch.isspace():
            out.append("-")
    return "".join(out)


def _extract_markdown_anchors(text: str) -> set[str]:
    stripped = _strip_fenced_code(text)
    anchors: set[str] = set()
    counts: dict[str, int] = {}
    for match in _HEADING_RE.finditer(stripped):
        base = _slugify_heading(match.group(2))
        if not base:
            continue
        idx = counts.get(base, 0)
        slug = base if idx == 0 else f"{base}-{idx}"
        counts[base] = idx + 1
        anchors.add(slug)
    return anchors


def _unquote_yaml_scalar(value: str) -> Any:
    raw = value.strip()
    if raw == "":
        return ""
    if (raw.startswith('"') and raw.endswith('"')) or (raw.startswith("'") and raw.endswith("'")):
        inner = raw[1:-1]
        if raw.startswith('"'):
            inner = inner.replace('\\"', '"').replace("\\n", "\n").replace("\\\\", "\\")
        else:
            inner = inner.replace("''", "'")
        return inner
    # Strip trailing unquoted YAML comment.
    no_comment = re.split(r"\s+#", raw, maxsplit=1)[0].strip()
    low = no_comment.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if low in ("null", "~"):
        return None
    if no_comment.startswith("[") and no_comment.endswith("]"):
        inner = no_comment[1:-1].strip()
        if not inner:
            return []
        return [_unquote_yaml_scalar(part) for part in inner.split(",")]
    if re.fullmatch(r"-?\d+", no_comment):
        return int(no_comment)
    return no_comment


def _parse_frontmatter(text: str) -> tuple[dict[str, Any] | None, str, int]:
    """Parse minimal YAML frontmatter from Markdown using stdlib only."""
    normalized = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    if not lines or lines[0].strip() != "---":
        return None, normalized, 1

    end_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() in ("---", "..."):
            end_idx = idx
            break
    if end_idx is None:
        return None, normalized, 1

    fm_lines = lines[1:end_idx]
    body = "\n".join(lines[end_idx + 1 :])
    body_start_line = end_idx + 2

    data: dict[str, Any] = {}
    i = 0
    while i < len(fm_lines):
        line = fm_lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        if line.startswith((" ", "\t")):
            # Unexpected top-level indentation without parent key
            return None, body, body_start_line
        if ":" not in line:
            return None, body, body_start_line

        key, rest = line.split(":", 1)
        key = key.strip()
        if not key:
            return None, body, body_start_line
        val_raw = rest.strip()

        if val_raw in (">", ">-", ">+", "|", "|-", "|+"):
            is_folded = val_raw.startswith(">")
            chomp = val_raw[1:] if len(val_raw) > 1 else ""
            block: list[str] = []
            i += 1
            base_indent: int | None = None
            while i < len(fm_lines):
                nxt = fm_lines[i]
                if nxt.strip() == "":
                    block.append("")
                    i += 1
                    continue
                indent = len(nxt) - len(nxt.lstrip(" "))
                if indent == 0:
                    break
                if base_indent is None:
                    base_indent = indent
                block.append(nxt[min(indent, base_indent) :])
                i += 1
            while block and block[-1] == "":
                block.pop()
            if is_folded:
                paragraphs: list[str] = []
                cur: list[str] = []
                for blk_line in block:
                    if blk_line == "":
                        if cur:
                            paragraphs.append(" ".join(cur))
                            cur = []
                        paragraphs.append("")
                    else:
                        cur.append(blk_line.strip())
                if cur:
                    paragraphs.append(" ".join(cur))
                joined = "\n".join(paragraphs)
            else:
                joined = "\n".join(block)
            if chomp == "+":
                joined += "\n"
            data[key] = joined
            continue

        if val_raw == "":
            # Nested mapping, block list, or multi-line plain scalar.
            i += 1
            items: list[Any] = []
            mapping: dict[str, Any] = {}
            plain_parts: list[str] = []
            kind: str | None = None
            while i < len(fm_lines):
                nxt = fm_lines[i]
                nxt_s = nxt.strip()
                if nxt_s == "" or nxt_s.startswith("#"):
                    i += 1
                    continue
                if not nxt.startswith((" ", "\t")):
                    break
                if nxt_s.startswith("- "):
                    if kind is None:
                        kind = "list"
                    items.append(_unquote_yaml_scalar(nxt_s[2:]))
                elif ":" in nxt_s and kind in (None, "dict"):
                    kind = "dict"
                    sub_k, sub_v = nxt_s.split(":", 1)
                    mapping[sub_k.strip()] = _unquote_yaml_scalar(sub_v)
                else:
                    kind = "scalar"
                    plain_parts.append(nxt_s)
                i += 1
            if kind == "list":
                data[key] = items
            elif kind == "dict":
                data[key] = mapping
            elif kind == "scalar":
                data[key] = " ".join(plain_parts)
            else:
                data[key] = ""
            continue

        # Single-line scalar possibly followed by indented plain continuation lines.
        parts = [val_raw]
        is_quoted = (val_raw.startswith('"') and val_raw.endswith('"')) or (
            val_raw.startswith("'") and val_raw.endswith("'")
        )
        i += 1
        if not is_quoted and not (val_raw.startswith("[") and val_raw.endswith("]")):
            while i < len(fm_lines):
                nxt = fm_lines[i]
                nxt_s = nxt.strip()
                if not nxt.startswith((" ", "\t")):
                    break
                if nxt_s == "" or nxt_s.startswith("#") or nxt_s.startswith("- "):
                    break
                parts.append(nxt_s)
                i += 1
        data[key] = _unquote_yaml_scalar(" ".join(parts))

    return data, body, body_start_line


def _load_collision_names(
    root: Path,
    collision_list: str | None,
    use_builtin: bool,
) -> set[str]:
    names: set[str] = set()
    if use_builtin:
        names.update(BUILTIN_COLLISION_SKILLS)

    if not collision_list:
        return names

    candidate = Path(collision_list)
    if not candidate.is_absolute():
        if not candidate.exists() and (root / candidate).exists():
            candidate = root / candidate

    if collision_list == "builtin" and not candidate.exists():
        names.update(BUILTIN_COLLISION_SKILLS)
        return names

    if not candidate.is_file():
        raise LcbError(
            f"Collision list file does not exist: {collision_list}",
            EXIT_CLI_ERROR,
            code="collision_list_not_found",
            details={"collision_list": collision_list},
        )

    raw = candidate.read_text(encoding="utf-8")
    if candidate.suffix.lower() == ".json":
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise LcbError(
                f"Malformed JSON in collision list: {exc}",
                EXIT_CLI_ERROR,
                code="invalid_collision_list",
                details={"collision_list": str(candidate)},
            ) from exc

        def _collect(val: Any) -> None:
            if isinstance(val, str):
                s = val.strip()
                if s:
                    names.add(s)
            elif isinstance(val, list):
                for entry in val:
                    if isinstance(entry, dict) and isinstance(entry.get("name"), str):
                        names.add(entry["name"].strip())
                    else:
                        _collect(entry)
            elif isinstance(val, dict):
                if "skills" in val:
                    _collect(val["skills"])
                else:
                    for sub_val in val.values():
                        _collect(sub_val)

        _collect(parsed)
    else:
        for line in raw.splitlines():
            clean = line.split("#", 1)[0].strip()
            if clean:
                names.add(clean)
    return names


def _check_symlinks_and_root_files(
    root: Path,
    errors: list[dict[str, Any]],
) -> None:
    for forbidden in _FORBIDDEN_ROOT_PATHS:
        target = root / forbidden
        if target.exists() or target.is_symlink():
            errors.append(
                _issue(
                    "forbidden_root_file",
                    f"Forbidden file at plugin root: {forbidden}",
                    path=forbidden,
                )
            )

    for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        cur_dir = Path(dirpath)
        kept_dirs: list[str] = []
        for dname in sorted(dirnames):
            if dname in _IGNORED_WALK_DIRS:
                continue
            dpath = cur_dir / dname
            if dpath.is_symlink():
                rel = _rel_posix(root, dpath)
                try:
                    resolved = realpath_in_repo(root, dpath)
                except LcbError as exc:
                    errors.append(
                        _issue(
                            "symlink_escape",
                            f"Directory symlink escapes repository root: {rel}",
                            path=rel,
                            error=exc.message,
                        )
                    )
                    continue
                if not resolved.exists():
                    errors.append(
                        _issue(
                            "broken_symlink",
                            f"Broken directory symlink: {rel}",
                            path=rel,
                        )
                    )
                continue
            kept_dirs.append(dname)
        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            fpath = cur_dir / fname
            if fpath.is_symlink():
                rel = _rel_posix(root, fpath)
                try:
                    resolved = realpath_in_repo(root, fpath)
                except LcbError as exc:
                    errors.append(
                        _issue(
                            "symlink_escape",
                            f"Symlink escapes repository root: {rel}",
                            path=rel,
                            error=exc.message,
                        )
                    )
                    continue
                if not resolved.exists():
                    errors.append(
                        _issue(
                            "broken_symlink",
                            f"Broken symlink inside repository: {rel}",
                            path=rel,
                        )
                    )


def _validate_plugin_manifest(
    root: Path,
    errors: list[dict[str, Any]],
) -> dict[str, Any] | None:
    manifest_path = root / "plugin.json"
    if not (manifest_path.exists() or manifest_path.is_symlink()):
        errors.append(
            _issue("missing_plugin_manifest", "Missing plugin.json at repository root", path="plugin.json")
        )
        return None

    try:
        resolved = realpath_in_repo(root, manifest_path)
    except LcbError as exc:
        errors.append(_issue("symlink_escape", exc.message, path="plugin.json"))
        return None

    if not resolved.is_file():
        errors.append(_issue("missing_plugin_manifest", "plugin.json is not a readable file", path="plugin.json"))
        return None

    try:
        data = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        errors.append(_issue("invalid_plugin_manifest", f"Invalid plugin.json: {exc}", path="plugin.json"))
        return None

    if not isinstance(data, dict):
        errors.append(
            _issue("invalid_plugin_manifest", "plugin.json must be a JSON object", path="plugin.json")
        )
        return None

    if "$schema" in data:
        errors.append(
            _issue(
                "schema_key_forbidden",
                "plugin.json must omit '$schema' for cross-harness compatibility",
                path="plugin.json",
            )
        )

    name = data.get("name")
    if not isinstance(name, str) or not name or not _KEBAB_RE.fullmatch(name) or len(name) > _MAX_SKILL_NAME_LEN:
        errors.append(
            _issue(
                "invalid_plugin_name",
                "plugin.json 'name' must be a non-empty kebab-case string (<=64 chars)",
                path="plugin.json",
            )
        )

    for opt_field in ("version", "description"):
        if opt_field in data and (not isinstance(data[opt_field], str) or not data[opt_field].strip()):
            errors.append(
                _issue(
                    "invalid_plugin_field",
                    f"plugin.json '{opt_field}' must be a non-empty string when present",
                    path="plugin.json",
                )
            )
    return data


def _validate_markdown_links_and_at_loads(
    root: Path,
    md_path: Path,
    errors: list[dict[str, Any]],
) -> None:
    rel = _rel_posix(root, md_path)
    raw = md_path.read_text(encoding="utf-8")
    masked = _strip_code_preserving_lines(raw)

    for line_no, line in enumerate(masked.splitlines(), start=1):
        if _AT_LOAD_RE.search(line):
            errors.append(
                _issue(
                    "at_force_load",
                    f"Disallowed '@'-force-load reference at line {line_no}",
                    path=rel,
                    line=line_no,
                )
            )

    current_anchors: set[str] | None = None
    target_anchor_cache: dict[Path, set[str]] = {}

    for match in _MD_LINK_RE.finditer(masked):
        raw_target = match.group(2).strip()
        if not raw_target:
            continue
        # Strip optional Markdown link title: path "title" or path 'title'
        target_part = raw_target
        if target_part.startswith("<") and ">" in target_part:
            target_part = target_part[1 : target_part.index(">")].strip()
        else:
            target_part = re.split(r'\s+(?=["\'])', target_part, maxsplit=1)[0].strip()

        if not target_part:
            continue
        low = target_part.lower()
        if low.startswith(("http://", "https://", "mailto:", "tel:", "data:", "javascript:")):
            continue

        line_no = masked.count("\n", 0, match.start()) + 1
        rel_target, _, anchor = target_part.partition("#")

        if rel_target == "":
            if anchor:
                if current_anchors is None:
                    current_anchors = _extract_markdown_anchors(raw)
                if anchor.lower() not in current_anchors:
                    errors.append(
                        _issue(
                            "broken_relative_link",
                            f"Broken same-file anchor '#{anchor}' at line {line_no}",
                            path=rel,
                            line=line_no,
                            target=target_part,
                        )
                    )
            continue

        candidate = md_path.parent / rel_target
        try:
            resolved = realpath_in_repo(root, candidate)
        except LcbError as exc:
            errors.append(
                _issue(
                    "broken_relative_link",
                    f"Relative link '{target_part}' escapes repository root at line {line_no}",
                    path=rel,
                    line=line_no,
                    target=target_part,
                    error=exc.message,
                )
            )
            continue

        if not resolved.exists():
            errors.append(
                _issue(
                    "broken_relative_link",
                    f"Broken relative link '{target_part}' at line {line_no}",
                    path=rel,
                    line=line_no,
                    target=target_part,
                )
            )
            continue

        if anchor and resolved.is_file() and resolved.suffix.lower() in (".md", ".markdown"):
            if resolved not in target_anchor_cache:
                target_anchor_cache[resolved] = _extract_markdown_anchors(
                    resolved.read_text(encoding="utf-8")
                )
            if anchor.lower() not in target_anchor_cache[resolved]:
                errors.append(
                    _issue(
                        "broken_relative_link",
                        f"Broken anchor '#{anchor}' in '{target_part}' at line {line_no}",
                        path=rel,
                        line=line_no,
                        target=target_part,
                    )
                )


def _validate_skills(
    root: Path,
    *,
    strict: bool,
    require_skills: bool,
    collision_names: set[str],
    errors: list[dict[str, Any]],
    warnings: list[dict[str, Any]],
) -> dict[str, str]:
    """Validate all skills/*/SKILL.md and return {skill_relpath: body_text}."""
    skill_bodies: dict[str, str] = {}
    skills_dir = root / "skills"

    if not skills_dir.exists():
        msg = "No skills/ directory found (0 skills validated)"
        if require_skills:
            errors.append(_issue("no_skills_found", msg, path="skills"))
        else:
            warnings.append(_issue("no_skills_found", msg, path="skills"))
        return skill_bodies

    if not skills_dir.is_dir():
        errors.append(_issue("invalid_skills_dir", "skills must be a directory", path="skills"))
        return skill_bodies

    skill_dirs: list[Path] = []
    for entry in sorted(skills_dir.iterdir(), key=lambda p: p.name.encode("utf-8")):
        if entry.is_dir():
            skill_dirs.append(entry)
        elif entry.name not in (".gitkeep", ".DS_Store"):
            warnings.append(
                _issue("stray_skills_entry", f"Unexpected non-directory in skills/: {entry.name}", path=f"skills/{entry.name}")
            )

    if not skill_dirs:
        msg = "skills/ contains 0 skill directories"
        if require_skills:
            errors.append(_issue("no_skills_found", msg, path="skills"))
        else:
            warnings.append(_issue("no_skills_found", msg, path="skills"))
        return skill_bodies

    for sdir in skill_dirs:
        dname = sdir.name
        dir_rel = _rel_posix(root, sdir)
        if not _KEBAB_RE.fullmatch(dname) or len(dname) > _MAX_SKILL_NAME_LEN:
            errors.append(
                _issue(
                    "invalid_skill_dir_name",
                    f"Skill directory '{dname}' must be kebab-case <= 64 chars",
                    path=dir_rel,
                )
            )

        skill_md = sdir / "SKILL.md"
        skill_rel = f"{dir_rel}/SKILL.md"
        if not (skill_md.exists() or skill_md.is_symlink()):
            errors.append(_issue("missing_skill_md", f"Missing SKILL.md in {dir_rel}", path=skill_rel))
            continue

        try:
            resolved_skill = realpath_in_repo(root, skill_md)
        except LcbError as exc:
            errors.append(_issue("symlink_escape", exc.message, path=skill_rel))
            continue
        if not resolved_skill.is_file():
            errors.append(_issue("missing_skill_md", f"{skill_rel} is not a regular file", path=skill_rel))
            continue

        raw_text = resolved_skill.read_text(encoding="utf-8")
        fm, body, _ = _parse_frontmatter(raw_text)
        if fm is None:
            errors.append(_issue("invalid_frontmatter", "Missing or malformed YAML frontmatter", path=skill_rel))
            continue

        fm_name = fm.get("name")
        if (
            not isinstance(fm_name, str)
            or not _KEBAB_RE.fullmatch(fm_name)
            or len(fm_name) > _MAX_SKILL_NAME_LEN
            or fm_name != dname
        ):
            errors.append(
                _issue(
                    "skill_name_mismatch",
                    f"Frontmatter name {fm_name!r} must be kebab-case <=64 chars and match directory '{dname}'",
                    path=skill_rel,
                )
            )

        if dname in collision_names or (isinstance(fm_name, str) and fm_name in collision_names):
            errors.append(
                _issue(
                    "skill_collision",
                    f"Skill name '{dname}' collides with reserved/installed skill list",
                    path=skill_rel,
                )
            )

        desc = fm.get("description")
        if not isinstance(desc, str) or not desc.strip():
            errors.append(_issue("missing_description", "Skill description must be a non-empty string", path=skill_rel))
        else:
            desc_clean = desc.strip()
            if len(desc_clean) > _DESC_HARD_LEN:
                errors.append(
                    _issue(
                        "description_too_long",
                        f"Description length {len(desc_clean)} exceeds hard limit {_DESC_HARD_LEN}",
                        path=skill_rel,
                    )
                )
            elif len(desc_clean) > _DESC_STRICT_LEN:
                target_list = errors if strict else warnings
                target_list.append(
                    _issue(
                        "description_exceeds_strict_limit",
                        f"Description length {len(desc_clean)} exceeds strict limit {_DESC_STRICT_LEN}",
                        path=skill_rel,
                    )
                )

            if not desc_clean.startswith("Use when"):
                errors.append(
                    _issue(
                        "description_must_start_use_when",
                        "Skill description must be third-person and start with 'Use when...'",
                        path=skill_rel,
                    )
                )

            if _FIRST_PERSON_RE.search(desc_clean):
                errors.append(
                    _issue(
                        "description_first_person",
                        "Skill description must use third-person phrasing (no first-person pronouns)",
                        path=skill_rel,
                    )
                )

            if _WORKFLOW_LEAK_RE.search(desc_clean):
                errors.append(
                    _issue(
                        "description_workflow_leak",
                        "Skill description must describe trigger conditions only, not workflow steps",
                        path=skill_rel,
                    )
                )

        body_bytes = len(body.encode("utf-8"))
        if body_bytes >= _BODY_MAX_BYTES:
            target_list = errors if strict else warnings
            target_list.append(
                _issue(
                    "body_exceeds_24k_bytes",
                    f"Skill body is {body_bytes} bytes (must be < {_BODY_MAX_BYTES} bytes)",
                    path=skill_rel,
                )
            )

        word_count = len(body.split())
        if word_count > _WORD_STRICT_MAX:
            target_list = errors if strict else warnings
            target_list.append(
                _issue(
                    "body_exceeds_word_budget",
                    f"Skill body has {word_count} words (strict limit <= {_WORD_STRICT_MAX})",
                    path=skill_rel,
                )
            )
        elif word_count > _WORD_TARGET:
            # Advisory target warning even under --strict (<=450 allowed).
            warnings.append(
                _issue(
                    "body_exceeds_word_target",
                    f"Skill body has {word_count} words (target <= {_WORD_TARGET})",
                    path=skill_rel,
                )
            )

        _validate_markdown_links_and_at_loads(root, resolved_skill, errors)

        refs_dir = sdir / "references"
        if refs_dir.is_dir():
            for ref_md in sorted(refs_dir.rglob("*.md"), key=lambda p: p.as_posix().encode("utf-8")):
                try:
                    resolved_ref = realpath_in_repo(root, ref_md)
                except LcbError as exc:
                    errors.append(_issue("symlink_escape", exc.message, path=_rel_posix(root, ref_md)))
                    continue
                if resolved_ref.is_file():
                    _validate_markdown_links_and_at_loads(root, resolved_ref, errors)

        skill_bodies[skill_rel] = body

    return skill_bodies


def _validate_scripts_stdlib_only(
    root: Path,
    errors: list[dict[str, Any]],
) -> int:
    scripts_dir = root / "scripts"
    if not scripts_dir.is_dir():
        return 0

    stdlib_names = sys.stdlib_module_names | {"__future__"}
    local_roots = {"lib", "scripts"}
    checked = 0

    for py_path in sorted(scripts_dir.rglob("*.py"), key=lambda p: p.as_posix().encode("utf-8")):
        if "__pycache__" in py_path.parts:
            continue
        rel = _rel_posix(root, py_path)
        try:
            resolved = realpath_in_repo(root, py_path)
        except LcbError as exc:
            errors.append(_issue("symlink_escape", exc.message, path=rel))
            continue

        if not resolved.is_file():
            continue
        checked += 1

        try:
            source = resolved.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=rel)
        except (OSError, UnicodeDecodeError, SyntaxError) as exc:
            errors.append(_issue("script_parse_error", f"Failed to parse {rel}: {exc}", path=rel))
            continue

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top not in stdlib_names and top not in local_roots:
                        errors.append(
                            _issue(
                                "non_stdlib_import",
                                f"Third-party/non-stdlib import '{alias.name}' in {rel}",
                                path=rel,
                                module=alias.name,
                                line=node.lineno,
                            )
                        )
            elif isinstance(node, ast.ImportFrom):
                if node.level > 0:
                    continue
                if node.module is None:
                    continue
                top = node.module.split(".")[0]
                if top not in stdlib_names and top not in local_roots:
                    errors.append(
                        _issue(
                            "non_stdlib_import",
                            f"Third-party/non-stdlib import from '{node.module}' in {rel}",
                            path=rel,
                            module=node.module,
                            line=node.lineno,
                        )
                    )
    return checked


def _normalize_prose_words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9_'-]+", text.lower())


def _validate_adapters_single_source(
    root: Path,
    skill_bodies: dict[str, str],
    errors: list[dict[str, Any]],
) -> int:
    adapters_dir = root / "adapters"
    if not adapters_dir.exists():
        return 0
    if not adapters_dir.is_dir():
        errors.append(_issue("invalid_adapters_dir", "adapters must be a directory", path="adapters"))
        return 0

    # Build fingerprint sets from canonical skills/*/SKILL.md prose (excluding code fences).
    skill_ngrams: dict[tuple[str, ...], str] = {}
    skill_lines: dict[str, str] = {}
    ngram_size = 12
    for skill_rel, body in skill_bodies.items():
        prose_only = _strip_fenced_code(body)
        words = _normalize_prose_words(prose_only)
        if len(words) >= ngram_size:
            for idx in range(len(words) - ngram_size + 1):
                gram = tuple(words[idx : idx + ngram_size])
                skill_ngrams.setdefault(gram, skill_rel)
        for line in prose_only.splitlines():
            clean = " ".join(line.split())
            if len(clean) >= 60 and not clean.startswith(("#", "|---")):
                skill_lines.setdefault(clean, skill_rel)

    checked = 0
    for item in sorted(adapters_dir.rglob("*"), key=lambda p: p.as_posix().encode("utf-8")):
        if "__pycache__" in item.parts or item.is_dir():
            continue
        rel = _rel_posix(root, item)
        try:
            resolved = realpath_in_repo(root, item)
        except LcbError as exc:
            errors.append(_issue("symlink_escape", exc.message, path=rel))
            continue

        if item.name.lower() == "skill.md":
            errors.append(
                _issue(
                    "adapter_skill_fork",
                    f"Forked SKILL.md forbidden under adapters/: {rel}",
                    path=rel,
                )
            )
            checked += 1
            continue

        if not resolved.is_file():
            continue
        checked += 1

        try:
            content = resolved.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue

        if resolved.suffix.lower() == ".json":
            try:
                json.loads(content)
            except json.JSONDecodeError as exc:
                errors.append(
                    _issue("invalid_adapter_json", f"Invalid JSON in adapter {rel}: {exc}", path=rel)
                )

        # Reject embedded SKILL.md-style frontmatter in adapters/.
        fm, _, _ = _parse_frontmatter(content)
        if fm is not None and isinstance(fm.get("description"), str) and fm["description"].strip().startswith("Use when"):
            errors.append(
                _issue(
                    "adapter_skill_fork",
                    f"Embedded SKILL.md frontmatter forbidden under adapters/: {rel}",
                    path=rel,
                )
            )
            continue

        # Check duplicated prose lines or 12-word sequences from canonical SKILL.md files.
        duplicated_from: str | None = None
        for line in content.splitlines():
            clean = " ".join(line.split())
            if clean in skill_lines:
                duplicated_from = skill_lines[clean]
                break
        if duplicated_from is None and skill_ngrams:
            adapter_words = _normalize_prose_words(content)
            for idx in range(len(adapter_words) - ngram_size + 1):
                gram = tuple(adapter_words[idx : idx + ngram_size])
                if gram in skill_ngrams:
                    duplicated_from = skill_ngrams[gram]
                    break
        if duplicated_from is not None:
            errors.append(
                _issue(
                    "adapter_duplicated_prose",
                    f"Adapter {rel} duplicates skill prose from {duplicated_from}",
                    path=rel,
                    source_skill=duplicated_from,
                )
            )

    return checked


def _discover_cli_subcommands(root: Path) -> tuple[list[str], str | None]:
    """Discover top-level CLI subcommands registered by `scripts/lcb.py` via pure AST inspection.

    Returns `(commands, error_reason)` and fails closed (non-None `error_reason`) when `scripts/lcb.py`
    or a registered subcommand module cannot be parsed or yields zero subcommands.
    """
    lcb_path = root / "scripts" / "lcb.py"
    if not lcb_path.is_file():
        return [], "scripts/lcb.py not found"
    try:
        resolved_lcb = realpath_in_repo(root, lcb_path)
        lcb_tree = ast.parse(resolved_lcb.read_text(encoding="utf-8"), filename="scripts/lcb.py")
    except (LcbError, OSError, UnicodeDecodeError, SyntaxError) as exc:
        return [], f"failed to parse scripts/lcb.py: {exc}"

    reg_modules: list[str] = []
    loop_vars: set[str] = set()
    direct_cmds: list[str] = []
    for node in lcb_tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "build_parser":
            for sub in ast.walk(node):
                if isinstance(sub, ast.For) and isinstance(sub.iter, (ast.Tuple, ast.List)):
                    if any(
                        isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Attribute)
                        and call.func.attr == "register_subparsers"
                        for call in ast.walk(sub)
                    ):
                        if isinstance(sub.target, ast.Name):
                            loop_vars.add(sub.target.id)
                        for elt in sub.iter.elts:
                            if isinstance(elt, ast.Name) and elt.id not in reg_modules:
                                reg_modules.append(elt.id)
            for sub in ast.walk(node):
                if (
                    isinstance(sub, ast.Call)
                    and isinstance(sub.func, ast.Attribute)
                    and sub.func.attr == "register_subparsers"
                    and isinstance(sub.func.value, ast.Name)
                    and sub.func.value.id not in loop_vars
                    and sub.func.value.id not in reg_modules
                ):
                    reg_modules.append(sub.func.value.id)
                elif (
                    isinstance(sub, ast.Call)
                    and isinstance(sub.func, ast.Attribute)
                    and sub.func.attr == "add_parser"
                    and sub.args
                    and isinstance(sub.args[0], ast.Constant)
                    and isinstance(sub.args[0].value, str)
                    and sub.args[0].value not in direct_cmds
                ):
                    direct_cmds.append(sub.args[0].value)

    commands: list[str] = []
    for mod in reg_modules:
        mod_path = root / "scripts" / "lib" / f"{mod}.py"
        if not mod_path.is_file():
            return [], f"registered subcommand module not found: scripts/lib/{mod}.py"
        try:
            resolved_mod = realpath_in_repo(root, mod_path)
            mtree = ast.parse(resolved_mod.read_text(encoding="utf-8"), filename=f"scripts/lib/{mod}.py")
        except (LcbError, OSError, UnicodeDecodeError, SyntaxError) as exc:
            return [], f"failed to parse scripts/lib/{mod}.py: {exc}"
        for node in mtree.body:
            if isinstance(node, ast.FunctionDef) and node.name == "register_subparsers":
                sp_param = node.args.args[0].arg if node.args.args else "subparsers"
                for sub in ast.walk(node):
                    if (
                        isinstance(sub, ast.Call)
                        and isinstance(sub.func, ast.Attribute)
                        and sub.func.attr == "add_parser"
                        and isinstance(sub.func.value, ast.Name)
                        and sub.func.value.id == sp_param
                        and sub.args
                        and isinstance(sub.args[0], ast.Constant)
                        and isinstance(sub.args[0].value, str)
                        and sub.args[0].value not in commands
                    ):
                        commands.append(sub.args[0].value)
    for cmd in direct_cmds:
        if cmd not in commands:
            commands.append(cmd)
    if not commands:
        return [], "AST discovery found zero CLI subcommands in scripts/lcb.py"
    return commands, None


def _validate_doc_budgets(
    root: Path,
    *,
    strict: bool,
    errors: list[dict[str, Any]],
    warnings: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Enforce the hard word ceiling on `scripts/lib/README.md` and report headroom as information."""
    budgets: dict[str, dict[str, Any]] = {}
    doc_path = root / LIB_README_REL
    if not doc_path.exists():
        return budgets
    try:
        resolved = realpath_in_repo(root, doc_path)
    except LcbError:
        return budgets
    if not resolved.is_file():
        return budgets

    text = resolved.read_text(encoding="utf-8")
    words = len(text.split())
    ceiling = LIB_README_WORD_CEILING
    headroom_words = ceiling - words
    headroom = round(headroom_words / ceiling, 4)
    headroom_pct = round((headroom_words / ceiling) * 100.0, 2)
    budgets[LIB_README_REL] = {
        "words": words,
        "ceiling": ceiling,
        "headroom": headroom,
        "headroom_words": headroom_words,
        "headroom_pct": headroom_pct,
    }
    target_list = errors if strict else warnings
    if words > ceiling:
        target_list.append(
            _issue(
                "doc_word_budget_exceeded",
                f"{LIB_README_REL} has {words} words (ceiling <= {ceiling})",
                path=LIB_README_REL,
                words=words,
                ceiling=ceiling,
                headroom=headroom,
                headroom_words=headroom_words,
                headroom_pct=headroom_pct,
            )
        )
    return budgets


def _validate_doc_drift(
    root: Path,
    skill_bodies: dict[str, str],
    *,
    strict: bool,
    errors: list[dict[str, Any]],
    warnings: list[dict[str, Any]],
) -> None:
    """Validate deterministic schema/subcommand/skill counts, volatile metadata absence, and README citations."""
    target_list = errors if strict else warnings

    schemas_dir = root / "schemas"
    actual_schema_files = (
        sorted(p.name for p in schemas_dir.glob("*.json") if p.is_file()) if schemas_dir.is_dir() else []
    )
    actual_schema_stems = sorted(
        name.removesuffix(".schema.json").removesuffix(".json") for name in actual_schema_files
    )
    actual_skills = sorted(Path(rel).parent.name for rel in skill_bodies)
    actual_subcommands, subcmd_error = _discover_cli_subcommands(root)

    readme_path = root / "README.md"
    if readme_path.exists():
        try:
            resolved_readme = realpath_in_repo(root, readme_path)
        except LcbError:
            resolved_readme = None
        if resolved_readme is not None and resolved_readme.is_file():
            readme_text = _strip_fenced_code(resolved_readme.read_text(encoding="utf-8"))
            if actual_schema_files:
                for match in _README_SCHEMA_COUNT_RE.finditer(readme_text):
                    declared = int(match.group(1))
                    if declared != len(actual_schema_files):
                        target_list.append(
                            _issue(
                                "doc_schema_count_drift",
                                f"README.md declares {declared} JSON schemas, but schemas/ contains {len(actual_schema_files)}",
                                path="README.md",
                                declared=declared,
                                actual=len(actual_schema_files),
                            )
                        )

            skills_hdr = re.search(r"^##\s+Skills\b.*$", readme_text, re.MULTILINE)
            if skills_hdr is not None:
                rest = readme_text[skills_hdr.end() :]
                next_hdr = re.search(r"^##\s+", rest, re.MULTILINE)
                skills_sec = rest[: next_hdr.start()] if next_hdr is not None else rest

                for match in _README_SKILL_COUNT_RE.finditer(skills_sec):
                    declared = int(match.group(1))
                    if declared != len(actual_skills):
                        target_list.append(
                            _issue(
                                "doc_skill_count_drift",
                                f"README.md Skills section declares {declared} skills, but skills/ contains {len(actual_skills)}",
                                path="README.md",
                                declared=declared,
                                actual=len(actual_skills),
                            )
                        )

                table_lines = [ln.strip() for ln in skills_sec.splitlines() if ln.strip().startswith("|")]
                if table_lines:
                    if _VOLATILE_SKILL_HEADER_RE.search(table_lines[0]) or any(
                        _SHA256_CELL_RE.search(ln) for ln in table_lines[1:]
                    ):
                        target_list.append(
                            _issue(
                                "doc_volatile_skill_metadata",
                                "README.md Skills table must not keep volatile byte/SHA-256 columns (owned by validate/pack_manifest.json)",
                                path="README.md",
                            )
                        )
                    listed_skills: list[str] = []
                    for row in table_lines[1:]:
                        if re.fullmatch(r"[\|\s:-]+", row):
                            continue
                        row_match = _README_SKILL_ROW_RE.search(row)
                        if row_match:
                            listed_skills.append(row_match.group(1))
                    if len(listed_skills) != len(set(listed_skills)) or set(listed_skills) != set(actual_skills):
                        target_list.append(
                            _issue(
                                "doc_skill_count_drift",
                                f"README.md Skills table lists {listed_skills}, but skills/ contains {actual_skills}",
                                path="README.md",
                                declared=listed_skills,
                                actual=actual_skills,
                            )
                        )

            cites = sorted(set(_README_BRACKET_CITE_RE.findall(readme_text)))
            if cites:
                from . import ground

                for cite in cites:
                    c_res, _ = ground._ground_citation(root, cite)
                    if not c_res.get("exists"):
                        target_list.append(
                            _issue(
                                "doc_broken_citation",
                                f"README.md cites missing target [{cite}] ({c_res.get('reason')})",
                                path="README.md",
                                target=cite,
                                reason=c_res.get("reason"),
                            )
                        )

    support_path = root / "SUPPORT.md"
    if support_path.exists():
        try:
            resolved_support = realpath_in_repo(root, support_path)
        except LcbError:
            resolved_support = None
        if resolved_support is not None and resolved_support.is_file():
            support_text = _strip_fenced_code(resolved_support.read_text(encoding="utf-8"))
            if actual_schema_files:
                for match in _SUPPORT_SCHEMA_COUNT_RE.finditer(support_text):
                    declared = int(match.group(1))
                    if declared != len(actual_schema_files):
                        target_list.append(
                            _issue(
                                "doc_schema_count_drift",
                                f"SUPPORT.md declares {declared} schema files, but schemas/ contains {len(actual_schema_files)}",
                                path="SUPPORT.md",
                                declared=declared,
                                actual=len(actual_schema_files),
                            )
                        )
                for line in support_text.splitlines():
                    if "`schemas/`" in line and "Covers" in line:
                        covers_part = line.split("Covers", 1)[1].split("|", 1)[0]
                        listed_stems = re.findall(r"`([a-z0-9_]+)`", covers_part)
                        if listed_stems and (
                            len(listed_stems) != len(set(listed_stems))
                            or set(listed_stems) != set(actual_schema_stems)
                        ):
                            target_list.append(
                                _issue(
                                    "doc_schema_count_drift",
                                    f"SUPPORT.md schemas/ row lists {listed_stems}, but schemas/ contains {actual_schema_stems}",
                                    path="SUPPORT.md",
                                    declared=listed_stems,
                                    actual=actual_schema_stems,
                                )
                            )

            subcommand_matches = list(_SUPPORT_SUBCOMMANDS_RE.finditer(support_text))
            if subcommand_matches:
                if subcmd_error or not actual_subcommands:
                    target_list.append(
                        _issue(
                            "cli_subcommand_discovery_failed",
                            f"SUPPORT.md declares CLI subcommands, but AST discovery failed "
                            f"({subcmd_error or 'no subcommands discovered'})",
                            path="scripts/lcb.py",
                            reason=subcmd_error or "empty_subcommands",
                        )
                    )
                else:
                    for match in subcommand_matches:
                        declared_n = int(match.group(1))
                        listed_cmds = re.findall(r"`([a-z0-9-]+)`", match.group(2))
                        if declared_n != len(actual_subcommands) or (
                            listed_cmds
                            and (
                                len(listed_cmds) != len(set(listed_cmds))
                                or set(listed_cmds) != set(actual_subcommands)
                            )
                        ):
                            target_list.append(
                                _issue(
                                    "doc_subcommand_drift",
                                    f"SUPPORT.md declares {declared_n} subcommands ({listed_cmds}), "
                                    f"but scripts/lcb.py registers {len(actual_subcommands)} ({actual_subcommands})",
                                    path="SUPPORT.md",
                                    declared_count=declared_n,
                                    declared_commands=listed_cmds,
                                    actual_count=len(actual_subcommands),
                                    actual_commands=actual_subcommands,
                                )
                            )


def validate_repository(
    repo: str | Path,
    *,
    strict: bool = False,
    require_skills: bool = False,
    collision_list: str | None = None,
    builtin_collisions: bool = False,
) -> dict[str, Any]:
    """Run all LCB repository validation checks and return a structured report."""
    root = repo_root(repo)
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    collision_names = _load_collision_names(root, collision_list, builtin_collisions)
    _check_symlinks_and_root_files(root, errors)
    schema_path = "schemas/run.schema.json"
    if (root / schema_path).exists():
        try:
            path = realpath_in_repo(root, schema_path)
            schema_check.read_schema(path)
        except (schema_check.SchemaError, LcbError) as exc:
            location = exc.location if isinstance(exc, schema_check.SchemaError) else "#"
            problem = str(exc) if isinstance(exc, schema_check.SchemaError) else f"# {exc}"
            errors.append(_issue("run_schema_unsupported", f"{schema_path}: {problem}", schema_path, location=location))
    plugin_data = _validate_plugin_manifest(root, errors)
    skill_bodies = _validate_skills(
        root,
        strict=strict,
        require_skills=require_skills,
        collision_names=collision_names,
        errors=errors,
        warnings=warnings,
    )
    scripts_checked = _validate_scripts_stdlib_only(root, errors)
    adapters_checked = _validate_adapters_single_source(root, skill_bodies, errors)
    doc_budgets = _validate_doc_budgets(root, strict=strict, errors=errors, warnings=warnings)
    _validate_doc_drift(root, skill_bodies, strict=strict, errors=errors, warnings=warnings)

    ok = len(errors) == 0
    return {
        "ok": ok,
        "schema_version": "1.0",
        "exit_code": EXIT_OK if ok else EXIT_POLICY_FAIL,
        "strict": strict,
        "repo_root": str(root),
        "plugin_name": plugin_data.get("name") if isinstance(plugin_data, dict) else None,
        "skills_checked": len(skill_bodies),
        "scripts_checked": scripts_checked,
        "adapters_checked": adapters_checked,
        "doc_budgets": doc_budgets,
        "errors": errors,
        "warnings": warnings,
    }


def handle_validate(args: argparse.Namespace) -> int:
    """Handle `lcb.py validate`."""
    report = validate_repository(
        args.repo,
        strict=bool(args.strict),
        require_skills=bool(args.require_skills),
        collision_list=args.collision_list,
        builtin_collisions=bool(args.builtin_collisions),
    )
    json_emit(report, pretty=bool(args.pretty))
    return EXIT_OK if report["ok"] else EXIT_POLICY_FAIL


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _has_excluded_segment(rel_posix: str) -> bool:
    parts = rel_posix.split("/")
    if any(part in _EXCLUDED_BUNDLE_SEGMENTS for part in parts):
        return True
    if rel_posix.endswith(".pyc"):
        return True
    return False


def _read_repo_file_bytes(root: Path, rel_posix: str) -> bytes:
    resolved = realpath_in_repo(root, rel_posix)
    if not resolved.is_file():
        raise LcbError(
            f"Missing required or staged file: {rel_posix}",
            EXIT_POLICY_FAIL,
            code="missing_pack_source",
            details={"path": rel_posix},
        )
    return resolved.read_bytes()


def _stage_adapter_dir_preserving_subpath(
    root: Path,
    src_dir: Path,
    bundle_prefix: str,
    entries: dict[str, tuple[bytes, int]],
) -> None:
    if not src_dir.is_dir():
        return
    for item in sorted(src_dir.rglob("*"), key=lambda p: p.as_posix().encode("utf-8")):
        if not item.is_file() or "__pycache__" in item.parts:
            continue
        rel_sub = item.relative_to(src_dir).as_posix()
        arc_rel = f"{bundle_prefix}/{rel_sub}" if bundle_prefix else rel_sub
        if _has_excluded_segment(arc_rel):
            continue
        resolved = realpath_in_repo(root, item)
        mode = 0o755 if (item.suffix in (".sh", ".py") or (item.stat().st_mode & 0o100)) else 0o644
        entries[arc_rel] = (resolved.read_bytes(), mode)


def _collect_pack_entries(
    root: Path,
    target: str,
    plugin_data: dict[str, Any],
) -> tuple[dict[str, tuple[bytes, int]], dict[str, str]]:
    """Build deterministic allowlisted entries and return (entries, source_skill_hashes)."""
    entries: dict[str, tuple[bytes, int]] = {}
    source_skill_hashes: dict[str, str] = {}

    def _add(rel_posix: str, mode: int = 0o644) -> bytes:
        if _has_excluded_segment(rel_posix):
            raise LcbError(
                f"Refused to package excluded path: {rel_posix}",
                EXIT_POLICY_FAIL,
                code="excluded_path_staged",
                details={"path": rel_posix},
            )
        data = _read_repo_file_bytes(root, rel_posix)
        entries[rel_posix] = (data, mode)
        return data

    # Shared Tier 0 allowlist
    _add("plugin.json", 0o644)
    for optional_doc in ("README.md", "LICENSE", "SUPPORT.md"):
        if (root / optional_doc).exists():
            _add(optional_doc, 0o644)

    skills_dir = root / "skills"
    if skills_dir.is_dir():
        for sdir in sorted(skills_dir.iterdir(), key=lambda p: p.name.encode("utf-8")):
            if not sdir.is_dir():
                continue
            skill_rel = f"skills/{sdir.name}/SKILL.md"
            skill_bytes = _add(skill_rel, 0o644)
            source_skill_hashes[skill_rel] = _sha256_bytes(skill_bytes)

            refs_dir = sdir / "references"
            if refs_dir.is_dir():
                for ref in sorted(refs_dir.rglob("*"), key=lambda p: p.as_posix().encode("utf-8")):
                    if ref.is_file() and "__pycache__" not in ref.parts:
                        _add(_rel_posix(root, ref), 0o644)

    if (root / "scripts" / "lcb.py").exists():
        _add("scripts/lcb.py", 0o755)
    lib_dir = root / "scripts" / "lib"
    if lib_dir.is_dir():
        for py in sorted(lib_dir.glob("*.py"), key=lambda p: p.name.encode("utf-8")):
            if py.is_file():
                _add(_rel_posix(root, py), 0o644)

    pytest_probe = "profiles/python-public-api/pytest_probe.py"
    if (root / pytest_probe).is_file():
        _add(pytest_probe, 0o644)

    observer = "profiles/cli-json-v1/observer.py"
    if (root / observer).is_file():
        _add(observer, 0o644)

    profile = "profiles/records-cli-v1"
    if (root / profile).is_dir():
        for name in (
            "brief.md", "records.py", "dispatch.py.in", "test_records.py.in", "observer.py", "public_runner.py", "storage_reader.py"
        ):
            _add(f"{profile}/{name}", 0o644)

    schemas_dir = root / "schemas"
    if schemas_dir.is_dir():
        for sch in sorted(schemas_dir.glob("*.json"), key=lambda p: p.name.encode("utf-8")):
            if sch.is_file():
                _add(_rel_posix(root, sch), 0o644)

    # Host-specific non-fork adapter staging
    if target in ("antigravity", "all"):
        ag_hooks = root / "adapters" / "antigravity" / "hooks.json"
        if ag_hooks.is_file():
            entries["hooks.json"] = (_read_repo_file_bytes(root, "adapters/antigravity/hooks.json"), 0o644)

    if target in ("gemini", "all"):
        gem_dir = root / "adapters" / "gemini"
        if (gem_dir / "gemini-extension.json").is_file():
            entries["gemini-extension.json"] = (
                _read_repo_file_bytes(root, "adapters/gemini/gemini-extension.json"),
                0o644,
            )
        if (gem_dir / "hooks" / "hooks.json").is_file():
            entries["hooks/hooks.json"] = (
                _read_repo_file_bytes(root, "adapters/gemini/hooks/hooks.json"),
                0o644,
            )
        if (gem_dir / "README.md").is_file():
            entries["adapters/gemini/README.md"] = (
                _read_repo_file_bytes(root, "adapters/gemini/README.md"),
                0o644,
            )

    if target in ("opencode", "all"):
        oc_dir = root / "adapters" / "opencode"
        _stage_adapter_dir_preserving_subpath(root, oc_dir, "adapters/opencode", entries)
        if (oc_dir / "opencode.json").is_file():
            oc_cfg = json.loads(_read_repo_file_bytes(root, "adapters/opencode/opencode.json").decode("utf-8"))
            if isinstance(oc_cfg, dict):
                oc_cfg["skills"] = {"paths": ["./skills"]}
                oc_cfg["plugin"] = ["./adapters/opencode/index.mjs"]
                entries["opencode.json"] = (
                    (json.dumps(oc_cfg, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8"),
                    0o644,
                )

    if target == "zcode":
        zc_dir = root / "adapters" / "zcode"
        if (zc_dir / ".zcode-plugin" / "plugin.json").is_file():
            entries[".zcode-plugin/plugin.json"] = (
                _read_repo_file_bytes(root, "adapters/zcode/.zcode-plugin/plugin.json"),
                0o644,
            )
        if (zc_dir / "hooks" / "hooks.json").is_file():
            entries["hooks/hooks.json"] = (
                _read_repo_file_bytes(root, "adapters/zcode/hooks/hooks.json"),
                0o644,
            )
        if (zc_dir / "README.md").is_file():
            entries["adapters/zcode/README.md"] = (
                _read_repo_file_bytes(root, "adapters/zcode/README.md"),
                0o644,
            )
    elif target == "all":
        zc_dir = root / "adapters" / "zcode"
        if (zc_dir / ".zcode-plugin" / "plugin.json").is_file():
            zc_manifest = json.loads(
                _read_repo_file_bytes(root, "adapters/zcode/.zcode-plugin/plugin.json").decode("utf-8")
            )
            if isinstance(zc_manifest, dict):
                zc_manifest["hooks"] = "./adapters/zcode/hooks/hooks.json"
                entries[".zcode-plugin/plugin.json"] = (
                    (json.dumps(zc_manifest, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8"),
                    0o644,
                )
        if (zc_dir / "hooks" / "hooks.json").is_file():
            entries["adapters/zcode/hooks/hooks.json"] = (
                _read_repo_file_bytes(root, "adapters/zcode/hooks/hooks.json"),
                0o644,
            )
        if (zc_dir / "README.md").is_file():
            entries["adapters/zcode/README.md"] = (
                _read_repo_file_bytes(root, "adapters/zcode/README.md"),
                0o644,
            )

    if target in ("claude", "all"):
        cl_dir = root / "adapters" / "claude"
        cl_manifest = cl_dir / ".claude-plugin" / "plugin.json"
        cl_hooks = cl_dir / "hooks" / "hooks.json"
        if target == "claude":
            # Claude Code loads `hooks/hooks.json` from the plugin root without a manifest entry.
            if cl_manifest.is_file():
                entries[".claude-plugin/plugin.json"] = (
                    _read_repo_file_bytes(root, "adapters/claude/.claude-plugin/plugin.json"),
                    0o644,
                )
            if cl_hooks.is_file():
                entries["hooks/hooks.json"] = (_read_repo_file_bytes(root, "adapters/claude/hooks/hooks.json"), 0o644)
        else:
            # In `all` the root `hooks/hooks.json` is Gemini's; point the manifest at the Claude copy.
            if cl_manifest.is_file():
                cl_data = json.loads(
                    _read_repo_file_bytes(root, "adapters/claude/.claude-plugin/plugin.json").decode("utf-8")
                )
                if isinstance(cl_data, dict) and cl_hooks.is_file():
                    cl_data["hooks"] = "./adapters/claude/hooks/hooks.json"
                entries[".claude-plugin/plugin.json"] = (
                    (json.dumps(cl_data, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8"),
                    0o644,
                )
            if cl_hooks.is_file():
                entries["adapters/claude/hooks/hooks.json"] = (
                    _read_repo_file_bytes(root, "adapters/claude/hooks/hooks.json"),
                    0o644,
                )
        if (cl_dir / "README.md").is_file():
            entries["adapters/claude/README.md"] = (
                _read_repo_file_bytes(root, "adapters/claude/README.md"),
                0o644,
            )

    if target in ("codex", "all"):
        codex_dir = root / "adapters" / "codex"
        if codex_dir.is_dir():
            _stage_adapter_dir_preserving_subpath(root, codex_dir, "adapters/codex", entries)
        else:
            codex_stub = {
                "name": plugin_data["name"],
                "version": plugin_data.get("version", "0.1.0"),
                "description": plugin_data.get("description", ""),
                "skills": "./skills/",
            }
            entries[".codex-plugin/plugin.json"] = (
                (json.dumps(codex_stub, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8"),
                0o644,
            )

    return entries, source_skill_hashes


def _write_dir_bundle(output_path: Path, sorted_items: list[tuple[str, bytes, int]]) -> None:
    output_path.mkdir(parents=True, exist_ok=False)
    output_path.chmod(0o755)
    for rel, data, mode in sorted_items:
        dst = output_path / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        for parent in dst.relative_to(output_path).parents:
            if str(parent) != ".":
                (output_path / parent).chmod(0o755)
        dst.write_bytes(data)
        dst.chmod(mode)


def _write_zip_bundle(output_path: Path, sorted_items: list[tuple[str, bytes, int]]) -> None:
    with zipfile.ZipFile(output_path, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for rel, data, mode in sorted_items:
            info = zipfile.ZipInfo(filename=rel, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | mode) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, data)


def _write_targz_bundle(output_path: Path, sorted_items: list[tuple[str, bytes, int]]) -> None:
    with open(output_path, "wb") as raw_f:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw_f, mtime=0, compresslevel=9) as gz_f:
            with tarfile.open(fileobj=gz_f, mode="w", format=tarfile.PAX_FORMAT) as tf:
                for rel, data, mode in sorted_items:
                    ti = tarfile.TarInfo(name=rel)
                    ti.size = len(data)
                    ti.mode = mode
                    ti.mtime = 0
                    ti.uid = 0
                    ti.gid = 0
                    ti.uname = ""
                    ti.gname = ""
                    ti.type = tarfile.REGTYPE
                    tf.addfile(ti, io.BytesIO(data))


def _verify_packaged_skill_hashes(
    output_path: Path,
    fmt: str,
    source_skill_hashes: dict[str, str],
) -> None:
    packaged_hashes: dict[str, str] = {}
    if fmt == "dir":
        for rel in source_skill_hashes:
            dst = output_path / rel
            if not dst.is_file():
                raise LcbError(
                    f"Packaged skill missing in directory bundle: {rel}",
                    EXIT_POLICY_FAIL,
                    code="skill_hash_mismatch",
                )
            packaged_hashes[rel] = _sha256_bytes(dst.read_bytes())
    elif fmt == "zip":
        with zipfile.ZipFile(output_path, mode="r") as zf:
            for rel in source_skill_hashes:
                try:
                    data = zf.read(rel)
                except KeyError as exc:
                    raise LcbError(
                        f"Packaged skill missing in zip archive: {rel}",
                        EXIT_POLICY_FAIL,
                        code="skill_hash_mismatch",
                    ) from exc
                packaged_hashes[rel] = _sha256_bytes(data)
    elif fmt == "tar.gz":
        with tarfile.open(output_path, mode="r:gz") as tf:
            for rel in source_skill_hashes:
                try:
                    member = tf.getmember(rel)
                    extracted = tf.extractfile(member)
                except KeyError as exc:
                    raise LcbError(
                        f"Packaged skill missing in tar.gz archive: {rel}",
                        EXIT_POLICY_FAIL,
                        code="skill_hash_mismatch",
                    ) from exc
                if extracted is None:
                    raise LcbError(
                        f"Packaged skill unreadable in tar.gz archive: {rel}",
                        EXIT_POLICY_FAIL,
                        code="skill_hash_mismatch",
                    )
                packaged_hashes[rel] = _sha256_bytes(extracted.read())

    for rel, expected_sha in source_skill_hashes.items():
        actual_sha = packaged_hashes.get(rel)
        if actual_sha != expected_sha:
            raise LcbError(
                f"SHA-256 mismatch for packaged skill {rel}",
                EXIT_POLICY_FAIL,
                code="skill_hash_mismatch",
                details={"path": rel, "expected": expected_sha, "actual": actual_sha},
            )


def handle_pack(args: argparse.Namespace) -> int:
    """Handle `lcb.py pack`."""
    root = repo_root(args.repo)
    target = str(args.target)
    fmt = str(args.format)
    allow_unverified = bool(args.allow_unverified)
    output_path = Path(args.output)

    if output_path.exists() or output_path.is_symlink():
        raise LcbError(
            f"Refusing to overwrite existing output destination: {output_path}",
            EXIT_POLICY_FAIL,
            code="output_exists",
            details={"output": str(output_path)},
        )

    unverified = target in _UNVERIFIED_TARGETS
    if unverified and not allow_unverified:
        raise LcbError(
            f"Target '{target}' is unverified; pass --allow-unverified to package",
            EXIT_POLICY_FAIL,
            code="unverified_target",
            details={"target": target},
        )

    validation = validate_repository(root, strict=True)
    if not validation["ok"]:
        raise LcbError(
            "Repository validation failed in strict mode before packing",
            EXIT_POLICY_FAIL,
            code="validation_failed",
            details=validation,
        )

    plugin_data = json.loads((root / "plugin.json").read_text(encoding="utf-8"))
    entries, source_skill_hashes = _collect_pack_entries(root, target, plugin_data)
    verification_status = "unverified" if unverified else "probed"

    sorted_file_keys = sorted(entries.keys(), key=lambda p: p.encode("utf-8"))
    manifest: dict[str, Any] = {
        "schema_version": "1.0",
        "name": plugin_data["name"],
        "version": plugin_data.get("version", "0.1.0"),
        "target": target,
        "format": fmt,
        "verification_status": verification_status,
        "unverified": unverified,
        "allow_unverified": allow_unverified,
        "files": [
            {
                "path": rel,
                "sha256": _sha256_bytes(entries[rel][0]),
                "mode": f"{entries[rel][1]:04o}",
            }
            for rel in sorted_file_keys
        ],
        "verified_skill_hashes": {
            rel: source_skill_hashes[rel]
            for rel in sorted(source_skill_hashes.keys(), key=lambda p: p.encode("utf-8"))
        },
    }
    manifest_bytes = (json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")
    entries["pack_manifest.json"] = (manifest_bytes, 0o644)

    sorted_items: list[tuple[str, bytes, int]] = [
        (rel, entries[rel][0], entries[rel][1])
        for rel in sorted(entries.keys(), key=lambda p: p.encode("utf-8"))
    ]

    output_path.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "dir":
        _write_dir_bundle(output_path, sorted_items)
        archive_sha256: str | None = None
    elif fmt == "zip":
        _write_zip_bundle(output_path, sorted_items)
        archive_sha256 = _sha256_bytes(output_path.read_bytes())
    elif fmt == "tar.gz":
        _write_targz_bundle(output_path, sorted_items)
        archive_sha256 = _sha256_bytes(output_path.read_bytes())
    else:  # pragma: no cover - guarded by argparse choices
        raise LcbError(f"Unsupported format: {fmt}", EXIT_CLI_ERROR, code="unsupported_format")

    _verify_packaged_skill_hashes(output_path, fmt, source_skill_hashes)

    payload = {
        "ok": True,
        "schema_version": "1.0",
        "target": target,
        "format": fmt,
        "output_path": str(output_path),
        "bundle_dir": str(output_path) if fmt == "dir" else None,
        "archive_path": str(output_path) if fmt != "dir" else None,
        "archive_sha256": archive_sha256,
        "verification_status": verification_status,
        "unverified": unverified,
        "allow_unverified": allow_unverified,
        "verified_skill_hashes": manifest["verified_skill_hashes"],
        "files_count": len(sorted_items),
    }
    json_emit(payload, pretty=bool(args.pretty))
    return EXIT_OK


def register_subparsers(subparsers: Any) -> None:
    """Register `validate` and `pack` subcommand parsers."""
    validate_p = subparsers.add_parser(
        "validate",
        help="Validate plugin manifest, skills, relative links, stdlib-only imports, and adapter parity",
    )
    validate_p.add_argument("--strict", action="store_true", help="Enable strict validation checks")
    validate_p.add_argument(
        "--require-skills",
        action="store_true",
        help="Fail when 0 skills exist under skills/",
    )
    validate_p.add_argument(
        "--collision-list",
        default=None,
        help="Path to JSON or TXT file of reserved skill names (or 'builtin')",
    )
    validate_p.add_argument(
        "--builtin-collisions",
        action="store_true",
        help="Check skills against built-in known installed plugin skill names",
    )
    validate_p.set_defaults(func=handle_validate)

    pack_p = subparsers.add_parser(
        "pack",
        help="Build deterministic Tier 0/1/2 distribution bundle and verify skill hashes",
    )
    pack_p.add_argument(
        "--target",
        choices=["bare", "antigravity", "gemini", "opencode", "zcode", "claude", "codex", "all"],
        default="bare",
        help="Target host packaging profile (default: bare)",
    )
    pack_p.add_argument("--output", required=True, help="New output directory or archive path")
    pack_p.add_argument(
        "--format",
        choices=["dir", "zip", "tar.gz"],
        default="dir",
        help="Bundle output format (default: dir)",
    )
    pack_p.add_argument(
        "--allow-unverified",
        action="store_true",
        help="Allow packaging unverified host targets (marks manifest unverified)",
    )
    pack_p.set_defaults(func=handle_pack)
