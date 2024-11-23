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

from solvara import (
    batchfetch,
    entity,
    marine_charters,
    sites,
    validate,
)
from solvara.marine_compliance_reports import (
    emissions_report as emissions_report,
)
from solvara.marine_compliance_reports import (
    incident_report as incident_report,
)
from solvara.marine_compliance_reports import (
    permit_report as permit_report,
)
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import parse_day
from solvara.units import format_cents, mean_int, ratio_bp


def pob_report(
    store: Store,
    *,
    site_code: str | None = None,
    vessel_code: str | None = None,
) -> Payload:
    """Persons on board per vessel against capacity, with the muster."""
    params = sites.site_filter_params(store, site_code)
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
    # Batched: completed movements and boarded counts for every
    # vessel in two queries, not three queries per vessel. POB and
    # the muster derive from the same completed movements
    # marine.pob_count/onboard_persons read per vessel.
    vessel_ids = [row["id"] for row in rows]
    movements = batchfetch.grouped(
        store,
        "SELECT vessel_id, person_name, direction FROM marine_transfers",
        "marine_transfers.vessel_id",
        vessel_ids,
        key="vessel_id",
        tail=" AND status = 'completed' ORDER BY vessel_id, completed_at, id",
    )
    boarded_by_vessel = batchfetch.totals(
        store,
        "SELECT vessel_id, COUNT(*) AS n FROM marine_transfers",
        "marine_transfers.vessel_id",
        vessel_ids,
        key="vessel_id",
        tail=" AND status = 'boarded' GROUP BY vessel_id",
    )
    vessels: list[Payload] = []
    over = 0
    for row in rows:
        vessel_movements = movements.get(row["id"], [])
        pob = sum(1 if move["direction"] == "embark" else -1 for move in vessel_movements)
        boarded = boarded_by_vessel.get(row["id"], {"n": 0})
        latest: dict[str, tuple[str, str]] = {}
        for move in vessel_movements:
            latest[str(move["person_name"]).lower()] = (
                str(move["person_name"]),
                str(move["direction"]),
            )
        onboard = sorted(name for name, direction in latest.values() if direction == "embark")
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
                "onboard": onboard,
            }
        )
    return {
        "vessel_count": len(vessels),
        "total_pob": entity.total_of(vessels, "pob"),
        "total_capacity": entity.total_of(vessels, "pob_capacity"),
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
    params = sites.site_filter_params(store, site_code)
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
    params = sites.site_filter_params(store, site_code)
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
    params = sites.site_filter_params(store, site_code)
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
