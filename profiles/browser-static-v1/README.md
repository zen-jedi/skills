# `browser-static-v1` project profile

An opt-in profile for `project init/check/accept --spec` that observes the **DOM of a locally served,
read-only HTML entry inside a pinned snapshot**, after a real headless Chromium-family engine has loaded
it. A spec selects it with `"profile": "browser-static-v1"` and an `entrypoint` ending in `.html`.

## What it observes (and what it does not)

- One step is `observe SELECTOR...`: the engine loads the entrypoint over loopback from inside the
  isolation namespace, the driver waits for the load event (`document.readyState === "complete"`), then
  prints one strict compact JSON line:
  `{"digest": "<sha256 of document.documentElement.outerHTML>", "title": <document.title>,
  "values": [<trimmed textContent of each selector's first match; null when it matches nothing>]}`.
- Expected values live in the signed spec, outside the subject. A mismatch is an ordinary red check.
- **This is not full interactive app automation.** No clicks, typing, navigation, screenshots, cookies,
  network beyond the loopback page server, or multi-page flows. One bounded static request, one render,
  one read.
- A page that never completes load, whose engine exits or never answers, prints
  `{"loaded": false, "reason": "engine_exited" | "engine_timeout" | "load_timeout" | "render_timeout"}`
  — a red value about the subject, never a fabricated success. A plain HTML parser cannot produce this
  line: it is read out of a live DevTools session of a running engine.

## Engine contract (deployment prerequisite)

- The engine comes **only** from trusted installation config `/etc/lcb/browser-engine.json`:
  `{"path": "/abs/chrome", "sha256": "<64 hex>"}`. The whole published trust contract is enforced
  before anything is executed, fail closed on any unsuitable fact: the config and the executable
  must be **absolute paths**, **non-symlink regular files** (every parent directory component too),
  **root-owned** and **not group/other-writable**, the executable must be executable and its
  SHA-256 must match the pin, and its installation directory must be one of the supported trusted
  official layouts (`/opt/google/chrome`). No download, no PATH lookup, no environment override;
  a relative path, an unanchored or writable directory, or a non-root owner is refused as the typed
  `engine_unavailable`, never a red or green verdict.
- Before any page load the observer runs `<engine> --version` and requires a Chromium-family identity
  (`Chrome/Chromium/ChromIUM/Edge/Brave` plus a version number). The run records that identity.
- If no qualified engine exists on the host, `project check/init/accept` fail with exit `5`
  `infrastructure_error` reason `engine_unavailable` — an honest typed unavailable, the same
  fail-closed class as a missing `bwrap`, never a red or green verdict about the subject.
- **Exact prerequisite for native QA:** create root-owned
  `/etc/lcb/browser-engine.json` pointing at a Chromium-family executable (for example
  `/usr/bin/google-chrome-stable`) with its exact SHA-256, on a host where
  `bwrap --unshare-all --ro-bind / / /bin/true` succeeds and the engine can start sandboxed
  (no `--no-sandbox` anywhere in this profile; the engine's own process sandbox must work under the
  AppArmor/userns policy of the host).

## Isolation

- Same Bubblewrap namespace as every service profile: `--unshare-all` (network namespace included; the
  page server and DevTools both run on loopback **inside** it), read-only `/snapshot`, fresh `/state`.
- The pinned `driver.py`, the pinned `serve.py` and the verified engine binary are `--ro-bind`-ed into
  the namespace. A Chromium-family engine resolves its resource files (`*.pak`, `icudtl.dat`, the V8
  snapshot) next to its own executable, so the observer additionally binds that closed, named
  resource allowlist — each file individually trust-checked (absolute, non-symlink, root-owned,
  root-only-writable regular file) — into the same dedicated read-only `/engine` tree. No host or
  parent directory of the installation is ever bound, nothing inside the namespace is writable, and
  no privilege is added. The engine gets a fresh empty `--user-data-dir` under `/state` per step —
  never a host or user profile. No `--no-sandbox`, `--disable-security-csp`,
  `--ignore-certificate-errors` or any other security relaxation is ever passed.
- The engine is started with `--headless=new --disable-gpu --no-first-run --no-default-browser-check`
  and a fixed DevTools port on loopback; the driver speaks the DevTools websocket with stdlib sockets
  only. No new production dependencies; the driver and server are stdlib-only like every profile file.

## Pin set

`observer-pins.browser-static-v1.json` (own file, own closed key set, like every service profile):
`checker_paths(seed=True, profile="browser-static-v1")` = the twelve shared `scripts/lib/*.py` files,
this profile's `observer.py`, `driver.py` **and `serve.py`**, plus both schemas — 17 keys (16 without
`project_seed.py` for `project check`). `cli-json-v1` and every other profile keep their exact pin sets
and files; nothing about them changes.

## Generated public tests

`project init` vendors `driver.py` and `serve.py`? No — exactly like the other service profiles it
vendors only `driver.py` as the protected `tests/lcb_profile_driver.py`. On a host without a qualified
pinned engine the generated test **skips with the exact prerequisite message** instead of failing: it
first asks the vendored driver for the engine identity and skips when none is available. Where an engine
is pinned (native CI), the same test executes the real render.

## Schema compatibility

`schemas/project_spec-v2.1.schema.json` is the only schema that admits `browser-static-v1`: it appends the
profile to the `profile` enum and makes the `entrypoint` pattern conditional — `browser-static-v1` takes
`^[a-z][a-z0-9_]{0,47}\.html$`, every other profile keeps its exact `\.py` pattern. The byte-frozen 2.0
schema (`schemas/project_spec.schema.json`) keeps its original three-profile enum and never admits this
profile; existing signed 2.1 specs stay valid with unchanged meaning, and the schema digest re-pin flow is
the standard fail-closed one (SUPPORT.md note 14).
