"""Grid-forming reporting: fleet inertia position and contracts.

Reports derive from the same presenters ``show`` uses.  The fleet
report answers the operator's question -- how much synthetic
inertia is actually online, proven and sold -- and exits 1 when an
active unit's tuning is unproven, an active unit is suspended or
unsold, or committed watts exceed headroom.  The contract report
exits 1 on draft settlements, active contracts with no verified
response event, non-compliant verified events, or contracts
expiring within thirty days of the report date.
"""

from __future__ import annotations

from datetime import timedelta

from solvara import gridforming
from solvara import gridforming_delivery as delivery
from solvara import gridforming_services as services
from solvara.entity_decisions import count_flag, count_where, total_of
from solvara.render import Payload
from solvara.sites import require_site_filter
from solvara.store import Store
from solvara.timeutil import date_or_today, parse_day
from solvara.units import half_up_div

EXPIRY_WINDOW_DAYS = 30


def fleet_report(
    store: Store, *, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    require_site_filter(store, site_code)
    ids = {
        str(row["code"]): row["id"]
        for row in store.fetch_all("SELECT id, code FROM gf_units")
    }
    rows: list[Payload] = []
    for unit in gridforming.list_units(store, site_code=site_code):
        proven = gridforming.tuning_proven(store, ids[str(unit["code"])])
        active = unit["status"] == "active"
        rows.append(
            {
                "unit": unit["code"],
                "site": unit["site"],
                "control_mode": unit["control_mode"],
                "status": unit["status"],
                "rated_w": unit["rated_w"],
                "headroom_w": unit["headroom_w"],
                "committed_w": unit["committed_w"],
                "kinetic_energy_ws": unit["kinetic_energy_ws"],
                "inertia_milli_s": unit["inertia_milli_s"],
                "verified_tests": unit["verified_tests"],
                "tuning_proven": proven,
                "unproven": active and not proven,
                "unsold": active and int(unit["committed_w"]) == 0,
                "overcommitted": int(unit["committed_w"]) > int(unit["headroom_w"]),
            }
        )
    active_rows = [row for row in rows if row["status"] == "active"]
    rated = total_of(active_rows, "rated_w")
    weighted = (
        half_up_div(
            sum(int(row["rated_w"]) * int(row["inertia_milli_s"]) for row in active_rows), rated
        )
        if rated
        else None
    )
    return {
        "as_of": date_or_today(as_of, "as_of").isoformat(),
        "unit_count": len(rows),
        "active_count": len(active_rows),
        "suspended_count": count_where(rows, "status", "suspended"),
        "active_rated_w": rated,
        "active_headroom_w": total_of(active_rows, "headroom_w"),
        "committed_w": total_of(active_rows, "committed_w"),
        "kinetic_energy_ws": total_of(active_rows, "kinetic_energy_ws"),
        "weighted_inertia_milli_s": weighted,
        "unproven_count": count_flag(rows, "unproven"),
        "unsold_count": count_flag(rows, "unsold"),
        "has_fleet_concern": any(
            bool(row["unproven"] or row["unsold"] or row["overcommitted"]) for row in rows
        )
        or count_where(rows, "status", "suspended") > 0,
        "units": rows,
    }


def contract_report(
    store: Store, *, unit_code: str | None = None, as_of: str | None = None
) -> Payload:
    if unit_code is not None:
        gridforming.unit_row(store, unit_code)
    day = date_or_today(as_of, "as_of")
    noncompliant: dict[str, int] = {}
    for event in delivery.list_events(store, status="verified"):
        if event["contract"] and not event["compliant"]:
            key = str(event["contract"])
            noncompliant[key] = noncompliant.get(key, 0) + 1
    rows: list[Payload] = []
    for contract in services.list_contracts(store, unit_code=unit_code):
        active = contract["status"] == "active"
        expiring = active and parse_day(str(contract["ends_on"])) <= day + timedelta(
            days=EXPIRY_WINDOW_DAYS
        )
        silent = active and int(contract["verified_events"]) == 0
        rows.append(
            {
                "contract": contract["code"],
                "unit": contract["unit"],
                "buyer": contract["buyer"],
                "service": contract["service"],
                "status": contract["status"],
                "ends_on": contract["ends_on"],
                "committed_w": contract["committed_w"],
                "verified_events": contract["verified_events"],
                "noncompliant_events": noncompliant.get(str(contract["code"]), 0),
                "draft_settlements": contract["draft_settlements"],
                "confirmed_amount_cents": contract["confirmed_amount_cents"],
                "expiring_soon": expiring,
                "silent": silent,
            }
        )
    active_rows = [row for row in rows if row["status"] == "active"]
    return {
        "as_of": day.isoformat(),
        "contract_count": len(rows),
        "active_count": len(active_rows),
        "active_committed_w": total_of(active_rows, "committed_w"),
        "verified_events": total_of(rows, "verified_events"),
        "noncompliant_events": total_of(rows, "noncompliant_events"),
        "draft_settlement_count": total_of(rows, "draft_settlements"),
        "confirmed_amount_cents": total_of(rows, "confirmed_amount_cents"),
        "expiring_soon_count": count_flag(rows, "expiring_soon"),
        "has_contract_concern": any(
            bool(row["silent"] or row["expiring_soon"])
            or int(row["draft_settlements"]) > 0
            or int(row["noncompliant_events"]) > 0
            for row in rows
        ),
        "contracts": rows,
    }
