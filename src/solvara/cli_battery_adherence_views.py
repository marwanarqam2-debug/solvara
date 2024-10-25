"""Battery dispatch-plan adherence report text view.

Headline, battery / site / direction tables, then the chase lists
by name -- the rendering seam ``battery health`` uses.  Actual
stored energy is always labelled inferred in the headline: it is
derived from SoC endpoints over nameplate, not metered.
"""

from __future__ import annotations

from solvara.render import Payload, table
from solvara.units import format_bp


def _bp(value: object) -> str:
    return format_bp(value if isinstance(value, int) else None)


def _summary_row(row: Payload) -> Payload:
    return {
        **row,
        "adherence_text": _bp(row["adherence_bp"]),
        "completion_text": _bp(row["completion_rate_bp"]),
        "on_target_text": _bp(row["on_target_rate_bp"]),
    }


def battery_adherence_lines(report: Payload) -> list[str]:
    rollup = report["rollup"]
    scope = report["site"] or "fleet"
    lines = [
        f"{scope} battery dispatch adherence {report['from']}..{report['to']}:"
        f" {rollup['completed_plans']}/{rollup['due_plans']} due plans completed"
        f" ({_bp(rollup['completion_rate_bp'])}), {rollup['scheduled_plans']} scheduled,"
        f" {rollup['cancelled_plans']} cancelled"
        f" ({_bp(rollup['cancellation_rate_bp'])}), adherence"
        f" {_bp(rollup['adherence_bp'])} (error {_bp(rollup['error_bp'])},"
        f" on-target {_bp(rollup['on_target_rate_bp'])} within"
        f" {report['tolerance_bp']}bp), planned {rollup['planned_stored_wh']} Wh"
        f" stored vs inferred actual {rollup['actual_stored_wh']} Wh"
        f" (variance {rollup['variance_wh']} Wh, gross"
        f" {rollup['abs_variance_wh']} Wh), mean endpoint variance"
        f" {rollup['mean_variance_bp']}bp, {rollup['batteries_below_threshold']}"
        f" of {rollup['batteries']} batteries below"
        f" {_bp(report['min_adherence_bp'])} (worst"
        f" {rollup['worst_battery'] or 'none known'}"
        f" {_bp(rollup['worst_battery_adherence_bp'])})"
    ]
    lines += table(
        [
            {
                **_summary_row(row),
                "flag_text": ",".join(row["flags"]) or "-",
            }
            for row in report["batteries"]
        ],
        [
            "asset",
            "site",
            "status",
            ("capacity_kwh", "capacity kWh"),
            ("due_plans", "due"),
            ("completed_plans", "done"),
            ("completion_text", "completion"),
            ("adherence_text", "adherence"),
            ("on_target_text", "on-target"),
            ("abs_variance_wh", "gross var Wh"),
            ("flag_text", "flags"),
        ],
    )
    lines += table(
        [_summary_row(row) for row in report["sites"]],
        [
            "site",
            "batteries",
            ("due_plans", "due"),
            ("completed_plans", "done"),
            ("completion_text", "completion"),
            ("adherence_text", "adherence"),
            ("on_target_text", "on-target"),
            ("variance_wh", "variance Wh"),
            ("abs_variance_wh", "gross var Wh"),
        ],
    )
    lines += table(
        [_summary_row(row) for row in report["by_direction"]],
        [
            "direction",
            ("due_plans", "due"),
            ("completed_plans", "done"),
            ("completion_text", "completion"),
            ("adherence_text", "adherence"),
            ("planned_stored_wh", "planned Wh"),
            ("actual_stored_wh", "actual Wh"),
            ("variance_wh", "variance Wh"),
        ],
    )
    lines += [
        f"below threshold {row['asset']} at {row['site']} ({row['status']}):"
        f" adherence {_bp(row['adherence_bp'])}, completion"
        f" {_bp(row['completion_rate_bp'])} ({row['completed_plans']}/"
        f"{row['due_plans']} due), on-target {_bp(row['on_target_rate_bp'])},"
        f" gross variance {row['abs_variance_wh']} Wh"
        for row in report["below_threshold"]
    ]
    lines += [
        f"off target {row['code']} {row['asset']} at {row['site']}"
        f" ({row['direction']}, {row['classification']}): SoC"
        f" {row['initial_soc_bp']}->{row['final_soc_bp']}bp vs projected"
        f" {row['projected_soc_bp']}bp (variance {row['variance_bp']}bp),"
        f" planned {row['planned_stored_wh']} Wh vs inferred actual"
        f" {row['actual_stored_wh']} Wh (variance {row['variance_wh']} Wh)"
        for row in report["off_target"]
    ]
    lines += [
        f"uncompleted {row['code']} {row['asset']} at {row['site']}"
        f" ({row['direction']} {row['starts_at']}..{row['ends_at']}):"
        f" planned {row['planned_stored_wh']} Wh to projected SoC"
        f" {row['projected_soc_bp']}bp"
        for row in report["uncompleted"]
    ]
    lines += [
        f"wrong-signed {row['code']} {row['asset']} at {row['site']}"
        f" ({row['direction']}): planned {row['planned_stored_wh']} Wh,"
        f" inferred actual {row['actual_stored_wh']} Wh"
        for row in report["wrong_signed"]
    ]
    lines += [
        f"no due plans {row['asset']} at {row['site']} ({row['status']}):"
        f" {row['capacity_kwh']} kWh nameplate"
        for row in report["no_due_plans"]
    ]
    return lines
