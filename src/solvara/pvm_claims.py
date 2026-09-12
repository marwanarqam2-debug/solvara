"""PV module warranty claims, RMA and supplier quality scorecards.

A claim is raised against a shipped batch at the site holding the
modules, optionally tied to the shipment that delivered them. The
affected module count may not exceed what the batch shipped to
that site, and a claim reported after the warranty term — counted
in whole years from the batch completion date — is refused rather
than filed to fail later. Performance-degradation claims carry the
measured power loss; the warranted loss is the batch degradation
rate times the whole years since completion, and the excess over
warranty is derived, never stored. Approval is second-person,
fixes the approved amount (never above the claimed amount) and
the remedy; an RMA code is issued for replace/repair remedies
before the modules come back, and replacement closes the loop.

Supplier scorecards live in ``pvm_scorecards``.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, pvm_batches, sites, validate
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import add_months, day_or_today, parse_day
from solvara.units import format_cents, require_bp, require_non_negative, require_positive

from solvara.pvm_claims_records import (
    CLAIM_TYPES as CLAIM_TYPES,
    REMEDIES as REMEDIES,
    CLAIM_STATUSES as CLAIM_STATUSES,
    CLAIM_TRANSITIONS as CLAIM_TRANSITIONS,
    _CLAIM_SELECT as _CLAIM_SELECT,
    _CLAIM_SPEC as _CLAIM_SPEC,
    claim_row as claim_row,
    warranty_expires_on as warranty_expires_on,
    whole_years_between as whole_years_between,
    present_claim as present_claim,
    get_claim as get_claim,
    list_claims as list_claims,
    _shipped_to_site as _shipped_to_site,
)


def add_claim(
    store: Store,
    actor: str,
    *,
    code: str,
    batch_code: str,
    site_code: str,
    shipment_code: str | None = None,
    claim_type: str,
    modules_affected: int,
    reported_on: str,
    measured_loss_bp: int | None = None,
    claim_amount_cents: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    claim_type = validate.require_choice(claim_type, CLAIM_TYPES, "claim_type")
    require_positive(modules_affected, "modules_affected")
    reported = parse_day(reported_on, "reported_on")
    if claim_type == "performance_degradation" and measured_loss_bp is None:
        raise errors.ValidationError(
            "a performance degradation claim needs a measured loss",
            code="measured_loss_required",
        )
    if measured_loss_bp is not None:
        require_bp(measured_loss_bp, "measured_loss")
    require_non_negative(claim_amount_cents, "claim_amount")
    note = validate.optional_text(note, "note")
    with store.transaction():
        batch = pvm_batches.batch_row(store, batch_code)
        if batch["status"] not in ("completed", "shipped", "closed"):
            raise errors.ConflictError(
                f"module batch {batch_code} is {batch['status']};" " claims need a completed batch",
                code="batch_not_completed",
            )
        site = sites.get_site_row(store, site_code)
        shipment_id: int | None = None
        if shipment_code is not None:
            from solvara import pvm_shipments

            shipment = pvm_shipments.shipment_row(store, shipment_code)
            if shipment["batch_code"] != batch_code:
                raise errors.ConflictError(
                    f"shipment {shipment_code} carries batch"
                    f" {shipment['batch_code']}, not {batch_code}",
                    code="shipment_batch_mismatch",
                )
            if shipment["site_code"] != site_code:
                raise errors.ConflictError(
                    f"shipment {shipment_code} went to"
                    f" {shipment['site_code']}, not {site_code}",
                    code="shipment_site_mismatch",
                )
            if shipment["status"] not in ("dispatched", "in_transit", "delivered"):
                raise errors.ConflictError(
                    f"shipment {shipment_code} is {shipment['status']}",
                    code="shipment_not_dispatched",
                )
            shipment_id = int(shipment["id"])
        shipped = _shipped_to_site(store, int(batch["id"]), int(site["id"]))
        if shipped == 0:
            raise errors.ConflictError(
                f"no modules of batch {batch_code} were shipped to" f" {site_code}",
                code="batch_not_at_site",
            )
        if modules_affected > shipped:
            raise errors.ConflictError(
                f"{modules_affected} affected modules exceed the"
                f" {shipped} shipped to {site_code}",
                code="claim_over_shipped",
            )
        completed = parse_day(str(batch["completed_on"]), "completed_on")
        if reported < completed:
            raise errors.ValidationError(
                f"reported_on {reported} precedes batch completion" f" {completed}",
                code="claim_before_completion",
            )
        expires = add_months(completed, int(batch["warranty_years"]) * 12)
        if reported > expires:
            raise errors.ConflictError(
                f"warranty for batch {batch_code} expired on {expires};"
                f" claim reported {reported}",
                code="warranty_expired",
            )
        return entity.create_row(
            store,
            actor,
            table="pvm_claims",
            label="warranty claim",
            values={
                "code": code,
                "batch_id": batch["id"],
                "shipment_id": shipment_id,
                "site_id": site["id"],
                "claim_type": claim_type,
                "modules_affected": modules_affected,
                "reported_on": reported.isoformat(),
                "measured_loss_bp": measured_loss_bp,
                "claim_amount_cents": claim_amount_cents,
                "approved_amount_cents": None,
                "remedy": "none",
                "rma_code": None,
                "status": "submitted",
                "decided_by": None,
                "decided_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="pvclaim.add",
            entity="pvm_claim",
            detail=f"{claim_type} on {batch_code} at {site_code}:"
            f" {modules_affected} modules, {format_cents(claim_amount_cents)}",
            present_row=lambda s, c: get_claim(s, c),
        )


def set_claim_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    approved_amount_cents: int | None = None,
    remedy: str | None = None,
    rma_code: str | None = None,
) -> Payload:
    """submitted -> under_review -> approved/rejected -> RMA -> replaced.

    Approval and rejection are second-person decisions dated no
    earlier than the report; approval fixes amount and remedy, and
    issuing an RMA needs a replace/repair remedy and a fresh RMA
    code. A degradation claim whose measured loss is inside the
    warranted rate cannot be approved as a degradation breach.
    """
    target = validate.require_choice(status, CLAIM_STATUSES, "status")
    day = day_or_today(on)
    if remedy is not None:
        remedy = validate.require_choice(remedy, REMEDIES, "remedy")
    if approved_amount_cents is not None:
        require_non_negative(approved_amount_cents, "approved_amount")
    with store.transaction():
        row = claim_row(store, code)
        entity.check_transition(
            "warranty claim", code, str(row["status"]), target, CLAIM_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target in ("approved", "rejected"):
            entity.second_person(
                row, "created_by", actor, "warranty claim", code, "filed", "decide it"
            )
            if day < str(row["reported_on"]):
                raise errors.ValidationError(
                    f"decided_on {day} precedes reported_on" f" {row['reported_on']}",
                    code="decided_before_reported",
                )
            extra = {"decided_by": actor, "decided_on": day}
        if target == "approved":
            if approved_amount_cents is None:
                raise errors.ValidationError(
                    "approving a claim needs an approved amount",
                    code="approved_amount_required",
                )
            if approved_amount_cents > int(row["claim_amount_cents"]):
                raise errors.ValidationError(
                    f"approved amount {approved_amount_cents} exceeds"
                    f" claimed {row['claim_amount_cents']}",
                    code="approved_over_claimed",
                )
            if remedy is None or remedy == "none":
                raise errors.ValidationError(
                    "approving a claim needs a remedy", code="remedy_required"
                )
            presented = present_claim(store, row)
            if (
                row["claim_type"] == "performance_degradation"
                and not presented["degradation_breach"]
            ):
                raise errors.ConflictError(
                    f"measured loss {row['measured_loss_bp']} bp is within"
                    f" the warranted {presented['warranted_loss_bp']} bp",
                    code="degradation_within_warranty",
                )
            extra["approved_amount_cents"] = approved_amount_cents
            extra["remedy"] = remedy
        if target == "rejected" and (approved_amount_cents is not None or remedy is not None):
            raise errors.ValidationError(
                "a rejected claim carries no approved amount or remedy",
                code="rejection_with_remedy",
            )
        if target == "rma_issued":
            if row["remedy"] not in ("replace", "repair"):
                raise errors.ConflictError(
                    f"claim {code} remedy is {row['remedy']};" " RMA needs replace or repair",
                    code="rma_remedy_mismatch",
                )
            if rma_code is None:
                raise errors.ValidationError(
                    "issuing an RMA needs an RMA code", code="rma_code_required"
                )
            rma_code = validate.require_code(rma_code, "rma_code")
            clash = store.fetch_one("SELECT code FROM pvm_claims WHERE rma_code = ?", (rma_code,))
            if clash is not None:
                raise errors.ConflictError(
                    f"RMA {rma_code} already belongs to claim" f" {clash['code']}",
                    code="rma_duplicate",
                )
            extra = {"rma_code": rma_code}
        entity.apply_status_change(
            store,
            actor,
            table="pvm_claims",
            label="warranty claim",
            row=row,
            target=target,
            transitions=CLAIM_TRANSITIONS,
            audit_action="pvclaim.status",
            entity="pvm_claim",
            extra=extra,
        )
        return get_claim(store, code)
