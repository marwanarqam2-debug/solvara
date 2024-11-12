"""Site rollups and the breach list for the SLA attainment report.

Rollups deduplicate site-level commitments: a guarantee or complaint
attributed to several contracts at one site counts once here, with
the guarantee measured over the union of its contract overlaps (see
``sla_attainment.py``), so site and fleet credits never double-count
shared commitments. Availability breaches rank by credit exposure,
response breaches by days late; the combined list puts availability
first because it carries the money.
"""

from __future__ import annotations

from datetime import date

from solvara import sla_measure as sm
from solvara.render import Payload
from solvara.store import Row
from solvara.units import format_cents


def breach_list(
    live_guarantees: list[Row],
    deduped: dict[int, Payload],
    guarantee_contracts: dict[int, list[tuple[Row, sm.Interval]]],
    live_complaints: list[Row],
    complaint_contracts: dict[int, list[str]],
    end: date,
) -> tuple[Payload, list[Payload], list[Payload]]:
    """Fleet response summary plus availability/response breaches."""
    fleet_response, response_breaches = sm.response(live_complaints, end)
    by_code = {str(r["code"]): r for r in live_complaints}
    for breach in response_breaches:
        breach["contracts"] = complaint_contracts[int(by_code[str(breach["complaint"])]["id"])]
    availability_breaches = [
        {
            "type": "availability",
            "guarantee": e["guarantee"],
            "site": row["site_code"],
            "contractor": e["contractor"],
            "contracts": [str(c["code"]) for c, _h in guarantee_contracts[int(row["id"])]],
            "guaranteed_bp": e["guaranteed_bp"],
            "measured_bp": e["measured_bp"],
            "shortfall_bp": e["shortfall_bp"],
            "credit_cents": e["credit_cents"],
            "measured_from": e["measured_from"],
            "measured_to": e["measured_to"],
            "partial_period": e["partial_period"],
        }
        for row in live_guarantees
        if (e := deduped[int(row["id"])])["breach"]
    ]
    availability_breaches.sort(key=lambda b: (-int(b["credit_cents"]), str(b["guarantee"])))
    response_breaches.sort(
        key=lambda b: (-int(b["days_late"]), str(b["complaint"]), str(b["type"]))
    )
    return fleet_response, availability_breaches, response_breaches


def site_rollups(
    scoped_sites: list[str],
    contract_entries: list[Payload],
    live_guarantees: list[Row],
    deduped: dict[int, Payload],
    live_complaints: list[Row],
    end: date,
) -> list[Payload]:
    """One deduplicated rollup per site with an in-scope contract."""
    sites: list[Payload] = []
    for site in scoped_sites:
        site_contracts = [c for c in contract_entries if c["site"] == site]
        site_guarantees = [deduped[int(r["id"])] for r in live_guarantees if r["site_code"] == site]
        response, _b = sm.response([r for r in live_complaints if r["site_code"] == site], end)
        credit = sum(int(e["credit_cents"]) for e in site_guarantees)
        sites.append(
            {
                "site": site,
                "contracts": len(site_contracts),
                "breached_contracts": sum(1 for c in site_contracts if not c["compliant"]),
                "guarantees": len(site_guarantees),
                "breached_guarantees": sum(1 for e in site_guarantees if e["breach"]),
                "unmeasurable_guarantees": sum(1 for e in site_guarantees if e["capacity_missing"]),
                "worst_shortfall_bp": max(
                    (
                        int(e["shortfall_bp"])
                        for e in site_guarantees
                        if e["shortfall_bp"] is not None
                    ),
                    default=None,
                ),
                "credit_exposure_cents": credit,
                "credit_exposure_usd": format_cents(credit),
                "response": response,
                "compliant": not any(e["breach"] for e in site_guarantees)
                and response["response_breaches"] == 0,
            }
        )
    return sites
