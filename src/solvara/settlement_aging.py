"""Settlement aging: pre-invoice and contested money by age band.

``billing aging`` ages invoiced receivables by days past due; this
report covers money that has not reached an invoice yet, plus
contested money, so the two never double-count:

- draft settlements, aged from period end;
- finalized settlements no invoiced/paid billing period contains
  (the finalized-but-unbilled state reconciliation flags), aged
  from period end -- once billed they leave this report;
- unresolved disputes (open, under review, accepted) on billed
  settlements, aged from when raised. A dispute on a
  finalized-but-unbilled settlement is not a separate item -- its
  cents are already inside that settlement's net -- but it is named
  on the item and counted in the unresolved totals and threshold
  check. Void settlements and their disputes are excluded.

Amounts are exact integer cents; settlement nets keep their sign
(net import is a credit), disputed cents are positive. Bands are
0-30, 31-60, 61-90 and over 90 days; age clamps at zero for items
dated after ``as_of``. Two batched queries feed the report.
"""

from __future__ import annotations

from datetime import date

from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import format_cents, require_non_negative
from solvara.validate import optional_code

BANDS = ("0_30", "31_60", "61_90", "over_90")
UNRESOLVED_DISPUTE_STATUSES = ("open", "under_review", "accepted")
DEFAULT_DISPUTED_THRESHOLD_DAYS = 30

_SETTLEMENTS_SQL = (
    "SELECT settlements.code, settlements.status, settlements.period_start,"
    " settlements.period_end, settlements.net_cents, settlements.partial,"
    " sites.code AS site_code,"
    " EXISTS (SELECT 1 FROM billing_periods"
    " JOIN contracts ON contracts.id = billing_periods.contract_id"
    " WHERE contracts.site_id = settlements.site_id"
    " AND billing_periods.status IN ('invoiced', 'paid')"
    " AND billing_periods.period_start || 'T00:00:00Z' <= settlements.period_start"
    " AND settlements.period_end <= billing_periods.period_end || 'T00:00:00Z') AS billed"
    " FROM settlements JOIN sites ON sites.id = settlements.site_id"
    " WHERE settlements.status != 'void' AND (? IS NULL OR sites.code = ?)"
    " ORDER BY settlements.period_end, settlements.code"
)
_DISPUTES_SQL = (
    "SELECT settlement_disputes.code, settlement_disputes.status,"
    " settlement_disputes.disputed_cents, settlement_disputes.created_at,"
    " settlements.code AS settlement_code, settlements.period_end AS settlement_period_end,"
    " sites.code AS site_code FROM settlement_disputes"
    " JOIN settlements ON settlements.id = settlement_disputes.settlement_id"
    " JOIN sites ON sites.id = settlements.site_id"
    " WHERE settlement_disputes.status IN ('open', 'under_review', 'accepted')"
    " AND settlements.status != 'void' AND (? IS NULL OR sites.code = ?)"
    " ORDER BY settlement_disputes.created_at, settlement_disputes.code"
)


def _band(age_days: int) -> str:
    if age_days <= 30:
        return "0_30"
    if age_days <= 60:
        return "31_60"
    if age_days <= 90:
        return "61_90"
    return "over_90"


def _age_days(as_of: date, stamp: str) -> int:
    """Whole days from a stored date/instant stamp to ``as_of``."""
    return max(0, (as_of - parse_day(stamp[:10])).days)


def _item(kind: str, row: Row, amount: int, age: int, **extra: object) -> Payload:
    return {
        "kind": kind,
        "code": row["code"],
        "settlement": row.get("settlement_code", row["code"]),
        "site": row["site_code"],
        "status": row["status"],
        "amount_cents": amount,
        "amount_usd": format_cents(amount),
        "age_days": age,
        "band": _band(age),
        **extra,
    }


def _settlement_items(rows: list[Row], as_of: date) -> tuple[list[Payload], set[str]]:
    """Draft/finalized-unbilled items, plus billed settlement codes."""
    items: list[Payload] = []
    billed: set[str] = set()
    for row in rows:
        if row["status"] == "finalized" and row["billed"]:
            billed.add(str(row["code"]))
            continue
        kind = "draft" if row["status"] == "draft" else "finalized_unbilled"
        items.append(
            _item(
                kind,
                row,
                int(row["net_cents"]),
                _age_days(as_of, str(row["period_end"])),
                period_start=row["period_start"],
                period_end=row["period_end"],
                partial=bool(row["partial"]),
                disputed_cents=0,
                disputes=[],
            )
        )
    return items, billed


def _dispute_items(
    rows: list[Row], as_of: date, billed: set[str], items: list[Payload]
) -> tuple[list[Payload], list[Payload]]:
    """Standalone dispute items plus every unresolved dispute.

    Disputes on finalized-unbilled settlements annotate that item
    instead of becoming a second item for the same cents.
    """
    hosts = {str(item["settlement"]): item for item in items}
    standalone: list[Payload] = []
    unresolved: list[Payload] = []
    for row in rows:
        age = _age_days(as_of, str(row["created_at"]))
        cents = int(row["disputed_cents"])
        unresolved.append(
            {
                "code": row["code"],
                "settlement": row["settlement_code"],
                "site": row["site_code"],
                "status": row["status"],
                "disputed_cents": cents,
                "raised_at": row["created_at"],
                "age_days": age,
                "band": _band(age),
            }
        )
        host = hosts.get(str(row["settlement_code"]))
        if host is not None and str(row["settlement_code"]) not in billed:
            host["disputed_cents"] = int(host["disputed_cents"]) + cents
            host["disputes"] = [*host["disputes"], row["code"]]
            continue
        standalone.append(
            _item(
                "dispute",
                row,
                cents,
                age,
                period_end=row["settlement_period_end"],
                raised_at=row["created_at"],
                disputed_cents=cents,
                disputes=[row["code"]],
            )
        )
    return standalone, unresolved


