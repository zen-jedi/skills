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
