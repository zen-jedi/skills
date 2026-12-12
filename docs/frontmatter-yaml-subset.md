# Skill Frontmatter YAML Subset — Conformance Table

`validate` and `pack` read `SKILL.md` frontmatter with one stdlib-only scalar
reader (`scripts/lib/pack_validate.py`), so a skill author's frontmatter is
accepted or refused identically by both entrypoints. This table is that
contract: what the reader deliberately supports, and what it deliberately
does not. It is derived from `docs/FOLLOWUPS.md` rows
[`233`](FOLLOWUPS.md) and [`297`](FOLLOWUPS.md) (the independent
#35 differential evidence), and each boundary was re-checked against PyYAML
6.0.3 on 2026-12-12 (raw cases and results: see the change that added this
file). No PyYAML (or any other YAML library) ships with the product; it is a
test-time oracle only.

## Scope

- **Input.** The `---`-delimited frontmatter block of a `SKILL.md` file
  (`scripts/lib/pack_validate.py:_parse_frontmatter`): a single YAML mapping
  whose keys are plain (unquoted, non-indented) scalar keys.
- **Normalization.** A leading BOM is stripped, and CRLF/CR line endings are
  normalized to LF before parsing. Only a column-0 `---` or `...` closes the
  frontmatter; an indented marker inside a block scalar is content.
- **Keys.** `name`, `description` and `compatibility` are checked by
  `validate`/`pack` (`description` phrasing and length budgets, `name`
  kebab-case, `compatibility` <= 500 characters); other keys are parsed but
  not semantically validated.

## Supported

| Form | Example | Read as | Boundary (checked vs PyYAML 6.0.3) |
|---|---|---|---|
| Plain scalar | `key: hello world` | str | Trailing ` #` comment dropped; an internal `#` (`fix for #237 leak`, `C# services`) stays. |
| Plain continuation | `key: one`<br>`  two` | `"one two"` | Indented non-`-` lines join with one space. |
| Comment-only value | `key: # note` | `None` | YAML reads the key as null. |
| Single-quoted | `key: 'it''s'` | `it's` | `''` is an escaped quote; only whitespace or a trailing `#` comment may follow the closing quote. |
| Double-quoted | `key: "a #b" # c` | `a #b` | Escape-aware closing-quote search; an internal `" #"` never cuts the value. |
| DQ escapes | `key: "a\tb\u00e9"` | decoded | Full vocabulary `\0 \a \b \t \n \v \f \r \e \" \\ \/ \  \N \_ \L \P` + `\xXX \uXXXX \UXXXXXXXX`, decoded in one left-to-right pass; `\q`-style or truncated escapes are `invalid_frontmatter` (exit 3). `\'` is **not** in the vocabulary. |
| Typed scalars | `key: true` / `false` / `null` / `~` / `42` / `-7` | bool/None/int | Only for keys other than `compatibility` (see below). |
| Flat flow list | `key: [a, b, c]` | `["a","b","c"]` | Single-line, flat, comma-split; elements re-read as scalars (`[]` is an empty list). |
| Nested block list | `key:`<br>`  - one`<br>`  - two` | list | Elements re-read as scalars. |
| Nested block mapping | `key:`<br>`  a: 1`<br>`  b: two` | dict | Values re-read as scalars; other nesting levels are not. |
| Literal block | `key: \|` / `\|-` / `\|+` | str | Chomping exact: strip drops every trailing break, clip keeps one, keep keeps all. |
| Folded block | `key: >` / `>-` / `>+` | str | Single break folds to a space; `k` blank lines fold to `k` newlines; breaks around more-indented lines never fold. |
| Block header comment | `key: \| # note` | str | The comment is dropped and the block still starts. |
| Indented `---`/`...` in a block | `key: \|`<br>`  before`<br>`  ---`<br>`  after` | content | Only a column-0 marker closes the frontmatter. |

### The `compatibility` raw-text special case

`compatibility` keeps its **raw text** (a trailing comment dropped, a
comment-only value `null`) instead of the typed read: `007`, `true`, `42`
stay text and the 500-character limit counts the decoded value for quoted and
block forms (`3352043`, FOLLOWUPS row 297). This is deliberate, not a YAML
conformance gap.

## Unsupported (kept out on purpose)

These shapes are **not** part of the subset. Depending on the shape the
reader either keeps them as raw text (so `compatibility` length checks still
apply to it) or refuses the file as `invalid_frontmatter` (exit 3, from both
`validate` and `pack`); nothing silently becomes YAML-typed. Multi-line
quoted flow scalars may coincide with YAML on simple shapes through the
plain-continuation path, but no coincidence is a guarantee.

| Shape | Example | Behaviour |
|---|---|---|
| Multi-line / unterminated quoted flow scalar | `key: "a`<br>`  b"` | Not guaranteed; a blank line inside is refused (`invalid_frontmatter`), an unterminated quote stays raw text. |
| DQ end-of-line continuation | `key: "a\`<br>`  b"` | Kept as raw text (`"a b"`, not YAML's `"ab"`). |
| Explicit block indentation indicator | `key: \|2` | Kept as raw text (header not recognized). |
| Tags | `key: !!str hello` | Raw text, tag characters included. |
| Anchors / aliases / merge keys | `key: &a v` / `key: *a` / `<<` | Raw text; never resolved. |
| Flow mappings / nested flow lists | `key: {a: 1}` / `[[a]]` | Raw text / naive comma split; not typed as a mapping. |
| Any other YAML feature | complex keys, sets, multiple documents, `!!binary`, ... | Out of scope. |

## Where the limits live

- Parser: `scripts/lib/pack_validate.py` (`_parse_frontmatter`,
  `_parse_fm_entries`, `_unquote_yaml_scalar`, `_decode_dq_escapes`,
  `_fold_block_lines`, `_quoted_scalar_text`).
- Regression coverage: `tests/unit/test_validate_pack.py` (quoted/hash and
  block-scalar boundaries, malformed escapes) and
  `tests/unit/test_scenarios_yaml.py` (typed scalars, flat lists).
- History: `docs/FOLLOWUPS.md` rows 233 and 297 (`docs/specs/phase-11.md`
  deferred this table to Phase 12).
