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
    cli_agri,
    cli_alarms,
    cli_ancillary,
    cli_asset_life,
    cli_assets,
    cli_battery,
    cli_blackstart,
    cli_budget,
    cli_carbon,
    cli_community_solar,
    cli_complaints,
    cli_contractors,
    cli_contracts,
    cli_core,
    cli_costing,
    cli_crew,
    cli_csp,
    cli_cyber,
    cli_decommissioning,
    cli_documents,
    cli_ev,
    cli_ev_network,
    cli_flexibility,
    cli_flicker,
    cli_forecasting,
    cli_geothermal,
    cli_grid,
    cli_guarantee,
    cli_hydrogen,
    cli_indexation,
    cli_insurance,
    cli_land,
    cli_ldes,
    cli_lease,
    cli_maintenance,
    cli_marine,
    cli_market,
    cli_metering,
    cli_noise,
    cli_parts,
    cli_performance,
    cli_planning,
    cli_portfolio,
    cli_procurement,
    cli_recycling,
    cli_recycling_ops,
    cli_reporting,
    cli_resilience,
    cli_restoration,
    cli_safety_access,
    cli_settlements,
    cli_site_permits,
    cli_sites,
    cli_soiling,
    cli_telemetry,
    cli_tidal,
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
    cli_asset_life.register,
    cli_carbon.register,
    cli_cyber.register,
    cli_hydrogen.register,
    cli_land.register,
    cli_ev.register,
    cli_ev_network.register,
    cli_recycling.register,
    cli_recycling_ops.register,
    cli_noise.register,
    cli_flicker.register,
    cli_complaints.register,
    cli_blackstart.register,
    cli_resilience.register,
    cli_restoration.register,
    cli_flexibility.register,
    cli_ldes.register,
    cli_agri.register,
    cli_marine.register,
    cli_geothermal.register,
    cli_soiling.register,
    cli_tidal.register,
    cli_csp.register,
    cli_community_solar.register,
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


_PARSER: argparse.ArgumentParser | None = None


