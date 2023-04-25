"""Shared CLI handler shapes so each cli_* module stays a thin wiring layer."""

from __future__ import annotations

import argparse
from collections.abc import Callable
from datetime import datetime
from typing import Any, Protocol

from solvara.render import Column, Payload, kv, table
from solvara.store import Store
from solvara.timeutil import parse_instant
from solvara.validate import require_actor

Columns = list[Column]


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
ArgSpec = tuple[tuple[str, ...], dict[str, Any]]
HandlerFn = Callable[[argparse.Namespace, Store], tuple[Payload, list[str], int]]
CommandSpec = tuple[str, str, HandlerFn, tuple[ArgSpec, ...]]


class SubParsers(Protocol):
    """The slice of argparse's subparsers action registrars actually use."""

    def add_parser(self, name: str, *, help: str | None = None) -> argparse.ArgumentParser: ...


def arg(*flags: str, **kwargs: Any) -> ArgSpec:
    return (flags, kwargs)


# Argument specs shared by several command groups, declared once.
CODE_ARG = arg("code")
SITE_ARG = arg("--site", required=True)
PART_ARG = arg("--part", required=True)
WORK_ORDER_ARG = arg("--work-order", required=True)
QUANTITY_ARG = arg("--quantity", type=int, required=True)
NOTE_ARG = arg("--note")
AS_OF_ARG = arg("--as-of", required=True)
WITHIN_DAYS_ARG = arg("--within-days", type=int, default=90)
STARTS_ARG = arg("--starts-at", required=True)
ENDS_ARG = arg("--ends-at", required=True)
FROM_ARG = arg("--from", dest="from_at", required=True)
REQUIRED = {"required": True}
TO_ARG = arg("--to", dest="to_at", required=True)


def cmd(name: str, help_text: str, handler: HandlerFn, *specs: ArgSpec) -> CommandSpec:
    """One declarative command spec without tuple-nesting ceremony."""
    return (name, help_text, handler, specs)


def command_group(
    sub: SubParsers, name: str, help_text: str, commands: tuple[CommandSpec, ...]
) -> None:
    group = sub.add_parser(name, help=help_text)
    actions = group.add_subparsers(dest=f"{name}_action", required=True)
    for command_name, command_help, handler, specs in commands:
        parser = actions.add_parser(command_name, help=command_help)
        for flags, kwargs in specs:
            parser.add_argument(*flags, **kwargs)
        parser.set_defaults(handler=handler)


def single_command(
    sub: SubParsers, name: str, help_text: str, handler: HandlerFn, specs: tuple[ArgSpec, ...]
) -> None:
    parser = sub.add_parser(name, help=help_text)
    for flags, kwargs in specs:
        parser.add_argument(*flags, **kwargs)
    parser.set_defaults(handler=handler)


# Handler factories: the recurring add/list/message handler shapes are
# declared once here; cli_* modules supply only the domain call. Every
# factory is built by _handler_factory from a result function taking
# the factory arguments plus (args, store), so the handler closure
# itself exists exactly once.
Build = Callable[[argparse.Namespace, Store, str], Payload]
BuildList = Callable[[argparse.Namespace, Store], list[Payload]]
BuildOne = Callable[[argparse.Namespace, Store], Payload]
Getter = Callable[[Store, str], Payload]
Setter = Callable[[Store, str, str, str], Payload]
WindowBuild = Callable[[argparse.Namespace, Store, datetime, datetime], Payload]
HandlerResult = tuple[Payload, list[str], int]


def _make_handler(
    run: Callable[[argparse.Namespace, Store], HandlerResult],
) -> HandlerFn:
    def handler(args: argparse.Namespace, store: Store) -> HandlerResult:
        return run(args, store)

    return handler


def _handler_factory(
    result: Callable[..., HandlerResult],
) -> Callable[..., HandlerFn]:
    def factory(*factory_args: Any) -> HandlerFn:
        return _make_handler(lambda args, store: result(*factory_args, args, store))

    return factory


def all_keys(item: Payload) -> Columns:
    return [(key, key) for key in item]


def _actor_item(build: Build, args: argparse.Namespace, store: Store) -> Payload:
    return build(args, store, require_actor(str(args.actor)))


def _one_result(key: str, keys: Columns, produce: Callable[[], Payload]) -> HandlerResult:
    """Show one produced record; all columns when ``keys`` is empty."""
    item = produce()
    return showing(key, item, keys or all_keys(item))


def _list_result(
    key: str, columns: Columns, build: BuildList, args: argparse.Namespace, store: Store
) -> HandlerResult:
    return listing(key, build(args, store), columns)


def _message_result(
    key: str,
    build: Build,
    message: Callable[[Payload], str],
    args: argparse.Namespace,
    store: Store,
) -> HandlerResult:
    item = _actor_item(build, args, store)
    return {key: item}, [message(item)], 0


def _show_result(
    key: str, keys: Columns, get: Getter, args: argparse.Namespace, store: Store
) -> HandlerResult:
    return showing(key, get(store, str(args.code)), keys)


def _status_result(
    key: str, set_status: Setter, args: argparse.Namespace, store: Store
) -> HandlerResult:
    return status_change(
        key,
        str(args.actor),
        lambda actor: set_status(store, actor, str(args.code), str(args.status)),
    )


