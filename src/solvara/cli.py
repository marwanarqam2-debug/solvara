"""Thin CLI: parse, call a domain function, format. Exit codes 0/1/2."""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from solvara import __version__
from solvara.errors import SolvaraError
from solvara.render import Payload, emit, emit_error
from solvara.store import Store

Handler = Callable[[argparse.Namespace, Store], tuple[Payload, list[str], int]]

_REGISTRARS: list[Callable[[argparse._SubParsersAction[Any]], None]] = []


def registrar(fn: Callable[[argparse._SubParsersAction[Any]], None]) -> Callable[..., None]:
    _REGISTRARS.append(fn)
    return fn


def _load_registrars() -> None:
    # Imported here so each cli_* module registers its commands on import;
    # the list is the single dispatch table for the whole CLI surface.
    from solvara import cli_assets, cli_core, cli_sites  # noqa: F401


def build_parser() -> argparse.ArgumentParser:
    _load_registrars()
    parser = argparse.ArgumentParser(
        prog="solvara",
        description="Operations CLI for renewable-energy generation fleets.",
    )
    parser.add_argument("--db", default=os.environ.get("SOLVARA_DB", "solvara.db"))
    parser.add_argument("--actor", default=os.environ.get("SOLVARA_ACTOR", ""))
    parser.add_argument("--json", action="store_true", help="emit JSON instead of text")
    parser.add_argument("--version", action="version", version=f"solvara {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    for register in _REGISTRARS:
        register(sub)
    return parser


def leaf_commands(parser: argparse.ArgumentParser) -> list[str]:
    """All leaf command paths, e.g. ``site add``; used by docs guard tests."""
    found: list[str] = []

    def walk(current: argparse.ArgumentParser, prefix: str) -> None:
        for action in current._actions:
            if isinstance(action, argparse._SubParsersAction):
                for name, child in action.choices.items():
                    walk(child, f"{prefix} {name}".strip())
        if prefix and current.get_default("handler") is not None:
            found.append(prefix)

    walk(parser, "")
    return sorted(found)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handler: Handler = args.handler
    try:
        with Store(Path(args.db)) as store:
            store.migrate()
            payload, lines, status = handler(args, store)
    except SolvaraError as exc:
        emit_error(exc.payload(), as_json=bool(args.json))
        return exc.exit_status
    except sqlite3.Error as exc:
        emit_error(
            {"error": "database_error", "message": str(exc)}, as_json=bool(args.json)
        )
        return 2
    emit(payload, lines, as_json=bool(args.json))
    return status


if __name__ == "__main__":
    sys.exit(main())
