"""Land reports: net gain, parcel register, recency, funds, works.

Net gain is judged per site against a required gain (10% by
default, the usual biodiversity-net-gain floor): baseline, current
and target unit scores are summed over every habitat on the site —
failed habitats stay in the baseline, so failure cannot shrink the
denominator — and the report flags any site whose current gain sits
below the requirement. The parcel register breaks the estate down
by use and status. Survey recency names parcels whose latest
verified survey is older than the allowed interval (or missing once
the parcel itself is older than that interval). Fund utilisation
shows, per fund and year, how much of the annual amount is
committed, paid and still free. The works ledger is the
chronological export of land works with cost totals by status.
"""

from __future__ import annotations  # noqa: I001

from solvara import community, entity, land, land_ops
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.sites import check_site_filter, require_site_filter
from solvara.store import Store
from solvara.timeutil import optional_day, parse_day
from solvara.units import format_cents, ratio_bp
from solvara.validate import require_choice

from solvara.land_reports_records import (
    _gain_row as _gain_row,
    net_gain_summary as net_gain_summary,
    parcel_register as parcel_register,
    survey_recency as survey_recency,
)


def fund_utilisation(
    store: Store,
    *,
    year: int,
    site_code: str | None = None,
    fund_code: str | None = None,
) -> Payload:
    """Per-fund committed/paid/remaining against the annual amount."""
    community.require_year(year)
    require_site_filter(store, site_code)
    check_site_filter(store, site_code)
    if fund_code is not None:
        community.fund_row(store, fund_code)
    rows: list[Payload] = []
    for fund in community.list_funds(store, site_code=site_code):
        if fund_code is not None and fund["code"] != fund_code:
            continue
        grants = [
            grant
            for grant in community.list_grants(store, fund_code=str(fund["code"]))
            if grant["application_year"] == year
        ]
        annual = int(fund["annual_amount_cents"])

        def total(statuses: tuple[str, ...], grants: list[Payload] = grants) -> int:
            return sum(
                int(grant["amount_cents"]) for grant in grants if grant["status"] in statuses
            )

        committed = total(community.COMMITTED_STATUSES)
        rows.append(
            {
                "fund": fund["code"],
                "site": fund["site"],
                "currency": fund["currency"],
                "status": fund["status"],
                "year": year,
                "annual_amount_cents": annual,
                "annual_amount": format_cents(annual),
                "committed_cents": committed,
                "approved_cents": total(("approved",)),
                "paid_cents": total(("paid",)),
                "pending_cents": total(("applied",)),
                "rejected_cents": total(("rejected",)),
                "remaining_cents": annual - committed,
                "remaining": format_cents(annual - committed),
                "utilisation_bp": ratio_bp(committed, annual),
                "grant_count": len(grants),
                "beneficiaries": sorted({str(g["beneficiary"]) for g in grants}),
            }
        )
    return {
        "year": year,
        "site": site_code,
        "fund": fund_code,
        "fund_count": len(rows),
        "annual_amount_cents": entity.total_of(rows, "annual_amount_cents"),
        "committed_cents": entity.total_of(rows, "committed_cents"),
        "paid_cents": entity.total_of(rows, "paid_cents"),
        "remaining_cents": entity.total_of(rows, "remaining_cents"),
        "funds": rows,
    }


def works_ledger(
    store: Store,
    *,
    parcel_code: str | None = None,
    site_code: str | None = None,
    status: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    """Chronological land-works export with cost totals by status/type."""
    require_site_filter(store, site_code)
    check_site_filter(store, site_code)
    if parcel_code is not None:
        land.parcel_row(store, parcel_code)
    if status is not None:
        require_choice(status, land_ops.WORK_STATUSES, "status")
    start = optional_day(from_on, "from")
    end = optional_day(to_on, "to")
    if start and end and end < start:
        raise ValidationError(f"to {end} precedes from {start}", code="bad_period")
    works = [
        work
        for work in land_ops.list_works(
            store, parcel_code=parcel_code, site_code=site_code, status=status
        )
        if (start is None or str(work["planned_on"]) >= start)
        and (end is None or str(work["planned_on"]) <= end)
    ]
    entries = [
        {
            "date": work["planned_on"],
            "code": work["code"],
            "parcel": work["parcel"],
            "site": work["site"],
            "work_type": work["work_type"],
            "contractor": work["contractor"],
            "cost_cents": work["cost_cents"],
            "cost": work["cost"],
            "status": work["status"],
            "completed_on": work["completed_on"],
            "days_late": work["days_late"],
        }
        for work in works
    ]

    def grouped(key: str, order: tuple[str, ...]) -> list[Payload]:
        return [
            {
                key: value,
                "count": len(group),
                "cost_cents": entity.total_of(group, "cost_cents"),
            }
            for value in order
            if (group := [work for work in works if work[key] == value])
        ]

    completed_cents = sum(
        int(work["cost_cents"]) for work in works if work["status"] == "completed"
    )
    open_cents = sum(
        int(work["cost_cents"]) for work in works if work["status"] in ("planned", "in_progress")
    )
    return {
        "parcel": parcel_code,
        "site": site_code,
        "status": status,
        "from_on": start,
        "to_on": end,
        "count": len(entries),
        "completed_cents": completed_cents,
        "completed_cost": format_cents(completed_cents),
        "open_cents": open_cents,
        "cancelled_cents": sum(
            int(work["cost_cents"]) for work in works if work["status"] == "cancelled"
        ),
        "by_status": grouped("status", land_ops.WORK_STATUSES),
        "by_type": grouped("work_type", land_ops.WORK_TYPES),
        "contractors": sorted({str(work["contractor"]) for work in works}),
        "entries": entries,
    }


def grazing_summary(
    store: Store, *, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    """Active grazing pressure and rent per site, as of a date."""
    require_site_filter(store, site_code)
    check_site_filter(store, site_code)
    day = parse_day(as_of, "as_of") if as_of else None
    agreements = land_ops.list_grazing(store, site_code=site_code)
    active = [
        row
        for row in agreements
        if row["status"] == "active"
        and (day is None or str(row["starts_on"]) <= day.isoformat() < str(row["ends_on"]))
    ]
    by_site: dict[str, list[Payload]] = {}
    for row in active:
        by_site.setdefault(str(row["site"]), []).append(row)
    rows = [
        {
            "site": name,
            "agreement_count": len(group),
            "head_count": entity.total_of(group, "head_count"),
            "rent_cents": entity.total_of(group, "rent_cents"),
            "livestock_types": sorted({str(row["livestock_type"]) for row in group}),
        }
        for name, group in sorted(by_site.items())
    ]
    return {
        "as_of": day.isoformat() if day else None,
        "site": site_code,
        "active_count": len(active),
        "head_count": entity.total_of(active, "head_count"),
        "rent_cents": entity.total_of(active, "rent_cents"),
        "rent": format_cents(entity.total_of(active, "rent_cents")),
        "sites": rows,
        "agreements": [
            {
                "code": row["code"],
                "parcel": row["parcel"],
                "site": row["site"],
                "grazier": row["grazier"],
                "livestock_type": row["livestock_type"],
                "head_count": row["head_count"],
                "head_per_ha_milli": row["head_per_ha_milli"],
                "starts_on": row["starts_on"],
                "ends_on": row["ends_on"],
                "rent_cents": row["rent_cents"],
            }
            for row in active
        ],
    }
