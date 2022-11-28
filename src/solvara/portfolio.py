"""Multi-site portfolio rollups and audit-trail slices.

The rollup answers one question per site and for the fleet: how much
capacity is installed and operating (by asset kind), what is open
against it (work, faults, alarms, incidents), what rent is overdue,
which operating assets are topology orphans, and how many competency
gaps sit at the site. Any overdue rent, orphan or gap is a negative
flag; open operational items are reported but do not by themselves
fail the rollup.
"""

from __future__ import annotations

from datetime import datetime

from solvara import competency_matrix
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import format_instant, parse_day, require_period
from solvara.units import format_bp, format_cents, ratio_bp

ASSET_KINDS = ("solar_array", "wind_turbine", "battery", "inverter")
_INSTALLED_EXCLUDED = ("planned", "decommissioned")


def _capacity_by_site(store: Store) -> dict[int, Payload]:
    """Installed/operating watts per site and kind, from one scan."""
    per_site: dict[int, Payload] = {}
    rows = store.fetch_all(
        "SELECT site_id, kind, status, COUNT(*) AS n, SUM(rated_power_w) AS watts,"
        " SUM(capacity_wh) AS storage_wh FROM assets GROUP BY site_id, kind, status"
    )
    for row in rows:
        bucket = per_site.setdefault(
            int(row["site_id"]),
            {
                "assets": 0,
                "operating_assets": 0,
                "installed_rated_w": 0,
                "operating_rated_w": 0,
                "storage_capacity_wh": 0,
                "by_kind": {
                    kind: {"assets": 0, "installed_w": 0, "operating_w": 0}
                    for kind in ASSET_KINDS
                },
                "by_status": {},
            },
        )
        watts = int(row["watts"] or 0)
        count = int(row["n"])
        bucket["assets"] = int(bucket["assets"]) + count
        status_counts: dict[str, int] = bucket["by_status"]  # type: ignore[assignment]
        status_counts[str(row["status"])] = status_counts.get(str(row["status"]), 0) + count
        kind_bucket: dict[str, int] = bucket["by_kind"][str(row["kind"])]  # type: ignore[index]
        kind_bucket["assets"] += count
        if row["status"] not in _INSTALLED_EXCLUDED:
            bucket["installed_rated_w"] = int(bucket["installed_rated_w"]) + watts
            bucket["storage_capacity_wh"] = int(bucket["storage_capacity_wh"]) + int(
                row["storage_wh"] or 0
            )
            kind_bucket["installed_w"] += watts
        if row["status"] == "operating":
            bucket["operating_assets"] = int(bucket["operating_assets"]) + count
            bucket["operating_rated_w"] = int(bucket["operating_rated_w"]) + watts
            kind_bucket["operating_w"] += watts
    return per_site


def _open_counts(store: Store) -> dict[int, dict[str, int]]:
    """Open work/faults/alarms/incidents grouped by site in four scans."""
    queries = {
        "open_work_orders": (
            "SELECT assets.site_id AS site_id, COUNT(*) AS n FROM work_orders"
            " JOIN assets ON assets.id = work_orders.asset_id"
            " WHERE work_orders.status IN ('open','in_progress','on_hold')"
            " GROUP BY assets.site_id"
        ),
        "open_faults": (
            "SELECT assets.site_id AS site_id, COUNT(*) AS n FROM faults"
            " JOIN assets ON assets.id = faults.asset_id"
            " WHERE faults.status != 'resolved' GROUP BY assets.site_id"
        ),
        "open_alarms": (
            "SELECT site_id, COUNT(*) AS n FROM alarms"
            " WHERE status != 'cleared' GROUP BY site_id"
        ),
        "open_incidents": (
            "SELECT site_id, COUNT(*) AS n FROM safety_incidents"
            " WHERE status != 'closed' GROUP BY site_id"
        ),
    }
    grouped: dict[int, dict[str, int]] = {}
    for metric, sql in queries.items():
        for row in store.fetch_all(sql):
            grouped.setdefault(int(row["site_id"]), {})[metric] = int(row["n"])
    return grouped


def _overdue_rent(store: Store, as_of: str) -> dict[int, tuple[int, int]]:
    """Outstanding scheduled rent due before ``as_of``, by site."""
    rows = store.fetch_all(
        "SELECT land_leases.site_id AS site_id, COUNT(*) AS n,"
        " SUM(lease_payments.amount_cents - lease_payments.paid_cents"
        "     - lease_payments.waived_cents) AS cents"
        " FROM lease_payments"
        " JOIN land_leases ON land_leases.id = lease_payments.lease_id"
        " WHERE lease_payments.status = 'scheduled' AND lease_payments.due_on < ?"
        " AND lease_payments.amount_cents"
        "     > lease_payments.paid_cents + lease_payments.waived_cents"
        " GROUP BY land_leases.site_id",
        (as_of,),
    )
    return {int(row["site_id"]): (int(row["n"]), int(row["cents"] or 0)) for row in rows}


def _orphans(store: Store) -> dict[int, list[str]]:
    """Operating assets wired into no active topology link, by site."""
    rows = store.fetch_all(
        "SELECT assets.site_id AS site_id, assets.code AS code FROM assets"
        " WHERE assets.status = 'operating' AND NOT EXISTS ("
        "   SELECT 1 FROM asset_links WHERE asset_links.status = 'active'"
        "   AND (asset_links.parent_asset_id = assets.id"
        "        OR asset_links.child_asset_id = assets.id))"
        " ORDER BY assets.code"
    )
    grouped: dict[int, list[str]] = {}
    for row in rows:
        grouped.setdefault(int(row["site_id"]), []).append(str(row["code"]))
    return grouped
