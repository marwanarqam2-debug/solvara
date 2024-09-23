"""Battery fleet health report text view.

Kept out of ``cli_battery`` (the dispatch commands) so the
rendering seam matches the asset-age report: headline, battery /
band / site tables, then the chase lists by name.  SoH is always
labelled estimated in the headline -- it is derived from dispatch
SoC swings, not a capacity test.
"""

from __future__ import annotations

from solvara.render import Payload, table
from solvara.units import format_bp


def _bp(value: object) -> str:
    return format_bp(value if isinstance(value, int) else None)


def battery_health_lines(report: Payload) -> list[str]:
    rollup = report["rollup"]
    scope = report["site"] or "fleet"
    lines = [
        f"{scope} battery health as of {report['as_of']}: {rollup['batteries']} batteries,"
        f" {rollup['nameplate_kwh']} kWh nameplate ({rollup['rated_kw']} kW rated),"
        f" estimated SoH known for {rollup['known_soh']} ({_bp(rollup['known_soh_bp'])}),"
        f" median {_bp(rollup['median_soh_bp'])} mean {_bp(rollup['mean_soh_bp'])}"
        f" worst {_bp(rollup['min_soh_bp'])} ({rollup['worst_battery'] or 'none known'}),"
        f" {rollup['below_min_soh']} below {_bp(report['min_soh_bp'])} floor,"
        f" {rollup['unknown_soh']} unknown, {rollup['idle']} idle beyond"
        f" {report['idle_days']}d, {rollup['never_dispatched']} never dispatched,"
        f" {rollup['deep_discharge_events']} deep discharges on"
        f" {rollup['deep_discharge_batteries']} batteries,"
        f" {_bp(rollup['equivalent_cycles_bp'])} equivalent cycles"
    ]
    lines += table(
        [
            {
                **row,
                "soh_text": _bp(row["soh_bp"]),
                "cycles": _bp(row["equivalent_cycles_bp"]),
                "flag_text": ",".join(row["flags"]) or "-",
            }
            for row in report["batteries"]
        ],
        [
            "asset",
            "site",
            "status",
            ("nameplate_kwh", "nameplate kWh"),
            ("soh_text", "est SoH"),
            ("soh_samples", "samples"),
            ("cycles", "eq cycles"),
            ("days_since_last_dispatch", "idle d"),
            ("deep_discharge_events", "deep"),
            ("flag_text", "flags"),
        ],
    )
    lines += table(
        [{**row, "median_soh": _bp(row["median_soh_bp"])} for row in report["by_band"]],
        [
            "band",
            "batteries",
            ("nameplate_kwh", "nameplate kWh"),
            ("median_soh", "median SoH"),
            "below_min_soh",
            "idle",
        ],
    )
    lines += table(
        [{**row, "median_soh": _bp(row["median_soh_bp"])} for row in report["sites"]],
        [
            "site",
            "batteries",
            ("nameplate_kwh", "nameplate kWh"),
            "known_soh",
            "unknown_soh",
            ("median_soh", "median SoH"),
            "below_min_soh",
            "idle",
            ("deep_discharge_events", "deep"),
        ],
    )
    lines += [
        f"below floor {row['asset']} at {row['site']} ({row['status']}):"
        f" estimated SoH {_bp(row['soh_bp'])} from {row['soh_samples']} plans,"
        f" latest {_bp(row['latest_soh_bp'])}, {row['nameplate_kwh']} kWh nameplate"
        for row in report["below_min_soh"]
    ]
    lines += [
        f"idle {row['asset']} at {row['site']} ({row['status']}):"
        + (
            " never dispatched"
            if row["never_dispatched"]
            else f" last dispatch ended {row['last_dispatch_ends_at']},"
            f" {row['days_since_last_dispatch']}d ago"
        )
        + f", estimated SoH {_bp(row['soh_bp'])}"
        for row in report["idle"]
    ]
    lines += [
        f"deep discharge {row['asset']} at {row['site']} ({row['status']}):"
        f" {row['deep_discharge_events']} events, deepest {_bp(row['deepest_soc_bp'])},"
        f" last plan {row['last_deep_discharge_plan']}"
        for row in report["deep_discharge"]
    ]
    lines += [
        f"unknown SoH {row['asset']} at {row['site']} ({row['status']}):"
        f" {row['completed_plans']} completed plans"
        f" ({row['unusable_plans']} unusable), {row['scheduled_plans']} scheduled,"
        f" {row['nameplate_kwh']} kWh nameplate"
        for row in report["unknown_soh"]
    ]
    return lines
