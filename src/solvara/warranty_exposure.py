"""Unified warranty exposure across the three warranty registers.

Asset warranties (``warranties``), second-life warranties
(``sl_warranties``) and blade warranties (``wr_warranties``) each have
their own register, claim lifecycle and remaining-limit rule, and each
already has a narrow report of its own. What none of them answers is
the portfolio question: how much cover is in force, how much of it is
committed or already recovered, which suppliers and sites carry the
exposure, and which lodged claims have been sitting undecided or
unpaid for too long. This module normalises the three registers into
one warranty shape and one claim shape with two batched ``UNION ALL``
queries -- never a query per warranty -- and the report module
aggregates them.

Normalisation choices, stated once here:

* The supplier is the warranty ``provider`` in every register; there
  is no supplier registry behind it, so grouping is by exact text.
* ``committed_cents`` is money the supplier has accepted: approved
  but not yet recovered, plus recovered. A blade claim settled for
  less than approved therefore commits only the settled amount, and a
  second-life claim approved but unpaid commits its claimed amount
  even though the second-life register's own remaining limit only
  deducts paid claims -- exposure is the stricter view.
* ``recovered_cents`` is settled (asset/blade) or paid (second-life,
  including a claim since closed after payment) money.
* A claim is *open* once lodged and until it is decided against,
  withdrawn, settled/paid or closed. An asset claim still in
  ``draft`` has not been lodged with the supplier, so it is counted
  by status but is neither open nor stale.
* Claim age runs from the lodgement date each register stores:
  ``claimed_on`` (second-life), ``reported_on`` (blade), and for asset
  claims the creation date, the only date that register records.
"""

from __future__ import annotations

from datetime import date

from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day

FAMILIES = ("asset", "second_life", "blade")
DEFAULT_WITHIN_DAYS = 90
DEFAULT_STALE_DAYS = 30
MAX_DAYS = 36500
AGE_BUCKETS = ("future", "0-30", "31-60", "61-90", "91+")
STAGES = ("draft", "undecided", "approved", "recovered", "rejected", "withdrawn", "closed")
OPEN_STAGES = ("undecided", "approved")

_WARRANTIES_SQL = """
SELECT 'asset' AS family, w.code AS code, a.code AS subject,
       s.code AS site, w.provider AS supplier, w.kind AS kind,
       w.status AS status, w.starts_on AS starts_on, w.ends_on AS ends_on,
       w.claim_limit_cents AS limit_cents, NULL AS deductible_cents
FROM warranties w
JOIN assets a ON a.id = w.asset_id
JOIN sites s ON s.id = a.site_id
UNION ALL
SELECT 'second_life', w.code, d.code, s.code, w.provider, 'second_life',
       w.status, w.starts_on, w.ends_on, w.claim_limit_cents, NULL
FROM sl_warranties w
JOIN sl_deployments d ON d.id = w.deployment_id
JOIN sites s ON s.id = d.site_id
UNION ALL
SELECT 'blade', w.code, b.code, s.code, w.provider, w.kind,
       w.status, w.starts_on, w.ends_on, w.limit_cents, w.deductible_cents
FROM wr_warranties w
JOIN wr_blades b ON b.id = w.blade_id
JOIN assets a ON a.id = b.asset_id
JOIN sites s ON s.id = a.site_id
ORDER BY ends_on, family, code
"""

