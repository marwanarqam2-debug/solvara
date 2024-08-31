"""Blade warranties and warranty claims.

A warranty covers one blade for one kind (blade, leading-edge,
repair, full-service) over a window with a money limit and a
deductible below it; live windows of the same kind on one blade
may not overlap. Claims move reported -> submitted -> approved /
rejected -> settled (or withdrawn), approval and settlement are
second-person, an approved amount never exceeds the claim, a
settlement never exceeds the approval, and the settled total
against a warranty never exceeds its limit: every bound is
refused whole, never clamped to fit.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive
from solvara.windrec_blades import require_live_blade
from solvara.windrec_damage import damage_row

WARRANTY_KINDS = ("blade", "leading_edge", "repair", "full_service")
WARRANTY_STATUSES = ("draft", "active", "suspended", "expired", "terminated")
WARRANTY_TRANSITIONS = entity.DRAFT_LIFECYCLE
CLAIM_STATUSES = ("reported", "submitted", "approved", "rejected", "settled", "withdrawn")
CLAIM_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "reported": ("submitted", "withdrawn"),
    "submitted": ("approved", "rejected", "withdrawn"),
    "approved": ("settled",),
    "rejected": (),
    "settled": (),
    "withdrawn": (),
}

_WARRANTY_SELECT = (
    "SELECT wr_warranties.*, wr_blades.code AS blade_code,"
    " assets.code AS asset_code FROM wr_warranties"
    " JOIN wr_blades ON wr_blades.id = wr_warranties.blade_id"
    " JOIN assets ON assets.id = wr_blades.asset_id"
)
_WARRANTY_SPEC: entity.Spec = (
    "code",
    ("blade", "blade_code"),
    ("asset", "asset_code"),
    "provider",
    "kind",
    "starts_on",
    "ends_on",
    "limit_cents",
    entity.cents_field("limit", "limit_cents"),
    "deductible_cents",
    entity.cents_field("deductible", "deductible_cents"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
warranty_row = entity.row_lookup(_WARRANTY_SELECT, "wr_warranties", "blade warranty")


def _settled_cents(store: Store, warranty_id: object) -> int:
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(settled_cents), 0) AS settled"
            " FROM wr_warranty_claims WHERE warranty_id = ?"
            " AND status = 'settled'",
            (warranty_id,),
        )
    )
    return int(row["settled"])


def present_warranty(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _WARRANTY_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS claims,"
            " COALESCE(SUM(CASE WHEN status IN"
            "   ('reported','submitted','approved') THEN 1 ELSE 0 END), 0)"
            "   AS open_claims,"
            " COALESCE(SUM(CASE WHEN status = 'settled'"
            "   THEN settled_cents END), 0) AS settled"
            " FROM wr_warranty_claims WHERE warranty_id = ?",
            (row["id"],),
        )
    )
    presented.update(entity.int_totals(totals, "claims", "open_claims"))
    settled = int(totals["settled"])
    presented["settled_cents"] = settled
    presented["remaining_limit_cents"] = int(row["limit_cents"]) - settled
    presented["limit_used_bp"] = ratio_bp(settled, int(row["limit_cents"]))
    return presented


get_warranty = entity.derived_presenter(warranty_row, present_warranty)
list_warranties = entity.presenting_lister(
    "list_warranties",
    _WARRANTY_SELECT,
    _WARRANTY_SPEC,
    "wr_warranties.starts_on, wr_warranties.code",
    (
        ("blade_code", "wr_blades.code", validate.optional_code),
        ("kind", "wr_warranties.kind", validate.choice_filter(WARRANTY_KINDS, "kind")),
        (
            "status",
            "wr_warranties.status",
            validate.choice_filter(WARRANTY_STATUSES, "status"),
        ),
    ),
    get_warranty,
)


def add_warranty(
    store: Store,
    actor: str,
    *,
    code: str,
    blade_code: str,
    provider: str,
    kind: str,
    starts_on: str,
    ends_on: str,
    limit_cents: int,
    deductible_cents: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    provider = validate.require_name(provider, "provider")
    kind = validate.require_choice(kind, WARRANTY_KINDS, "kind")
    starts = parse_day(starts_on, "starts_on").isoformat()
    ends = parse_day(ends_on, "ends_on").isoformat()
    if ends <= starts:
        raise errors.ValidationError(
            "ends_on must be after starts_on", code="warranty_window_inverted"
        )
    require_positive(limit_cents, "limit")
    require_non_negative(deductible_cents, "deductible")
    if deductible_cents >= limit_cents:
        raise errors.ValidationError(
            "deductible must be below the warranty limit",
            code="deductible_past_limit",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        blade = require_live_blade(store, blade_code)
        clash = store.fetch_one(
            "SELECT code FROM wr_warranties WHERE blade_id = ? AND kind = ?"
            " AND status IN ('draft','active','suspended')"
            " AND starts_on < ? AND ? < ends_on ORDER BY code LIMIT 1",
            (blade["id"], kind, ends, starts),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"blade {blade_code} already has live {kind} warranty"
                f" {clash['code']} overlapping {starts}..{ends}",
                code="warranty_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="wr_warranties",
            label="blade warranty",
            values={
                "code": code,
                "blade_id": blade["id"],
                "provider": provider,
                "kind": kind,
                "starts_on": starts,
                "ends_on": ends,
                "limit_cents": limit_cents,
                "deductible_cents": deductible_cents,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="bladewarranty.add",
            entity="blade_warranty",
            detail=f"{kind} from {provider} on {blade_code}",
            present_row=lambda s, c: get_warranty(s, c),
        )


def set_warranty_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, WARRANTY_STATUSES, "status")

    def guard(row: Row) -> None:
        if target in ("terminated", "expired"):
            open_claim = store.fetch_one(
                "SELECT code FROM wr_warranty_claims WHERE warranty_id = ?"
                " AND status IN ('reported','submitted','approved')"
                " ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if open_claim is not None:
                raise errors.ConflictError(
                    f"blade warranty {code} still has open claim"
                    f" {open_claim['code']}",
                    code="warranty_claims_open",
                )

    return entity.lifecycle_status(
        store,
        actor,
        table="wr_warranties",
        label="blade warranty",
        lookup=warranty_row,
        code=code,
        target=target,
        transitions=WARRANTY_TRANSITIONS,
        audit_action="bladewarranty.status",
        entity="blade_warranty",
        present_row=lambda s, c, _row: get_warranty(s, c),
        guard=guard,
        expires_on=lambda row: str(row["ends_on"]),
    )


_CLAIM_SELECT = (
    "SELECT wr_warranty_claims.*, wr_warranties.code AS warranty_code,"
    " wr_warranties.blade_id AS warranty_blade_id,"
    " wr_warranties.status AS warranty_status,"
    " wr_warranties.starts_on AS warranty_starts_on,"
    " wr_warranties.ends_on AS warranty_ends_on,"
    " wr_warranties.limit_cents AS warranty_limit_cents,"
    " wr_warranties.deductible_cents AS warranty_deductible_cents,"
    " wr_blades.code AS blade_code, wr_damage.code AS damage_code"
    " FROM wr_warranty_claims"
    " JOIN wr_warranties ON wr_warranties.id = wr_warranty_claims.warranty_id"
    " JOIN wr_blades ON wr_blades.id = wr_warranties.blade_id"
    " LEFT JOIN wr_damage ON wr_damage.id = wr_warranty_claims.damage_id"
)
_CLAIM_SPEC: entity.Spec = (
    "code",
    ("warranty", "warranty_code"),
    ("blade", "blade_code"),
    ("damage", "damage_code"),
    "claimed_cents",
    entity.cents_field("claimed", "claimed_cents"),
    "approved_cents",
    entity.cents_field("approved", "approved_cents", optional=True),
    "settled_cents",
    entity.cents_field("settled", "settled_cents", optional=True),
    "reported_on",
    "status",
    "created_by",
    "decided_by",
    "decided_on",
    *entity.SPEC_TAIL,
)
claim_row = entity.row_lookup(_CLAIM_SELECT, "wr_warranty_claims", "warranty claim")


def present_claim(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _CLAIM_SPEC)
    presented["payable_after_deductible_cents"] = max(
        0, int(row["claimed_cents"]) - int(row["warranty_deductible_cents"])
    )
    return presented


get_claim = entity.derived_presenter(claim_row, present_claim)
list_claims = entity.presenting_lister(
    "list_claims",
    _CLAIM_SELECT,
    _CLAIM_SPEC,
    "wr_warranty_claims.reported_on, wr_warranty_claims.code",
    (
        ("warranty_code", "wr_warranties.code", validate.optional_code),
        ("blade_code", "wr_blades.code", validate.optional_code),
        (
            "status",
            "wr_warranty_claims.status",
            validate.choice_filter(CLAIM_STATUSES, "status"),
        ),
    ),
    get_claim,
)


def add_claim(
    store: Store,
    actor: str,
    *,
    code: str,
    warranty_code: str,
    damage_code: str | None = None,
    claimed_cents: int,
    reported_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    require_positive(claimed_cents, "claimed")
    reported = parse_day(reported_on, "reported_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        warranty = warranty_row(store, warranty_code)
        if warranty["status"] != "active":
            raise errors.ConflictError(
                f"blade warranty {warranty_code} is {warranty['status']};"
                " claims need an active warranty",
                code="warranty_not_active",
            )
        if not str(warranty["starts_on"]) <= reported < str(warranty["ends_on"]):
            raise errors.ValidationError(
                f"reported_on {reported} sits outside warranty"
                f" {warranty_code} {warranty['starts_on']}..{warranty['ends_on']}",
                code="claim_outside_warranty",
            )
        remaining = int(warranty["limit_cents"]) - _settled_cents(store, warranty["id"])
        if claimed_cents > remaining:
            raise errors.ValidationError(
                f"claim exceeds the remaining warranty limit"
                f" ({remaining} cents); refused, not clamped",
                code="claim_past_limit",
            )
        damage_id: int | None = None
        if damage_code is not None:
            damage = damage_row(store, damage_code)
            if int(damage["blade_id"]) != int(warranty["blade_id"]):
                raise errors.ValidationError(
                    f"damage {damage_code} is not on the warranted blade"
                    f" {warranty['blade_code']}",
                    code="claim_damage_mismatch",
                )
            damage_id = int(damage["id"])
        return entity.create_row(
            store,
            actor,
            table="wr_warranty_claims",
            label="warranty claim",
            values={
                "code": code,
                "warranty_id": warranty["id"],
                "damage_id": damage_id,
                "claimed_cents": claimed_cents,
                "approved_cents": None,
                "settled_cents": None,
                "reported_on": reported,
                "status": "reported",
                "created_by": actor,
                "decided_by": None,
                "decided_on": None,
                "note": note,
            },
            audit_action="bladeclaim.add",
            entity="blade_warranty_claim",
            detail=f"against {warranty_code}",
            present_row=lambda s, c: get_claim(s, c),
        )


def set_claim_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    amount_cents: int | None = None,
) -> Payload:
    target = validate.require_choice(status, CLAIM_STATUSES, "status")
    day = day_or_today(on, "on")
    if target in ("approved", "settled"):
        if amount_cents is None:
            raise errors.ValidationError(
                f"moving a claim to {target} needs its amount",
                code="claim_amount_required",
            )
        require_non_negative(amount_cents, "amount")
    elif amount_cents is not None:
        raise errors.ValidationError(
            "an amount is recorded on approval or settlement only",
            code="claim_amount_misplaced",
        )
    with store.transaction():
        row = claim_row(store, code)
        entity.check_transition(
            "warranty claim", code, str(row["status"]), target, CLAIM_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target in ("approved", "rejected", "settled"):
            entity.second_person(
                row,
                "created_by",
                actor,
                "warranty claim",
                code,
                "reported by",
                f"move it to {target}",
            )
            if day < str(row["reported_on"]):
                raise errors.ValidationError(
                    f"decided_on {day} precedes reported_on {row['reported_on']}",
                    code="decided_before_reported",
                )
        if target == "approved":
            assert amount_cents is not None  # noqa: S101 - checked above
            if amount_cents > int(row["claimed_cents"]):
                raise errors.ValidationError(
                    "approved amount exceeds the claim; refused, not clamped",
                    code="approved_past_claimed",
                )
            extra = {
                "approved_cents": amount_cents,
                "decided_by": actor,
                "decided_on": day,
            }
        if target == "rejected":
            extra = {"decided_by": actor, "decided_on": day}
        if target == "settled":
            assert amount_cents is not None  # noqa: S101 - checked above
            if amount_cents > int(row["approved_cents"] or 0):
                raise errors.ValidationError(
                    "settled amount exceeds the approval; refused, not clamped",
                    code="settled_past_approved",
                )
            settled = _settled_cents(store, row["warranty_id"])
            if settled + amount_cents > int(row["warranty_limit_cents"]):
                raise errors.ConflictError(
                    "settlement would exceed the warranty limit",
                    code="settled_past_limit",
                )
            extra = {"settled_cents": amount_cents}
        entity.apply_status_change(
            store,
            actor,
            table="wr_warranty_claims",
            label="warranty claim",
            row=row,
            target=target,
            transitions=CLAIM_TRANSITIONS,
            audit_action="bladeclaim.status",
            entity="blade_warranty_claim",
            extra=extra,
        )
        return get_claim(store, code)
