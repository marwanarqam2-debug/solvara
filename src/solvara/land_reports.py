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
from solvara.sites import get_site_row
from solvara.store import Store
from solvara.timeutil import add_months, parse_day, whole_months_between
from solvara.units import format_cents, format_milliunits, ratio_bp
from solvara.validate import optional_code, require_choice


def _site_filter(store: Store, site_code: str | None) -> None:
    if site_code is not None:
        get_site_row(store, site_code)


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
    _site_filter(store, site_code)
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
    _site_filter(store, site_code)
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
