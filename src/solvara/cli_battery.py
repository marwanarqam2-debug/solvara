"""Battery dispatch commands."""

from __future__ import annotations

import argparse
from typing import Any

from solvara import (
    battery,
    battery_adherence,
    battery_adherence_report,
    battery_arbitrage_report,
    battery_health,
    battery_health_report,
)
from solvara.cli_battery_adherence_views import battery_adherence_lines
from solvara.cli_battery_arbitrage_views import battery_arbitrage_lines
from solvara.cli_battery_health_views import battery_health_lines
from solvara.cli_common import Columns, arg, cmd, command_group
from solvara.cli_fields import (
    REQ,
    entity_command,
    field,
    lines_report_command,
    list_command,
    or_empty,
    percent,
    power,
    read_command,
)
from solvara.render import Payload, kv
from solvara.store import Store

_KEYS: Columns = [
    "code",
    "asset",
    "direction",
    "status",
    ("starts_at", "starts"),
    ("ends_at", "ends"),
    ("power_kw", "power kW"),
    "efficiency",
    ("initial_soc", "initial SoC"),
    ("projected_soc", "projected SoC"),
    ("energy_kwh", "energy kWh"),
    ("final_soc", "final SoC"),
    ("variance_bp", "variance bp"),
]
_COLUMNS: Columns = [
    "code",
    "asset",
    "direction",
    "status",
    ("starts_at", "starts"),
    ("power_kw", "kW"),
    ("projected_soc", "proj SoC"),
]
_SOC_KEYS: Columns = [
    "asset",
    "status",
    ("capacity_kwh", "capacity kWh"),
    ("known", "SoC known"),
    ("soc", "state of charge"),
    ("last_completed_plan", "last completed plan"),
    ("scheduled_plans", "scheduled plans"),
    ("scheduled_stored_wh", "scheduled stored Wh"),
    ("charged_wh", "charged Wh"),
    ("discharged_wh", "discharged Wh"),
    ("equivalent_cycles_bp", "equivalent cycles bp"),
]
_E, _L, _R, _F = entity_command, list_command, read_command, field
_PLAN = ("dispatch_plan", _KEYS)


def _soc(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = battery.soc_report(store, args.asset)
    # Unknown state of charge is a partial answer, never a success.
    return {"battery_soc": report}, kv(report, _SOC_KEYS), 0 if report["known"] else 1


def register(sub: Any) -> None:
    command_group(
        sub,
        "battery",
        "battery dispatch and state of charge",
        (
            _E(
                "plan",
                "schedule a charge or discharge window",
                *_PLAN,
                battery.add_plan,
                (
                    _F("code"),
                    _F("--asset", kw="asset_code", **REQ),
                    _F("--direction", choices=battery.DIRECTIONS, **REQ),
                    _F("--starts-at", **REQ),
                    _F("--ends-at", **REQ),
                    _F("--power-kw", kw="power_w", conv=power("power_kw"), **REQ),
                    _F(
                        "--initial-soc-percent",
                        kw="initial_soc_bp",
                        conv=percent("initial_soc_percent"),
                        **REQ,
                    ),
                    _F(
                        "--efficiency-percent",
                        kw="efficiency_bp",
                        conv=percent("efficiency_percent"),
                        default="100",
                    ),
                    _F(
                        "--min-soc-percent",
                        kw="min_soc_bp",
                        conv=percent("min_soc_percent"),
                        default="0",
                    ),
                    _F(
                        "--max-soc-percent",
                        kw="max_soc_bp",
                        conv=percent("max_soc_percent"),
                        default="100",
                    ),
                    _F("--soc-reset", action="store_true"),
                    _F("--note", conv=or_empty),
                ),
            ),
            _L(
                "list",
                "list dispatch plans",
                "dispatch_plans",
                _COLUMNS,
                battery.list_plans,
                (
                    _F("--asset", kw="asset_code"),
                    _F("--status", choices=battery.PLAN_STATUSES),
                    _F("--direction", choices=battery.DIRECTIONS),
                ),
            ),
            _R("show", "show one dispatch plan", *_PLAN, battery.get_plan, (_F("code"),)),
            _E(
                "complete",
                "record the measured final state of charge",
                *_PLAN,
                battery.complete_plan,
                (
                    _F("code"),
                    _F(
                        "--final-soc-percent",
                        kw="final_soc_bp",
                        conv=percent("final_soc_percent"),
                        **REQ,
                    ),
                ),
            ),
            _E(
                "cancel",
                "cancel a scheduled dispatch plan",
                *_PLAN,
                battery.cancel_plan,
                (_F("code"),),
            ),
            cmd("soc", "state-of-charge and throughput report", _soc, arg("asset")),
            lines_report_command(
                "health",
                "fleet health: estimated state of health, cycles, idle/deep flags",
                "battery_health",
                battery_health_report.health_report,
                (
                    _F("--as-of", **REQ),
                    _F("--site", kw="site_code"),
                    _F(
                        "--min-soh-bp",
                        type=int,
                        default=battery_health.DEFAULT_MIN_SOH_BP,
                    ),
                    _F(
                        "--idle-days",
                        type=int,
                        default=battery_health.DEFAULT_IDLE_DAYS,
                    ),
                    _F(
                        "--deep-discharge-bp",
                        type=int,
                        default=battery_health.DEFAULT_DEEP_DISCHARGE_BP,
                    ),
                ),
                battery_health_lines,
                # Exit 1 only on a known estimated SoH below the
                # floor; unknown SoH, idle and deep-discharge flags
                # warn at 0 (nothing proves an unknown battery bad).
                lambda report: bool(report["attention_required"]),
            ),
            lines_report_command(
                "adherence",
                "dispatch-plan adherence: planned vs actual stored energy/SoC",
                "battery_adherence",
                battery_adherence_report.adherence_report,
                (
                    _F("--from", dest="from_on", kw="from_on", **REQ),
                    _F("--to", dest="to_on", kw="to_on", **REQ),
                    _F("--site", kw="site_code"),
                    _F(
                        "--min-adherence-bp",
                        type=int,
                        default=battery_adherence.DEFAULT_MIN_ADHERENCE_BP,
                    ),
                    _F(
                        "--tolerance-bp",
                        type=int,
                        default=battery_adherence.DEFAULT_TOLERANCE_BP,
                    ),
                ),
                battery_adherence_lines,
                # Exit 1 when a battery's known adherence or
                # completion is below the floor; no due plan is
                # unknown and warns at 0.
                lambda report: bool(report["attention_required"]),
            ),
            lines_report_command(
                "arbitrage",
                "arbitrage value: charge cost vs discharge revenue, cycles",
                "battery_arbitrage",
                battery_arbitrage_report.arbitrage_report,
                (
                    _F("--from", dest="from_on", kw="from_on", **REQ),
                    _F("--to", dest="to_on", kw="to_on", **REQ),
                    _F("--site", kw="site_code"),
                ),
                battery_arbitrage_lines,
                # Exit 1 on a battery's fully priced negative net;
                # unpriced energy makes the net unknown and warns.
                lambda report: bool(report["attention_required"]),
            ),
        ),
    )
