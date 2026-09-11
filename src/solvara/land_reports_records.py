"""Land reports: net gain, parcel register, recency, funds, works.

Split from ``land_reports`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``land_reports``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, land
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.sites import check_site_filter, require_site_filter
from solvara.store import Store
from solvara.timeutil import parse_day, whole_months_between
from solvara.units import format_milliunits, ratio_bp
from solvara.validity import horizon_months


def _gain_row(site: str, habitats: list[Payload], required_bp: int, parcels: int) -> Payload:
    baseline = entity.total_of(habitats, "baseline_units_milli")
    current = entity.total_of(habitats, "current_units_milli")
    target = entity.total_of(habitats, "target_units_milli")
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
        "achieved_count": entity.count_where(habitats, "status", "achieved"),
        "failed_count": entity.count_where(habitats, "status", "failed"),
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
    total_area = entity.total_of(parcels, "area_milli_ha")

    def breakdown(key: str, order: tuple[str, ...]) -> list[Payload]:
        rows: list[Payload] = []
        for value in order:
            group = [row for row in parcels if row[key] == value]
            if not group:
                continue
            area = entity.total_of(group, "area_milli_ha")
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
        due = horizon_months(anchor, months)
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