def _build_window(build: WindowBuild, args: argparse.Namespace, store: Store) -> Payload:
    """Run one --from/--to window build with parsed bounds."""
    return build(
        args,
        store,
        parse_instant(str(args.from_at), "from"),
        parse_instant(str(args.to_at), "to"),
    )


def _window_result(
    build: WindowBuild, negative_key: str, args: argparse.Namespace, store: Store
) -> HandlerResult:
    """Report over a --from/--to window; exit 1 when ``negative_key`` is set."""
    report = _build_window(build, args, store)
    return {"report": report}, kv(report, all_keys(report)), 1 if report[negative_key] else 0


def _status_note_result(
    key: str,
    set_status: Callable[..., Payload],
    note_attr: str,
    note_kwarg: str,
    args: argparse.Namespace,
    store: Store,
) -> HandlerResult:
    """Status change carrying one optional text argument (note/resolution)."""
    return status_change(
        key,
        str(args.actor),
        lambda actor: set_status(
            store,
            actor,
            str(args.code),
            str(args.status),
            **{note_kwarg: getattr(args, note_attr) or ""},
        ),
    )


def _path_result(
    key: str,
    build: BuildOne,
    message: Callable[[Payload], str],
    args: argparse.Namespace,
    store: Store,
) -> HandlerResult:
    result = build(args, store)
    return {key: result}, [message(result)], 0


def _report_bad_news(report: Payload, negative: Callable[[Payload], bool] | str | None) -> bool:
    if callable(negative):
        return negative(report)
    return bool(report.get(negative)) if negative else False


def _report_lines(key: str, report: Payload) -> list[str]:
    if "as_of" not in report:
        return kv(report, all_keys(report))
    headlines = [
        f"{name}: {report[name]}"
        for name, value in report.items()
        if (name.endswith(("_count", "_cents", "_bp")) and isinstance(value, int)) or value is True
    ]
    headlines += [
        f"{name}: {', '.join(str(item) for item in report[name])}"
        for name in report
        if name.endswith("_categories") and isinstance(report[name], list)
    ]
    return [f"{key} as of {report['as_of']}", *headlines]


def _report_result(
    key: str,
    build: BuildOne,
    render_lines: Callable[[Payload], list[str]],
    negative: Callable[[Payload], bool] | str | None,
    args: argparse.Namespace,
    store: Store,
) -> HandlerResult:
    """Report payload with rendered lines; exit 1 on bad news.

    ``negative`` is either a predicate over the report or the name of
    a truthy report field (overdue money, lapsed consent, stale
    claims, overspend).
    """
    report = build(args, store)
    status = 1 if _report_bad_news(report, negative) else 0
    return {key: report}, render_lines(report), status


entity_handler: Callable[[str, Columns, Build], HandlerFn] = _handler_factory(
    lambda key, keys, build, a, s: _one_result(key, keys, lambda: _actor_item(build, a, s))
)
list_handler: Callable[[str, Columns, BuildList], HandlerFn] = _handler_factory(_list_result)
message_handler: Callable[[str, Build, Callable[[Payload], str]], HandlerFn] = _handler_factory(
    _message_result
)
show_handler: Callable[[str, Columns, Getter], HandlerFn] = _handler_factory(_show_result)
status_handler: Callable[[str, Setter], HandlerFn] = _handler_factory(_status_result)
window_report_handler: Callable[[WindowBuild, str], HandlerFn] = _handler_factory(_window_result)
status_note_handler: Callable[[str, Callable[..., Payload], str, str], HandlerFn] = (
    _handler_factory(_status_note_result)
)
path_handler: Callable[[str, BuildOne, Callable[[Payload], str]], HandlerFn] = _handler_factory(
    _path_result
)
# Reads never mutate and do not require an actor.
read_handler: Callable[[str, Columns, BuildOne], HandlerFn] = _handler_factory(
    lambda key, keys, build, a, s: _one_result(key, keys, lambda: build(a, s))
)


def lines_handler(
    key: str,
    build: BuildOne,
    render_lines: Callable[[Payload], list[str]],
    negative: Callable[[Payload], bool] | str | None = None,
) -> HandlerFn:
    return _make_handler(
        lambda args, store: _report_result(key, build, render_lines, negative, args, store)
    )


class _ReportHandlerFactory(Protocol):
    def __call__(
        self,
        key: str,
        build: BuildOne,
        negative: Callable[[Payload], bool] | str | None = None,
    ) -> HandlerFn: ...


def window_lines_handler(
    key: str,
    build: WindowBuild,
    render_lines: Callable[[Payload], list[str]],
    negative: Callable[[Payload], bool] | str | None = None,
) -> HandlerFn:
    """Window report with caller-rendered lines: ``lines_handler`` over
    a --from/--to window, so report commands declare only the domain
    call and its text shape instead of repeating the parse/return
    scaffolding around them."""

    def handler(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
        report = _build_window(build, args, store)
        status = 1 if _report_bad_news(report, negative) else 0
        return {key: report}, render_lines(report), status

    return handler


# Report handler rendering headline counts / key-value pairs by default.
report_handler: _ReportHandlerFactory = lambda key, build, negative=None: lines_handler(  # noqa: E731
    key, build, lambda report: _report_lines(key, report), negative
)
