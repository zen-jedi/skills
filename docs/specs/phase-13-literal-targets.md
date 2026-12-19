# P13.U15 — Declare literal file targets without changing existing glob semantics

Approved 2026-12-19.

The optional `triage --literal-targets PATH...` flag declares individual existing or planned files. At least one of this flag and `--targets` is required. Preserve every legacy invocation and the existing semantics of class globs. Process ordinary targets first. Explicit allowed paths and declared literals cannot be combined.

Check the input before normalization. Reject empty, dot and parent basenames, trailing separators, malformed classes, * and ? wildcards, directories, non-regular existing targets and conflicts with ordinary targets with exit 2 and `invalid_target`. A valid bracket component names itself. Resolve existing ancestors and the final symlink, retaining any missing tail. Absolute inputs and paths escaping the repository fail with exit 3 and `path_escapes_repo`. Reject internal .lcb paths before and after resolution with exit 3 and `invalid_target`. Check canonical spellings too. Reject overlap with ordinary target entries including directory or glob coverage. Collapse literal aliases of the same resolved file to one target.

Use the resolved repository-relative file name throughout impact analysis, approvals, verification, allowed_paths and literal_paths. Report missing files in planned_targets even with a missing parent. Existing ignored files are existing targets. Retain P13.U9 matching and re-triage rules. An active literal grant cannot become a glob by reuse of its spelling. Refusal leaves the scope unchanged.
