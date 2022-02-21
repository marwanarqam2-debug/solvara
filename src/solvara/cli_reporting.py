"""Report, export/import, backup/restore, health, metrics, user commands."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from solvara import access, reporting, transfer
from solvara.cli_common import arg, command_group, entity_handler, list_handler, single_command
from solvara.render import Payload, kv, table
from solvara.store import Store
from solvara.timeutil import parse_instant
from solvara.validate import require_actor


def _site_report(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = reporting.site_performance(
        store,
        site_code=args.site,
        start=parse_instant(args.from_at, "from"),
        end=parse_instant(args.to_at, "to"),
    )
    lines = kv(report, [(key, key) for key in report])
    return {"report": report}, lines, 1 if report["partial"] else 0


def _fleet_report(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = reporting.fleet_performance(
        store, start=parse_instant(args.from_at, "from"), end=parse_instant(args.to_at, "to")
    )
    lines = table(
        list(report["sites"]),
        [
            ("site", "site"),
            ("generation_kwh", "generation kWh"),
            ("capacity_factor", "capacity factor"),
            ("availability", "availability"),
            ("open_faults", "faults"),
            ("partial", "partial"),
        ],
    )
    return {"report": report}, lines, 1 if report["partial"] else 0


def _export(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    result = transfer.write_export(store, Path(args.path))
    return {"export": result}, [f"exported to {result['path']}"], 0


def _import(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    result = transfer.read_import(store, require_actor(args.actor), Path(args.path))
    lines = [
        f"imported {sum(result['imported'].values())} rows," f" {len(result['failures'])} failures"
    ]
    lines += [f"{f['table']} row {f['row']}: {f['error']}" for f in result["failures"]]
    return {"import": result}, lines, 1 if result["partial"] else 0


def _backup(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    result = transfer.backup(store, Path(args.path))
    return {"backup": result}, [f"backup written to {result['path']} ({result['bytes']} bytes)"], 0


def _restore(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    require_actor(args.actor)
    result = transfer.restore(Path(args.path), Path(args.to), force=args.force)
    return {"restore": result}, [f"restored to {result['path']}"], 0


def _health(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    result = transfer.health(store)
    lines = [
        f"status {result['status']} schema {result['schema_version']}"
        f" integrity {result['integrity']}"
    ]
    return {"health": result}, lines, 0 if result["status"] == "ok" else 1


def _metrics(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    result = transfer.metrics(store)
    return {"metrics": result}, kv(result, [(key, key) for key in result]), 0


_user_add = entity_handler(
    "user",
    [],
    lambda a, s, actor: access.add_user(s, actor, code=a.code, name=a.name, role=a.role),
)
_user_list = list_handler(
    "users",
    [("code", "code"), ("name", "name"), ("role", "role"), ("status", "status")],
    lambda a, s: access.list_users(s),
)


def _user_status(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    from solvara.cli_common import status_change

    return status_change(
        "user",
        args.actor,
        lambda actor: access.set_user_status(store, actor, args.code, args.status),
    )


def register(sub: Any) -> None:
    command_group(
        sub,
        "report",
        "performance reports",
        (
            (
                "site",
                "one site performance",
                _site_report,
                (
                    arg("--site", required=True),
                    arg("--from", dest="from_at", required=True),
                    arg("--to", dest="to_at", required=True),
                ),
            ),
            (
                "fleet",
                "all sites performance",
                _fleet_report,
                (
                    arg("--from", dest="from_at", required=True),
                    arg("--to", dest="to_at", required=True),
                ),
            ),
        ),
    )
    single_command(sub, "export", "export all data as JSON", _export, (arg("path"),))
    single_command(sub, "import", "import a JSON export", _import, (arg("path"),))
    single_command(sub, "backup", "back up the database", _backup, (arg("path"),))
    single_command(
        sub,
        "restore",
        "restore a backup",
        _restore,
        (
            arg("path"),
            arg("--to", required=True),
            arg("--force", action="store_true"),
        ),
    )
    single_command(sub, "health", "database health", _health, ())
    single_command(sub, "metrics", "operational metrics", _metrics, ())
    command_group(
        sub,
        "user",
        "user accounts and roles",
        (
            (
                "add",
                "add a user (first must be admin)",
                _user_add,
                (
                    arg("code"),
                    arg("--name", required=True),
                    arg("--role", required=True, choices=access.ROLES),
                ),
            ),
            ("list", "list users", _user_list, ()),
            (
                "status",
                "activate or disable a user",
                _user_status,
                (
                    arg("code"),
                    arg("status", choices=("active", "disabled")),
                ),
            ),
        ),
    )
