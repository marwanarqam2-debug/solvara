"""Grid connection queue report text view.

Kept out of ``cli_grid`` (the agreement/instruction commands) so
the rendering seam matches the other report views: headline,
stage/band/site tables, then stale, oldest and future-dated
applications by name -- the chase lists an operator acts on.
"""

from __future__ import annotations

from solvara.render import Payload, table
from solvara.units import format_bp


def _days(value: object) -> str:
    return f"{value}d" if value is not None else "n/a"


def grid_queue_lines(report: Payload) -> list[str]:
    """Headline, stage/band/site tables, then the chase lists."""
    rollup = report["rollup"]
    scope = report["site"] or "fleet"
    headroom = f"{rollup['headroom_w']} W" if rollup["headroom_w"] is not None else "n/a"
    lines = [
        f"{scope} grid queue as of {report['as_of']}:"
        f" {rollup['applications']} applications"
        f" ({rollup['live_applications']} live,"
        f" {rollup['queued_applications']} queued,"
        f" {rollup['draft_applications']} draft,"
        f" {rollup['terminal_applications']} terminal),"
        f" {rollup['queued_export_kw']} kW queued export against"
        f" {headroom} headroom at {rollup['limited_sites']} limited sites,"
        f" shortfall {rollup['shortfall_w']} W,"
        f" mean age {_days(rollup['mean_age_days'])}"
        f" median {_days(rollup['median_age_days'])}"
        f" oldest {_days(rollup['max_age_days'])}"
        f" ({rollup['oldest_application'] or 'none'}),"
        f" {rollup['stale']} stale beyond {report['stale_days']}d"
        f" or past target COD, {rollup['future_dated']} future-dated"
        + (" ATTENTION REQUIRED" if report["attention_required"] else "")
    ]
    lines += table(
        [{**row, "export_share": format_bp(row["export_share_bp"])} for row in report["by_stage"]],
        [
            "stage",
            "applications",
            ("export_kw", "export kW"),
            ("export_share", "export share"),
            "mean_age_days",
            "max_age_days",
            "stale",
        ],
    )
    lines += table(
        list(report["by_age_band"]),
        ["age_band", "applications", ("export_kw", "export kW"), "stale"],
    )
    lines += table(
        list(report["by_technology"]),
        ["technology", "applications", ("export_kw", "export kW"), "stale"],
    )
    lines += table(
        list(report["sites"]),
        [
            "site",
            "queued_applications",
            ("queued_export_kw", "queued kW"),
            ("headroom_kw", "headroom kW"),
            ("shortfall_kw", "shortfall kW"),
            "queued_fits_headroom",
            "stale",
            "flags",
        ],
    )
    lines += [
        f"stale {row['request']} at {row['site']} ({row['stage']},"
        f" {row['technology']}, cluster {row['cluster']}):"
        f" {row['age_days']}d old, submitted {row['submitted_on']},"
        f" target COD {row['target_cod_on']}, {row['export_kw']} kW,"
        f" reasons {', '.join(row['stale_reasons'])}"
        for row in report["stale"]
    ]
    lines += [
        f"oldest {row['request']} at {row['site']} ({row['stage']}):"
        f" {row['age_days']}d [{row['age_band']}], {row['export_kw']} kW"
        for row in report["oldest"]
    ]
    lines += [
        f"future-dated {row['request']} at {row['site']} ({row['stage']}):"
        f" submitted {row['submitted_on']}, {-int(row['age_days'])}d after as-of,"
        f" {row['export_kw']} kW"
        for row in report["future_dated"]
    ]
    return lines
