"""Staging lots: major components parked at an O&M base.

A lot states how many of one component kind sit (or will sit) on the
quay, how many are already reserved for a campaign, the unit mass
the crane must handle, a criticality and the minimum available stock
the base promises to hold. Drafting refuses a unit heavier than the
base crane can lift -- a component that cannot be loaded is not
staged, it is stranded. Marking a lot staged needs the base active
and a staged date; available quantity, total and available mass and
the below-minimum-stock flag all derive from the stored integers.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import ofl_bases as bases
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive

COMPONENT_KINDS = (
    "blade",
    "gearbox",
    "generator",
    "converter",
    "transformer",
    "yaw_drive",
    "pitch_bearing",
    "cable_joint",
    "main_shaft",
    "hub",
)
CRITICALITIES = ("critical", "major", "minor")
STAGING_STATUSES = ("planned", "staged", "depleted", "cancelled")
STAGING_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("staged", "cancelled"),
    "staged": ("depleted", "cancelled"),
    "depleted": (),
    "cancelled": (),
}

_SELECT = (
    "SELECT ofl_staging.*, ofl_bases.code AS base_code,"
    " ofl_bases.status AS base_status,"
    " ofl_bases.crane_capacity_kg AS crane_capacity_kg"
    " FROM ofl_staging"
    " JOIN ofl_bases ON ofl_bases.id = ofl_staging.base_id"
)
_SPEC: entity.Spec = (
    "code",
    ("base", "base_code"),
    "base_status",
    "component_kind",
    "quantity",
    "reserved_quantity",
    "unit_mass_kg",
    "criticality",
    "min_stock",
    "staged_on",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
staging_row = entity.row_lookup(_SELECT, "ofl_staging", "staging lot", "ofl_staging_not_found")


def present_staging(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    quantity = int(row["quantity"])
    reserved = int(row["reserved_quantity"])
    unit_mass = int(row["unit_mass_kg"])
    available = quantity - reserved
    presented["available_quantity"] = available
    presented["total_mass_kg"] = quantity * unit_mass
    presented["available_mass_kg"] = available * unit_mass
    presented["reserved_share_bp"] = ratio_bp(reserved, quantity)
    presented["crane_utilisation_bp"] = ratio_bp(unit_mass, int(row["crane_capacity_kg"]))
    presented["below_min_stock"] = available < int(row["min_stock"])
    return presented


get_staging = entity.derived_presenter(staging_row, present_staging)
list_staging = entity.presenting_lister(
    "list_staging",
    _SELECT,
    _SPEC,
    "ofl_staging.code",
    (
        ("base_code", "ofl_bases.code", validate.optional_code),
        ("status", "ofl_staging.status", validate.choice_filter(STAGING_STATUSES, "status")),
        (
            "component_kind",
            "ofl_staging.component_kind",
            validate.choice_filter(COMPONENT_KINDS, "component_kind"),
        ),
        (
            "criticality",
            "ofl_staging.criticality",
            validate.choice_filter(CRITICALITIES, "criticality"),
        ),
    ),
    get_staging,
)


def add_staging(
    store: Store,
    actor: str,
    *,
    code: str,
    base_code: str,
    component_kind: str,
    quantity: int,
    reserved_quantity: int,
    unit_mass_kg: int,
    criticality: str,
    min_stock: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    component_kind = validate.require_choice(component_kind, COMPONENT_KINDS, "component_kind")
    criticality = validate.require_choice(criticality, CRITICALITIES, "criticality")
    require_positive(quantity, "quantity")
    require_non_negative(reserved_quantity, "reserved_quantity")
    if reserved_quantity > quantity:
        raise errors.ValidationError(
            "reserved quantity exceeds the staged quantity",
            code="ofl_reserved_above_quantity",
        )
    require_positive(unit_mass_kg, "unit_mass")
    require_non_negative(min_stock, "min_stock")
    note = validate.optional_text(note, "note")
    with store.transaction():
        base = bases.require_base(store, base_code)
        if unit_mass_kg > int(base["crane_capacity_kg"]):
            raise errors.ValidationError(
                f"unit mass {unit_mass_kg}kg exceeds the base crane"
                f" capacity of {base['crane_capacity_kg']}kg",
                code="ofl_unit_above_crane_capacity",
            )
        return entity.create_row(
            store,
            actor,
            table="ofl_staging",
            label="staging lot",
            values={
                "code": code,
                "base_id": base["id"],
                "component_kind": component_kind,
                "quantity": quantity,
                "reserved_quantity": reserved_quantity,
                "unit_mass_kg": unit_mass_kg,
                "criticality": criticality,
                "min_stock": min_stock,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="oflstage.add",
            entity="ofl_staging",
            detail=f"{base_code} {quantity}x {component_kind} {unit_mass_kg}kg",
            present_row=lambda s, c: get_staging(s, c),
        )


def set_staging_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, STAGING_STATUSES, "status")
    staged_on = day_or_today(on, "on") if target == "staged" else None
    if on is not None and target != "staged":
        parse_day(on, "on")
    with store.transaction():
        row: Row = staging_row(store, code)

        def guard() -> None:
            if target == "staged":
                bases.require_base(store, str(row["base_code"]), active=True)

        extra: dict[str, object] = {}
        if target == "staged":
            extra = {"staged_on": staged_on}
        entity.apply_status_change(
            store,
            actor,
            table="ofl_staging",
            label="staging lot",
            row=row,
            target=target,
            transitions=STAGING_TRANSITIONS,
            audit_action="oflstage.status",
            entity="ofl_staging",
            guard=guard,
            extra=extra,
        )
        return get_staging(store, code)
