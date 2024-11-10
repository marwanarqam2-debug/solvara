"""Read-only SLA attainment report over a date window (``contract sla``).

Contracts carry no SLA terms of their own, so attainment joins the
commitments that do exist at a contract's site: availability
guarantees (``guaranteed_bp`` with an LD rate/cap, contractor-bound)
and complaint response deadlines (acknowledge in 2 days, resolve in
7/14/30 days by severity, stored at intake). ``guarantee report``
only snapshots active guarantees as of a day and ``complaint sla``
only lists open complaints; this report instead evaluates a whole
half-open window ``[from, to)`` per contract and per site, including
settled guarantees and closed complaints, and prices the credit
exposure. Faults carry no acknowledgement timestamp, so fault
response is deliberately not measured.

Scope is contracts overlapping the window in ``active``,
``suspended`` or ``expired`` status (drafts never committed and
terminated contracts are counted as excluded, not evaluated).
Availability is measured with the guarantee-grade method of
``availability.py`` -- capacity-weighted, overlapping unplanned
outages unioned per asset, planned outages reported but never
charged -- over guarantee period intersected with the window and
with the contract's overlap. A guarantee or complaint at a site
with several in-scope contracts is attributed to each of them
(flagged ``shared``); site and fleet rollups deduplicate, measuring
a shared guarantee once over the union of its contract overlaps, so
rollup credits never double-count. Response is judged as of the
window end: an acknowledgement or resolution on/after ``to`` had
not happened inside the window, so a deadline before ``to`` with no
action inside the window is a breach, while a deadline on/after
``to`` with no action yet is pending, not a breach. Rejected
complaints are counted but excluded from response denominators
(no rejection date is stored). A guarantee at a site with no
installed capacity is unmeasurable, flagged, and is not a breach.
Credits are the LD formula (shortfall bp x rate, capped) on the
measured slice; for a settled guarantee measured over its full
period that reproduces its settled LD. Five batched queries:
contracts, guarantees, assets, outages, complaints.
"""

from __future__ import annotations

from solvara import sla_fetch, sla_rollups, validate
from solvara import sla_measure as sm
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import format_cents, ratio_bp

IN_SCOPE_STATUSES = ("active", "suspended", "expired")
_PERIODS_PER_YEAR = {"monthly": 12, "quarterly": 4, "annual": 1}
Interval = sm.Interval


