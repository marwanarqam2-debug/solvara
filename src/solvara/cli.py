"""Thin CLI: parse, call a domain function, format. Exit codes 0/1/2."""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from solvara import (
    __version__,
    cli_alarms,
    cli_ancillary,
    cli_assets,
    cli_battery,
    cli_budget,
    cli_contractors,
    cli_contracts,
    cli_core,
    cli_costing,
    cli_crew,
    cli_decommissioning,
    cli_documents,
    cli_forecasting,
    cli_grid,
    cli_guarantee,
    cli_indexation,
    cli_insurance,
    cli_lease,
    cli_maintenance,
    cli_market,
    cli_metering,
    cli_parts,
    cli_performance,
    cli_planning,
    cli_portfolio,
    cli_procurement,
    cli_reporting,
    cli_safety_access,
    cli_settlements,
    cli_site_permits,
    cli_sites,
    cli_telemetry,
    cli_topology,
    cli_training,
    cli_warranty_env,
    cli_weather,
)
from solvara.access import authorize
from solvara.errors import SolvaraError
from solvara.observability import configure_logging, log_command
from solvara.render import Payload, emit, emit_error
from solvara.store import Store

Handler = Callable[[argparse.Namespace, Store], tuple[Payload, list[str], int]]
Registrar = Callable[[Any], None]

