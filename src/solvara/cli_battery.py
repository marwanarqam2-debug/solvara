"""Battery dispatch commands."""

from __future__ import annotations

import argparse
from typing import Any

from solvara import battery
from solvara.cli_common import arg, command_group, entity_handler, list_handler, showing
from solvara.render import Payload, kv
from solvara.store import Store
from solvara.units import parse_percent_bp, parse_power_w

_PLAN_KEYS = [
    ("code", "code"),
    ("asset", "asset"),
    ("direction", "direction"),
    ("status", "status"),
    ("starts_at", "starts"),
    ("ends_at", "ends"),
    ("power_kw", "power kW"),
    ("efficiency", "efficiency"),
    ("initial_soc", "initial SoC"),
    ("projected_soc", "projected SoC"),
    ("energy_kwh", "energy kWh"),
    ("final_soc", "final SoC"),
    ("variance_bp", "variance bp"),
]
_PLAN_COLUMNS = [
    ("code", "code"),
    ("asset", "asset"),
    ("direction", "direction"),
    ("status", "status"),
    ("starts_at", "starts"),
    ("power_kw", "kW"),
    ("projected_soc", "proj SoC"),
]


def _plan(args: argparse.Namespace, store: Store, actor: str) -> Payload:
    return battery.add_plan(
        store,
        actor,
        code=args.code,
        asset_code=args.asset,
        direction=args.direction,
        starts_at=args.starts_at,
        ends_at=args.ends_at,
        power_w=parse_power_w(args.power_kw, "power_kw"),
        initial_soc_bp=parse_percent_bp(args.initial_soc_percent, "initial_soc_percent"),
        efficiency_bp=parse_percent_bp(args.efficiency_percent, "efficiency_percent"),
        min_soc_bp=parse_percent_bp(args.min_soc_percent, "min_soc_percent"),
        max_soc_bp=parse_percent_bp(args.max_soc_percent, "max_soc_percent"),
        soc_reset=bool(args.soc_reset),
        note=args.note or "",
    )


def _complete(args: argparse.Namespace, store: Store, actor: str) -> Payload:
    return battery.complete_plan(
        store,
        actor,
        args.code,
        final_soc_bp=parse_percent_bp(args.final_soc_percent, "final_soc_percent"),
    )


def _cancel(args: argparse.Namespace, store: Store, actor: str) -> Payload:
    return battery.cancel_plan(store, actor, args.code)


def _show(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    return showing("dispatch_plan", battery.get_plan(store, args.code), _PLAN_KEYS)


def _soc(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = battery.soc_report(store, args.asset)
    lines = kv(
        report,
        [
            ("asset", "asset"),
            ("status", "status"),
            ("capacity_kwh", "capacity kWh"),
            ("known", "SoC known"),
            ("soc", "state of charge"),
            ("last_completed_plan", "last completed plan"),
            ("scheduled_plans", "scheduled plans"),
            ("scheduled_stored_wh", "scheduled stored Wh"),
            ("charged_wh", "charged Wh"),
            ("discharged_wh", "discharged Wh"),
            ("equivalent_cycles_bp", "equivalent cycles bp"),
        ],
    )
    # Unknown state of charge is a partial answer, never a success.
    return {"battery_soc": report}, lines, 0 if report["known"] else 1


def register(sub: Any) -> None:
    command_group(
        sub,
        "battery",
        "battery dispatch and state of charge",
        (
            (
                "plan",
                "schedule a charge or discharge window",
                entity_handler("dispatch_plan", _PLAN_KEYS, _plan),
                (
                    arg("code"),
                    arg("--asset", required=True),
                    arg("--direction", required=True, choices=battery.DIRECTIONS),
                    arg("--starts-at", required=True),
                    arg("--ends-at", required=True),
                    arg("--power-kw", required=True),
                    arg("--initial-soc-percent", required=True),
                    arg("--efficiency-percent", default="100"),
                    arg("--min-soc-percent", default="0"),
                    arg("--max-soc-percent", default="100"),
                    arg("--soc-reset", action="store_true"),
                    arg("--note"),
                ),
            ),
            (
                "list",
                "list dispatch plans",
                list_handler(
                    "dispatch_plans",
                    _PLAN_COLUMNS,
                    lambda args, store: battery.list_plans(
                        store, asset_code=args.asset, status=args.status, direction=args.direction
                    ),
                ),
                (
                    arg("--asset"),
                    arg("--status", choices=battery.PLAN_STATUSES),
                    arg("--direction", choices=battery.DIRECTIONS),
                ),
            ),
            ("show", "show one dispatch plan", _show, (arg("code"),)),
            (
                "complete",
                "record the measured final state of charge",
                entity_handler("dispatch_plan", _PLAN_KEYS, _complete),
                (arg("code"), arg("--final-soc-percent", required=True)),
            ),
            (
                "cancel",
                "cancel a scheduled dispatch plan",
                entity_handler("dispatch_plan", _PLAN_KEYS, _cancel),
                (arg("code"),),
            ),
            ("soc", "state-of-charge and throughput report", _soc, (arg("asset"),)),
        ),
    )
