"""Batched row fetching for the SLA attainment report.

One query per entity family for every in-scope site, through
``batchfetch.grouped``, so the report's query count stays flat as
the register grows: guarantees (active/settled, overlapping the
window), the installed asset base, outages overlapping the window,
and complaints received inside it. Rows come back flattened in
site-id order; guarantees and complaints are then sorted by site
code so report ordering does not depend on insertion order.
"""

from __future__ import annotations

from datetime import date

from solvara import batchfetch
from solvara.store import Row, Store


def fetch_rows(
    store: Store, site_ids: list[int], start: date, end: date
) -> tuple[list[Row], list[Row], list[Row], list[Row]]:
    """Guarantees, assets, outages and complaints for the sites."""

    def batched(select: str, column: str, tail: str, params: tuple[object, ...]) -> list[Row]:
        groups = batchfetch.grouped(
            store, select, column, site_ids, key="site_id", tail=tail, params=params
        )
        return [row for sid in site_ids for row in groups.get(sid, [])]

    guarantee_rows = batched(
        "SELECT availability_guarantees.*, sites.code AS site_code,"
        " contractors.code AS contractor_code FROM availability_guarantees"
        " JOIN sites ON sites.id = availability_guarantees.site_id"
        " JOIN contractors ON contractors.id = availability_guarantees.contractor_id",
        "availability_guarantees.site_id",
        " AND availability_guarantees.status IN ('active', 'settled')"
        " AND availability_guarantees.period_start < ? AND ? < availability_guarantees.period_end"
        " ORDER BY availability_guarantees.code",
        (end.isoformat(), start.isoformat()),
    )
    guarantee_rows.sort(key=lambda r: (str(r["site_code"]), str(r["code"])))
    assets = batched(
        "SELECT * FROM assets",
        "assets.site_id",
        " AND status NOT IN ('planned', 'decommissioned') ORDER BY code",
        (),
    )
    outages = batched(
        "SELECT outages.*, assets.site_id AS site_id FROM outages"
        " JOIN assets ON assets.id = outages.asset_id",
        "assets.site_id",
        " AND outages.starts_at < ? AND (? < outages.ends_at OR outages.ends_at IS NULL)"
        " ORDER BY outages.starts_at, outages.code",
        (f"{end.isoformat()}T00:00:00Z", f"{start.isoformat()}T00:00:00Z"),
    )
    complaint_rows = batched(
        "SELECT noise_complaints.*, sites.code AS site_code,"
        " noise_receptors.site_id AS site_id FROM noise_complaints"
        " JOIN noise_receptors ON noise_receptors.id = noise_complaints.receptor_id"
        " JOIN sites ON sites.id = noise_receptors.site_id",
        "noise_receptors.site_id",
        " AND noise_complaints.received_on >= ? AND noise_complaints.received_on < ?"
        " ORDER BY noise_complaints.received_on, noise_complaints.code",
        (start.isoformat(), end.isoformat()),
    )
    complaint_rows.sort(key=lambda r: (str(r["site_code"]), str(r["received_on"]), str(r["code"])))
    return guarantee_rows, assets, outages, complaint_rows
