"""Estimated-versus-actual cost variance over a date window.

``cost report`` totals a period (actual money by kind/contractor,
estimates only as one lump) and ``budget variance`` compares spend
with allocations; neither says *where* actuals ran away from their
estimates. This report does: one batched query loads every entry
incurred in the window (optionally one site), and the same rows are
folded by kind, contractor (internal when unattributed), site and
work order, each with variance in cents and basis points of its
estimate. Void entries never enter a split; they surface only in
``void_cents``/``void_entries`` so a voided overrun cannot hide.

A group breaches when its variance exceeds the threshold percent of
its estimate, or when it spent with no estimate at all (variance bp
is then ``None``: unestimated spend is the purest overrun). The
report-level ``over_threshold`` is set when the overall variance
breaches *or any kind/contractor/site group does*, so an overrun
masked by an underrun elsewhere still exits 1. Exactly at the
threshold is not a breach. Read-only: nothing is written or audited.
"""

from __future__ import annotations

from solvara import validate
from solvara.costing import COST_KINDS
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp, require_non_negative

Bucket = dict[str, int]
_FIELDS = (
    "estimated_cents",
    "actual_cents",
    "approved_cents",
    "estimated_entries",
    "actual_entries",
    "approved_entries",
)


def _bucket() -> Bucket:
    return dict.fromkeys(_FIELDS, 0)


def _add(bucket: Bucket, status: str, amount: int) -> None:
    if status == "estimated":
        bucket["estimated_cents"] += amount
        bucket["estimated_entries"] += 1
    else:  # actual or approved; approved money is actual money too
        bucket["actual_cents"] += amount
        bucket["actual_entries"] += 1
        if status == "approved":
            bucket["approved_cents"] += amount
            bucket["approved_entries"] += 1


def _breaches(bucket: Bucket, threshold_bp: int) -> bool:
    variance = bucket["actual_cents"] - bucket["estimated_cents"]
    if variance <= 0:
        return False
    if bucket["estimated_cents"] == 0:
        return True
    bp = ratio_bp(variance, bucket["estimated_cents"])
    return bp is not None and bp > threshold_bp


def _present(
    key_name: str,
    key: str | None,
    bucket: Bucket,
    totals: Bucket,
    threshold_bp: int,
) -> Payload:
    variance = bucket["actual_cents"] - bucket["estimated_cents"]
    return {
        key_name: key,
        **bucket,
        "unapproved_cents": bucket["actual_cents"] - bucket["approved_cents"],
        "variance_cents": variance,
        "variance_bp": ratio_bp(variance, bucket["estimated_cents"]),
        "estimated_share_bp": ratio_bp(bucket["estimated_cents"], totals["estimated_cents"]),
        "actual_share_bp": ratio_bp(bucket["actual_cents"], totals["actual_cents"]),
        "approved_share_bp": ratio_bp(bucket["approved_cents"], bucket["actual_cents"]),
        "over_threshold": _breaches(bucket, threshold_bp),
    }


def _sorted_groups(
    key_name: str,
    groups: dict[str | None, Bucket],
    totals: Bucket,
    threshold_bp: int,
) -> list[Payload]:
    """Groups by variance descending; ties by key, internal last."""
    presented = [
        _present(key_name, key, bucket, totals, threshold_bp) for key, bucket in groups.items()
    ]
    return sorted(
        presented,
        key=lambda item: (
            -int(item["variance_cents"]),
            item[key_name] is None,
            item[key_name] or "",
        ),
    )


