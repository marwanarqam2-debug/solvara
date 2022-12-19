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
                    kind: {"assets": 0, "installed_w": 0, "operating_w": 0} for kind in ASSET_KINDS
                },
                "by_status": {},
            },
        )
        watts = int(row["watts"] or 0)
        count = int(row["n"])
        bucket["assets"] = int(bucket["assets"]) + count
        status_counts: dict[str, int] = bucket["by_status"]
        status_counts[str(row["status"])] = status_counts.get(str(row["status"]), 0) + count
        kind_bucket: dict[str, int] = bucket["by_kind"][str(row["kind"])]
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


_EMPTY_CAPACITY: Payload = {
    "assets": 0,
    "operating_assets": 0,
    "installed_rated_w": 0,
    "operating_rated_w": 0,
    "storage_capacity_wh": 0,
    "by_kind": {kind: {"assets": 0, "installed_w": 0, "operating_w": 0} for kind in ASSET_KINDS},
    "by_status": {},
}


def rollup(store: Store, *, as_of: str) -> Payload:
    """Per-site portfolio position plus fleet totals at ``as_of``."""
    day = parse_day(as_of, "as_of")
    capacity = _capacity_by_site(store)
    open_items = _open_counts(store)
    overdue = _overdue_rent(store, day.isoformat())
    orphans = _orphans(store)
    sites: list[Payload] = []
    for site in store.fetch_all("SELECT * FROM sites ORDER BY code"):
        site_id = int(site["id"])
        cap = capacity.get(site_id, _EMPTY_CAPACITY)
        installed = int(cap["installed_rated_w"])
        operating = int(cap["operating_rated_w"])
        operating_bp = ratio_bp(operating, installed)
        rent_count, rent_cents = overdue.get(site_id, (0, 0))
        site_orphans = orphans.get(site_id, [])
        gaps = int(
            competency_matrix.matrix(
                store,
                as_of=day.isoformat(),
                filters=competency_matrix.MatrixFilters(site_code=str(site["code"])),
            )[
                "gap_count"
            ]
        )
        flags = []
        if rent_cents > 0:
            flags.append("overdue_rent")
        if site_orphans:
            flags.append("orphan_assets")
        if gaps > 0:
            flags.append("competency_gaps")
        if int(site["grid_limit_w"]) > 0 and operating > int(site["grid_limit_w"]):
            flags.append("over_grid_limit")
        counts = open_items.get(site_id, {})
        sites.append(
            {
                "site": site["code"],
                "name": site["name"],
                "kind": site["kind"],
                "status": site["status"],
                "grid_limit_w": int(site["grid_limit_w"]),
                "assets": int(cap["assets"]),
                "operating_assets": int(cap["operating_assets"]),
                "installed_rated_w": installed,
                "operating_rated_w": operating,
                "operating_bp": operating_bp,
                "operating_percent": format_bp(operating_bp),
                "storage_capacity_wh": int(cap["storage_capacity_wh"]),
                "capacity_by_kind": cap["by_kind"],
                "assets_by_status": cap["by_status"],
                "open_work_orders": counts.get("open_work_orders", 0),
                "open_faults": counts.get("open_faults", 0),
                "open_alarms": counts.get("open_alarms", 0),
                "open_incidents": counts.get("open_incidents", 0),
                "overdue_rent_count": rent_count,
                "overdue_rent_cents": rent_cents,
                "overdue_rent_usd": format_cents(rent_cents),
                "orphan_assets": site_orphans,
                "orphan_count": len(site_orphans),
                "competency_gap_count": gaps,
                "flags": flags,
            }
        )
    fleet = _fleet_totals(sites)
    fleet["competency_gap_count"] = int(
        competency_matrix.matrix(store, as_of=day.isoformat())["gap_count"]
    )
    return {
        "as_of": day.isoformat(),
        "site_count": len(sites),
        "sites": sites,
        "fleet": fleet,
        "flagged_site_count": sum(1 for site in sites if site["flags"]),
        "negative": any(bool(site["flags"]) for site in sites),
    }


def _fleet_totals(sites: list[Payload]) -> Payload:
    """Sum the site rows; ratios recomputed from summed watts."""
    summed = (
        "assets",
        "operating_assets",
        "installed_rated_w",
        "operating_rated_w",
        "storage_capacity_wh",
        "open_work_orders",
        "open_faults",
        "open_alarms",
        "open_incidents",
        "overdue_rent_count",
        "overdue_rent_cents",
        "orphan_count",
    )
    totals: Payload = {key: sum(int(site[key]) for site in sites) for key in summed}
    by_kind: dict[str, dict[str, int]] = {
        kind: {"assets": 0, "installed_w": 0, "operating_w": 0} for kind in ASSET_KINDS
    }
    for site in sites:
        for kind in ASSET_KINDS:
            source: dict[str, int] = site["capacity_by_kind"][kind]
            for field in ("assets", "installed_w", "operating_w"):
                by_kind[kind][field] += int(source[field])
    operating_bp = ratio_bp(int(totals["operating_rated_w"]), int(totals["installed_rated_w"]))
    totals["capacity_by_kind"] = by_kind
    totals["operating_bp"] = operating_bp
    totals["operating_percent"] = format_bp(operating_bp)
    totals["overdue_rent_usd"] = format_cents(int(totals["overdue_rent_cents"]))
    totals["operating_sites"] = sum(1 for site in sites if site["status"] == "operating")
    return totals


def audit_slice(store: Store, *, start: datetime, end: datetime) -> Payload:
    """Audit-trail counts by actor, action and entity in [start, end)."""
    require_period(start, end, "audit window")
    bounds = (format_instant(start), format_instant(end))
    grouped: dict[str, list[Payload]] = {}
    for dimension in ("actor", "action", "entity"):
        rows = store.fetch_all(
            f"SELECT {dimension} AS name, COUNT(*) AS n FROM audit_log"  # noqa: S608
            " WHERE at >= ? AND at < ? GROUP BY name ORDER BY n DESC, name",
            bounds,
        )
        grouped[dimension] = [{"name": row["name"], "count": int(row["n"])} for row in rows]
    total = store.fetch_one(
        "SELECT COUNT(*) AS n, MIN(at) AS first_at, MAX(at) AS last_at"
        " FROM audit_log WHERE at >= ? AND at < ?",
        bounds,
    )
    return {
        "from": bounds[0],
        "to": bounds[1],
        "total": int(total["n"]) if total else 0,
        "first_at": total["first_at"] if total else None,
        "last_at": total["last_at"] if total else None,
        "by_actor": grouped["actor"],
        "by_action": grouped["action"],
        "by_entity": grouped["entity"],
    }
