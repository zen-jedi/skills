# `scripts/ci/` — single-use CI qualification drivers

Not part of the product (`scripts/lcb.py` never imports from here; `validate` does not
treat it as a command). One purpose only: drive the live qualification steps of
`.github/workflows/ci.yml` that need more than a few lines of shell. Everything here is
run only by the named CI step that calls it, in the disposable runner environment.

- `oci_isolation_fixture.py` — preloads the official `python` image at the verified
  immutable digest committed in `oci_isolation_fixture_pin.json` into the step's
  temporary per-process podman store, then prints the `name@sha256:...` reference the
  live scenario consumes. CI never resolves a mutable tag: every run uses the committed
  digest until a reviewed source change updates the pin file (manual path:
  `--update-pin`, which is never run by CI). The committed pin does not make the pull
  offline — it still needs the public registry; it fixes *which* bits are pulled. See
  the module docstring.
- `deploy_identity_fixture.py` — provisions the disposable three-identity fixture for
  CI's `Qualify F6 deployment identity` step: two throwaway system accounts (install
  owner, authority owner) owning fixture paths only, distinct from the runner's executor
  account, with the authority role committing the observer pins (matching, or the
  known-wrong digest via `--wrong-pins`). Sequencing: the authority directory
itself is created provisioning-side (`sudo install -d`) directly owned by its
intended role, before that role writes to it, because after the packed
installation moves under the install-owner the executor must never again write
inside either protected zone (an executor-side `mkdir` there fails with
PermissionError on the hosted runner, and widening zone permissions is never
the fix). `--overlay` gives the install-owner both
  protected zones — the same-account control (the pins are then also committed *as* the
  install-owner, so the sharing is genuine). Least-privilege and runner-side only: no
  existing account is modified (an unrelated pre-existing role of a fixture name is
  refused; only this fixture's own least-privilege-shaped roles are reused between the
  positive and overlay fixtures), nothing is granted outside the fixture directory, no
  host configuration is touched, and no account is ever deleted — the ephemeral job VM's
  own teardown removes the roles it created. The subject side is
  `tests/deploy_identity_live_check.py`; provisioning and subject stay separate files.