def cost_variance(
    store: Store,
    *,
    from_on: str,
    to_on: str,
    site_code: str | None = None,
    threshold_bp: int = 1000,
    top: int = 5,
) -> Payload:
    """Variance report for entries incurred in ``[from_on, to_on]``."""
    start = parse_day(from_on, "from")
    end = parse_day(to_on, "to")
    if end < start:
        raise ValidationError("to must not be before from", code="bad_period")
    require_non_negative(threshold_bp, "threshold_percent")
    validate.require_range("cost", "top", top, 1, 100)
    site = get_site_row(store, site_code) if site_code else None
    site_id = site["id"] if site else None
    rows = store.fetch_all(
        "SELECT cost_entries.kind, cost_entries.status, cost_entries.amount_cents,"
        " contractors.code AS contractor_code, sites.code AS site_code,"
        " work_orders.code AS work_order_code FROM cost_entries"
        " JOIN work_orders ON work_orders.id = cost_entries.work_order_id"
        " JOIN assets ON assets.id = work_orders.asset_id"
        " JOIN sites ON sites.id = assets.site_id"
        " LEFT JOIN contractors ON contractors.id = cost_entries.contractor_id"
        " WHERE cost_entries.incurred_on BETWEEN ? AND ?"
        " AND (? IS NULL OR assets.site_id = ?)",
        (start.isoformat(), end.isoformat(), site_id, site_id),
    )
    totals = _bucket()
    by_kind: dict[str | None, Bucket] = {kind: _bucket() for kind in COST_KINDS}
    by_contractor: dict[str | None, Bucket] = {}
    by_site: dict[str | None, Bucket] = {}
    by_work: dict[str, tuple[str, Bucket]] = {}
    void_cents = void_entries = 0
    for row in rows:
        status, amount = str(row["status"]), int(row["amount_cents"])
        if status == "void":
            void_cents += amount
            void_entries += 1
            continue
        _add(totals, status, amount)
        _add(by_kind[str(row["kind"])], status, amount)
        contractor = row["contractor_code"]
        _add(
            by_contractor.setdefault(str(contractor) if contractor else None, _bucket()),
            status,
            amount,
        )
        _add(by_site.setdefault(str(row["site_code"]), _bucket()), status, amount)
        work = by_work.setdefault(str(row["work_order_code"]), (str(row["site_code"]), _bucket()))
        _add(work[1], status, amount)
    kind_rows = [_present("kind", kind, by_kind[kind], totals, threshold_bp) for kind in COST_KINDS]
    contractor_rows = _sorted_groups("contractor", by_contractor, totals, threshold_bp)
    site_rows = _sorted_groups("site", by_site, totals, threshold_bp)
    breaches: list[Payload] = [
        {
            "dimension": dimension,
            "key": item[key_name] if item[key_name] is not None else "internal",
            "estimated_cents": item["estimated_cents"],
            "actual_cents": item["actual_cents"],
            "variance_cents": item["variance_cents"],
            "variance_bp": item["variance_bp"],
        }
        for dimension, key_name, group in (
            ("kind", "kind", kind_rows),
            ("contractor", "contractor", contractor_rows),
            ("site", "site", site_rows),
        )
        for item in group
        if item["over_threshold"]
    ]
    breaches.sort(key=lambda b: (-int(b["variance_cents"]), str(b["dimension"]), str(b["key"])))
    work_rows = [
        {**_present("work_order", code, bucket, totals, threshold_bp), "site": work_site}
        for code, (work_site, bucket) in by_work.items()
    ]
    overruns = sorted(
        (item for item in work_rows if int(item["variance_cents"]) > 0),
        key=lambda item: (-int(item["variance_cents"]), str(item["work_order"])),
    )
    variance = totals["actual_cents"] - totals["estimated_cents"]
    overall = _breaches(totals, threshold_bp)
    return {
        "from": start.isoformat(),
        "to": end.isoformat(),
        "site": validate.require_code(site_code, "site") if site_code else None,
        "threshold_bp": threshold_bp,
        "top": top,
        "entries": totals["estimated_entries"] + totals["actual_entries"],
        "void_entries": void_entries,
        "void_cents": void_cents,
        **totals,
        "unapproved_cents": totals["actual_cents"] - totals["approved_cents"],
        "variance_cents": variance,
        "variance_bp": ratio_bp(variance, totals["estimated_cents"]),
        "approved_share_bp": ratio_bp(totals["approved_cents"], totals["actual_cents"]),
        "internal_estimated_cents": by_contractor.get(None, _bucket())["estimated_cents"],
        "internal_actual_cents": by_contractor.get(None, _bucket())["actual_cents"],
        "work_orders": len(work_rows),
        "overrun_work_orders": len(overruns),
        "underrun_work_orders": sum(1 for i in work_rows if int(i["variance_cents"]) < 0),
        "on_estimate_work_orders": sum(1 for i in work_rows if i["variance_cents"] == 0),
        "unestimated_work_orders": sum(
            1 for i in work_rows if i["estimated_cents"] == 0 and int(i["actual_cents"]) > 0
        ),
        "estimate_only_work_orders": sum(
            1 for i in work_rows if int(i["estimated_cents"]) > 0 and i["actual_cents"] == 0
        ),
        "overall_over_threshold": overall,
        "over_threshold": overall or bool(breaches),
        "breach_count": len(breaches),
        "breaches": breaches,
        "by_kind": kind_rows,
        "by_contractor": contractor_rows,
        "by_site": site_rows,
        "top_overruns": overruns[:top],
    }
