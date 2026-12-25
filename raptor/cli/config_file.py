"""The command line's settings file: defaults for the options of `raptor`.

A TOML file, by default `$XDG_CONFIG_HOME/swallowtail/config.toml`. A table
is named after a command and gives that command's options by their long name;
`[defaults]` gives an option for every command that has it::

    [defaults]
    jobs = 4

    [run]
    runs = 200

    [mcp]
    port = 8765

The command line wins over the environment (`RAPTOR_SEED`,
`RAPTOR_WORKSPACE`), which wins over the file. An option that writes to a
model cannot be set here: a forgotten line would change files.
"""
from __future__ import annotations

import argparse
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from raptor.cli.exitcodes import USAGE, CliError

#: Environment variable -> the option it gives a default for.
ENVIRONMENT = {"RAPTOR_SEED": "seed", "RAPTOR_WORKSPACE": "workspace"}

#: Options that choose what is written, changed or asked for: never a default.
NOT_SETTABLE = frozenset({
    "help", "version", "config", "no-config", "in-place", "apply", "force",
    "output", "save", "save-model", "set", "set-file", "ignore", "restore",
    "delete", "find", "replace", "backup"})

DEFAULTS = "defaults"


def config_path() -> Path:
    """The settings file: `RAPTOR_CONFIG`, else the user's own."""
    named = os.environ.get("RAPTOR_CONFIG")
    if named:
        return Path(named).expanduser()
    base = os.environ.get("XDG_CONFIG_HOME") or "~/.config"
    from raptor.core.former_name import app_folder
    return app_folder(Path(base).expanduser()) / "config.toml"


def read(path: str | None = None) -> tuple[Path, dict[str, dict[str, Any]]]:
    """The settings file's tables; `{}` when the user has none. A file that
    was named (`--config`, `RAPTOR_CONFIG`) must exist."""
    import tomllib
    file = Path(path).expanduser() if path else config_path()
    if not file.is_file():
        if path or os.environ.get("RAPTOR_CONFIG"):
            raise CliError(f"no such settings file: {file}", USAGE)
        return file, {}
    try:
        with file.open("rb") as handle:
            data = tomllib.load(handle)
    except (OSError, ValueError) as exc:      # TOMLDecodeError, UnicodeError
        raise CliError(f"cannot read the settings file {file}: {exc}",
                       USAGE) from exc
    for name, table in data.items():
        if not isinstance(table, dict):
            raise CliError(
                f"{file}: {name!r} must be inside a table, such as [run]",
                USAGE)
    return file, data


def _options(parser: argparse.ArgumentParser) -> dict[str, argparse.Action]:
    """{long name without dashes: action} for one parser."""
    return {option[2:]: action
            for action in parser._actions                    # noqa: SLF001
            for option in action.option_strings if option.startswith("--")}


def _subcommands(parser: argparse.ArgumentParser
                 ) -> dict[str, argparse.ArgumentParser]:
    for action in parser._actions:                           # noqa: SLF001
        if isinstance(action, argparse._SubParsersAction):   # noqa: SLF001
            return dict(action.choices)
    return {}


def _family(parser: argparse.ArgumentParser
            ) -> Iterator[argparse.ArgumentParser]:
    """A command's parser and those of its actions (`optimise spares`)."""
    yield parser
    for child in _subcommands(parser).values():
        yield from _family(child)


def _text(value: Any) -> str:
    return ",".join(str(v) for v in value) if isinstance(value, list) else str(value)


def _set_default(parser: argparse.ArgumentParser, name: str, value: Any,
                 where: str) -> bool:
    """Make `value` the default of option `name`; False when there is none."""
    action = _options(parser).get(name)
    if action is None:
        return False
    if action.nargs == 0:                       # a switch: --strict
        if not isinstance(value, bool):
            raise CliError(f"{where}: {name} must be true or false", USAGE)
        if value:
            parser.set_defaults(**{action.dest: action.const})
        return True
    if isinstance(action, argparse._AppendAction):           # noqa: SLF001
        values = value if isinstance(value, list) else [value]
        parser.set_defaults(**{action.dest: [str(v) for v in values]})
        return True
    # Checked now, so a wrong value names the file and not only the option.
    try:
        checked = parser._get_value(action, _text(value))    # noqa: SLF001
        parser._check_value(action, checked)                 # noqa: SLF001
    except argparse.ArgumentError as exc:
        raise CliError(f"{where}: {name}: {exc.message}", USAGE) from exc
    parser.set_defaults(**{action.dest: checked})
    return True


def _refuse_unsettable(name: str, where: str) -> None:
    if name in NOT_SETTABLE:
        raise CliError(f"{where}: {name} cannot be set here; give it on the "
                       "command line", USAGE)


def apply(parser: argparse.ArgumentParser, command: str | None,
          path: str | None = None) -> list[str]:
    """Give `command`'s parser its defaults from the settings file and the
    environment. Returns options to put before the user's own for `mcp`,
    whose options belong to the server and are not known to this parser."""
    commands = _subcommands(parser)
    file, data = read(path)
    for table in data:
        if table != DEFAULTS and table not in commands:
            raise CliError(f"{file}: there is no command {table!r} for the "
                           f"table [{table}]", USAGE)
    chosen = commands.get(command or "")
    if chosen is None:
        return []
    family = list(_family(chosen))
    _apply_defaults(data.get(DEFAULTS, {}), family, commands, file)
    for variable, name in ENVIRONMENT.items():
        value = os.environ.get(variable)
        if value:
            for p in family:
                _set_default(p, name, value, variable)
    own = data.get(command or "", {})
    if command == "mcp":
        return _as_arguments(own, f"{file} [mcp]")
    _apply_own(own, family, f"{file} [{command}]", str(command))
    return []


def _apply_defaults(table: dict[str, Any],
                    family: list[argparse.ArgumentParser],
                    commands: dict[str, argparse.ArgumentParser],
                    file: Path) -> None:
    """`[defaults]`: only for the commands that have the option, but an
    option that no command has is a spelling mistake."""
    for name, value in table.items():
        where = f"{file} [{DEFAULTS}]"
        _refuse_unsettable(name, where)
        known = [_set_default(p, name, value, where) for p in family]
        if not any(known) and not any(
                name in _options(p) for c in commands.values()
                for p in _family(c)):
            raise CliError(f"{where}: no command has an option --{name}",
                           USAGE)


def _apply_own(table: dict[str, Any], family: list[argparse.ArgumentParser],
               where: str, command: str) -> None:
    """The command's own table."""
    for name, value in table.items():
        _refuse_unsettable(name, where)
        # the environment wins over the file
        if any(os.environ.get(v) and n == name for v, n in ENVIRONMENT.items()):
            continue
        if not any([_set_default(p, name, value, where) for p in family]):
            raise CliError(f"{where}: raptor {command} has no option "
                           f"--{name}", USAGE)


def _as_arguments(table: dict[str, Any], where: str) -> list[str]:
    out: list[str] = []
    for name, value in table.items():
        _refuse_unsettable(name, where)
        if isinstance(value, bool):
            out += [f"--{name}"] if value else []
        else:
            out += [f"--{name}", _text(value)]
    return out