REGISTRARS: tuple[Registrar, ...] = (
    cli_core.register,
    cli_contracts.register,
    cli_sites.register,
    cli_assets.register,
    cli_battery.register,
    cli_metering.register,
    cli_settlements.register,
    cli_maintenance.register,
    cli_crew.register,
    cli_parts.register,
    cli_decommissioning.register,
    cli_forecasting.register,
    cli_grid.register,
    cli_reporting.register,
    cli_telemetry.register,
    cli_indexation.register,
    cli_planning.register,
    cli_safety_access.register,
    cli_warranty_env.register,
    cli_alarms.register,
    cli_lease.register,
    cli_site_permits.register,
    cli_insurance.register,
    cli_costing.register,
    cli_contractors.register,
    cli_budget.register,
    cli_topology.register,
    cli_guarantee.register,
    cli_procurement.register,
    cli_documents.register,
    cli_training.register,
    cli_portfolio.register,
    cli_weather.register,
    cli_performance.register,
    cli_market.register,
    cli_ancillary.register,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="solvara",
        description="Operations CLI for renewable-energy generation fleets.",
    )
    parser.add_argument("--db", default=os.environ.get("SOLVARA_DB", "solvara.db"))
    parser.add_argument("--actor", default=os.environ.get("SOLVARA_ACTOR", ""))
    parser.add_argument("--json", action="store_true", help="emit JSON instead of text")
    parser.add_argument("--version", action="version", version=f"solvara {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    for register in REGISTRARS:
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


# Leaf commands that mutate state; everything else is a read. User
# management additionally requires an admin once users exist.
MUTATING = frozenset(
    {
        "site add",
        "site status",
        "asset add",
        "asset status",
        "battery plan",
        "battery complete",
        "battery cancel",
        "forecast add",
        "contract add",
        "contract status",
        "billing generate",
        "billing invoice",
        "billing pay",
        "billing void",
        "decommission start",
        "decommission step",
        "decommission approve",
        "decommission cancel",
        "meter add",
        "meter retire",
        "reading add",
        "tariff add",
        "curtailment add",
        "curtailment cancel",
        "agreement add",
        "agreement status",
        "schedule add",
        "instruction issue",
        "instruction ack",
        "instruction comply",
        "instruction verify",
        "instruction reject",
        "instruction cancel",
        "channel add",
        "channel retire",
        "sample add",
        "index add",
        "index value-add",
        "clause add",
        "clause end",
        "dispute raise",
        "dispute review",
        "dispute accept",
        "dispute reject",
        "dispute resolve",
        "adjustment add",
        "adjustment approve",
        "adjustment reject",
        "adjustment apply",
        "plan add",
        "plan status",
        "plan generate",
        "plan skip",
        "incident report",
        "incident investigate",
        "incident root-cause",
        "incident close",
        "action add",
        "action complete",
        "action verify",
        "action cancel",
        "access request",
        "access approve",
        "access deny",
        "access cancel",
        "access check-in",
        "access check-out",
        "warranty add",
        "warranty void",
        "claim add",
        "claim submit",
        "claim approve",
        "claim reject",
        "claim settle",
        "claim withdraw",
        "environment factor-add",
        "alarm-rule add",
        "alarm-rule disable",
        "alarm-rule enable",
        "alarm-rule retire",
        "alarm raise",
        "alarm ack",
        "alarm shelve",
        "alarm unshelve",
        "alarm clear",
        "alarm evaluate",
        "alarm-report escalations",
        "lease add",
        "lease status",
        "lease schedule",
        "lease renew",
        "lease pay",
        "lease waive",
        "sitepermit add",
        "sitepermit status",
        "policy add",
        "policy status",
        "insclaim add",
        "insclaim submit",
        "insclaim approve",
        "insclaim reject",
        "insclaim settle",
        "insclaim withdraw",
        "bulk-import",
        "settlement create",
        "settlement finalize",
        "settlement void",
        "work add",
        "work status",
        "permit request",
        "permit issue",
        "permit activate",
        "permit release",
        "permit cancel",
        "inspection add",
        "fault add",
        "fault status",
        "outage add",
        "outage close",
        "crew add",
        "crew status",
        "cert add",
        "shift add",
        "shift cancel",
        "part add",
        "part consume",
        "part receive",
        "part return",
        "part adjust",
        "part reorder",
        "contractor add",
        "contractor status",
        "contractor update",
        "assignment add",
        "assignment status",
        "cost add",
        "cost actualize",
        "cost approve",
        "cost void",
        "budget add",
        "budget allocate",
        "budget phase",
        "budget approve",
        "budget lock",
        "topology link",
        "topology unlink",
        "guarantee add",
        "guarantee activate",
        "guarantee measure",
        "guarantee settle",
        "guarantee void",
        "supplier add",
        "supplier status",
        "supplier catalog-add",
        "supplier catalog-remove",
        "purchase add",
        "purchase line-add",
        "purchase line-remove",
        "purchase approve",
        "purchase place",
        "purchase cancel",
        "receipt record",
        "receipt void",
        "document add",
        "document approve",
        "document withdraw",
        "training course-add",
        "training course-status",
        "training record-add",
        "competency requirement-add",
        "competency requirement-status",
        "market price-add",
        "ancillary add",
        "ancillary status",
        "enrollment add",
        "enrollment status",
        "serviceevent add",
        "serviceevent deliver",
        "serviceevent fail",
        "serviceevent verify",
        "trade add",
        "trade close",
        "trade settle",
        "ppa add",
        "ppa settle",
        "ppa finalize",
        "ppa void",
        "pack add",
        "pack generate",
        "pack approve",
        "weather station-add",
        "weather station-status",
        "weather observe",
        "weather flag-suspects",
        "user add",
        "user status",
        "import",
        "restore",
    }
)
ADMIN_ONLY = frozenset({"user add", "user status", "import", "restore"})


def command_path(args: argparse.Namespace) -> str:
    action = getattr(args, f"{args.command}_action", None)
    return f"{args.command} {action}" if action else str(args.command)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handler: Handler = args.handler
    started = time.monotonic()
    configure_logging()
    try:
        with Store(Path(args.db)) as store:
            store.migrate()
            path = command_path(args)
            authorize(
                store,
                str(args.actor or ""),
                mutating=path in MUTATING,
                admin_only=path in ADMIN_ONLY,
            )
            payload, lines, status = handler(args, store)
    except SolvaraError as exc:
        log_command(
            command_path(args),
            str(args.actor or ""),
            exc.exit_status,
            started,
            error_code=exc.code,
        )
        emit_error(exc.payload(), as_json=bool(args.json))
        return exc.exit_status
    except sqlite3.Error as exc:
        log_command(
            command_path(args),
            str(args.actor or ""),
            2,
            started,
            error_code="database_error",
        )
        emit_error({"error": "database_error", "message": str(exc)}, as_json=bool(args.json))
        return 2
    log_command(command_path(args), str(args.actor or ""), status, started)
    emit(payload, lines, as_json=bool(args.json))
    return status


if __name__ == "__main__":
    sys.exit(main())
