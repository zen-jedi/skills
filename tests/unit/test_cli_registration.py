"""Static command discovery must follow the same aliases as the real CLI."""

import argparse
import shutil

import lcb
from conftest import SCRIPTS_DIR
from lib.pack import _discover_cli_subcommands


def test_aliased_commands_ignore_the_model_module(temp_repo):
    scripts = temp_repo / "scripts"
    library = scripts / "lib"
    library.mkdir(parents=True)
    (scripts / "lcb.py").write_text(
        "from lib import project_commands as project\n"
        "def build_parser(subparsers):\n"
        "    for module in (project,):\n"
        "        module.register_subparsers(subparsers)\n"
    )
    (library / "project.py").write_text("def register_subparsers(p): p.add_parser('decoy')\n")
    commands = library / "project_commands.py"
    commands.write_text("raise RuntimeError('must not import')\ndef register_subparsers(p): p.add_parser('project')\n")

    assert _discover_cli_subcommands(temp_repo) == (["project"], None)
    commands.unlink()
    assert _discover_cli_subcommands(temp_repo) == (
        [], "registered subcommand module not found: scripts/lib/project_commands.py"
    )


def test_pack_discovers_the_full_cli_in_registration_order(temp_repo):
    shutil.copytree(SCRIPTS_DIR, temp_repo / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
    parser = lcb.build_parser()
    commands, = (a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    assert _discover_cli_subcommands(temp_repo) == (list(commands.choices), None)
