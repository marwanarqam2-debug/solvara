"""LDES capacity contracts and degradation/augmentation works.

A capacity contract sells a slice of one unit's discharge power and
stored-energy capacity for a term at a monthly fee. Activation is
second-person and may never overcommit the plant: the sum of active
contracts on a unit stays within its discharge rating and current
capacity, so the same megawatt is never sold twice.

Augmentation works are how degraded capacity is measured and won
back. A work is planned, approved by a second person (it spends
money), started only while the unit is out of service (a capacity
test excepted), and completed by someone other than the approver
with the measured capacity after the work. Completion rewrites the
unit's current capacity in the same transaction, refusing any
result that would strand stored energy outside the usable band or
above nameplate; augmentation and refurbishment must gain capacity,
a degradation assessment must not invent it.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, validate
from solvara.entity_lifecycle import (
    update_row,
)
from solvara.errors import ConflictError, ValidationError
from solvara.ldes import check_inventory_bounds, require_live_unit, unit_row
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import require_non_negative, require_positive

from solvara.ldes_contracts_records import (
    CONTRACT_STATUSES as CONTRACT_STATUSES,
    CONTRACT_TRANSITIONS as CONTRACT_TRANSITIONS,
    AUGMENTATION_KINDS as AUGMENTATION_KINDS,
    AUGMENTATION_STATUSES as AUGMENTATION_STATUSES,
    AUGMENTATION_TRANSITIONS as AUGMENTATION_TRANSITIONS,
    _CONTRACT_SELECT as _CONTRACT_SELECT,
    _CONTRACT_SPEC as _CONTRACT_SPEC,
    contract_row as contract_row,
    get_contract as get_contract,
    list_contracts as list_contracts,
    add_contract as add_contract,
    _check_not_overcommitted as _check_not_overcommitted,
)


def set_contract_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, CONTRACT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = contract_row(store, code)
        entity.check_transition(
            "ldes contract", code, str(row["status"]), target, CONTRACT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "active":
            require_live_unit(store, str(row["unit_code"]))
            _check_not_overcommitted(store, row)
            if row["status"] == "draft":
                entity.second_person(
                    row, "created_by", actor, "ldes contract", code, "drafted", "approve it"
                )
                if day < str(row["starts_on"]):
                    raise ValidationError(
                        f"approval date {day} precedes contract start {row['starts_on']}",
                        code="approved_before_start",
                    )
                extra = {"approved_by": actor, "approved_on": day}
        if target == "terminated":
            live = store.fetch_one(
                "SELECT code FROM ldes_dispatches WHERE contract_id = ?"
                " AND status IN ('scheduled','dispatched') ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if live is not None:
                raise ConflictError(
                    f"contract {code} still has live dispatch {live['code']}",
                    code="contract_dispatch_live",
                )
        entity.apply_status_change(
            store,
            actor,
            table="ldes_contracts",
            label="ldes contract",
            row=row,
            target=target,
            transitions=CONTRACT_TRANSITIONS,
            audit_action="ldescontract.status",
            entity="ldes_contract",
            extra=extra,
            expires_on=str(row["ends_on"]),
        )
        return get_contract(store, code)


_AUGMENT_SELECT = (
    "SELECT ldes_augmentations.*, ldes_units.code AS unit_code,"
    " sites.code AS site_code FROM ldes_augmentations"
    " JOIN ldes_units ON ldes_units.id = ldes_augmentations.unit_id"
    " JOIN sites ON sites.id = ldes_units.site_id"
)
_AUGMENT_SPEC: entity.Spec = (
    "code",
    ("unit", "unit_code"),
    ("site", "site_code"),
    "kind",
    "scheduled_on",
    "completed_on",
    "capacity_before_wh",
    entity.kwh_field("capacity_before_kwh", "capacity_before_wh", optional=True),
    "capacity_after_wh",
    entity.kwh_field("capacity_after_kwh", "capacity_after_wh", optional=True),
    (
        "capacity_delta_wh",
        lambda r: (
            int(r["capacity_after_wh"]) - int(r["capacity_before_wh"])
            if r["capacity_after_wh"] is not None
            else None
        ),
    ),
    "cost_cents",
    entity.cents_field("cost", "cost_cents"),
    "status",
    "created_by",
    "approved_by",
    "approved_on",
    "completed_by",
    *entity.SPEC_TAIL,
)
augmentation_row = entity.row_lookup(_AUGMENT_SELECT, "ldes_augmentations", "ldes augmentation")
get_augmentation = entity.presenter(augmentation_row, _AUGMENT_SPEC)
list_augmentations = entity.lister(
    "list_augmentations",
    _AUGMENT_SELECT,
    _AUGMENT_SPEC,
    "ldes_augmentations.scheduled_on, ldes_augmentations.code",
    (
        ("unit_code", "ldes_units.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "ldes_augmentations.status",
            validate.choice_filter(AUGMENTATION_STATUSES, "status"),
        ),
        ("kind", "ldes_augmentations.kind", validate.choice_filter(AUGMENTATION_KINDS, "kind")),
    ),
)


def add_augmentation(
    store: Store,
    actor: str,
    *,
    code: str,
    unit_code: str,
    kind: str,
    scheduled_on: str,
    cost_cents: int = 0,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, AUGMENTATION_KINDS, "kind")
    scheduled = parse_day(scheduled_on, "scheduled_on")
    require_non_negative(cost_cents, "cost")
    note = validate.optional_text(note, "note")
    with store.transaction():
        unit = require_live_unit(store, unit_code)
        live = store.fetch_one(
            "SELECT code FROM ldes_augmentations WHERE unit_id = ?"
            " AND status IN ('planned','approved','in_progress') ORDER BY code LIMIT 1",
            (unit["id"],),
        )
        if live is not None:
            raise ConflictError(
                f"unit {unit_code} already has open augmentation work {live['code']}",
                code="augmentation_open",
            )
        return entity.create_row(
            store,
            actor,
            table="ldes_augmentations",
            label="ldes augmentation",
            values={
                "code": code,
                "unit_id": unit["id"],
                "kind": kind,
                "scheduled_on": scheduled.isoformat(),
                "cost_cents": cost_cents,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="ldesaugment.add",
            entity="ldes_augmentation",
            detail=f"{kind} on {unit_code} scheduled {scheduled.isoformat()}",
            present_row=lambda s, c: get_augmentation(s, c),
        )


def set_augmentation_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    capacity_after_wh: int | None = None,
) -> Payload:
    target = validate.require_choice(status, AUGMENTATION_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = augmentation_row(store, code)
        entity.check_transition(
            "ldes augmentation", code, str(row["status"]), target, AUGMENTATION_TRANSITIONS
        )
        unit = unit_row(store, str(row["unit_code"]))
        extra: dict[str, object] = {}
        if target == "approved":
            entity.second_person(
                row, "created_by", actor, "ldes augmentation", code, "planned", "approve the spend"
            )
            extra = {"approved_by": actor, "approved_on": day}
        if (
            target == "in_progress"
            and row["kind"] != "capacity_test"
            and unit["status"] not in ("maintenance", "suspended", "commissioning")
        ):
            raise ConflictError(
                f"unit {row['unit_code']} is {unit['status']}; augmentation"
                " work needs it in maintenance, suspended or commissioning",
                code="unit_in_service",
            )
        if target == "completed":
            if capacity_after_wh is None:
                raise ValidationError(
                    "completing augmentation work requires --capacity-after-kwh",
                    code="capacity_required",
                )
            require_positive(capacity_after_wh, "capacity_after")
            if actor == row["approved_by"]:
                raise ConflictError(
                    f"augmentation {code} was approved by {actor};"
                    " a different person must complete it",
                    code="segregation_of_duties",
                )
            if day < str(row["scheduled_on"]):
                raise ValidationError(
                    f"completion date {day} precedes scheduled {row['scheduled_on']}",
                    code="completed_before_scheduled",
                )
            before = int(unit["current_capacity_wh"])
            if row["kind"] in ("augmentation", "refurbishment") and capacity_after_wh <= before:
                raise ValidationError(
                    f"{row['kind']} must gain capacity: {capacity_after_wh} Wh"
                    f" does not exceed the current {before} Wh",
                    code="capacity_not_gained",
                )
            if row["kind"] == "degradation_assessment" and capacity_after_wh > before:
                raise ValidationError(
                    "a degradation assessment cannot invent capacity:"
                    f" {capacity_after_wh} Wh exceeds the current {before} Wh",
                    code="capacity_invented",
                )
            if capacity_after_wh > int(unit["nameplate_capacity_wh"]):
                raise ValidationError(
                    f"capacity after {capacity_after_wh} Wh exceeds nameplate"
                    f" {unit['nameplate_capacity_wh']} Wh",
                    code="capacity_above_nameplate",
                )
            check_inventory_bounds(unit, int(unit["stored_wh"]), capacity_wh=capacity_after_wh)
            update_row(store, "ldes_units", unit["id"], {"current_capacity_wh": capacity_after_wh})
            extra = {
                "completed_by": actor,
                "completed_on": day,
                "capacity_before_wh": before,
                "capacity_after_wh": capacity_after_wh,
            }
        entity.apply_status_change(
            store,
            actor,
            table="ldes_augmentations",
            label="ldes augmentation",
            row=row,
            target=target,
            transitions=AUGMENTATION_TRANSITIONS,
            audit_action="ldesaugment.status",
            entity="ldes_augmentation",
            extra=extra,
            audit_detail=f"{row['status']}->{target}"
            + (f" capacity {capacity_after_wh} Wh" if target == "completed" else ""),
        )
        return get_augmentation(store, code)
