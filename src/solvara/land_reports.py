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

from __future__ import annotations

from solvara import community, land, land_ops
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.sites import check_site_filter, require_site_filter
from solvara.store import Store
from solvara.timeutil import add_months, parse_day, whole_months_between
from solvara.units import format_cents, format_milliunits, ratio_bp
from solvara.validate import require_choice


def _gain_row(site: str, habitats: list[Payload], required_bp: int, parcels: int) -> Payload:
    baseline = sum(int(row["baseline_units_milli"]) for row in habitats)
    current = sum(int(row["current_units_milli"]) for row in habitats)
    target = sum(int(row["target_units_milli"]) for row in habitats)
    gain = land.net_gain_bp(current, baseline)
    return {
        "site": site,
        "parcel_count": parcels,
        "habitat_count": len(habitats),
        "baseline_units_milli": baseline,
        "baseline_units": format_milliunits(baseline),
        "current_units_milli": current,
        "current_units": format_milliunits(current),
        "target_units_milli": target,
        "target_units": format_milliunits(target),
        "net_gain_bp": gain,
        "target_gain_bp": land.net_gain_bp(target, baseline),
        "required_gain_bp": required_bp,
        "meets_required": gain is not None and gain >= required_bp,
        "achieved_count": sum(1 for row in habitats if row["status"] == "achieved"),
        "failed_count": sum(1 for row in habitats if row["status"] == "failed"),
        "shortfall_units_milli": max(target - current, 0),
    }


def net_gain_summary(
    store: Store,
    *,
    site_code: str | None = None,
    required_gain_bp: int = 1_000,
) -> Payload:
    """Baseline vs current vs target per site; flag below-required gain."""
    if not 0 <= required_gain_bp <= 100_000:
        raise ValidationError("required_gain must be 0%..1000%", code="bad_threshold")
    require_site_filter(store, site_code)
    check_site_filter(store, site_code)
    habitats = land.list_habitats(store, site_code=site_code)
    parcels = land.list_parcels(store, site_code=site_code)
    by_site: dict[str, list[Payload]] = {}
    for habitat in habitats:
        by_site.setdefault(str(habitat["site"]), []).append(habitat)
    parcel_counts: dict[str, int] = {}
    for parcel in parcels:
        parcel_counts[str(parcel["site"])] = parcel_counts.get(str(parcel["site"]), 0) + 1
    site_names = sorted(set(by_site) | set(parcel_counts))
    if site_code is not None and site_code not in site_names:
        site_names = [site_code]
    rows = [
        _gain_row(name, by_site.get(name, []), required_gain_bp, parcel_counts.get(name, 0))
        for name in site_names
    ]
    overall = _gain_row(site_code or "all", habitats, required_gain_bp, len(parcels))
    below = [row for row in rows if not row["meets_required"]]
    return {
        "site": site_code,
        "required_gain_bp": required_gain_bp,
        "site_count": len(rows),
        "below_required_count": len(below),
        "below_required": bool(below),
        "baseline_units_milli": overall["baseline_units_milli"],
        "current_units_milli": overall["current_units_milli"],
        "target_units_milli": overall["target_units_milli"],
        "net_gain_bp": overall["net_gain_bp"],
        "target_gain_bp": overall["target_gain_bp"],
        "sites": rows,
    }


