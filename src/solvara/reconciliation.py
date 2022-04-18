"""Settlement-to-billing reconciliation.

A settlement's header totals must equal the sum of its tariff lines,
each line amount must recompute from its energy and price, and a
finalized settlement should be picked up by exactly the billing
periods that contain it. Reconciliation reports every mismatch it
finds instead of trusting the stored totals: imported or hand-edited
data can disagree with itself, and finance needs to see that before
an invoice goes out, not after.
"""

from __future__ import annotations

from solvara import settlements
from solvara.render import Payload
from solvara.store import Store
from solvara.units import energy_value_cents, format_cents


def _line_discrepancies(item: Payload) -> list[Payload]:
    """Header-vs-lines and per-line recomputation mismatches."""
    found: list[Payload] = []
    lines = list(item["lines"])
    for kind in settlements.TARIFF_KINDS:
        kind_lines = [line for line in lines if line["kind"] == kind]
        energy = sum(int(line["energy_wh"]) for line in kind_lines)
        amount = sum(int(line["amount_cents"]) for line in kind_lines)
        if energy != int(item[f"{kind}_wh"]):
            found.append(
                {
                    "check": f"{kind}_energy",
                    "stored": int(item[f"{kind}_wh"]),
                    "computed": energy,
                }
            )
        if amount != int(item[f"{kind}_cents"]):
            found.append(
                {
                    "check": f"{kind}_amount",
                    "stored": int(item[f"{kind}_cents"]),
                    "computed": amount,
                }
            )
    net = int(item["export_cents"]) - int(item["import_cents"])
    if net != int(item["net_cents"]):
        found.append({"check": "net_amount", "stored": int(item["net_cents"]), "computed": net})
    for line in lines:
        recomputed = energy_value_cents(
            int(line["energy_wh"]), int(line["price_micro_cents_per_kwh"])
        )
        if recomputed != int(line["amount_cents"]):
            found.append(
                {
                    "check": "line_amount",
                    "tariff": line["tariff_code"],
                    "kind": line["kind"],
                    "stored": int(line["amount_cents"]),
                    "computed": recomputed,
                }
            )
    return found


def _billing_links(store: Store, item: Payload) -> list[Payload]:
    """Billing periods at the settlement's site overlapping its period.

    ``contained`` mirrors the invoicing rule (period fully inside the
    billing window); ``included`` additionally requires the settlement
    to be finalized and the period to have been invoiced, which is
    when its net cents actually reached an invoice.
    """
    rows = store.fetch_all(
        "SELECT billing_periods.code, billing_periods.status,"
        " billing_periods.period_start, billing_periods.period_end,"
        " billing_periods.settlement_cents, billing_periods.amount_cents,"
        " billing_periods.paid_cents, contracts.code AS contract_code"
        " FROM billing_periods"
        " JOIN contracts ON contracts.id = billing_periods.contract_id"
        " JOIN sites ON sites.id = contracts.site_id"
        " WHERE sites.code = ? AND billing_periods.status != 'void'"
        " AND billing_periods.period_start < substr(?, 1, 10)"
        " AND substr(?, 1, 10) < billing_periods.period_end"
        " ORDER BY billing_periods.period_start, billing_periods.code",
        (item["site"], item["period_end"], item["period_start"]),
    )
    links: list[Payload] = []
    for row in rows:
        start_instant = f"{row['period_start']}T00:00:00Z"
        end_instant = f"{row['period_end']}T00:00:00Z"
        contained = (
            start_instant <= str(item["period_start"]) and str(item["period_end"]) <= end_instant
        )
        included = (
            contained and item["status"] == "finalized" and row["status"] in ("invoiced", "paid")
        )
        links.append(
            {
                "billing_period": row["code"],
                "contract": row["contract_code"],
                "status": row["status"],
                "period_start": row["period_start"],
                "period_end": row["period_end"],
                "contained": contained,
                "included": included,
                "settlement_cents": row["settlement_cents"],
                "amount_cents": row["amount_cents"],
                "paid_cents": row["paid_cents"],
            }
        )
    return links


def reconcile_settlement(store: Store, code: str) -> Payload:
    """Full reconciliation of one settlement against lines and billing."""
    item = settlements.get_settlement(store, code)
    discrepancies = _line_discrepancies(item)
    links = _billing_links(store, item)
    billed = any(link["included"] for link in links)
    unbilled = item["status"] == "finalized" and not billed
    return {
        "settlement": item["code"],
        "site": item["site"],
        "status": item["status"],
        "partial": item["partial"],
        "net_cents": item["net_cents"],
        "net_usd": format_cents(int(item["net_cents"])),
        "line_count": len(list(item["lines"])),
        "discrepancies": discrepancies,
        "billing_periods": links,
        "billed": billed,
        "unbilled_finalized": unbilled,
        "reconciled": not discrepancies and not unbilled,
    }


def reconciliation_report(store: Store, *, site_code: str | None = None) -> Payload:
    """Fleet-wide settlement reconciliation summary.

    Totals are split by status so draft money is never presented as
    finalized money, and every settlement with a discrepancy or a
    finalized-but-unbilled state is named.
    """
    items = settlements.list_settlements(store, site_code=site_code)
    by_status: dict[str, dict[str, int]] = {}
    problems: list[Payload] = []
    for item in items:
        bucket = by_status.setdefault(
            str(item["status"]),
            {"count": 0, "export_wh": 0, "import_wh": 0, "net_cents": 0, "partial": 0},
        )
        bucket["count"] += 1
        bucket["export_wh"] += int(item["export_wh"])
        bucket["import_wh"] += int(item["import_wh"])
        bucket["net_cents"] += int(item["net_cents"])
        bucket["partial"] += 1 if item["partial"] else 0
        discrepancies = _line_discrepancies(item)
        links = _billing_links(store, item)
        unbilled = item["status"] == "finalized" and not any(link["included"] for link in links)
        if discrepancies or unbilled:
            problems.append(
                {
                    "settlement": item["code"],
                    "site": item["site"],
                    "status": item["status"],
                    "net_cents": item["net_cents"],
                    "discrepancies": discrepancies,
                    "unbilled_finalized": unbilled,
                }
            )
    finalized = by_status.get("finalized", {"net_cents": 0})
    return {
        "site": site_code,
        "settlement_count": len(items),
        "by_status": by_status,
        "finalized_net_cents": finalized["net_cents"],
        "finalized_net_usd": format_cents(int(finalized["net_cents"])),
        "problem_count": len(problems),
        "problems": problems,
        "reconciled": not problems,
    }
