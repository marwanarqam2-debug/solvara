"""Guarantee exposure report: who is below their guarantee so far.

Every active guarantee is measured over the slice of its period that
has elapsed as of the report date (``[period_start, min(as_of,
period_end))``) with the same unioned, capacity-weighted method as
final measurement, so the at-risk flag is an early warning in the
same units the settlement will use. Exposure prices the shortfall
seen so far at the guarantee's LD rate and cap; it is what would be
owed if the period ended today at today's measured availability, not
a forecast. Settled guarantees contribute their final LD total.
"""

from __future__ import annotations

from solvara import availability, entity, guarantees, validate
from solvara.contractors import contractor_row
from solvara.errors import ConflictError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Store
from solvara.timeutil import parse_day
from solvara.units import format_bp, format_cents


def guarantee_report(
    store: Store,
    *,
    as_of: str,
    site_code: str | None = None,
    contractor_code: str | None = None,
) -> Payload:
    report_day = parse_day(as_of, "as_of")
    site_filter = validate.optional_code(site_code, "site")
    site_id = int(get_site_row(store, site_filter)["id"]) if site_filter else None
    contractor_filter = validate.optional_code(contractor_code, "contractor")
    contractor_id = (
        int(contractor_row(store, contractor_filter)["id"]) if contractor_filter else None
    )
    rows = store.fetch_all(
        "SELECT availability_guarantees.*, sites.code AS site_code,"
        " contractors.code AS contractor_code FROM availability_guarantees"
        " JOIN sites ON sites.id = availability_guarantees.site_id"
        " JOIN contractors ON contractors.id = availability_guarantees.contractor_id"
        " WHERE (? IS NULL OR availability_guarantees.site_id = ?)"
        " AND (? IS NULL OR availability_guarantees.contractor_id = ?)"
        " ORDER BY availability_guarantees.period_start, availability_guarantees.code",
        (site_id, site_id, contractor_id, contractor_id),
    )
    entries: list[Payload] = []
    settled_ld_cents = 0
    counts = {"draft": 0, "active": 0, "settled": 0, "void": 0}
    for row in rows:
        status = str(row["status"])
        counts[status] += 1
        if status == "settled":
            settled_ld_cents += int(row["ld_cents"] or 0)
        if status != "active":
            continue
        start = parse_day(str(row["period_start"]))
        end = parse_day(str(row["period_end"]))
        window = availability.partial_window(start, end, report_day)
        entry: Payload = {
            "code": row["code"],
            "site": row["site_code"],
            "contractor": row["contractor_code"],
            "period_start": row["period_start"],
            "period_end": row["period_end"],
            "guaranteed_bp": int(row["guaranteed_bp"]),
            "guaranteed_percent": format_bp(int(row["guaranteed_bp"])),
            "elapsed_days": (window[1] - window[0]).days if window else 0,
            "period_days": (end - start).days,
            "measured_to_date_bp": None,
            "measured_to_date_percent": None,
            "shortfall_to_date_bp": None,
            "ld_exposure_cents": 0,
            "ld_exposure_usd": format_cents(0),
            "at_risk": False,
            "capacity_missing": False,
        }
        if window is not None:
            try:
                result = availability.measure_availability(
                    store, site_id=int(row["site_id"]), start_day=window[0], end_day=window[1]
                )
            except ConflictError as exc:
                if exc.code != "no_installed_capacity":
                    raise
                entry["capacity_missing"] = True
            else:
                measured_bp = int(result["measured_bp"])
                shortfall = max(0, int(row["guaranteed_bp"]) - measured_bp)
                cap = int(row["ld_cap_cents"]) if row["ld_cap_cents"] is not None else None
                exposure = guarantees.ld_for_shortfall(
                    shortfall, int(row["ld_rate_cents_per_bp"]), cap
                )
                entry["measured_to_date_bp"] = measured_bp
                entry["measured_to_date_percent"] = format_bp(measured_bp)
                entry["shortfall_to_date_bp"] = shortfall
                entry["ld_exposure_cents"] = exposure
                entry["ld_exposure_usd"] = format_cents(exposure)
                entry["at_risk"] = shortfall > 0
        entries.append(entry)
    at_risk = [entry for entry in entries if entry["at_risk"]]
    return {
        "as_of": report_day.isoformat(),
        "site": site_filter,
        "contractor": contractor_filter,
        "draft_count": counts["draft"],
        "active_count": counts["active"],
        "settled_count": counts["settled"],
        "void_count": counts["void"],
        "at_risk_count": len(at_risk),
        "total_ld_exposure_cents": entity.total_of(entries, "ld_exposure_cents"),
        "settled_ld_cents": settled_ld_cents,
        "guarantees": entries,
    }
