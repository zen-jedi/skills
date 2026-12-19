"""Reconcile the real distribution with the checkout, including installed diagnostics."""

import hashlib
import json
import zipfile
from pathlib import Path

from conftest import REPO_ROOT


def test_bare_release_inventory(run_lcb, tmp_path):
    def pack(name):
        destination = tmp_path / name
        proc = run_lcb("--repo", str(REPO_ROOT), "pack", "--target", "bare",
                       "--format", "zip", "--output", str(destination))
        assert proc.returncode == 0, proc.stdout
        report = json.loads(proc.stdout)
        assert report["archive_sha256"] == hashlib.sha256(destination.read_bytes()).hexdigest()
        return destination, report

    path, report = pack("first.zip")
    repeat, _ = pack("repeat.zip")
    assert path.read_bytes() == repeat.read_bytes()
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        assert len(names) == len(set(names)) == report["files_count"]
        manifest = json.loads(archive.read("pack_manifest.json"))
        listed = {item["path"]: item for item in manifest["files"]}
        assert len(listed) == len(manifest["files"]) == len(names) - 1
        assert listed.keys() == set(names) - {"pack_manifest.json"}
        for name, item in listed.items():
            assert item["sha256"] == hashlib.sha256(archive.read(name)).hexdigest(), name
            assert int(item["mode"], 8) == (archive.getinfo(name).external_attr >> 16) & 0o777, name

        # Derive the expected distribution independently. A card can disappear from
        # both the archive and its manifest and leave all remaining hashes correct.
        root = REPO_ROOT / "skills"
        sources = {p.relative_to(REPO_ROOT).as_posix(): p.read_bytes()
                   for p in [*root.glob("*/SKILL.md"), *root.glob("*/references/**/*.md")]}
        shipped = {n: archive.read(n) for n in names if n.startswith("skills/") and n.endswith(".md")}
        assert sources and shipped == sources
        skills = {name: hashlib.sha256(data).hexdigest() for name, data in sources.items()
                  if Path(name).name == "SKILL.md"}
        assert manifest["verified_skill_hashes"] == report["verified_skill_hashes"] == skills
        support = archive.read("SUPPORT.md").decode()
        row, = (line for line in support.splitlines() if "`bare.zip`" in line and line.startswith("|"))
        for field in ("files_count", "archive_sha256"):
            assert f"`{field}`" in row and field in report
