# `python-library-v1` project profile

An opt-in JSON-callable library profile for `project init/check/accept --spec`, alongside `cli-json-v1`,
`http-sqlite-v1` and `queue-worker-v1`. A **version 2.1** spec selects it with `"version": "2.1"` and `"profile": "python-library-v1"` (2.0 keeps its byte-frozen schema and three profiles). The
`python-public-api` pytest probe is a different, optional review helper and is unrelated to this profile.

## Supported surface

- **Pin set (per profile).** The authority pins `observer-pins.python-library-v1.v2.1.json` (the 2.1-namespaced file for this
  profile) with the closed key set `checker_paths(seed=True, profile="python-library-v1", version="2.1")`: the shared `scripts/lib/` checker modules, both
  schemas, and this profile's `observer.py` and `driver.py` (16 keys; 15 without `project_seed.py` for
  `project check`). `cli-json-v1` and the other service profiles keep their own exact pin files and key sets.
- **Observer.** `observer.py` is the shared service observer (bounded stdout capture, `--json-status-fd`
  exit check), identical to `http-sqlite-v1`/`queue-worker-v1`.
- **Driver steps.** Each claim step's `argv` is handed to the pinned in-namespace driver:
  `python3 -I -S -B /profile/driver.py /snapshot/<entry> <argv>`
  - `call DOTTED_PATH ARGS_JSON` — import the entrypoint module (by its flat stem, with the entry's own
    directory — the declared snapshot root — at the head of `sys.path`, never the driver's working directory,
    which the observer sets to the step's state directory) and call the named public callable. `DOTTED_PATH` is `name` or `module.name...`. `ARGS_JSON` is
    one strict JSON document `{"args": [...], "kwargs": {...}}` (either member optional) of plain JSON values.
  - `lookup DOTTED_PATH` — print `{"callable": true|false}` without calling.
- **Observation values.**
  - A normal return prints `{"return": value}` with deterministic compact JSON (`sort_keys`, no NaN). A return
    whose compact JSON form exceeds `VALUE_LIMIT` (32,768) bytes prints
    `{"return": {"oversized_sha256": "<sha256>"}}`; a return with no JSON form (an object, a set) prints
    `{"return": {"non_json_sha256": "<sha256 of repr>"}}`.
  - `ValueError`, `TypeError` or `KeyError` from the call prints `{"exception": "<TypeName>"}` (a named
    exception is a positive observable, not a crash).
  - Any other exception prints `{"error": "internal_exception"}` and a call past `CALL_SECONDS` (20 s) prints
    `{"error": "timeout"}` — both red values, never an observer failure.
  - A missing dotted path exits `4` with empty stdout; a malformed `ARGS_JSON` or usage exits `2`. A module
    that fails to import exits `3`.
- **Isolation.** The subject module is imported only inside the existing Bubblewrap namespace
  (`--unshare-all`, read-only `/snapshot`, no network), in the `-I -S -B` subject interpreter. The control
  interpreter never imports subject code. Gold expected values live in the signed spec, outside the subject.
- **Generated public tests** vendor the pinned driver as protected `tests/lcb_profile_driver.py`, exactly like
  the other service profiles; `cli-json-v1` generated tests are byte-identical to before.

## Actual limits

- Only one call per step; only positional and keyword arguments of plain JSON types. No star-args, no
  generators, no context managers, no stateful session across steps.
- Only `ValueError`, `TypeError` and `KeyError` are named exceptions; every other exception class is
  indistinguishable (`internal_exception`) — an exception type outside that set cannot be asserted positively.
- A return over 32 KiB or without a JSON form is observable only as its digest.
- The 20 s call bound and the 60 s outer observer deadline apply; no retries.
- No browser, network, subprocess or filesystem-effect support: a callable that needs any of those is out of
  scope for this profile.
- `project_seed` seeds the entrypoint with `raise SystemExit(0)`; the developer replaces it with the library
  module.

## Schema and approval compatibility

`schemas/project_spec.schema.json` only appends `python-library-v1` to the `profile` enum. Existing signed
specs (any earlier profile) stay valid and byte-identical in meaning. The schema is a pinned checker file:
its digest is recorded in every `observer-pins*.json`, so an installation upgrade that ships this change
makes existing authorities report exit `5` `observer_pin_mismatch` until the owner reviews the changed bytes
and commits fresh digests — the standard fail-closed re-pin flow (`SUPPORT.md` note 14), not a regression.
