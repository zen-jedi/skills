# `scripts/ci/` — single-use CI qualification drivers

Not part of the product (`scripts/lcb.py` never imports from here; `validate` does not
treat it as a command). One purpose only: drive the live qualification steps of
`.github/workflows/ci.yml` that need more than a few lines of shell. Everything here is
run only by the named CI step that calls it, in the disposable runner environment.

- `oci_isolation_fixture.py` — preloads the official `python` image at a verified
  immutable digest into the step's temporary per-process podman store, then prints the
  `name@sha256:...` reference the live scenario consumes. See its module docstring.
