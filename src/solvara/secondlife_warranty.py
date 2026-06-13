"""Second-life warranties and warranty claims.

Split from secondlife_commercial at the warranty seam: warranties
run over exact windows that may not overlap another live warranty
on the same deployment, claims are bounded by the remaining claim
limit, capacity-shortfall claims must measure below the warranted
floor, and approval is second-person. Re-exported from
secondlife_commercial so existing callers keep one import surface.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.entity_lifecycle import (
    DRAFT_LIFECYCLE,
    DRAFT_STATUSES,
)
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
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


def _warranty_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    from solvara.secondlife_commercial import _live_deployment_guard

    return _live_deployment_guard("second-life warranty")(store, code, target)


set_warranty_status = entity.status_setter(
    WARRANTY_STATUSES,
    table="sl_warranties",
    label="second-life warranty",
    lookup=warranty_row,
    transitions=WARRANTY_TRANSITIONS,
    audit_action="slwarranty.status",
    entity="sl_warranty",
    get_one=get_warranty,
    guard_factory=lambda s, c, t: _warranty_guard(s, c, t),
    expires_on=lambda row: str(row["ends_on"]),
)

_CLAIM_SELECT = (
    "SELECT sl_warranty_claims.*, sl_warranties.code AS warranty_code,"
    " sl_warranties.status AS warranty_status,"
    " sl_warranties.starts_on AS warranty_starts_on,"
    " sl_warranties.ends_on AS warranty_ends_on,"
    " sl_warranties.capacity_floor_bp AS capacity_floor_bp,"
    " sl_warranties.claim_limit_cents AS claim_limit_cents,"
    " sl_deployments.code AS deployment_code FROM sl_warranty_claims"
    " JOIN sl_warranties ON sl_warranties.id = sl_warranty_claims.warranty_id"
    " JOIN sl_deployments ON sl_deployments.id = sl_warranties.deployment_id"
)
_CLAIM_SPEC: entity.Spec = (
    "code",
    ("warranty", "warranty_code"),
    ("deployment", "deployment_code"),
    "kind",
    "claimed_on",
    "measured_soh_bp",
    entity.bp_field("measured_soh_percent", "measured_soh_bp"),
    "capacity_floor_bp",
    "claimed_cents",
    entity.cents_field("claimed_usd", "claimed_cents"),
    "status",
    "created_by",
    "decided_by",
    "decided_on",
    "paid_on",
    *entity.SPEC_TAIL,
)
claim_row = entity.row_lookup(_CLAIM_SELECT, "sl_warranty_claims", "warranty claim")
get_claim = entity.presenter(claim_row, _CLAIM_SPEC)
list_claims = entity.lister(
    "list_claims",
    _CLAIM_SELECT,
    _CLAIM_SPEC,
    "sl_warranty_claims.claimed_on, sl_warranty_claims.code",
    (
        ("warranty_code", "sl_warranties.code", validate.optional_code),
        ("deployment_code", "sl_deployments.code", validate.optional_code),
        ("status", "sl_warranty_claims.status", validate.choice_filter(CLAIM_STATUSES, "status")),
        ("kind", "sl_warranty_claims.kind", validate.choice_filter(CLAIM_KINDS, "kind")),
    ),
)


def add_claim(
    store: Store,
    actor: str,
    *,
    code: str,
    warranty_code: str,
    kind: str,
    claimed_on: str,
    measured_soh_bp: int,
    claimed_cents: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, CLAIM_KINDS, "kind")
    day = parse_day(claimed_on, "claimed_on").isoformat()
    require_bp(measured_soh_bp, "measured_soh", code="measured_soh_out_of_range")
    require_positive(claimed_cents, "claimed")
    note = validate.optional_text(note, "note")
    with store.transaction():
        warranty = warranty_row(store, warranty_code)
        if warranty["status"] != "active":
            raise errors.ConflictError(
                f"second-life warranty {warranty_code} is {warranty['status']};"
                " claims need an active warranty",
                code="warranty_not_active",
            )
        if not str(warranty["starts_on"]) <= day < str(warranty["ends_on"]):
            raise errors.ValidationError(
                f"claimed_on {day} is outside warranty window"
                f" {warranty['starts_on']}..{warranty['ends_on']}",
                code="claim_outside_warranty",
            )
        if kind == "capacity_shortfall" and measured_soh_bp >= int(warranty["capacity_floor_bp"]):
            raise errors.ValidationError(
                f"measured SoH {measured_soh_bp} bp is not below warranted"
                f" floor {warranty['capacity_floor_bp']} bp",
                code="claim_not_below_floor",
            )
        remaining = int(warranty["claim_limit_cents"]) - _paid_claims_cents(store, warranty["id"])
        if claimed_cents > remaining:
            raise errors.ValidationError(
                f"claimed {claimed_cents} cents exceeds remaining limit {remaining} cents",
                code="claim_exceeds_limit",
            )
        return entity.create_row(
            store,
            actor,
            table="sl_warranty_claims",
            label="warranty claim",
            values={
                "code": code,
                "warranty_id": warranty["id"],
                "kind": kind,
                "claimed_on": day,
                "measured_soh_bp": measured_soh_bp,
                "claimed_cents": claimed_cents,
                "status": "reported",
                "created_by": actor,
                "decided_by": None,
                "decided_on": None,
                "paid_on": None,
                "note": note,
            },
            audit_action="slclaim.add",
            entity="sl_warranty_claim",
            detail=f"{kind} claim on {warranty_code}",
            present_row=lambda s, c: get_claim(s, c),
        )


def set_claim_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, CLAIM_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = claim_row(store, code)
        entity.check_transition(
            "warranty claim", code, str(row["status"]), target, CLAIM_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target in ("approved", "rejected"):
            entity.second_person(
                row, "created_by", actor, "warranty claim", code, "reported", "decide it"
            )
            if day < str(row["claimed_on"]):
                raise errors.ValidationError(
                    f"decided_on {day} precedes claimed_on {row['claimed_on']}",
                    code="decided_before_claimed",
                )
            extra = {"decided_by": actor, "decided_on": day}
        if target == "paid":
            if day < str(row["claimed_on"]):
                raise errors.ValidationError(
                    f"paid_on {day} precedes claimed_on {row['claimed_on']}",
                    code="paid_before_claimed",
                )
            remaining = int(row["claim_limit_cents"]) - _paid_claims_cents(
                store, row["warranty_id"]
            )
            if int(row["claimed_cents"]) > remaining:
                raise errors.ConflictError(
                    f"warranty claim {code} {row['claimed_cents']} cents exceeds"
                    f" remaining limit {remaining} cents",
                    code="claim_exceeds_limit",
                )
            extra = {"paid_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="sl_warranty_claims",
            label="warranty claim",
            row=row,
            target=target,
            transitions=CLAIM_TRANSITIONS,
            audit_action="slclaim.status",
            entity="sl_warranty_claim",
            extra=extra,
        )
        return get_claim(store, code)
