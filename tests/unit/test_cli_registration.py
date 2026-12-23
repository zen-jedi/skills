"""Static command discovery must follow the same aliases as the real CLI."""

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
