"""Marine permit, incident and emissions reporting.

Split from ``marine_reports`` at the compliance seam: permit
expiry from validity windows, open incidents with criticals
named, and emissions from verified fuel logs only. Each report
names its bad-news field so the CLI exits 1 while it stands.
"""

from __future__ import annotations

from solvara import entity, marine_safety, sites, validate
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_window, parse_day
from solvara.units import format_milliunits, half_up_div, ratio_bp
from solvara.validity import horizon_day


def permit_report(
    store: Store,
    *,
    as_of: str,
    within_days: int = 30,
    site_code: str | None = None,
) -> Payload:
    """Active permits expiring soon or already lapsed; exits 1 on either."""
    day = parse_day(as_of, "as_of")
    if within_days < 0:
        raise ValidationError("within_days must not be negative", code="negative_value")
    params = sites.site_filter_params(store, site_code)
    rows = store.fetch_all(
        "SELECT marine_permits.*, sites.code AS site_code,"
        " marine_vessels.code AS vessel_code FROM marine_permits"
        " JOIN sites ON sites.id = marine_permits.site_id"
        " LEFT JOIN marine_vessels ON marine_vessels.id = marine_permits.vessel_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " AND marine_permits.status IN ('active','suspended')"
        " ORDER BY marine_permits.valid_to, marine_permits.code",
        params,
    )
    horizon = horizon_day(day, within_days)
    entries: list[Payload] = []
    expiring = 0
    lapsed = 0
    for row in rows:
        valid_to = parse_day(str(row["valid_to"]))
        state = "lapsed" if valid_to <= day else "expiring" if valid_to <= horizon else "current"
        expiring += 1 if state == "expiring" else 0
        lapsed += 1 if state == "lapsed" else 0
        entries.append(
            {
                "code": row["code"],
                "site": row["site_code"],
                "vessel": row["vessel_code"],
                "permit_kind": row["permit_kind"],
                "authority": row["authority"],
                "valid_from": row["valid_from"],
                "valid_to": row["valid_to"],
                "days_remaining": (valid_to - day).days,
                "expiry_state": state,
                "status": row["status"],
            }
        )
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "active_count": len(entries),
        "expiring_count": expiring,
        "lapsed_count": lapsed,
        "has_expiry_risk": expiring + lapsed > 0,
        "permits": entries,
    }


