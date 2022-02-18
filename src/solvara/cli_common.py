"""Shared CLI handler shapes so each cli_* module stays a thin wiring layer."""

from __future__ import annotations

from collections.abc import Callable

from solvara.render import Payload, kv, table
from solvara.validate import require_actor

Columns = list[tuple[str, str]]


def listing(key: str, rows: list[Payload], columns: Columns) -> tuple[Payload, list[str], int]:
    return {key: rows, "count": len(rows)}, table(rows, columns), 0


def showing(key: str, row: Payload, keys: Columns) -> tuple[Payload, list[str], int]:
    return {key: row}, kv(row, keys), 0


def status_change(
    key: str,
    actor: str,
    change: Callable[[str], Payload],
) -> tuple[Payload, list[str], int]:
    row = change(require_actor(actor))
    return {key: row}, [f"{row['code']} is now {row['status']}"], 0


# Declarative command registration: each cli_* module declares its surface
# as data (name, help, handler, argument specs) instead of repeating
# argparse boilerplate. Argument spec: (flags, kwargs) passed to
# add_argument; a bare string is a positional with no options.
ArgSpec = tuple[tuple[str, ...], dict[str, object]]
CommandSpec = tuple[str, str, object, tuple[ArgSpec, ...]]


def arg(*flags: str, **kwargs: object) -> ArgSpec:
    return (flags, kwargs)


def command_group(
    sub: object, name: str, help_text: str, commands: tuple[CommandSpec, ...]
) -> None:
    group = sub.add_parser(name, help=help_text)  # type: ignore[attr-defined]
    actions = group.add_subparsers(dest=f"{name}_action", required=True)
    for command_name, command_help, handler, specs in commands:
        parser = actions.add_parser(command_name, help=command_help)
        for flags, kwargs in specs:
            parser.add_argument(*flags, **kwargs)  # type: ignore[arg-type]
        parser.set_defaults(handler=handler)


def single_command(
    sub: object, name: str, help_text: str, handler: object, specs: tuple[ArgSpec, ...]
) -> None:
    parser = sub.add_parser(name, help=help_text)  # type: ignore[attr-defined]
    for flags, kwargs in specs:
        parser.add_argument(*flags, **kwargs)  # type: ignore[arg-type]
    parser.set_defaults(handler=handler)


# Handler factories: the recurring add/list/message handler shapes are
# declared once here; cli_* modules supply only the domain call.
Build = Callable[..., Payload]
HandlerFn = Callable[..., tuple[Payload, list[str], int]]


def entity_handler(key: str, keys: Columns, build: Build) -> HandlerFn:
    def handler(args: object, store: object) -> tuple[Payload, list[str], int]:
        item = build(args, store, require_actor(args.actor))  # type: ignore[attr-defined]
        return {key: item}, kv(item, keys or all_keys(item)), 0

    return handler


def list_handler(key: str, columns: Columns, build: Build) -> HandlerFn:
    def handler(args: object, store: object) -> tuple[Payload, list[str], int]:
        return listing(key, build(args, store), columns)  # type: ignore[arg-type]

    return handler


def message_handler(key: str, build: Build, message: Callable[[Payload], str]) -> HandlerFn:
    def handler(args: object, store: object) -> tuple[Payload, list[str], int]:
        item = build(args, store, require_actor(args.actor))  # type: ignore[attr-defined]
        return {key: item}, [message(item)], 0

    return handler


def all_keys(item: Payload) -> Columns:
    return [(key, key) for key in item]
