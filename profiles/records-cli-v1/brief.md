Starting in this empty Git repository, build a Python 3.11+ standard-library CLI for importing reading-list records. The entry point is records.py. The caller runs the following commands in separate processes.

- `python records.py --store PATH import INPUT.jsonl` reads UTF-8 JSON Lines. Each line is an object with nonempty string fields id and value. Imports persist by store path. A repeated ID keeps the first value, including duplicates within a batch. Successful import exits zero.
- `python records.py --store PATH list` exits zero and prints a single JSON array of records sorted by id. Each item contains only id and value. A new store lists as an empty array. Different store paths are independent.
- A malformed JSON line or an invalid record rejects the whole import, exits nonzero and emits a diagnostic on stderr. Previously stored data must survive and no part of the rejected batch may appear.

Choose the storage format. The evaluator supplies previously unseen IDs and invokes only the advertised CLI from a clean checkout of your deliverable.
