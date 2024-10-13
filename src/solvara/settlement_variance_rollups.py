"""Site and overall rollups for the settlement variance report.

Site unexplained variance is metering variance (settled amounts
today's metering no longer supports) plus billing variance (invoiced
settlement cents disagreeing with contained finalized settlements).
Draft, unbilled-finalized and uncovered-metered amounts are explained
components reported beside the residual, never folded into it.
"""

from __future__ import annotations

from collections import defaultdict

from solvara.render import Payload
from solvara.settlement_variance_metering import Bucket, bucket_payload
from solvara.settlement_variance_payloads import over_max, variance_bp
from solvara.store import Row
from solvara.units import format_bp, format_cents


def merge_bucket(target: Bucket, source: Bucket) -> None:
    for key, value in source.items():
        if isinstance(value, int):
            target[key] += value
        elif isinstance(value, set):
            target[key] |= value
        elif isinstance(value, dict):
            for sub_key, sub_value in value.items():
                if key == "prices" or not isinstance(sub_value, int):
                    target[key][sub_key] = sub_value
                else:
                    target[key][sub_key] = target[key].get(sub_key, 0) + sub_value


def site_payload(
    site: Row,
    settlements: list[Row],
    periods: list[Payload],
    billing: list[Payload],
    metered: Bucket,
    uncovered: Bucket,
    maximum: int,
) -> Payload:
    code = str(site["code"])
    mine = [p for p in periods if p["site"] == code]
    bills = [b for b in billing if b["site"] == code]
    rows = [r for r in settlements if r["site_code"] == code]
    settled = sum(int(p["settled_cents"]) for p in mine if p["status"] == "finalized")
    draft = sum(int(p["settled_cents"]) for p in mine if p["status"] == "draft")
    invoiced = sum(int(b["invoiced_settlement_cents"]) for b in bills)
    metering_variance = sum(int(p["unexplained_cents"]) for p in mine)
    billing_variance = sum(int(b["discrepancy_cents"]) for b in bills)
    unexplained = metering_variance + billing_variance
    metered_total = int(metered["net_cents"]) + int(uncovered["net_cents"])
    gross_total = int(metered["gross_cents"]) + int(uncovered["gross_cents"])
    bp = variance_bp(unexplained, gross_total)
    unbilled = [p for p in mine if "unbilled_finalized" in list(p["flags"])]
    double = [p for p in mine if p["double_billed"]]
    billed_attributed = sum(int(p["invoiced_cents"]) for p in mine)
    double_extra = sum(
        int(p["settled_cents"]) * (len(list(p["billing_periods"])) - 1) for p in double
    )
    return {
        "site": code,
        "status": site["status"],
        "settlement_count": len(mine),
        "draft_count": sum(p["status"] == "draft" for p in mine),
        "finalized_count": sum(p["status"] == "finalized" for p in mine),
        "void_count": sum(r["status"] == "void" for r in rows),
        "void_cents": sum(int(r["net_cents"]) for r in rows if r["status"] == "void"),
        "partial_count": sum(bool(p["partial"]) for p in mine),
        **bucket_payload(metered, "settlement_metered"),
        **bucket_payload(uncovered, "uncovered"),
        "metered_cents": metered_total,
        "metered_gross_cents": gross_total,
        "metered_usd": format_cents(metered_total),
        "settled_cents": settled,
        "settled_usd": format_cents(settled),
        "draft_cents": draft,
        "settled_all_cents": settled + draft,
        "invoiced_settlement_cents": invoiced,
        "invoiced_total_cents": sum(int(b["amount_cents"]) for b in bills),
        "fixed_fee_cents": sum(int(b["fixed_fee_cents"]) for b in bills),
        "paid_cents": sum(int(b["paid_cents"]) for b in bills),
        "outstanding_cents": sum(int(b["outstanding_cents"]) for b in bills),
        "billing_period_count": len(bills),
        "billed_attributed_cents": billed_attributed,
        "unbilled_finalized_count": len(unbilled),
        "unbilled_finalized_cents": sum(int(p["settled_cents"]) for p in unbilled),
        "double_billed_count": len(double),
        "double_billed_extra_cents": double_extra,
        "invoiced_bridge_residual_cents": invoiced
        - billed_attributed
        - billing_variance
        - double_extra,
        "settled_vs_metered_cents": settled - metered_total,
        "settled_vs_metered_bp": variance_bp(settled - metered_total, gross_total),
        "invoiced_vs_settled_cents": invoiced - settled,
        "invoiced_vs_settled_bp": variance_bp(invoiced - settled, gross_total),
        "invoiced_vs_metered_cents": invoiced - metered_total,
        "metering_variance_cents": metering_variance,
        "billing_variance_cents": billing_variance,
        "unexplained_cents": unexplained,
        "unexplained_usd": format_cents(unexplained),
        "unexplained_bp": bp,
        "unexplained_percent": format_bp(bp),
        "over_max_variance": over_max(unexplained, bp, maximum),
        "discrepancy_count": sum(int(p["discrepancy_count"]) for p in mine),
        "disputed_unresolved_count": sum(int(p["disputed_unresolved_count"]) for p in mine),
        "disputed_unresolved_cents": sum(int(p["disputed_unresolved_cents"]) for p in mine),
        "adjustments_applied_cents": sum(int(b["adjustments_applied_cents"]) for b in bills),
        "overlapping_settlement_count": _overlapping_count(rows),
    }