def sla_report(store: Store, *, from_on: str, to_on: str, site_code: str | None = None) -> Payload:
    start, end = parse_day(from_on, "from"), parse_day(to_on, "to")
    if end <= start:
        raise ValidationError("sla window --to must be after --from", code="bad_period")
    window: Interval = (start, end)
    site_filter = validate.optional_code(site_code, "site")
    site_id = int(get_site_row(store, site_filter)["id"]) if site_filter else None
    contracts = store.fetch_all(
        "SELECT contracts.*, sites.code AS site_code FROM contracts"
        " JOIN sites ON sites.id = contracts.site_id"
        " WHERE contracts.starts_on < ? AND ? < contracts.ends_on"
        " AND (? IS NULL OR contracts.site_id = ?)"
        " ORDER BY sites.code, contracts.code",
        (end.isoformat(), start.isoformat(), site_id, site_id),
    )
    excluded = {"draft": 0, "terminated": 0}
    scoped: list[tuple[Row, Interval]] = []
    for row in contracts:
        overlap = sm.intersect(
            window, (parse_day(str(row["starts_on"])), parse_day(str(row["ends_on"])))
        )
        if overlap is not None and str(row["status"]) in IN_SCOPE_STATUSES:
            scoped.append((row, overlap))
        else:
            excluded[str(row["status"])] = excluded.get(str(row["status"]), 0) + 1
    site_ids = sorted({int(row["site_id"]) for row, _ in scoped})
    guarantee_rows, assets, outages, complaint_rows = sla_fetch.fetch_rows(
        store, site_ids, start, end
    )
    assets_by_site: dict[int, list[Row]] = {}
    for asset in assets:
        assets_by_site.setdefault(int(asset["site_id"]), []).append(asset)
    outages_by_asset: dict[int, list[Row]] = {}
    for outage in outages:
        outages_by_asset.setdefault(int(outage["asset_id"]), []).append(outage)

    def guarantee_period(row: Row) -> Interval:
        return parse_day(str(row["period_start"])), parse_day(str(row["period_end"]))

    # Which in-scope contracts each guarantee/complaint is attributed to.
    guarantee_contracts: dict[int, list[tuple[Row, Interval]]] = {}
    for grow in guarantee_rows:
        hits = [
            (crow, hit)
            for crow, overlap in scoped
            if crow["site_id"] == grow["site_id"]
            and (hit := sm.intersect(overlap, guarantee_period(grow))) is not None
        ]
        if hits:
            guarantee_contracts[int(grow["id"])] = hits
    complaint_contracts: dict[int, list[str]] = {}
    for row in complaint_rows:
        received = parse_day(str(row["received_on"]))
        codes = [
            str(crow["code"])
            for crow, overlap in scoped
            if crow["site_code"] == row["site_code"] and overlap[0] <= received < overlap[1]
        ]
        if codes:
            complaint_contracts[int(row["id"])] = codes
    live_guarantees = [r for r in guarantee_rows if int(r["id"]) in guarantee_contracts]
    live_complaints = [r for r in complaint_rows if int(r["id"]) in complaint_contracts]

    def entry_for(row: Row, intervals: list[Interval], shared: bool) -> Payload:
        measured = sm.measure(
            assets_by_site.get(int(row["site_id"]), []), outages_by_asset, sm.merge(intervals)
        )
        partial = sm.merge(intervals) != [guarantee_period(row)]
        return sm.guarantee_entry(row, measured, partial=partial, shared=shared)

    # Deduplicated guarantee evaluations over the union of overlaps.
    deduped = {
        int(row["id"]): entry_for(
            row,
            [hit for _crow, hit in guarantee_contracts[int(row["id"])]],
            len(guarantee_contracts[int(row["id"])]) > 1,
        )
        for row in live_guarantees
    }
    contract_entries: list[Payload] = []
    for crow, overlap in scoped:
        entries = [
            entry_for(grow, [hit], len(guarantee_contracts[int(grow["id"])]) > 1)
            for grow in live_guarantees
            for hit_crow, hit in guarantee_contracts[int(grow["id"])]
            if hit_crow["id"] == crow["id"]
        ]
        mine = [
            r for r in live_complaints if str(crow["code"]) in complaint_contracts[int(r["id"])]
        ]
        response, _breaches = sm.response(mine, end)
        credit = sum(int(e["credit_cents"]) for e in entries)
        annualised = int(crow["fixed_fee_cents"]) * _PERIODS_PER_YEAR[str(crow["billing_cycle"])]
        contract_entries.append(
            {
                "contract": crow["code"],
                "site": crow["site_code"],
                "counterparty": crow["counterparty"],
                "kind": crow["kind"],
                "status": crow["status"],
                "starts_on": crow["starts_on"],
                "ends_on": crow["ends_on"],
                "overlap_from": overlap[0].isoformat(),
                "overlap_to": overlap[1].isoformat(),
                "overlap_days": (overlap[1] - overlap[0]).days,
                "fixed_fee_cents": int(crow["fixed_fee_cents"]),
                "billing_cycle": crow["billing_cycle"],
                "annualised_fixed_fee_cents": annualised,
                "guarantees": entries,
                "guarantee_count": len(entries),
                "breached_guarantees": sum(1 for e in entries if e["breach"]),
                "unmeasurable_guarantees": sum(1 for e in entries if e["capacity_missing"]),
                "worst_shortfall_bp": max(
                    (int(e["shortfall_bp"]) for e in entries if e["shortfall_bp"] is not None),
                    default=None,
                ),
                "credit_exposure_cents": credit,
                "credit_exposure_usd": format_cents(credit),
                "credit_share_of_annualised_bp": ratio_bp(credit, annualised),
                "response": response,
                "compliant": not any(e["breach"] for e in entries)
                and response["response_breaches"] == 0,
            }
        )
    fleet_response, availability_breaches, response_breaches = sla_rollups.breach_list(
        live_guarantees, deduped, guarantee_contracts, live_complaints, complaint_contracts, end
    )
    sites = sla_rollups.site_rollups(
        sorted({str(crow["site_code"]) for crow, _ in scoped}),
        contract_entries,
        live_guarantees,
        deduped,
        live_complaints,
        end,
    )
    credit_total = sum(int(e["credit_cents"]) for e in deduped.values())
    breaches = availability_breaches + response_breaches
    return {
        "from": start.isoformat(),
        "to": end.isoformat(),
        "window_days": (end - start).days,
        "site": site_filter,
        "compliant": not breaches,
        "breach_count": len(breaches),
        "availability_breach_count": len(availability_breaches),
        "response_breach_count": len(response_breaches),
        "contracts_in_scope": len(contract_entries),
        "contracts_excluded": excluded,
        "breached_contracts": sum(1 for c in contract_entries if not c["compliant"]),
        "guarantees_evaluated": len(deduped),
        "breached_guarantees": sum(1 for e in deduped.values() if e["breach"]),
        "unmeasurable_guarantees": sum(1 for e in deduped.values() if e["capacity_missing"]),
        "partial_guarantees": sum(1 for e in deduped.values() if e["partial_period"]),
        "shared_guarantees": sum(1 for e in deduped.values() if e["shared"]),
        "settled_guarantees": sum(1 for r in live_guarantees if r["status"] == "settled"),
        "settled_ld_cents": sum(
            int(r["ld_cents"] or 0) for r in live_guarantees if r["status"] == "settled"
        ),
        "credit_exposure_cents": credit_total,
        "credit_exposure_usd": format_cents(credit_total),
        "response": fleet_response,
        "contracts": contract_entries,
        "sites": sites,
        "breaches": breaches,
    }
