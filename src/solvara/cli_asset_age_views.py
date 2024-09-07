"""Asset age / lifecycle report text view.

Kept out of ``cli_assets`` (the register commands) so the rendering
seam matches the maintenance reports: headline, band/kind/site
tables, then the chase lists by name.
"""

from __future__ import annotations

from solvara.render import Payload, table
from solvara.units import format_bp


def _days(value: object) -> str:
    return f"{value}d" if value is not None else "n/a"


def asset_age_lines(report: Payload) -> list[str]:
    """Headline, band/site tables, then stale and oldest by name.

    Stale planned/installed assets are what an operator must move
    or retire, and unknown/future install dates are the data gaps
    behind the age figures, so all three render as named lines
    under the tables rather than bare counts.
    """
    rollup = report["rollup"]
    scope = report["site"] or "fleet"
    lines = [
        f"{scope} asset age as of {report['as_of']}: {rollup['total']} assets,"
        f" {rollup['rated_kw']} kW rated ({rollup['capacity_kwh']} kWh storage),"
        f" {rollup['dated']} dated ({format_bp(rollup['dated_bp'])}),"
        f" {rollup['unknown_install_date']} unknown install date,"
        f" {rollup['future_install_date']} future-dated,"
        f" mean age {_days(rollup['mean_age_days'])}"
        f" median {_days(rollup['median_age_days'])}"
        f" oldest {_days(rollup['max_age_days'])}"
        f" ({rollup['oldest_asset'] or 'none'}),"
        f" {rollup['stale']} stale beyond {report['stale_days']}d"
        f" (planned {rollup['stale_planned']},"
        f" installed {rollup['stale_installed']})"
    ]
    lines += table(
        [{**row, "rated_share": format_bp(row["rated_share_bp"])} for row in report["by_band"]],
        [
            "band",
            "total",
            ("rated_kw", "rated kW"),
            ("rated_share", "rated share"),
            ("capacity_kwh", "capacity kWh"),
            "stale",
        ],
    )
    lines += table(
        list(report["by_kind"]),
        [
            "kind",
            "total",
            "dated",
            ("unknown_install_date", "unknown"),
            ("rated_kw", "rated kW"),
            ("mean_age_days", "mean_d"),
            ("median_age_days", "median_d"),
            ("max_age_days", "oldest_d"),
            "stale",
        ],
    )
    lines += table(
        list(report["sites"]),
        [
            "site",
            "total",
            "dated",
            ("unknown_install_date", "unknown"),
            ("rated_kw", "rated kW"),
            ("mean_age_days", "mean_d"),
            ("max_age_days", "oldest_d"),
            "stale",
        ],
    )
    lines += [
        f"stale {row['asset']} at {row['site']} ({row['kind']}, {row['status']}"
        f" since {row['status_since']} via {row['status_since_basis']}):"
        f" {row['days_in_status']}d in status,"
        f" {row['days_beyond_stale']}d beyond {report['stale_days']}d,"
        f" installed {row['installed_on'] or 'unknown'}, {row['rated_kw']} kW"
        for row in report["stale"]
    ]
    lines += [
        f"oldest {row['asset']} at {row['site']} ({row['kind']}, {row['status']}):"
        f" installed {row['installed_on']}, {row['age_days']}d [{row['age_band']}],"
        f" {row['rated_kw']} kW"
        for row in report["oldest"]
    ]
    lines += [
        f"unknown install date {row['asset']} at {row['site']}"
        f" ({row['kind']}, {row['status']}): {row['rated_kw']} kW,"
        f" {row['days_in_status']}d in status"
        for row in report["unknown_install_date"]
    ]
    lines += [
        f"future install date {row['asset']} at {row['site']}"
        f" ({row['kind']}, {row['status']}): installed {row['installed_on']},"
        f" {-int(row['age_days'])}d after as-of, {row['rated_kw']} kW"
        for row in report["future_install_date"]
    ]
    return lines
