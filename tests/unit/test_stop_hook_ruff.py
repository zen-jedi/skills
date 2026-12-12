"""The Stop hook runs one pinned ruff: the repo venv's own, else a PATH ruff whose
`--version` identifies it as the exact `ruff==` pin in requirements-dev.txt."""

from __future__ import annotations

import importlib.util
import stat
from pathlib import Path
from unittest import mock

import pytest

HOOK = Path(__file__).resolve().parents[2] / ".claude" / "hooks" / "stop_check.py"
PIN = "0.17.6"  # requirements-dev.txt


def _load(repo: Path):
    spec = importlib.util.spec_from_file_location(f"stop_check_{id(repo)}", repo / ".claude" / "hooks" / "stop_check.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert Path(mod.ROOT) == repo  # the copied hook's repo, not this test suite's
    mod._state_file = lambda: repo.parent / "state.json"  # keep block() writes out of the repo
    return mod


def _tree(tmp_path: Path, reqs: str | None) -> Path:
    repo = tmp_path / "repo"
    (repo / ".claude" / "hooks").mkdir(parents=True)
    (repo / ".claude" / "hooks" / "stop_check.py").write_text(HOOK.read_text(encoding="utf-8"), encoding="utf-8")
    if reqs is not None:
        (repo / "requirements-dev.txt").write_text(reqs, encoding="utf-8")
    return repo


def _fake_ruff(path: Path, version: str, product: str = "ruff") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f'#!/bin/sh\n[ "$1" = "--version" ] && echo "{product} {version}" && exit 0\nexit 0\n', encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def _with_path_ruff(repo: Path, exe: Path | None):
    # Patches the real shutil.which (the loaded hook shares it), so every patch is undone after each test.
    mod = _load(repo)
    patcher = mock.patch.object(mod.shutil, "which", lambda name: str(exe) if exe else None)
    patcher.start()
    _WHICH_PATCHES.append(patcher)
    return mod


@pytest.fixture(autouse=True)
def _undo_which_patches():
    yield
    while _WHICH_PATCHES:
        _WHICH_PATCHES.pop().stop()


def _resolve(repo: Path) -> object:
    return _load(repo)._resolve_ruff()


def _blocks(repo: Path, method: str = "_resolve_ruff") -> None:
    with pytest.raises(SystemExit) as exc:
        getattr(_load(repo), method)()
    assert exc.value.code == 2


REQS = f"pytest>=8\nruff=={PIN}\n"
_WHICH_PATCHES: list = []


def test_repo_venv_ruff_is_preferred(tmp_path: Path) -> None:
    repo = _tree(tmp_path, REQS)
    venv = _fake_ruff(repo / ".venv" / "bin" / "ruff", PIN)
    assert _resolve(repo) == str(venv)  # PATH is not even consulted


@pytest.mark.parametrize("version", [
    PIN,                              # stock pinned ruff
    f"{PIN} (abc123 2026-12-01)",     # build info after the version is fine
])
def test_path_ruff_matching_pin_resolves(tmp_path: Path, version: str) -> None:
    repo = _tree(tmp_path, REQS)
    exe = _fake_ruff(tmp_path / "bin" / "ruff", version)
    mod = _with_path_ruff(repo, exe)
    assert mod._resolve_ruff() == str(exe)


@pytest.mark.parametrize("version,product", [
    (PIN, "some-tool"),   # wrong product, same version
    ("0.0.1", "ruff"),    # wrong version
])
def test_mismatched_path_ruff_blocks(tmp_path: Path, version: str, product: str) -> None:
    repo = _tree(tmp_path, REQS)
    exe = _fake_ruff(tmp_path / "bin" / "ruff", version, product)
    mod = _with_path_ruff(repo, exe)
    with pytest.raises(SystemExit) as exc:
        mod._resolve_ruff()
    assert exc.value.code == 2


def test_missing_ruff_blocks(tmp_path: Path) -> None:
    repo = _tree(tmp_path, REQS)
    mod = _with_path_ruff(repo, None)
    with pytest.raises(SystemExit) as exc:
        mod._resolve_ruff()
    assert exc.value.code == 2


def test_non_executable_venv_ruff_blocks(tmp_path: Path) -> None:
    repo = _tree(tmp_path, REQS)
    exe = repo / ".venv" / "bin" / "ruff"
    exe.parent.mkdir(parents=True)
    exe.write_text("#!/bin/sh\necho boom\n", encoding="utf-8")  # no +x
    _blocks(repo)


@pytest.mark.parametrize("reqs,ok", [
    (f"ruff >={PIN}\n", False),                 # not an exact pin
    (f"ruff == {PIN}\n", True),                 # whitespace around == is allowed
    (f"ruff=={PIN} # pinned by CI\n", True),    # inline comment is allowed
    (f"ruff=={PIN}\nruff==0.0.1\n", False),    # two pins
    ("pytest>=8\n", False),                     # no ruff pin at all
])
def test_requirements_dev_pin_parsing(tmp_path: Path, reqs: str, ok: bool) -> None:
    repo = _tree(tmp_path, reqs)
    if ok:
        assert _load(repo)._ruff_pin() == PIN
    else:
        _blocks(repo, "_ruff_pin")


def test_an_existing_requirements_dir_instead_of_the_file_blocks(tmp_path: Path) -> None:
    repo = _tree(tmp_path, None)
    (repo / "requirements-dev.txt").mkdir()  # exists, but reads as a directory (OSError), not missing
    _blocks(repo, "_ruff_pin")


def test_invalid_utf8_requirements_dev_blocks(tmp_path: Path) -> None:
    repo = _tree(tmp_path, None)
    (repo / "requirements-dev.txt").write_bytes(b"ruff==\xff\xfe\x00bad\n")  # exists, not UTF-8
    _blocks(repo, "_ruff_pin")


def test_pre_p0u1_tree_without_requirements_accepts_any_ruff(tmp_path: Path) -> None:
    repo = _tree(tmp_path, None)
    exe = _fake_ruff(tmp_path / "bin" / "ruff", "9.9.9")
    mod = _with_path_ruff(repo, exe)
    assert mod._resolve_ruff() == str(exe)
