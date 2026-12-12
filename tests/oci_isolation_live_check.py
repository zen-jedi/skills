"""The one live CI scenario for the OCI isolation backend (Phase 12 F1 qualification).

This file is deliberately NOT named ``test_*.py``. Ordinary pytest collection — the local
Stop hook, the repo's own ``python -m pytest tests``, and the CI ``Test`` step's
``tests/*`` directory walk — never collects it: directory recursion only picks up
``test_*.py``/``*_test.py`` file names. It runs only when its exact path is passed on the
command line, which exactly one place does: the existing 3.11-only
``Qualify the OCI isolation backend`` step of ``.github/workflows/ci.yml``. That step
first preloads the official ``python`` image at a verified immutable digest into the
temporary per-process CI store (``scripts/ci/oci_isolation_fixture.py``) and exports
``LCB_ISOLATION_IMAGE``/``LCB_ISOLATION_TOOL``, so when this file runs there the
environment is guaranteed: any missing prerequisite is a hard failure of the step —
this file contains no skip path, so no run of it can ever be a misleading green.

What is deliberately NOT here: no fixture provisioning, no registry access, no
``podman build``. This file is the offline *subject*: it exercises the product paths
(``isolation.snapshot_launch`` / ``findings._isolated``) against the operator-selected,
digest-pinned image the environment already provides. The product stays
local-digest-only, rootless and network-off (``--pull=never --network=none --read-only
--cap-drop=ALL``); nothing here broadens the subject or client environment.

What is unavailable locally (and why an explicit local run is an honest red, not a
skip): a bare host with no rootless Podman, no user namespaces, or no preloaded
digest-pinned image fails the first checks below with the exact missing prerequisite.
Deterministic contract tests for the same seam (CLI contract double, argv shapes, typed
refusals, cleanup, env separation) stay in ``tests/unit/test_isolation_backend.py`` and
remain genuinely runnable everywhere.
"""

from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from lib import findings, isolation  # noqa: E402


def test_qualified_podman_client_is_rootless() -> None:
    """(step 1) the podman client exists and reports a genuinely rootless engine."""
    podman = isolation._podman_binary()
    assert podman, "live OCI qualification: no podman client on PATH"
    assert isolation.podman_is_rootless(podman), (
        f"live OCI qualification: podman at {podman} is not a working rootless engine "
        "(missing, rootful, or `podman info --format json` failed)")


def test_qualified_backend_and_image_are_selected() -> None:
    """(step 2) the operator environment selected the OCI backend with a strictly
    digest-pinned image, so the controls below measure that backend, not a bwrap
    fallback on whatever host happens to run this file."""
    assert isolation.selected_backend() == isolation.PODMAN, (
        "live OCI qualification: LCB_ISOLATION_BACKEND is not podman")
    assert isolation.image_reference(), (
        "live OCI qualification: no LCB_ISOLATION_IMAGE digest-pinned reference "
        "(a mutable tag is refused)")


def test_positive_control_observer_computation(tmp_path: Path) -> None:
    """(step 3) a real observer computation through the public product path.

    ``findings._isolated`` launches the fully restricted rootless container with the
    pinned in-image interpreter as entrypoint and computes ``6 * 7``. The wrong-shape
    regression (the interpreter restated as an operand after the image) cannot pass
    here: Python would try to execute its own interpreter file as a script.
    """
    result = findings._isolated(tmp_path, ["/usr/bin/python3", "-c", "print(6 * 7)"], 300)
    assert result.get("error") is None, result
    assert result["exit_code"] == 0, result
    assert result["output"] == 42, result


def test_negative_control_wrong_result_reported_verbatim(tmp_path: Path) -> None:
    """(step 4) an ordinary wrong-result subject must be reported, not masked.

    The constrained container runs a subject that computes the wrong answer (43); the
    product must surface the subject's real output — evidence the positive control is a
    measurement of the container, not a tautology.
    """
    result = findings._isolated(tmp_path, ["/usr/bin/python3", "-c", "print(6 * 7 + 1)"], 300)
    assert result.get("error") is None, result
    assert result["exit_code"] == 0, result
    assert result["output"] == 43, result


def test_negative_control_failing_subject_exit_code_surfaced(tmp_path: Path) -> None:
    """(step 5) a failing subject surfaces its real nonzero exit code, not a green."""
    result = findings._isolated(
        tmp_path, ["/usr/bin/python3", "-c", "import sys; sys.exit(3)"], 300)
    assert result.get("error") == "process_failed", result
    assert result["exit_code"] == 3, result


def test_no_skip_path_exists_in_this_file() -> None:
    """Self-check of the mechanism this file relies on: no skip, ever. The needles are
    built by concatenation so this assertion's own source does not match itself."""
    source = Path(__file__).read_text(encoding="utf-8")
    skip_call = "pytest" + "." + "skip"
    skip_mark = "skip" + "if"
    assert skip_call not in source and skip_mark not in source, (
        "the live scenario must never skip to success")