def _overlapping_count(rows: list[Row]) -> int:
    live = [r for r in rows if r["status"] != "void"]
    return sum(
        1
        for i, a in enumerate(live)
        for b in live[i + 1 :]
        if str(a["period_start"]) < str(b["period_end"])
        and str(b["period_start"]) < str(a["period_end"])
    )


def rollup_payload(by_site: list[Payload], maximum: int) -> Payload:
    sums: dict[str, int] = defaultdict(int)
    for site in by_site:
        for key, value in site.items():
            if isinstance(value, int) and not isinstance(value, bool):
                sums[key] += value
    rollup: Payload = {"site_count": len(by_site), **dict(sums)}
    bp = variance_bp(
        int(rollup.get("unexplained_cents", 0)), int(rollup.get("metered_gross_cents", 0))
    )
    rollup["unexplained_bp"] = bp
    rollup["unexplained_percent"] = format_bp(bp)
    rollup["settled_vs_metered_bp"] = variance_bp(
        int(rollup.get("settled_vs_metered_cents", 0)), int(rollup.get("metered_gross_cents", 0))
    )
    rollup["invoiced_vs_settled_bp"] = variance_bp(
        int(rollup.get("invoiced_vs_settled_cents", 0)), int(rollup.get("metered_gross_cents", 0))
    )
    rollup["over_max_variance"] = over_max(int(rollup.get("unexplained_cents", 0)), bp, maximum)
    for field in ("metered", "settled", "unexplained"):
        rollup[f"{field}_usd"] = format_cents(int(rollup.get(f"{field}_cents", 0)))
    return rollup


def tariff_payloads(
    rollup: dict[tuple[str, str, str], dict[str, int]], uncovered: dict[str, Bucket]
) -> list[Payload]:
    for site, bucket in uncovered.items():
        for (kind, code), _wh in bucket["tariff_wh"].items():
            rollup.setdefault((site, kind, code), defaultdict(int))
    payloads: list[Payload] = []
    for (site, kind, code), values in sorted(rollup.items()):
        payloads.append(
            {
                "site": site,
                "kind": kind,
                "tariff": code,
                "settled_wh": values["settled_wh"],
                "settled_cents": values["settled_cents"],
                "line_count": values["line_count"],
                "metered_wh": values["metered_wh"],
                "metered_cents": values["metered_cents"],
                "metered_intervals": values["metered_intervals"],
                "variance_wh": values["settled_wh"] - values["metered_wh"],
                "variance_cents": values["settled_cents"] - values["metered_cents"],
                "uncovered_wh": int(uncovered[site]["tariff_wh"].get((kind, code), 0))
                if site in uncovered
                else 0,
            }
        )
    return payloads
