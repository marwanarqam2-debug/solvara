"""Marine operations reporting.

Every report derives from the registers rather than restating
them: POB from completed transfers, charter money from the same
hire derivation settlement freezes, emissions from verified fuel
logs only, permit expiry from validity windows, and go/no-go rates
from decided windows. Each report names its bad-news field so the
CLI exits 1 while it stands — open critical incidents, completed
charters awaiting settlement, permits expired while still active,
unverified fuel, or proposed windows whose start has passed
undecided.
"""

from __future__ import annotations

from datetime import timedelta

from solvara import (
    entity,
    marine,
    marine_charters,
    marine_safety,
    marine_transfers,
    sites,
    validate,
)
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_window, parse_day
from solvara.units import format_cents, format_milliunits, half_up_div, mean_int, ratio_bp


def _site_params(store: Store, site_code: str | None) -> list[object]:
    sites.check_site_filter(store, site_code)
    return [site_code, site_code]


def pob_report(
    store: Store,
    *,
    site_code: str | None = None,
    vessel_code: str | None = None,
) -> Payload:
    """Persons on board per vessel against capacity, with the muster."""
    params = _site_params(store, site_code)
    vessel = validate.optional_code(vessel_code, "vessel")
    rows = store.fetch_all(
        "SELECT marine_vessels.*, sites.code AS site_code FROM marine_vessels"
        " JOIN sites ON sites.id = marine_vessels.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR marine_vessels.code = ?)"
        " AND marine_vessels.status != 'retired'"
        " ORDER BY marine_vessels.code",
        [*params, vessel, vessel],
    )
    vessels: list[Payload] = []
    over = 0
    for row in rows:
        pob = marine.pob_count(store, row["id"])
        boarded = entity.require_written(
            store.fetch_one(
                "SELECT COUNT(*) AS n FROM marine_transfers"
                " WHERE vessel_id = ? AND status = 'boarded'",
                (row["id"],),
            )
        )
        over += 1 if pob > int(row["pob_capacity"]) else 0
        vessels.append(
            {
                "vessel": row["code"],
                "site": row["site_code"],
                "vessel_kind": row["vessel_kind"],
                "status": row["status"],
                "pob": pob,
                "pob_capacity": int(row["pob_capacity"]),
                "utilisation_bp": ratio_bp(pob, int(row["pob_capacity"])),
                "boarded_transfers": int(boarded["n"]),
                "onboard": marine_transfers.onboard_persons(store, row["id"]),
            }
        )
    return {
        "vessel_count": len(vessels),
        "total_pob": sum(int(v["pob"]) for v in vessels),
        "total_capacity": sum(int(v["pob_capacity"]) for v in vessels),
        "over_capacity_count": over,
        "has_over_capacity": over > 0,
        "vessels": vessels,
    }


def charter_ledger(
    store: Store,
    *,
    site_code: str | None = None,
    vessel_code: str | None = None,
    status: str | None = None,
) -> Payload:
    """Chronological charter ledger; exits 1 on unsettled completions."""
    checked = validate.optional_choice(status, marine_charters.CHARTER_STATUSES, "status")
    params = _site_params(store, site_code)
    vessel = validate.optional_code(vessel_code, "vessel")
    rows = store.fetch_all(
        "SELECT marine_charters.*, marine_vessels.code AS vessel_code,"
        " sites.code AS site_code FROM marine_charters"
        " JOIN marine_vessels ON marine_vessels.id = marine_charters.vessel_id"
        " JOIN sites ON sites.id = marine_vessels.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR marine_vessels.code = ?)"
        " AND (? IS NULL OR marine_charters.status = ?)"
        " ORDER BY marine_charters.starts_on, marine_charters.code",
        [*params, vessel, vessel, checked, checked],
    )
    entries: list[Payload] = []
    totals = {name: 0 for name in marine_charters.CHARTER_STATUSES}
    for row in rows:
        amount = marine_charters.charter_amount_cents(row)
        if row["status"] == "settled":
            totals["settled"] += int(row["settled_amount_cents"])
        elif amount is not None:
            totals[str(row["status"])] += amount
        entries.append(
            {
                "date": row["starts_on"],
                "code": row["code"],
                "vessel": row["vessel_code"],
                "site": row["site_code"],
                "charterer": row["charterer"],
                "ends_on": row["ends_on"],
                "term_days": marine_charters.charter_term_days(row),
                "offhire_days": row["offhire_days"],
                "amount_due_cents": amount,
                "amount_due": format_cents(amount) if amount is not None else None,
                "settled_amount_cents": row["settled_amount_cents"],
                "status": row["status"],
            }
        )
    outstanding = totals["completed"]
    return {
        "count": len(entries),
        "completed_unsettled_cents": outstanding,
        "settled_cents": totals["settled"],
        "settled_share_bp": ratio_bp(totals["settled"], totals["settled"] + outstanding),
        "has_outstanding": outstanding > 0,
        "entries": entries,
    }


