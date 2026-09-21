"""Core commands: init, status, audit listing and audit summary."""

from __future__ import annotations

import argparse
from typing import Any

from solvara import __version__, audit_summary
from solvara.render import Payload, table
from solvara.store import Store
from solvara.units import format_bp


def _init(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    payload: Payload = {
        "database": str(store.path),
        "schema_version": store.schema_version(),
        "version": __version__,
    }
    return payload, [f"database ready at {store.path} (schema {store.schema_version()})"], 0


def _status(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    counts = {name: store.count_rows(name) for name in store.table_names()}
    payload: Payload = {
        "version": __version__,
        "schema_version": store.schema_version(),
        "counts": counts,
    }
    lines = [f"solvara {__version__} schema {store.schema_version()}"]
    lines += [f"{name}: {count}" for name, count in counts.items()]
    return payload, lines, 0


def _audit(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    rows = store.fetch_all(
        "SELECT * FROM audit_log"
        " WHERE (? IS NULL OR entity = ?)"
        " AND (? IS NULL OR entity_code = ?)"
        " ORDER BY id DESC LIMIT ?",
        (args.entity, args.entity, args.code, args.code, args.limit),
    )
    entries = [dict(row) for row in reversed(rows)]
    lines = table(
        entries,
        [
            "id",
            "at",
            "actor",
            "action",
            "entity",
            ("entity_code", "code"),
            "detail",
        ],
    )
    return {"audit": entries, "count": len(entries)}, lines, 0


def _summary_lines(report: Payload) -> list[str]:
    scope = ""
    if report["entity"] is not None:
        scope += f" entity={report['entity']}"
    if report["code"] is not None:
        scope += f" code={report['code']}"
    lines = [
        f"audit summary {report['from']}..{report['to']}{scope}:"
        f" {report['total']} entries, {report['distinct_actors']} actors,"
        f" {report['distinct_actions']} actions,"
        f" {report['distinct_entities']} entities"
        f" ({report['distinct_entity_codes']} codes),"
        f" {report['active_days']} active days"
    ]
    if report["total"]:
        busiest = report["busiest_day"]
        lines.append(
            f"first {report['first_at']} last {report['last_at']};"
            f" busiest day {busiest['day']}: {busiest['count']} entries"
        )
    else:
        lines.append("no audit entries in window")
    for dimension in ("by_actor", "by_action", "by_entity"):
        lines.append(dimension.replace("_", " "))
        rows = [{**item, "share": format_bp(item["share_bp"])} for item in report[dimension]]
        lines += table(rows, ["name", "count", "share"])
    lines.append("by day")
    day_rows = [{**item, "share": format_bp(item["share_bp"])} for item in report["by_day"]]
    lines += table(day_rows, ["day", "count", "share"])
    watch = report["watch"]
    if watch["actors"] or watch["actions"]:
        rules = [f"actor {item['name']}: {item['count']}" for item in watch["by_actor"]]
        rules += [f"action {item['name']}: {item['count']}" for item in watch["by_action"]]
        verdict = "WATCH TRIPPED" if watch["tripped"] else "watch clear"
        lines.append(f"{verdict}: {watch['matched']} matching entries ({'; '.join(rules)})")
    return lines


def _audit_summary(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = audit_summary.summarize(
        store,
        from_at=args.from_at,
        to_at=args.to_at,
        days=args.days,
        as_of=args.as_of,
        entity=args.entity,
        code=args.code,
        watch_actors=args.watch_actor,
        watch_actions=args.watch_action,
    )
    # Exit 1 only when a watch rule trips, so a cron wrapper can
    # alert on the summary alone; an empty window is a clean answer.
    return {"audit_summary": report}, _summary_lines(report), 1 if report["watch"]["tripped"] else 0


def register(sub: Any) -> None:
    init = sub.add_parser("init", help="create or migrate the database")
    init.set_defaults(handler=_init)
    status = sub.add_parser("status", help="version, schema and row counts")
    status.set_defaults(handler=_status)
    # Bare `audit` keeps listing entries (its original surface); the
    # optional subcommand adds the rollup beside it. Filters for the
    # summary go after `summary`, like every other command group.
    audit = sub.add_parser("audit", help="show the audit trail")
    audit.add_argument("--entity")
    audit.add_argument("--code")
    audit.add_argument("--limit", type=int, default=50)
    audit.set_defaults(handler=_audit)
    actions = audit.add_subparsers(dest="audit_action")
    summary = actions.add_parser(
        "summary",
        help="audit counts by actor/action/entity/day (exit 1 if a watch trips)",
    )
    summary.add_argument("--from", dest="from_at", help="window start instant (with --to)")
    summary.add_argument("--to", dest="to_at", help="window end instant, exclusive (with --from)")
    summary.add_argument(
        "--days",
        type=int,
        help=f"calendar days ending on --as-of, 1..{audit_summary.MAX_DAYS}"
        f" (default {audit_summary.DEFAULT_DAYS})",
    )
    summary.add_argument(
        "--as-of", help="last day of the --days window YYYY-MM-DD (default today UTC)"
    )
    summary.add_argument("--entity", help="only this entity, as in the audit listing")
    summary.add_argument("--code", help="only this entity code, as in the audit listing")
    summary.add_argument(
        "--watch-actor",
        action="append",
        metavar="ACTOR",
        help="exit 1 if this actor appears in the window (repeatable)",
    )
    summary.add_argument(
        "--watch-action",
        action="append",
        metavar="ACTION",
        help="exit 1 if this action appears in the window (repeatable)",
    )
    summary.set_defaults(handler=_audit_summary)
