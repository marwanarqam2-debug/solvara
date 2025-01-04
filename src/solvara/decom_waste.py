"""Waste and recycling manifests for dismantled plant.

Every load leaving site is a manifest: material, destination,
carrier and mass, planned against the program, shipped only while
the program is active, then received (with the recycled share
stated at the gate, never assumed) or rejected back for
re-dispatch. A rejected or in-transit load blocks program
completion and cancellation, so waste cannot be stranded on paper
while the land is signed off as restored.
"""

from __future__ import annotations

from solvara import decom_programs as programs
from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive

MATERIALS = (
    "pv_module",
    "steel",
    "copper",
    "aluminium",
    "concrete",
    "battery",
    "oil",
    "hazardous",
    "timber",
    "mixed",
    "other",
)
MANIFEST_STATUSES = ("planned", "shipped", "received", "closed", "rejected", "cancelled")
MANIFEST_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("shipped", "cancelled"),
    "shipped": ("received", "rejected"),
    "rejected": ("shipped", "cancelled"),
    "received": ("closed",),
    "closed": (),
    "cancelled": (),
}

_SELECT = (
    "SELECT decom_waste_manifests.*,"
    " decom_programs.code AS program_code,"
    " decom_programs.status AS program_status"
    " FROM decom_waste_manifests"
    " JOIN decom_programs"
    " ON decom_programs.id = decom_waste_manifests.program_id"
)
_SPEC: entity.Spec = (
    "code",
    ("program", "program_code"),
    "program_status",
    "material",
    "destination",
    "carrier",
    "mass_grams",
    entity.kg_field("mass_kg", "mass_grams"),
    "recycled_grams",
    entity.kg_field("recycled_kg", "recycled_grams"),
    "status",
    "shipped_on",
    "received_on",
    "created_by",
    *entity.SPEC_TAIL,
)
manifest_row = entity.row_lookup(
    _SELECT, "decom_waste_manifests", "waste manifest", "decom_manifest_not_found"
)


def present_manifest(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["recycling_bp"] = ratio_bp(int(row["recycled_grams"]), int(row["mass_grams"]))
    return presented


get_manifest = entity.derived_presenter(manifest_row, present_manifest)
list_manifests = entity.presenting_lister(
    "list_manifests",
    _SELECT,
    _SPEC,
    "decom_waste_manifests.created_at, decom_waste_manifests.code",
    (
        ("program_code", "decom_programs.code", validate.optional_code),
        (
            "status",
            "decom_waste_manifests.status",
            validate.choice_filter(MANIFEST_STATUSES, "status"),
        ),
        (
            "material",
            "decom_waste_manifests.material",
            validate.choice_filter(MATERIALS, "material"),
        ),
    ),
    get_manifest,
)


def add_manifest(
    store: Store,
    actor: str,
    *,
    code: str,
    program_code: str,
    material: str,
    destination: str,
    carrier: str,
    mass_grams: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    material = validate.require_choice(material, MATERIALS, "material")
    destination = validate.require_name(destination, "destination")
    carrier = validate.require_name(carrier, "carrier")
    require_positive(mass_grams, "mass")
    note = validate.optional_text(note, "note")
    with store.transaction():
        program = programs.require_program(store, program_code)
        return entity.create_row(
            store,
            actor,
            table="decom_waste_manifests",
            label="waste manifest",
            values={
                "code": code,
                "program_id": program["id"],
                "material": material,
                "destination": destination,
                "carrier": carrier,
                "mass_grams": mass_grams,
                "recycled_grams": 0,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="decomwaste.add",
            entity="decom_waste_manifest",
            detail=f"{program_code} {material} {mass_grams}g to {destination}",
            present_row=lambda s, c: get_manifest(s, c),
        )


def set_manifest_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    on: str | None = None,
    recycled_grams: int | None = None,
) -> Payload:
    target = validate.require_choice(status, MANIFEST_STATUSES, "status")
    moved_on = day_or_today(on, "on") if target in ("shipped", "received") else None
    if on is not None and target not in ("shipped", "received"):
        parse_day(on, "on")
    if target == "received":
        if recycled_grams is None:
            raise errors.ValidationError(
                "receiving a manifest needs its recycled mass",
                code="decom_recycled_required",
            )
        require_non_negative(recycled_grams, "recycled")
    elif recycled_grams is not None:
        raise errors.ValidationError(
            "recycled mass is stated only on receipt", code="decom_recycled_early"
        )
    with store.transaction():
        row: Row = manifest_row(store, code)
        program = programs.program_row(store, str(row["program_code"]))

        def guard() -> None:
            if target == "shipped":
                programs.require_active_program(store, program, "shipping waste")
            if target == "received":
                if int(recycled_grams or 0) > int(row["mass_grams"]):
                    raise errors.ValidationError(
                        "recycled mass exceeds manifest mass;"
                        " refused, not clamped",
                        code="decom_recycled_above_mass",
                    )
                if row["shipped_on"] is not None and str(moved_on) < str(row["shipped_on"]):
                    raise errors.ValidationError(
                        "received date precedes shipped date",
                        code="decom_received_before_shipped",
                    )

        extra: dict[str, object] = {}
        if target == "shipped":
            extra = {"shipped_on": moved_on, "received_on": None, "recycled_grams": 0}
        elif target == "received":
            extra = {"received_on": moved_on, "recycled_grams": recycled_grams}
        entity.apply_status_change(
            store,
            actor,
            table="decom_waste_manifests",
            label="waste manifest",
            row=row,
            target=target,
            transitions=MANIFEST_TRANSITIONS,
            audit_action="decomwaste.status",
            entity="decom_waste_manifest",
            guard=guard,
            extra=extra,
        )
        return get_manifest(store, code)