_CLAIMS_SQL = """
SELECT 'asset' AS family, c.code AS code, w.code AS warranty,
       s.code AS site, w.provider AS supplier, c.status AS status,
       c.claimed_cents AS claimed_cents,
       CASE WHEN c.status IN ('approved', 'settled')
            THEN c.approved_cents END AS approved_cents,
       CASE WHEN c.status = 'settled'
            THEN COALESCE(c.approved_cents, 0) ELSE 0 END AS recovered_cents,
       CASE WHEN c.status = 'approved'
            THEN COALESCE(c.approved_cents, 0) ELSE 0 END AS pending_cents,
       substr(c.created_at, 1, 10) AS opened_on, NULL AS decided_on
FROM warranty_claims c
JOIN warranties w ON w.id = c.warranty_id
JOIN assets a ON a.id = w.asset_id
JOIN sites s ON s.id = a.site_id
UNION ALL
SELECT 'second_life', c.code, w.code, s.code, w.provider, c.status,
       c.claimed_cents,
       CASE WHEN c.status = 'approved' OR c.paid_on IS NOT NULL
            THEN c.claimed_cents END,
       CASE WHEN c.paid_on IS NOT NULL THEN c.claimed_cents ELSE 0 END,
       CASE WHEN c.status = 'approved' THEN c.claimed_cents ELSE 0 END,
       c.claimed_on, c.decided_on
FROM sl_warranty_claims c
JOIN sl_warranties w ON w.id = c.warranty_id
JOIN sl_deployments d ON d.id = w.deployment_id
JOIN sites s ON s.id = d.site_id
UNION ALL
SELECT 'blade', c.code, w.code, s.code, w.provider, c.status,
       c.claimed_cents,
       CASE WHEN c.status IN ('approved', 'settled')
            THEN c.approved_cents END,
       CASE WHEN c.status = 'settled'
            THEN COALESCE(c.settled_cents, 0) ELSE 0 END,
       CASE WHEN c.status = 'approved'
            THEN COALESCE(c.approved_cents, 0) ELSE 0 END,
       c.reported_on, c.decided_on
FROM wr_warranty_claims c
JOIN wr_warranties w ON w.id = c.warranty_id
JOIN wr_blades b ON b.id = w.blade_id
JOIN assets a ON a.id = b.asset_id
JOIN sites s ON s.id = a.site_id
ORDER BY opened_on, family, code
"""

_STAGE_BY_STATUS = {
    "draft": "draft",
    "submitted": "undecided",
    "reported": "undecided",
    "under_review": "undecided",
    "approved": "approved",
    "settled": "recovered",
    "paid": "recovered",
    "rejected": "rejected",
    "withdrawn": "withdrawn",
    "closed": "closed",
}


def fetch_warranties(store: Store) -> list[Payload]:
    """Every warranty in every register, one batched query."""
    return [dict(row) for row in store.fetch_all(_WARRANTIES_SQL)]


def fetch_claims(store: Store) -> list[Payload]:
    """Every warranty claim in every register, one batched query."""
    return [dict(row) for row in store.fetch_all(_CLAIMS_SQL)]


def claim_stage(row: Row | Payload) -> str:
    """Normalised lifecycle stage; closed-after-payment is recovered."""
    if row["family"] == "second_life" and int(row["recovered_cents"] or 0) > 0:
        return "recovered"
    return _STAGE_BY_STATUS[str(row["status"])]


def age_bucket(age_days: int) -> str:
    """Fixed ageing bucket for an open claim's age in days."""
    if age_days < 0:
        return "future"
    if age_days <= 30:
        return "0-30"
    if age_days <= 60:
        return "31-60"
    if age_days <= 90:
        return "61-90"
    return "91+"


def present_claim(row: Payload, as_of: date, stale_days: int) -> Payload:
    """One claim with stage, age, bucket and stale flag at ``as_of``."""
    stage = claim_stage(row)
    opened = parse_day(str(row["opened_on"]), "opened_on")
    age = (as_of - opened).days
    is_open = stage in OPEN_STAGES
    return {
        **row,
        "stage": stage,
        "is_open": is_open,
        "age_days": age,
        "age_bucket": age_bucket(age) if is_open else None,
        "stale": bool(is_open and age > stale_days),
        "committed_cents": int(row["recovered_cents"] or 0) + int(row["pending_cents"] or 0),
    }


def classify_warranty(row: Payload, as_of: date) -> str:
    """Cover classification at ``as_of`` over the half-open window.

    Closed (void/terminated) and draft registers keep their own class
    whatever the dates say; a live register past its end is expired,
    before its start is not started, suspended inside the window is
    suspended, and only an active warranty inside
    ``[starts_on, ends_on)`` is in force.
    """
    status = str(row["status"])
    if status in ("void", "terminated"):
        return "closed"
    if status == "draft":
        return "draft"
    if status == "expired" or as_of >= parse_day(str(row["ends_on"]), "ends_on"):
        return "expired"
    if as_of < parse_day(str(row["starts_on"]), "starts_on"):
        return "not_started"
    if status == "suspended":
        return "suspended"
    return "in_force"