def _cached_parser() -> argparse.ArgumentParser:
    """The process-wide parser, built once.

    Registering 400+ leaves costs far more than running one command,
    and the declaration never changes within a process, so ``main``
    reuses one parser instead of rebuilding it per invocation. The
    ``--db``/``--actor`` environment defaults are read on first use.
    """
    global _PARSER
    if _PARSER is None:
        _PARSER = build_parser()
    return _PARSER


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
# Declared by command group so a new leaf is added beside its kin.
_MUTATING_BY_GROUP: dict[str, tuple[str, ...]] = {
    "site": ("add", "status"),
    "asset": ("add", "status"),
    "battery": ("plan", "complete", "cancel"),
    "forecast": ("add",),
    "contract": ("add", "status"),
    "billing": ("generate", "invoice", "pay", "void"),
    "decommission": ("start", "step", "approve", "cancel"),
    "meter": ("add", "retire"),
    "reading": ("add",),
    "tariff": ("add",),
    "curtailment": ("add", "cancel"),
    "agreement": ("add", "status"),
    "schedule": ("add",),
    "instruction": ("issue", "ack", "comply", "verify", "reject", "cancel"),
    "channel": ("add", "retire"),
    "sample": ("add",),
    "index": ("add", "value-add"),
    "clause": ("add", "end"),
    "dispute": ("raise", "review", "accept", "reject", "resolve"),
    "adjustment": ("add", "approve", "reject", "apply"),
    "plan": ("add", "status", "generate", "skip"),
    "incident": ("report", "investigate", "root-cause", "close"),
    "action": ("add", "complete", "verify", "cancel"),
    "access": ("request", "approve", "deny", "cancel", "check-in", "check-out"),
    "warranty": ("add", "void"),
    "claim": ("add", "submit", "approve", "reject", "settle", "withdraw"),
    "environment": ("factor-add",),
    "alarm-rule": ("add", "disable", "enable", "retire"),
    "alarm": ("raise", "ack", "shelve", "unshelve", "clear", "evaluate"),
    "alarm-report": ("escalations",),
    "lease": ("add", "status", "schedule", "renew", "pay", "waive"),
    "sitepermit": ("add", "status"),
    "policy": ("add", "status"),
    "insclaim": ("add", "submit", "approve", "reject", "settle", "withdraw"),
    "bulk-import": ("",),
    "settlement": ("create", "finalize", "void"),
    "work": ("add", "status"),
    "permit": ("request", "issue", "activate", "release", "cancel"),
    "inspection": ("add",),
    "fault": ("add", "status"),
    "outage": ("add", "close"),
    "crew": ("add", "status"),
    "cert": ("add",),
    "shift": ("add", "cancel"),
    "part": ("add", "consume", "receive", "return", "adjust", "reorder"),
    "contractor": ("add", "status", "update"),
    "assignment": ("add", "status"),
    "cost": ("add", "actualize", "approve", "void"),
    "budget": ("add", "allocate", "phase", "approve", "lock"),
    "topology": ("link", "unlink"),
    "guarantee": ("add", "activate", "measure", "settle", "void"),
    "supplier": ("add", "status", "catalog-add", "catalog-remove"),
    "purchase": ("add", "line-add", "line-remove", "approve", "place", "cancel"),
    "receipt": ("record", "void"),
    "document": ("add", "approve", "withdraw"),
    "training": ("course-add", "course-status", "record-add"),
    "competency": ("requirement-add", "requirement-status"),
    "market": ("price-add",),
    "ancillary": ("add", "status"),
    "enrollment": ("add", "status"),
    "serviceevent": ("add", "deliver", "fail", "verify"),
    "trade": ("add", "close", "settle"),
    "ppa": ("add", "settle", "finalize", "void"),
    "pack": ("add", "generate", "approve"),
    "weather": ("station-add", "station-status", "observe", "flag-suspects"),
    "valuation": ("add",),
    "otdevice": ("add", "status"),
    "firmware": ("add", "status"),
    "vuln": ("add", "accept", "mitigate", "patched", "reopen"),
    "patch": (
        "add",
        "device-add",
        "device-remove",
        "approve",
        "start",
        "device-patch",
        "device-fail",
        "device-skip",
        "complete",
        "cancel",
    ),
    "repower": ("add", "asset-add", "asset-remove", "approve", "start", "complete", "cancel"),
    "carbon": ("project-add", "project-status"),
    "credit": ("issue", "activate"),
    "transfer": ("add", "approve", "reject", "complete"),
    "retire": ("add", "cancel"),
    "emissions": ("add", "status"),
    "electrolyser": ("add", "status"),
    "hydrogen": ("production-add", "production-status"),
    "h2storage": ("add", "status", "movement-add", "movement-cancel", "transfer"),
    "offtake": (
        "contract-add",
        "contract-status",
        "delivery-add",
        "delivery-deliver",
        "delivery-invoice",
        "delivery-cancel",
    ),
    "h2quality": ("add",),
    "parcel": ("add", "status"),
    "habitat": ("add", "status"),
    "survey": ("add", "status"),
    "landwork": ("add", "status"),
    "community": ("fund-add", "fund-status", "grant-add", "grant-status"),
    "grazing": ("add", "status"),
    "evcharger": ("add", "status", "fault-add", "fault-status", "assign-hub"),
    "evvehicle": ("add", "status", "odometer", "health-add", "health-status"),
    "charge": ("start", "complete", "interrupt", "cancel"),
    "v2g": ("add", "dispatch", "complete", "fail", "cancel"),
    "depot": ("add", "status"),
    "recycler": ("add", "status"),
    "eolbatch": ("add", "assign", "status"),
    "composition": ("add", "status"),
    "recovery": ("add", "status"),
    "custody": ("add", "status"),
    "hazlot": ("add", "status"),
    "recyclecert": ("add", "status"),
    "receptor": ("add", "status"),
    "noise": ("limit-add", "limit-status", "reading-add", "reading-status", "exceedance"),
    "flicker": (
        "calendar-add",
        "calendar-status",
        "event-add",
        "event-status",
        "curtail-add",
        "curtail-status",
    ),
    "complaint": ("add", "status"),
    "mitigation": ("add", "status"),
    "blackstart": ("add", "status"),
    "crankpath": ("add", "status"),
    "islandzone": ("add", "status"),
    "critload": ("add", "status"),
    "sequence": ("add", "status"),
    "seqstep": ("add", "status"),
    "drill": ("add", "status"),
    "remediation": ("add", "status"),
    "readiness": ("add", "status"),
    "islandevent": ("add", "status"),
    "flexportfolio": ("add", "status"),
    "flexload": ("add", "status"),
    "flexcontract": ("add", "status"),
    "flexevent": ("add", "status", "baseline"),
    "flexdispatch": ("status",),
    "flexsample": ("add",),
    "flexmeasure": ("add",),
    "flexsettle": ("add", "status"),
    "ldes": ("add", "status"),
    "ldescycle": ("add", "status"),
    "ldesdispatch": ("add", "status"),
    "ldescontract": ("add", "status"),
    "ldesaugment": ("add", "status"),
    "ldesreading": ("add", "status"),
    "dualplot": ("add", "status"),
    "cropcycle": ("add", "status"),
    "lightsched": ("add", "status"),
    "soilrec": ("add", "status"),
    "grazerot": ("add", "status"),
    "revshare": ("add", "status"),
    "vessel": ("add", "status"),
    "charter": ("add", "status"),
    "wxwindow": ("add", "status"),
    "marinetransfer": ("add", "status"),
    "portcall": ("add", "status"),
    "marinepermit": ("add", "status"),
    "marineincident": ("add", "status"),
    "fuellog": ("add", "status"),
    "geoplant": ("add", "status"),
    "geowell": ("add", "status"),
    "georeading": ("add", "status"),
    "geobrine": ("add", "status"),
    "georeinject": ("add", "status"),
    "geoworkover": ("add", "status"),
    "geooutput": ("add", "status"),
    "geoheatsale": ("add", "status"),
    "soilstation": ("add", "status"),
    "soilmeasure": ("add", "status"),
    "cleanrobot": ("add", "status"),
    "cleancampaign": ("add", "status"),
    "trackerfleet": ("add", "status"),
    "stowevent": ("add", "status"),
    "tidaldevice": ("add", "status"),
    "tidalcable": ("add", "status"),
    "tidalwindow": ("add", "status"),
    "tidaloutput": ("add", "status"),
    "subseainspect": ("add", "status"),
    "marineclean": ("add", "status"),
    "cspplant": ("add", "status"),
    "heliofield": ("add", "status"),
    "cspreceiver": ("add", "status"),
    "thermalstorage": ("add", "status"),
    "cspfluidstock": ("add", "status"),
    "cspfluidmove": ("add", "status"),
    "thermaldispatch": ("add", "status"),
    "mirrorwash": ("add", "status"),
    "reflectivity": ("add", "status"),
    "cspoutput": ("add", "status"),
    "csgarden": ("add", "status"),
    "cssubscriber": ("add", "status"),
    "cssubscription": ("add", "status", "transfer"),
    "cswaitlist": ("add", "status", "accept"),
    "csperiod": ("add", "status"),
    "cscredit": ("apply", "void"),
    "evhub": ("add", "status"),
    "evconnector": ("add", "status"),
    "evtariff": ("add", "status", "band-add", "band-status"),
    "evloadcap": ("add", "status"),
    "roaming": (
        "partner-add",
        "partner-status",
        "usage-add",
        "usage-status",
        "settlement-add",
        "settlement-status",
    ),
    "evdriver": ("add", "status", "assign", "assignment-status", "card-add", "card-status"),
    "evreservation": ("add", "status"),
    "user": ("add", "status"),
    "import": ("",),
    "restore": ("",),
}
MUTATING = frozenset(
    f"{group} {action}" if action else group
    for group, actions in _MUTATING_BY_GROUP.items()
    for action in actions
)
ADMIN_ONLY = frozenset({"user add", "user status", "import", "restore"})


def command_path(args: argparse.Namespace) -> str:
    action = getattr(args, f"{args.command}_action", None)
    return f"{args.command} {action}" if action else str(args.command)


def main(argv: list[str] | None = None) -> int:
    args = _cached_parser().parse_args(argv)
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
