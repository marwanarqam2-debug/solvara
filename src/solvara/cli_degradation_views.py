"""Asset degradation trend text view.

Headline with the breach verdict, the fleet month table, kind
slopes, then worst decliners, breaches and insufficient assets by
name -- the chase lists an operator acts on, not bare counts.
"""

from __future__ import annotations

from solvara.render import Payload, table
from solvara.units import format_bp


def _slope(row: Payload) -> str:
    if row["slope_bp_per_month"] is None:
        return "n/a"
    return f"{row['slope_bp_per_month']} bp/month"


def degradation_lines(report: Payload) -> list[str]:
    rollup = report["rollup"]
    scope = report["site"] or "fleet"
    if report["kind"]:
        scope = f"{scope} {report['kind']}"
    lines = [
        f"{scope} degradation {report['from']} to {report['to']}:"
        f" {rollup['assets']} generation assets,"
        f" {rollup['judged_assets']} judged over >= {report['min_months']} clean months,"
        f" fleet slope {_slope(report['fleet'])},"
        f" worst {rollup['worst_asset'] or 'none'}"
        f" ({rollup['worst_slope_bp_per_month']} bp/month),"
        f" {rollup['breaching_assets']} breaching assets,"
        f" {rollup['breaching_kinds']} breaching kinds,"
        f" fleet breach {rollup['fleet_breach']}"
        f" beyond -{report['max_decline_bp_per_month']} bp/month,"
        f" {rollup['clean_asset_months']} clean /"
        f" {rollup['partial_asset_months']} partial asset-months"
    ]
    lines += table(
        [
            {**row, "capacity_factor": format_bp(row["capacity_factor_bp"])}
            for row in report["months"]
        ],
        [
            "month",
            "days",
            "clipped",
            ("assets_clean", "clean"),
            "assets_total",
            ("generation_kwh", "generation kWh"),
            "capacity_factor",
            ("capacity_factor_bp", "cf bp"),
            "partial",
        ],
    )
    lines += table(
        [
            {
                **row,
                "mean_capacity_factor": format_bp(row["mean_capacity_factor_bp"]),
            }
            for row in report["by_kind"]
        ],
        [
            "kind",
            "assets",
            "clean_months",
            "mean_capacity_factor",
            ("slope_bp_per_month", "slope bp/mo"),
            ("endpoint_change_bp", "endpoint bp"),
            "judged",
            "breach",
        ],
    )
    lines += [
        f"decliner #{row['rank']} {row['asset']} at {row['site']}"
        f" ({row['kind']}, {row['status']}, {row['rated_kw']} kW):"
        f" slope {row['slope_bp_per_month']} bp/month"
        f" ({row['slope_numerator']}/{row['slope_denominator']} exact),"
        f" mean capacity factor {format_bp(row['mean_capacity_factor_bp'])},"
        f" endpoint {row['endpoint_change_bp']} bp"
        f" over {row['clean_months']} clean months, breach {row['breach']}"
        for row in report["worst_decliners"]
    ]
    lines += [
        f"breach {row['scope']} {row['name']}: slope"
        f" {row['slope_bp_per_month']} bp/month"
        f" ({row['slope_numerator']}/{row['slope_denominator']} exact)"
        f" beyond -{report['max_decline_bp_per_month']} bp/month"
        for row in report["breaches"]
    ]
    lines += [
        f"insufficient {row['asset']} at {row['site']} ({row['kind']}):"
        f" {row['clean_months']} clean months of {row['min_months']} needed"
        f" [{', '.join(row['flags'])}]"
        for row in report["insufficient"]
    ]
    excluded = report["excluded"]
    lines.append(
        "excluded:"
        f" {excluded['non_generation_kind']['count']} non-generation,"
        f" {excluded['not_installed']['count']} not installed,"
        f" {excluded['kind_filtered']['count']} kind-filtered"
    )
    return lines
