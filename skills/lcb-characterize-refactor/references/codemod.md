# Repeating a refactor across six or more files

Use this after committing and locking characterization tests. Keep the current scope and the ten non-test file limit per wave, including any new helper files.

1. List the intended files and the exact source construct to change. Identify a similar construct that must stay untouched, such as a same-named import bound to another module.
2. Use a language-aware transform when the match depends on syntax or symbol identity. Preview it on one representative file and the near miss. Check exports, binding identity, comments and initialization order.
3. Preview the scoped batch. Compare the proposed paths and edit counts with the list. Stop on a surprise or an ambiguous match. Keep the match narrow and handle exceptions separately.
4. Apply only the reviewed changes. Repeat the preview on the result. A second pass must propose no additional edits. Review the diff for unrelated formatting, generated files and changes to locked tests.

Run the skill's package and consumer gates on each wave. A clean second pass shows that the transform is repeatable. The locked tests and verification still decide whether behavior was preserved.
