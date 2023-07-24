"""Declared material composition of end-of-life batches.

Composition lines state what a batch is made of in exact grams and
cap later recovery per material: a recycler cannot report recovering
more silver than the batch was declared to hold. Declaring more
composition than the batch weighs, or a second line for one
material, is refused; verification is a second-person act and a
processed, closed or cancelled batch has frozen composition.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.recycling import (
    COMPOSITION_STATUSES,
    COMPOSITION_TRANSITIONS,
    MATERIALS,
    batch_input_grams,
)
from solvara.recycling_batches import batch_row
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import format_kg, ratio_bp, require_positive

_COMPOSITION_SELECT = (
    "SELECT batch_compositions.*, eol_batches.code AS batch_code,"
    " sites.code AS site_code FROM batch_compositions"
    " JOIN eol_batches ON eol_batches.id = batch_compositions.batch_id"
    " JOIN sites ON sites.id = eol_batches.site_id"
)
_COMPOSITION_SPEC: entity.Spec = (
    "code",
    ("batch", "batch_code"),
    ("site", "site_code"),
    "material",
    "expected_mass_grams",
    entity.kg_field("expected_mass_kg", "expected_mass_grams"),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
composition_row = entity.row_lookup(_COMPOSITION_SELECT, "batch_compositions", "batch composition")


def present_composition(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _COMPOSITION_SPEC)
    batch = batch_row(store, str(row["batch_code"]))
    recovered = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(mass_grams), 0) AS grams"
            " FROM material_recoveries WHERE batch_id = ? AND material = ?"
            " AND status IN ('recorded','verified')",
            (row["batch_id"], row["material"]),
        )
    )
    presented["share_bp"] = ratio_bp(int(row["expected_mass_grams"]), batch_input_grams(batch))
    presented["recovered_grams"] = int(recovered["grams"])
    presented["recovery_of_expected_bp"] = ratio_bp(
        int(recovered["grams"]), int(row["expected_mass_grams"])
    )
    return presented


get_composition = entity.derived_presenter(composition_row, present_composition)

list_compositions = entity.presenting_lister(
    "list_compositions",
    _COMPOSITION_SELECT,
    _COMPOSITION_SPEC,
    "batch_compositions.batch_id, batch_compositions.material",
    (
        ("batch_code", "eol_batches.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "material",
            "batch_compositions.material",
            validate.choice_filter(MATERIALS, "material"),
        ),
        (
            "status",
            "batch_compositions.status",
            validate.choice_filter(COMPOSITION_STATUSES, "status"),
        ),
    ),
    get_composition,
)


def add_composition(
    store: Store,
    actor: str,
    *,
    code: str,
    batch_code: str,
    material: str,
    expected_mass_grams: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    material = validate.require_choice(material, MATERIALS, "material")
    require_positive(expected_mass_grams, "expected_mass_kg")
    note = validate.optional_text(note, "note")
    with store.transaction():
        batch = batch_row(store, batch_code)
        if batch["status"] in ("closed", "cancelled", "processed"):
            raise errors.ConflictError(
                f"eol batch {batch_code} is {batch['status']};" " its composition is frozen",
                code="batch_frozen",
            )
        existing = store.fetch_one(
            "SELECT code FROM batch_compositions" " WHERE batch_id = ? AND material = ?",
            (batch["id"], material),
        )
        if existing is not None:
            raise errors.ConflictError(
                f"eol batch {batch_code} already declares {material}"
                f" composition {existing['code']}",
                code="composition_duplicate",
            )
        declared = entity.require_written(
            store.fetch_one(
                "SELECT COALESCE(SUM(expected_mass_grams), 0) AS grams"
                " FROM batch_compositions WHERE batch_id = ?",
                (batch["id"],),
            )
        )
        total = int(declared["grams"]) + expected_mass_grams
        if total > batch_input_grams(batch):
            raise errors.ValidationError(
                f"declared composition {format_kg(total)} kg exceeds"
                f" batch {batch_code} input"
                f" {format_kg(batch_input_grams(batch))} kg",
                code="composition_exceeds_input",
            )
        return entity.create_row(
            store,
            actor,
            table="batch_compositions",
            label="batch composition",
            values={
                "code": code,
                "batch_id": batch["id"],
                "material": material,
                "expected_mass_grams": expected_mass_grams,
                "status": "declared",
                "created_by": actor,
                "note": note,
            },
            audit_action="composition.add",
            entity="batch_composition",
            detail=f"{material} {format_kg(expected_mass_grams)} kg in {batch_code}",
            present_row=lambda s, c: get_composition(s, c),
        )


def set_composition_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """declared -> verified, by a second person."""
    target = validate.require_choice(status, COMPOSITION_STATUSES, "status")
    day = parse_day(on, "on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = composition_row(store, code)
        entity.check_transition(
            "batch composition", code, str(row["status"]), target, COMPOSITION_TRANSITIONS
        )
        entity.require_second_person(
            row["created_by"],
            actor,
            f"batch composition {code} was declared by {actor};" " a second person must verify it",
        )
        batch = batch_row(store, str(row["batch_code"]))
        if day < str(batch["retired_on"]):
            raise errors.ValidationError(
                f"verification on {day} precedes retirement {batch['retired_on']}",
                code="verified_before_retirement",
            )
        entity.apply_status_change(
            store,
            actor,
            table="batch_compositions",
            label="batch composition",
            row=row,
            target=target,
            transitions=COMPOSITION_TRANSITIONS,
            audit_action="composition.status",
            entity="batch_composition",
            extra={"verified_by": actor, "verified_on": day},
        )
        return get_composition(store, code)