def _empty_bucket() -> Payload:
    return {
        "count": 0,
        "settlement_count": 0,
        "dispute_count": 0,
        "settlements_cents": 0,
        "disputed_cents": 0,
        "total_cents": 0,
    }


def _accumulate(bucket: Payload, item: Payload) -> None:
    bucket["count"] = int(bucket["count"]) + 1
    bucket["total_cents"] = int(bucket["total_cents"]) + int(item["amount_cents"])
    if item["kind"] == "dispute":
        bucket["dispute_count"] = int(bucket["dispute_count"]) + 1
        bucket["disputed_cents"] = int(bucket["disputed_cents"]) + int(item["amount_cents"])
    else:
        bucket["settlement_count"] = int(bucket["settlement_count"]) + 1
        bucket["settlements_cents"] = int(bucket["settlements_cents"]) + int(item["amount_cents"])


def _by_site(items: list[Payload]) -> list[Payload]:
    sites: dict[str, Payload] = {}
    for item in items:
        entry = sites.setdefault(
            str(item["site"]),
            {
                "site": item["site"],
                **_empty_bucket(),
                "over_90_count": 0,
                "over_90_cents": 0,
                "oldest_age_days": 0,
                "oldest_code": None,
            },
        )
        _accumulate(entry, item)
        if item["band"] == "over_90":
            entry["over_90_count"] = int(entry["over_90_count"]) + 1
            entry["over_90_cents"] = int(entry["over_90_cents"]) + int(item["amount_cents"])
        if int(item["age_days"]) >= int(entry["oldest_age_days"]):
            entry["oldest_age_days"] = int(item["age_days"])
            entry["oldest_code"] = item["code"]
    return sorted(sites.values(), key=lambda e: (-int(e["oldest_age_days"]), str(e["site"])))


def settlement_aging(
    store: Store,
    *,
    as_of: date,
    site_code: str | None = None,
    disputed_threshold_days: int = DEFAULT_DISPUTED_THRESHOLD_DAYS,
) -> Payload:
    """Age-banded unsettled and disputed settlement exposure."""
    site_code = optional_code(site_code, "site")
    require_non_negative(disputed_threshold_days, "disputed_threshold_days")
    settlement_rows = store.fetch_all(_SETTLEMENTS_SQL, (site_code, site_code))
    dispute_rows = store.fetch_all(_DISPUTES_SQL, (site_code, site_code))
    items, billed = _settlement_items(settlement_rows, as_of)
    standalone, unresolved = _dispute_items(dispute_rows, as_of, billed, items)
    items = sorted([*items, *standalone], key=lambda i: (-int(i["age_days"]), str(i["code"])))

    buckets = {name: _empty_bucket() for name in BANDS}
    by_kind = {k: {"count": 0, "cents": 0} for k in ("draft", "finalized_unbilled", "dispute")}
    for item in items:
        _accumulate(buckets[str(item["band"])], item)
        entry = by_kind[str(item["kind"])]
        entry["count"] += 1
        entry["cents"] += int(item["amount_cents"])
    disputes_by_status = {s: {"count": 0, "disputed_cents": 0} for s in UNRESOLVED_DISPUTE_STATUSES}
    for dispute in unresolved:
        entry = disputes_by_status[str(dispute["status"])]
        entry["count"] += 1
        entry["disputed_cents"] += int(dispute["disputed_cents"])

    over_90 = [item for item in items if item["band"] == "over_90"]
    beyond = [d for d in unresolved if int(d["age_days"]) > disputed_threshold_days]
    settlements_cents = sum(int(i["amount_cents"]) for i in items if i["kind"] != "dispute")
    disputed_item_cents = sum(int(i["amount_cents"]) for i in items if i["kind"] == "dispute")
    total_cents = settlements_cents + disputed_item_cents
    unresolved_cents = sum(int(d["disputed_cents"]) for d in unresolved)
    oldest = items[0] if items else None
    return {
        "as_of": as_of.isoformat(),
        "site": site_code,
        "disputed_threshold_days": disputed_threshold_days,
        "item_count": len(items),
        "settlement_count": sum(1 for i in items if i["kind"] != "dispute"),
        "dispute_item_count": len(standalone),
        "settlements_cents": settlements_cents,
        "disputed_item_cents": disputed_item_cents,
        "total_cents": total_cents,
        "total_usd": format_cents(total_cents),
        "unresolved_dispute_count": len(unresolved),
        "unresolved_disputed_cents": unresolved_cents,
        "unresolved_disputed_usd": format_cents(unresolved_cents),
        "buckets": [{"band": name, **buckets[name]} for name in BANDS],
        "by_kind": by_kind,
        "disputes_by_status": disputes_by_status,
        "by_site": _by_site(items),
        "oldest_item": (
            {k: oldest[k] for k in ("kind", "code", "settlement", "site", "age_days", "band")}
            | {"amount_cents": oldest["amount_cents"]}
            if oldest is not None
            else None
        ),
        "over_90_count": len(over_90),
        "over_90_cents": sum(int(i["amount_cents"]) for i in over_90),
        "disputed_beyond_threshold_count": len(beyond),
        "disputed_beyond_threshold_cents": sum(int(d["disputed_cents"]) for d in beyond),
        "disputed_beyond_threshold": [str(d["code"]) for d in beyond],
        "attention_required": any(int(i["amount_cents"]) != 0 for i in over_90) or bool(beyond),
        "items": items,
    }