def window_report(
    store: Store,
    *,
    as_of: str,
    site_code: str | None = None,
    vessel_code: str | None = None,
) -> Payload:
    """Go/no-go record and margins; exits 1 on undecided past windows."""
    day = parse_day(as_of, "as_of")
    params = _site_params(store, site_code)
    vessel = validate.optional_code(vessel_code, "vessel")
    rows = store.fetch_all(
        "SELECT marine_weather_windows.*, sites.code AS site_code,"
        " marine_vessels.code AS vessel_code FROM marine_weather_windows"
        " JOIN sites ON sites.id = marine_weather_windows.site_id"
        " LEFT JOIN marine_vessels"
        " ON marine_vessels.id = marine_weather_windows.vessel_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR marine_vessels.code = ?)"
        " ORDER BY marine_weather_windows.starts_at, marine_weather_windows.code",
        [*params, vessel, vessel],
    )
    counts = {"proposed": 0, "go": 0, "no_go": 0, "cancelled": 0}
    overdue: list[str] = []
    wave_margins: list[int] = []
    entries: list[Payload] = []
    for row in rows:
        counts[str(row["status"])] += 1
        if row["status"] == "proposed" and str(row["starts_at"])[:10] < day.isoformat():
            overdue.append(str(row["code"]))
        if row["status"] in ("go", "no_go"):
            wave_margins.append(int(row["limit_wave_milli_m"]) - int(row["forecast_wave_milli_m"]))
        entries.append(
            {
                "code": row["code"],
                "site": row["site_code"],
                "vessel": row["vessel_code"],
                "starts_at": row["starts_at"],
                "ends_at": row["ends_at"],
                "status": row["status"],
                "decision_reason": row["decision_reason"],
            }
        )
    decided = counts["go"] + counts["no_go"]
    return {
        "as_of": day.isoformat(),
        "window_count": len(entries),
        "proposed_count": counts["proposed"],
        "go_count": counts["go"],
        "no_go_count": counts["no_go"],
        "cancelled_count": counts["cancelled"],
        "go_rate_bp": ratio_bp(counts["go"], decided),
        "mean_wave_margin_milli_m": mean_int(wave_margins),
        "overdue_proposed": overdue,
        "has_overdue_proposed": bool(overdue),
        "windows": entries,
    }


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
    params = _site_params(store, site_code)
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
    horizon = day + timedelta(days=within_days)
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
    params = _site_params(store, site_code)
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
    params = _site_params(store, site_code)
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


def ops_report(
    store: Store,
    *,
    as_of: str,
    site_code: str | None = None,
) -> Payload:
    """One-page marine operations picture as of a date.

    Composes the register derivations: fleet by status, live
    charters, POB, decided windows, open incidents, permit expiry
    and verified emissions. Exits 1 while any composed bad-news
    field stands.
    """
    day = parse_day(as_of, "as_of")
    params = _site_params(store, site_code)
    fleet = store.fetch_all(
        "SELECT marine_vessels.status AS status, COUNT(*) AS n"
        " FROM marine_vessels JOIN sites ON sites.id = marine_vessels.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " GROUP BY marine_vessels.status ORDER BY marine_vessels.status",
        params,
    )
    pob = pob_report(store, site_code=site_code)
    ledger = charter_ledger(store, site_code=site_code)
    windows = window_report(store, as_of=day.isoformat(), site_code=site_code)
    permits = permit_report(store, as_of=day.isoformat(), site_code=site_code)
    incidents = incident_report(store, site_code=site_code)
    emissions = emissions_report(store, site_code=site_code)
    issues: list[str] = []
    if incidents["has_open_critical"]:
        issues.append("open_critical_incidents")
    if ledger["has_outstanding"]:
        issues.append("charter_settlement_outstanding")
    if permits["lapsed_count"]:
        issues.append("permits_lapsed")
    if windows["has_overdue_proposed"]:
        issues.append("weather_windows_undecided")
    if emissions["has_unverified"]:
        issues.append("fuel_logs_unverified")
    if pob["has_over_capacity"]:
        issues.append("pob_over_capacity")
    return {
        "as_of": day.isoformat(),
        "site": site_code,
        "fleet_by_status": {str(row["status"]): int(row["n"]) for row in fleet},
        "vessel_count": pob["vessel_count"],
        "total_pob": pob["total_pob"],
        "total_pob_capacity": pob["total_capacity"],
        "charter_count": ledger["count"],
        "charter_settled_cents": ledger["settled_cents"],
        "charter_outstanding_cents": ledger["completed_unsettled_cents"],
        "go_count": windows["go_count"],
        "no_go_count": windows["no_go_count"],
        "go_rate_bp": windows["go_rate_bp"],
        "open_incidents": incidents["open_count"],
        "open_critical_incidents": incidents["open_critical_count"],
        "near_miss_count": incidents["near_miss_count"],
        "active_permits": permits["active_count"],
        "expiring_permits": permits["expiring_count"],
        "lapsed_permits": permits["lapsed_count"],
        "verified_fuel_logs": emissions["verified_logs"],
        "co2_grams": emissions["co2_grams"],
        "co2_kg": emissions["co2_kg"],
        "issues": issues,
        "has_issues": bool(issues),
    }
