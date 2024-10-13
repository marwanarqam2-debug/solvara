"""Per-period and per-billing-period variance payloads.

A period is one non-void settlement: stored header net against
metering recomputed over its exact period and against the invoiced
billing periods containing it. A billing payload compares the stored
invoiced settlement cents with the finalized settlements the period
contains, which is where invoiced-but-unexplained money appears.
"""

from __future__ import annotations

from solvara import reconciliation
from solvara.render import Payload
from solvara.settlement_variance_metering import Bucket, bucket_payload
from solvara.store import Row
from solvara.timeutil import parse_instant
from solvara.units import format_bp, format_cents, ratio_bp


def variance_bp(variance: int, base: int) -> int | None:
    """Signed variance bp of a gross base; 0/0 is 0, x/0 is None."""
    if base == 0:
        return 0 if variance == 0 else None
    return ratio_bp(variance, abs(base))


def over_max(variance: int, bp: int | None, maximum: int) -> bool:
    return variance != 0 and (bp is None or abs(bp) > maximum)


def period_payload(
    row: Row,
    bucket: Bucket,
    lines: list[Payload],
    inclusions: dict[str, list[str]],
    disputes: dict[int, Row],
    start_stamp: str,
    end_stamp: str,
    maximum: int,
) -> Payload:
    item: Payload = {
        "export_wh": row["export_wh"],
        "import_wh": row["import_wh"],
        "export_cents": row["export_cents"],
        "import_cents": row["import_cents"],
        "net_cents": row["net_cents"],
        "lines": lines,
    }
    discrepancies = reconciliation._line_discrepancies(item)
    net, metered = int(row["net_cents"]), int(bucket["net_cents"])
    variance = net - metered
    bp = variance_bp(variance, int(bucket["gross_cents"]))
    billed_in = inclusions.get(str(row["code"]), [])
    billed = bool(billed_in) and row["status"] == "finalized"
    invoiced = net if billed else 0
    dispute = disputes.get(int(row["id"]))
    contained = start_stamp <= str(row["period_start"]) and str(row["period_end"]) <= end_stamp
    flags = [
        name
        for name, present in (
            ("partial", bool(row["partial"])),
            ("unpriced", bool(bucket["unpriced_intervals"])),
            ("header_discrepancy", bool(discrepancies)),
            ("unbilled_finalized", row["status"] == "finalized" and not billed),
            ("double_billed", len(billed_in) > 1),
            ("straddles_window", not contained),
            ("negative_intervals", bool(bucket["negative_intervals"])),
            ("no_metering", bucket["intervals"] == 0 and net != 0),
            ("disputed", dispute is not None),
        )
        if present
    ]
    overlap = (
        min(parse_instant(str(row["period_end"])), parse_instant(end_stamp))
        - max(parse_instant(str(row["period_start"])), parse_instant(start_stamp))
    ).total_seconds()
    return {
        "settlement": row["code"],
        "site": row["site_code"],
        "status": row["status"],
        "partial": bool(row["partial"]),
        "period_start": row["period_start"],
        "period_end": row["period_end"],
        "contained_in_window": contained,
        "overlap_seconds": int(overlap),
        "settled_export_wh": row["export_wh"],
        "settled_import_wh": row["import_wh"],
        "settled_export_cents": row["export_cents"],
        "settled_import_cents": row["import_cents"],
        "settled_cents": net,
        "settled_usd": format_cents(net),
        "line_count": len(lines),
        "lines_net_cents": sum(
            int(line["amount_cents"]) * (1 if line["kind"] == "export" else -1) for line in lines
        ),
        "discrepancies": discrepancies,
        "discrepancy_count": len(discrepancies),
        **bucket_payload(bucket, "metered"),
        "metered_usd": format_cents(metered),
        "meters": sorted(bucket["meters"]),
        "tariffs": sorted(bucket["tariffs"]),
        "export_variance_wh": int(row["export_wh"]) - int(bucket["export_wh"]),
        "import_variance_wh": int(row["import_wh"]) - int(bucket["import_wh"]),
        "export_variance_cents": int(row["export_cents"]) - int(bucket["export_cents"]),
        "import_variance_cents": int(row["import_cents"]) - int(bucket["import_cents"]),
        "settled_vs_metered_cents": variance,
        "unexplained_cents": variance,
        "unexplained_bp": bp,
        "unexplained_percent": format_bp(bp),
        "over_max_variance": over_max(variance, bp, maximum),
        "billed": billed,
        "billing_periods": billed_in,
        "invoiced_cents": invoiced,
        "invoiced_vs_settled_cents": invoiced - net if row["status"] == "finalized" else None,
        "double_billed": len(billed_in) > 1,
        "disputed_unresolved_count": int(dispute["n"]) if dispute else 0,
        "disputed_unresolved_cents": int(dispute["cents"]) if dispute else 0,
        "flags": flags,
    }


def billing_payload(
    period: Row,
    inside: list[Row],
    adjustments: dict[int, Row],
    start_stamp: str,
    end_stamp: str,
    maximum: int,
) -> Payload:
    expected = sum(int(r["net_cents"]) for r in inside)
    gross = sum(abs(int(r["net_cents"])) for r in inside)
    stored = int(period["settlement_cents"] or 0)
    discrepancy = stored - expected
    bp = variance_bp(discrepancy, gross)
    amount = int(period["amount_cents"] or 0)
    amount_discrepancy = amount - int(period["fixed_fee_cents"]) - stored
    adjustment = adjustments.get(int(period["id"]))
    flags = [
        name
        for name, present in (
            ("orphan_invoiced", not inside and stored != 0),
            ("settlement_discrepancy", discrepancy != 0),
            ("amount_discrepancy", amount_discrepancy != 0),
            ("partial", bool(period["partial"])),
            ("no_settlements", not inside),
        )
        if present
    ]
    return {
        "billing_period": period["code"],
        "contract": period["contract_code"],
        "site": period["site_code"],
        "status": period["status"],
        "period_start": period["period_start"],
        "period_end": period["period_end"],
        "contained_in_window": start_stamp[:10] <= str(period["period_start"])
        and str(period["period_end"]) <= end_stamp[:10],
        "fixed_fee_cents": period["fixed_fee_cents"],
        "invoiced_settlement_cents": stored,
        "expected_settlement_cents": expected,
        "expected_gross_cents": gross,
        "discrepancy_cents": discrepancy,
        "discrepancy_bp": bp,
        "discrepancy_percent": format_bp(bp),
        "over_max_variance": over_max(discrepancy, bp, maximum),
        "amount_cents": amount,
        "amount_discrepancy_cents": amount_discrepancy,
        "paid_cents": period["paid_cents"],
        "outstanding_cents": amount - int(period["paid_cents"]),
        "partial": bool(period["partial"]),
        "settlements": [str(r["code"]) for r in inside],
        "adjustments_applied_count": int(adjustment["n"]) if adjustment else 0,
        "adjustments_applied_cents": int(adjustment["cents"]) if adjustment else 0,
        "flags": flags,
    }