def parcel_register(
    store: Store,
    *,
    site_code: str | None = None,
    status: str | None = None,
    current_use: str | None = None,
) -> Payload:
    """Every parcel with area totals broken down by use and status."""
    require_site_filter(store, site_code)
    check_site_filter(store, site_code)
    parcels = land.list_parcels(store, site_code=site_code, status=status, current_use=current_use)
    total_area = sum(int(row["area_milli_ha"]) for row in parcels)

    def breakdown(key: str, order: tuple[str, ...]) -> list[Payload]:
        rows: list[Payload] = []
        for value in order:
            group = [row for row in parcels if row[key] == value]
            if not group:
                continue
            area = sum(int(row["area_milli_ha"]) for row in group)
            rows.append(
                {
                    key: value,
                    "parcel_count": len(group),
                    "area_milli_ha": area,
                    "area_ha": format_milliunits(area),
                    "share_bp": ratio_bp(area, total_area),
                }
            )
        return rows

    return {
        "site": site_code,
        "status": status,
        "current_use": current_use,
        "parcel_count": len(parcels),
        "total_area_milli_ha": total_area,
        "total_area_ha": format_milliunits(total_area),
        "habitat_area_milli_ha": sum(
            int(row["area_milli_ha"])
            for row in parcels
            if row["current_use"] in ("habitat", "grazing")
        ),
        "by_use": breakdown("current_use", land.PARCEL_USES),
        "by_status": breakdown("status", land.PARCEL_STATUSES),
        "by_grade": breakdown("land_grade", land.LAND_GRADES),
        "parcels": [
            {
                "parcel": row["code"],
                "site": row["site"],
                "area_milli_ha": row["area_milli_ha"],
                "area_ha": row["area_ha"],
                "current_use": row["current_use"],
                "land_grade": row["land_grade"],
                "status": row["status"],
                "acquired_on": row["acquired_on"],
                "habitat_count": row["habitat_count"],
                "net_gain_bp": row["net_gain_bp"],
                "latest_survey_on": row["latest_survey_on"],
            }
            for row in parcels
        ],
    }


def survey_recency(
    store: Store,
    *,
    as_of: str,
    months: int = 12,
    site_code: str | None = None,
) -> Payload:
    """Parcels whose verified-survey evidence is older than ``months``.

    The clock runs from the latest verified/locked survey, or from
    acquisition when a parcel has never been surveyed, so a newly
    acquired parcel is not stale on day one. Draft surveys do not
    reset the clock. Returned parcels are out of scope.
    """
    day = parse_day(as_of, "as_of")
    if months <= 0:
        raise ValidationError("months must be positive", code="non_positive_value")
    require_site_filter(store, site_code)
    check_site_filter(store, site_code)
    rows: list[Payload] = []
    for parcel in land.list_parcels(store, site_code=site_code):
        if parcel["status"] == "returned":
            continue
        latest = parcel["latest_survey_on"]
        anchor = parse_day(str(latest or parcel["acquired_on"]))
        due = add_months(anchor, months)
        rows.append(
            {
                "parcel": parcel["code"],
                "site": parcel["site"],
                "current_use": parcel["current_use"],
                "status": parcel["status"],
                "acquired_on": parcel["acquired_on"],
                "latest_survey_on": latest,
                "survey_count": parcel["survey_count"],
                "months_since_evidence": whole_months_between(anchor, day),
                "due_on": due.isoformat(),
                "stale": day > due,
            }
        )
    rows.sort(key=lambda row: (not row["stale"], str(row["due_on"]), str(row["parcel"])))
    stale = [row for row in rows if row["stale"]]
    return {
        "as_of": day.isoformat(),
        "site": site_code,
        "months": months,
        "parcel_count": len(rows),
        "stale_count": len(stale),
        "never_surveyed_count": sum(1 for row in rows if not row["latest_survey_on"]),
        "stale_found": bool(stale),
        "parcels": rows,
    }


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
        "annual_amount_cents": sum(int(row["annual_amount_cents"]) for row in rows),
        "committed_cents": sum(int(row["committed_cents"]) for row in rows),
        "paid_cents": sum(int(row["paid_cents"]) for row in rows),
        "remaining_cents": sum(int(row["remaining_cents"]) for row in rows),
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
    start = parse_day(from_on, "from").isoformat() if from_on else None
    end = parse_day(to_on, "to").isoformat() if to_on else None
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
                "cost_cents": sum(int(work["cost_cents"]) for work in group),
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
            "head_count": sum(int(row["head_count"]) for row in group),
            "rent_cents": sum(int(row["rent_cents"]) for row in group),
            "livestock_types": sorted({str(row["livestock_type"]) for row in group}),
        }
        for name, group in sorted(by_site.items())
    ]
    return {
        "as_of": day.isoformat() if day else None,
        "site": site_code,
        "active_count": len(active),
        "head_count": sum(int(row["head_count"]) for row in active),
        "rent_cents": sum(int(row["rent_cents"]) for row in active),
        "rent": format_cents(sum(int(row["rent_cents"]) for row in active)),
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
