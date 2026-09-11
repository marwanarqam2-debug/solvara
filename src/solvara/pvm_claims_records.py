"""PV module warranty claims, RMA and supplier quality scorecards.

Split from ``pvm_claims`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``pvm_claims``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import add_months, parse_day

CLAIM_TYPES = (
    "product_warranty",
    "performance_degradation",
    "shipping_damage",
    "connector",
    "fire_safety",
    "other",
)
REMEDIES = ("none", "replace", "repair", "refund", "credit")
CLAIM_STATUSES = (
    "submitted",
    "under_review",
    "approved",
    "rejected",
    "rma_issued",
    "replaced",
    "closed",
)
CLAIM_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "submitted": ("under_review", "approved", "rejected"),
    "under_review": ("approved", "rejected"),
    "approved": ("rma_issued", "closed"),
    "rejected": ("closed",),
    "rma_issued": ("replaced", "closed"),
    "replaced": ("closed",),
    "closed": (),
}
_CLAIM_SELECT = (
    "SELECT pvm_claims.*, pvm_batches.code AS batch_code,"
    " pvm_batches.model AS model,"
    " pvm_batches.completed_on AS batch_completed_on,"
    " pvm_batches.warranty_years AS warranty_years,"
    " pvm_batches.degradation_bp_per_year AS degradation_bp_per_year,"
    " pvm_shipments.code AS shipment_code, sites.code AS site_code"
    " FROM pvm_claims"
    " JOIN pvm_batches ON pvm_batches.id = pvm_claims.batch_id"
    " LEFT JOIN pvm_shipments ON pvm_shipments.id = pvm_claims.shipment_id"
    " JOIN sites ON sites.id = pvm_claims.site_id"
)
_CLAIM_SPEC: entity.Spec = (
    "code",
    ("batch", "batch_code"),
    "model",
    ("shipment", "shipment_code"),
    ("site", "site_code"),
    "claim_type",
    "modules_affected",
    "reported_on",
    "measured_loss_bp",
    entity.bp_field("measured_loss_percent", "measured_loss_bp", optional=True),
    "claim_amount_cents",
    entity.cents_field("claim_amount_usd", "claim_amount_cents"),
    "approved_amount_cents",
    entity.cents_field("approved_amount_usd", "approved_amount_cents", optional=True),
    "remedy",
    "rma_code",
    "status",
    "decided_by",
    "decided_on",
    "created_by",
    *entity.SPEC_TAIL,
)
claim_row = entity.row_lookup(_CLAIM_SELECT, "pvm_claims", "warranty claim")


def warranty_expires_on(row: Row) -> str | None:
    """Completion plus the warranty term, as an ISO day."""
    if row["batch_completed_on"] is None:
        return None
    start = parse_day(str(row["batch_completed_on"]), "completed_on")
    return add_months(start, int(row["warranty_years"]) * 12).isoformat()


def whole_years_between(start: str, end: str) -> int:
    """Whole anniversaries from ``start`` to ``end`` (never negative)."""
    first = parse_day(start, "start")
    last = parse_day(end, "end")
    years = last.year - first.year
    if add_months(first, years * 12) > last:
        years -= 1
    return max(years, 0)


def present_claim(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _CLAIM_SPEC)
    expires = warranty_expires_on(row)
    presented["warranty_expires_on"] = expires
    presented["within_warranty"] = bool(expires is not None and str(row["reported_on"]) <= expires)
    if row["batch_completed_on"] is not None:
        age_years = whole_years_between(str(row["batch_completed_on"]), str(row["reported_on"]))
    else:
        age_years = 0
    presented["age_years"] = age_years
    warranted = age_years * int(row["degradation_bp_per_year"])
    presented["warranted_loss_bp"] = warranted
    measured = row["measured_loss_bp"]
    presented["excess_loss_bp"] = int(measured) - warranted if measured is not None else None
    presented["degradation_breach"] = bool(
        row["claim_type"] == "performance_degradation"
        and measured is not None
        and int(measured) > warranted
    )
    presented["is_open"] = row["status"] in (
        "submitted",
        "under_review",
        "approved",
        "rma_issued",
    )
    return presented


get_claim = entity.derived_presenter(claim_row, present_claim)
list_claims = entity.presenting_lister(
    "list_claims",
    _CLAIM_SELECT,
    _CLAIM_SPEC,
    "pvm_claims.reported_on, pvm_claims.code",
    (
        ("batch_code", "pvm_batches.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("claim_type", "pvm_claims.claim_type", validate.choice_filter(CLAIM_TYPES, "claim_type")),
        ("status", "pvm_claims.status", validate.choice_filter(CLAIM_STATUSES, "status")),
    ),
    get_claim,
)


def _shipped_to_site(store: Store, batch_id: int, site_id: int) -> int:
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(modules), 0) AS modules FROM pvm_shipments"
            " WHERE batch_id = ? AND site_id = ? AND status IN"
            " ('dispatched','in_transit','delivered')",
            (batch_id, site_id),
        )
    )
    return int(row["modules"])
