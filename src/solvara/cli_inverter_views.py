"""Inverter efficiency report text view.

Headline, per-inverter and per-site tables, then the chase
lists: breaches, worst judged, clipping-suspect and
insufficient inverters by name with their reasons.
"""

from __future__ import annotations

from solvara.render import Payload, table
from solvara.units import format_bp


def _bp(value: object) -> str:
    return format_bp(value if isinstance(value, int) else None)


def inverter_efficiency_lines(report: Payload) -> list[str]:
    """Headline, inverter/site tables, then the chase lists."""
    rollup = report["rollup"]
    scope = report["site"] or "fleet"
    lines = [
        f"{scope} inverter efficiency {report['from']} to {report['to']}:"
        f" {rollup['inverters']} inverters"
        f" ({rollup['judged_inverters']} judged,"
        f" {rollup['partial_inverters']} partial,"
        f" {rollup['breaching_inverters']} below"
        f" {_bp(report['min_efficiency_bp'])}),"
        f" DC {rollup['dc_input_wh']} Wh AC {rollup['ac_output_wh']} Wh"
        f" losses {rollup['losses_wh']} Wh,"
        f" clean efficiency {_bp(rollup['clean_efficiency_bp'])}"
        f" (metered {_bp(rollup['efficiency_bp'])}),"
        f" mean judged {_bp(rollup['mean_judged_efficiency_bp'])}"
        f" median {_bp(rollup['median_judged_efficiency_bp'])}"
        f" worst {rollup['worst_inverter'] or 'none'}"
        f" {_bp(rollup['worst_efficiency_bp'])},"
        f" export capture {_bp(rollup['export_capture_bp'])},"
        f" {rollup['clipping_suspect_inverters']} clipping-suspect"
        f" ({rollup['at_rating_windows']} at-rating windows,"
        f" DC above AC capacity {rollup['dc_above_ac_capacity_wh']} Wh)"
        + (" ATTENTION REQUIRED" if report["attention_required"] else "")
    ]
    lines += table(
        [
            {
                **row,
                "efficiency": _bp(row["efficiency_bp"]),
                "dc_ac": _bp(row["dc_ac_ratio_bp"]),
                "peak": _bp(row["peak_loading_bp"]),
            }
            for row in report["inverters"]
        ],
        [
            "inverter",
            "site",
            "status",
            ("rated_kw", "rated kW"),
            ("dc_input_kwh", "DC kWh"),
            ("ac_output_kwh", "AC kWh"),
            ("losses_kwh", "loss kWh"),
            "efficiency",
            ("dc_ac", "DC/AC"),
            "judged",
            "breach",
            ("peak", "peak load"),
            "flags",
        ],
    )
    lines += table(
        [
            {
                **row,
                "efficiency": _bp(row["clean_efficiency_bp"]),
                "capture": _bp(row["export_capture_bp"]),
            }
            for row in report["sites"]
        ],
        [
            "site",
            "inverters",
            "judged_inverters",
            ("dc_input_kwh", "DC kWh"),
            ("ac_output_kwh", "AC kWh"),
            ("efficiency", "clean eff"),
            ("export_kwh", "export kWh"),
            ("capture", "export capture"),
            "export_partial",
            "flags",
        ],
    )
    lines += [
        f"breach {row['inverter']} at {row['site']}:"
        f" {_bp(row['efficiency_bp'])} below {_bp(report['min_efficiency_bp'])},"
        f" DC {row['dc_input_wh']} Wh AC {row['ac_output_wh']} Wh"
        f" losses {row['losses_wh']} Wh"
        for row in report["breaches"]
    ]
    lines += [
        f"worst #{row['rank']} {row['inverter']} at {row['site']}:"
        f" {_bp(row['efficiency_bp'])}, losses {row['losses_wh']} Wh,"
        f" DC/AC {_bp(row['dc_ac_ratio_bp'])}"
        for row in report["worst"]
    ]
    lines += [
        f"clipping-suspect {row['inverter']} at {row['site']}:"
        f" {row['at_rating_windows']} windows {row['at_rating_seconds']}s"
        f" at/above {_bp(report['clip_threshold_bp'])} of rated,"
        f" peak {_bp(row['peak_loading_bp'])},"
        f" DC above AC capacity {row['dc_above_ac_capacity_wh']} Wh"
        " (upper bound, not a measured loss)"
        for row in report["clipping"]
    ]
    lines += [
        f"insufficient {row['inverter']} at {row['site']}:"
        f" {', '.join(row['partial_reasons']) or 'not judged'},"
        f" efficiency {_bp(row['efficiency_bp'])}"
        for row in report["insufficient"]
    ]
    lines += [
        f"excluded {row['inverter']} at {row['site']}: status {row['status']}"
        for row in report["excluded_inverters"]
    ]
    return lines
