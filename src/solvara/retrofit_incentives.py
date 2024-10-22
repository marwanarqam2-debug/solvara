"""Retrofit incentive funding.

Split from retrofit_delivery at the incentive seam: installations
stay there; an incentive is grant, rebate, tax-credit, loan or
subsidy money applied for against a building (and optionally its
package). Approval is second-person capped at the amount applied
for, payment capped at the amount approved: funding can shrink at
each step, never grow.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.retrofit_buildings import building_row
from solvara.retrofit_packages import package_row
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_non_negative

INCENTIVE_KINDS = ("grant", "rebate", "tax_credit", "loan", "subsidy")
INCENTIVE_STATUSES = ("applied", "approved", "paid", "rejected", "expired")
INCENTIVE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "applied": ("approved", "rejected", "expired"),
    "approved": ("paid", "expired"),
    "paid": (),
    "rejected": (),
    "expired": (),
}


_INCENTIVE_SELECT = (
    "SELECT retrofit_incentives.*, retrofit_buildings.code AS building_code,"
    " retrofit_packages.code AS package_code FROM retrofit_incentives"
    " JOIN retrofit_buildings"
    "   ON retrofit_buildings.id = retrofit_incentives.building_id"
    " LEFT JOIN retrofit_packages"
    "   ON retrofit_packages.id = retrofit_incentives.package_id"
)
_INCENTIVE_SPEC: entity.Spec = (
    "code",
    ("building", "building_code"),
    ("package", "package_code"),
    "programme",
    "kind",
    "applied_cents",
    entity.cents_field("applied_usd", "applied_cents"),
    "approved_cents",
    entity.cents_field("approved_usd", "approved_cents", optional=True),
    "paid_cents",
    entity.cents_field("paid_usd", "paid_cents", optional=True),
    "status",
    "applied_on",
    "decided_by",
    "decided_on",
    "paid_on",
    "created_by",
    *entity.SPEC_TAIL,
)
incentive_row = entity.row_lookup(_INCENTIVE_SELECT, "retrofit_incentives", "incentive")


def present_incentive(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _INCENTIVE_SPEC)
    presented["funding_bp_of_applied"] = ratio_bp(
        int(row["paid_cents"]) if row["paid_cents"] is not None else 0,
        int(row["applied_cents"]),
    )
    presented["is_open"] = row["status"] in ("applied", "approved")
    return presented


get_incentive = entity.derived_presenter(incentive_row, present_incentive)
list_incentives = entity.presenting_lister(
    "list_incentives",
    _INCENTIVE_SELECT,
    _INCENTIVE_SPEC,
    "retrofit_incentives.applied_on, retrofit_incentives.code",
    (
        ("building_code", "retrofit_buildings.code", validate.optional_code),
        (
            "status",
            "retrofit_incentives.status",
            validate.choice_filter(INCENTIVE_STATUSES, "status"),
        ),
        ("kind", "retrofit_incentives.kind", validate.choice_filter(INCENTIVE_KINDS, "kind")),
    ),
    get_incentive,
)


def add_incentive(
    store: Store,
    actor: str,
    *,
    code: str,
    building_code: str,
    package_code: str | None = None,
    programme: str,
    kind: str,
    applied_cents: int,
    applied_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    programme = validate.require_name(programme, "programme")
    kind = validate.require_choice(kind, INCENTIVE_KINDS, "kind")
    if applied_cents <= 0:
        raise errors.ValidationError("applied amount must be positive", code="non_positive_value")
    day = parse_day(applied_on, "applied_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        building = building_row(store, building_code)
        if building["status"] == "retired":
            raise errors.ConflictError(
                f"building {building_code} is retired", code="building_retired"
            )
        package_id: int | None = None
        if package_code is not None:
            package = package_row(store, package_code)
            if int(package["building_id"]) != int(building["id"]):
                raise errors.ValidationError(
                    f"package {package_code} belongs to building"
                    f" {package['building_code']}, not {building_code}",
                    code="package_building_mismatch",
                )
            package_id = int(package["id"])
        return entity.create_row(
            store,
            actor,
            table="retrofit_incentives",
            label="incentive",
            values={
                "code": code,
                "building_id": building["id"],
                "package_id": package_id,
                "programme": programme,
                "kind": kind,
                "applied_cents": applied_cents,
                "approved_cents": None,
                "paid_cents": None,
                "status": "applied",
                "applied_on": day,
                "decided_by": None,
                "decided_on": None,
                "paid_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="rbincentive.add",
            entity="retrofit_incentive",
            detail=f"{kind} {programme} for {building_code}",
            present_row=lambda s, c: get_incentive(s, c),
        )


def set_incentive_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    approved_cents: int | None = None,
    paid_cents: int | None = None,
) -> Payload:
    """applied -> approved (second person, capped) / rejected / expired;
    approved -> paid (capped at approved) / expired."""
    target = validate.require_choice(status, INCENTIVE_STATUSES, "status")
    day = day_or_today(on)
    with store.transaction():
        row = incentive_row(store, code)
        entity.check_transition(
            "incentive", code, str(row["status"]), target, INCENTIVE_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target in ("approved", "rejected"):
            entity.require_second_person(
                row["created_by"],
                actor,
                f"incentive {code} was applied for by {actor};" " a second person must decide it",
            )
            if day < str(row["applied_on"]):
                raise errors.ValidationError(
                    f"decided_on {day} precedes applied_on {row['applied_on']}",
                    code="decided_before_applied",
                )
            extra = {"decided_by": actor, "decided_on": day}
        if target == "approved":
            if approved_cents is None:
                raise errors.ValidationError(
                    "approving an incentive requires --approved-usd",
                    code="approved_amount_required",
                )
            require_non_negative(approved_cents, "approved")
            if approved_cents > int(row["applied_cents"]):
                raise errors.ValidationError(
                    f"approved {approved_cents} cents exceeds applied"
                    f" {row['applied_cents']} cents",
                    code="approved_exceeds_applied",
                )
            extra["approved_cents"] = approved_cents
        if target == "paid":
            if paid_cents is None:
                raise errors.ValidationError(
                    "paying an incentive requires --paid-usd",
                    code="paid_amount_required",
                )
            require_non_negative(paid_cents, "paid")
            if paid_cents > int(row["approved_cents"]):
                raise errors.ValidationError(
                    f"paid {paid_cents} cents exceeds approved" f" {row['approved_cents']} cents",
                    code="paid_exceeds_approved",
                )
            if day < str(row["decided_on"]):
                raise errors.ValidationError(
                    f"paid_on {day} precedes decided_on {row['decided_on']}",
                    code="paid_before_decided",
                )
            extra = {"paid_cents": paid_cents, "paid_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="retrofit_incentives",
            label="incentive",
            row=row,
            target=target,
            transitions=INCENTIVE_TRANSITIONS,
            audit_action="rbincentive.status",
            entity="retrofit_incentive",
            extra=extra,
        )
        return get_incentive(store, code)


__all__ = [
    "INCENTIVE_KINDS",
    "INCENTIVE_STATUSES",
    "INCENTIVE_TRANSITIONS",
    "add_incentive",
    "get_incentive",
    "incentive_row",
    "list_incentives",
    "set_incentive_status",
]
