# W16 — Removing a symbolic link

Owner approval on 2026-12-21 covers a new implementation. The parked
`claude/debt-w16` branch and its draft expectations remain historical.

## Decision

When a shell operation can remove or replace an existing symbolic link,
check the directory entry and keep the checks on the resolved destination.
Either refusal stops the operation. Resolve the parent against the working
directory of the command, including aliases and `..`, and keep the final
component unchanged. For an entry outside the repository, retain the
existing outside-path decision. A parent resolution error for a known link
stops the operation.

Use the same write policy for the repository-relative entry, including
protected paths, exact signed approvals, the stop lane, locked paths and
allowed paths. Under P13.U9 a literal directory admits its descendants
and grants no permission to a sibling matching a character class.
Checking a name does not rewrite the inode or consume a second file
from the existing change limit. With neither a policy nor a scope, keep
the previous behavior.

## Operations and controls

- Check the names removed by `rm`, `unlink` and the removal forms of
  `shred`. Plain `shred` still checks the content write to its target.
- For `mv`, check source links and links being replaced. A destination
  directory, including one named with `-t` or `--target-directory`, is
  followed. Check an existing child link at the destination basename.
  With `-T` or `--no-target-directory`, check the replacement itself.
- For destructive `find`, retain the existing traversal, selection and
  size limits. Check a link used as a starting point and links reached
  during scoped traversal. Policy-only name filters that exclude the
  protected entry still clear it.
- A trailing slash or `/.` refers to the directory. Keep existing
  target checks for these forms. Keep the shell parser's refusal of
  incomplete words before any pathname interpretation.

Run `tests/unit/test_link_entries.py` with the existing find, locked-link
and literal-path suites. Exercise the hook in disposable repositories.
No filesystem command from a submitted hook payload needs to run.
