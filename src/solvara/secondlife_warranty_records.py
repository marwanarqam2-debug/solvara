"""Second-life warranties and warranty claims.

Split from ``secondlife_warranty`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``secondlife_warranty``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.entity_lifecycle import (
    DRAFT_LIFECYCLE,
    DRAFT_STATUSES,
)
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import require_bp, require_positive

WARRANTY_STATUSES = DRAFT_STATUSES
WARRANTY_TRANSITIONS = DRAFT_LIFECYCLE
CLAIM_KINDS = ("capacity_shortfall", "defect", "safety")
CLAIM_STATUSES = ("reported", "under_review", "approved", "rejected", "paid", "closed")
CLAIM_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "reported": ("under_review", "rejected", "closed"),
    "under_review": ("approved", "rejected", "closed"),
    "approved": ("paid", "closed"),
    "rejected": ("closed",),
    "paid": ("closed",),
    "closed": (),
}


_WARRANTY_SELECT = (
    "SELECT sl_warranties.*, sl_deployments.code AS deployment_code,"
    " sl_deployments.status AS deployment_status FROM sl_warranties"
    " JOIN sl_deployments ON sl_deployments.id = sl_warranties.deployment_id"
)
_WARRANTY_SPEC: entity.Spec = (
    "code",
    ("deployment", "deployment_code"),
    "provider",
    "starts_on",
    "ends_on",
    "coverage_bp",
    entity.bp_field("coverage_percent", "coverage_bp"),
    "capacity_floor_bp",
    entity.bp_field("capacity_floor_percent", "capacity_floor_bp"),
    "claim_limit_cents",
    entity.cents_field("claim_limit_usd", "claim_limit_cents"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
warranty_row = entity.row_lookup(_WARRANTY_SELECT, "sl_warranties", "second-life warranty")


def _paid_claims_cents(store: Store, warranty_id: object) -> int:
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(claimed_cents), 0) AS paid FROM sl_warranty_claims"
            " WHERE warranty_id = ? AND status = 'paid'",
            (warranty_id,),
        )
    )
    return int(row["paid"])


def present_warranty(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _WARRANTY_SPEC)
    paid = _paid_claims_cents(store, row["id"])
    presented["paid_claims_cents"] = paid
    presented["remaining_claim_cents"] = int(row["claim_limit_cents"]) - paid
    counts = entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS open_claims FROM sl_warranty_claims"
            " WHERE warranty_id = ? AND status IN ('reported','under_review','approved')",
            (row["id"],),
        )
    )
    presented["open_claim_count"] = int(counts["open_claims"])
    return presented


get_warranty = entity.derived_presenter(warranty_row, present_warranty)
list_warranties = entity.presenting_lister(
    "list_warranties",
    _WARRANTY_SELECT,
    _WARRANTY_SPEC,
    "sl_warranties.ends_on, sl_warranties.code",
    (
        ("deployment_code", "sl_deployments.code", validate.optional_code),
        ("status", "sl_warranties.status", validate.choice_filter(WARRANTY_STATUSES, "status")),
    ),
    get_warranty,
)


def add_warranty(
    store: Store,
    actor: str,
    *,
    code: str,
    deployment_code: str,
    provider: str,
    starts_on: str,
    ends_on: str,
    coverage_bp: int,
    capacity_floor_bp: int,
    claim_limit_cents: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    provider = validate.require_name(provider, "provider")
    from solvara.secondlife_commercial import _overlap, _window, deployment_row

    start, end = _window(starts_on, ends_on)
    require_bp(coverage_bp, "coverage", code="coverage_out_of_range", positive=True)
    require_bp(
        capacity_floor_bp, "capacity_floor", code="capacity_floor_out_of_range", positive=True
    )
    require_positive(claim_limit_cents, "claim_limit")
    note = validate.optional_text(note, "note")
    with store.transaction():
        deployment = deployment_row(store, deployment_code)
        if deployment["status"] in ("decommissioned", "returned"):
            raise errors.ConflictError(
                f"second-life deployment {deployment_code} is {deployment['status']}",
                code="deployment_closed",
            )
        _overlap(store, "sl_warranties", deployment["id"], start, end, "warranty")
        return entity.create_row(
            store,
            actor,
            table="sl_warranties",
            label="second-life warranty",
            values={
                "code": code,
                "deployment_id": deployment["id"],
                "provider": provider,
                "starts_on": start,
                "ends_on": end,
                "coverage_bp": coverage_bp,
                "capacity_floor_bp": capacity_floor_bp,
                "claim_limit_cents": claim_limit_cents,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="slwarranty.add",
            entity="sl_warranty",
            detail=f"warranty on {deployment_code} by {provider}",
            present_row=lambda s, c: get_warranty(s, c),
        )