def incident_report(
    store: Store,
    *,
    site_code: str | None = None,
    vessel_code: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    """Incident and near-miss record; exits 1 while a critical is open."""
    start, end = day_window(from_on, to_on)
    params = sites.site_filter_params(store, site_code)
    vessel = validate.optional_code(vessel_code, "vessel")
    rows = store.fetch_all(
        "SELECT marine_incidents.*, marine_vessels.code AS vessel_code,"
        " sites.code AS site_code FROM marine_incidents"
        " JOIN marine_vessels ON marine_vessels.id = marine_incidents.vessel_id"
        " JOIN sites ON sites.id = marine_incidents.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR marine_vessels.code = ?)"
        " AND (? IS NULL OR substr(marine_incidents.occurred_at, 1, 10) >= ?)"
        " AND (? IS NULL OR substr(marine_incidents.occurred_at, 1, 10) <= ?)"
        " ORDER BY marine_incidents.occurred_at, marine_incidents.code",
        [*params, vessel, vessel, start, start, end, end],
    )
    entries: list[Payload] = [
        {
            "code": row["code"],
            "vessel": row["vessel_code"],
            "site": row["site_code"],
            "incident_kind": row["incident_kind"],
            "severity": row["severity"],
            "occurred_at": row["occurred_at"],
            "persons_involved": int(row["persons_involved"]),
            "lost_time_milli_hours": int(row["lost_time_milli_hours"]),
            "status": row["status"],
        }
        for row in rows
    ]
    near_misses = sum(1 for e in entries if e["incident_kind"] == "near_miss")
    open_critical = sum(
        1 for e in entries if e["severity"] == "critical" and e["status"] != "closed"
    )
    by_kind = entity.grouped_rows(
        entries,
        "incident_kind",
        lambda group: {
            "incidents": len(group),
            "open": sum(1 for e in group if e["status"] != "closed"),
            "lost_time_milli_hours": sum(int(e["lost_time_milli_hours"]) for e in group),
        },
    )
    return {
        "from": start,
        "to": end,
        "incident_count": len(entries),
        "near_miss_count": near_misses,
        "near_miss_share_bp": ratio_bp(near_misses, len(entries)),
        "open_count": sum(1 for e in entries if e["status"] != "closed"),
        "open_critical_count": open_critical,
        "has_open_critical": open_critical > 0,
        "persons_involved": sum(int(e["persons_involved"]) for e in entries),
        "lost_time_milli_hours": sum(int(e["lost_time_milli_hours"]) for e in entries),
        "by_kind": by_kind,
        "incidents": entries,
    }


def emissions_report(
    store: Store,
    *,
    site_code: str | None = None,
    vessel_code: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    """Verified fuel burn and CO2 by vessel/fuel; exits 1 if unverified."""
    start, end = day_window(from_on, to_on)
    params = sites.site_filter_params(store, site_code)
    vessel = validate.optional_code(vessel_code, "vessel")
    rows = store.fetch_all(
        "SELECT marine_fuel_logs.*, marine_vessels.code AS vessel_code,"
        " sites.code AS site_code FROM marine_fuel_logs"
        " JOIN marine_vessels ON marine_vessels.id = marine_fuel_logs.vessel_id"
        " JOIN sites ON sites.id = marine_vessels.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR marine_vessels.code = ?)"
        " AND (? IS NULL OR marine_fuel_logs.recorded_on >= ?)"
        " AND (? IS NULL OR marine_fuel_logs.recorded_on <= ?)"
        " ORDER BY marine_fuel_logs.recorded_on, marine_fuel_logs.code",
        [*params, vessel, vessel, start, start, end, end],
    )
    verified: list[Payload] = []
    unverified = 0
    for row in rows:
        if row["status"] == "recorded":
            unverified += 1
        if row["status"] != "verified":
            continue
        verified.append(
            {
                "code": row["code"],
                "vessel": row["vessel_code"],
                "site": row["site_code"],
                "recorded_on": row["recorded_on"],
                "fuel_kind": row["fuel_kind"],
                "quantity_milli_l": int(row["quantity_milli_l"]),
                "distance_milli_nm": int(row["distance_milli_nm"]),
                "operating_milli_hours": int(row["operating_milli_hours"]),
                "co2_grams": marine_safety.co2_grams(
                    str(row["fuel_kind"]), int(row["quantity_milli_l"])
                ),
            }
        )

    def totals(group: list[Payload]) -> dict[str, object]:
        distance = sum(int(e["distance_milli_nm"]) for e in group)
        grams = sum(int(e["co2_grams"]) for e in group)
        return {
            "logs": len(group),
            "quantity_milli_l": sum(int(e["quantity_milli_l"]) for e in group),
            "distance_milli_nm": distance,
            "co2_grams": grams,
            "co2_kg": format_milliunits(grams),
            "co2_grams_per_nm": half_up_div(grams * 1000, distance) if distance else None,
        }

    total = totals(verified)
    return {
        "from": start,
        "to": end,
        "verified_logs": len(verified),
        "unverified_logs": unverified,
        "has_unverified": unverified > 0,
        "quantity_milli_l": total["quantity_milli_l"],
        "distance_milli_nm": total["distance_milli_nm"],
        "co2_grams": total["co2_grams"],
        "co2_kg": total["co2_kg"],
        "co2_grams_per_nm": total["co2_grams_per_nm"],
        "by_vessel": entity.grouped_rows(verified, "vessel", totals),
        "by_fuel": entity.grouped_rows(verified, "fuel_kind", totals),
        "logs": verified,
    }
