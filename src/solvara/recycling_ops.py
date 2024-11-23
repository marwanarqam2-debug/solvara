"""Material recovery records: what came out of a batch, and its fate.

Each record is one material stream leaving processing — glass,
silicon, silver, copper, steel, blade composite and the rest — with
an exact gram mass, a disposition (reused, recycled, energy
recovery, landfill, hazardous treatment), an optional purity and an
exact cent value, either stated or derived from a per-tonne price
through the single half-up division in ``units``.

Mass balance is enforced at record time, not reported after the
fact: recorded plus verified recovery may never exceed the batch
input, and recovery of one material may never exceed its declared
composition line when one exists. Hazardous material must go to
hazardous treatment and only hazardous material may; landfill and
energy recovery never count toward the recovery rate. Verification
and rejection are second-person decisions, and a rejected record
frees its mass for a corrected record.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.entity_lifecycle import (
    apply_status_change,
    check_transition,
    second_person,
)
from solvara.entity_present import (
    Spec,
    bp_field,
    cents_field,
    derived_presenter,
    kg_field,
    present,
)
from solvara.recycling import MATERIALS, batch_input_grams, mass_balance
from solvara.recycling_batches import batch_row
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import (
    format_cents,
    format_kg,
    half_up_div,
    mass_value_cents,
    ratio_bp,
    require_bp,
    require_non_negative,
    require_positive,
)

DISPOSITIONS = ("reused", "recycled", "energy_recovery", "landfill", "hazardous_treatment")
RECOVERY_STATUSES = ("recorded", "verified", "rejected")
RECOVERY_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "rejected"),
    "verified": (),
    "rejected": (),
}

_RECOVERY_SELECT = (
    "SELECT material_recoveries.*, eol_batches.code AS batch_code,"
    " eol_batches.source_kind AS source_kind,"
    " sites.code AS site_code,"
    " recycling_contracts.code AS contract_code"
    " FROM material_recoveries"
    " JOIN eol_batches ON eol_batches.id = material_recoveries.batch_id"
    " JOIN sites ON sites.id = eol_batches.site_id"
    " LEFT JOIN recycling_contracts"
    "   ON recycling_contracts.id = eol_batches.contract_id"
)
_RECOVERY_SPEC: Spec = (
    "code",
    ("batch", "batch_code"),
    ("site", "site_code"),
    ("contract", "contract_code"),
    "source_kind",
    "material",
    "disposition",
    "mass_grams",
    kg_field("mass_kg", "mass_grams"),
    "purity_bp",
    bp_field("purity_percent", "purity_bp", optional=True),
    "price_cents_per_tonne",
    "value_cents",
    cents_field("value", "value_cents"),
    "recovered_on",
    "status",
    "created_by",
    "decided_by",
    "decided_on",
    *entity.SPEC_TAIL,
)
recovery_row = entity.row_lookup(_RECOVERY_SELECT, "material_recoveries", "material recovery")


def present_recovery(store: Store, row: Row) -> Payload:
    presented = present(row, _RECOVERY_SPEC)
    batch = batch_row(store, str(row["batch_code"]))
    presented["share_of_input_bp"] = ratio_bp(int(row["mass_grams"]), batch_input_grams(batch))
    presented["counts_as_recovered"] = row["disposition"] in ("reused", "recycled")
    presented["value_per_tonne_cents"] = half_up_div(
        int(row["value_cents"]) * 1_000_000, int(row["mass_grams"])
    )
    return presented


get_recovery = derived_presenter(recovery_row, present_recovery)

list_recoveries = entity.presenting_lister(
    "list_recoveries",
    _RECOVERY_SELECT,
    _RECOVERY_SPEC,
    "material_recoveries.recovered_on, material_recoveries.code",
    (
        ("batch_code", "eol_batches.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("contract_code", "recycling_contracts.code", validate.optional_code),
        (
            "material",
            "material_recoveries.material",
            validate.choice_filter(MATERIALS, "material"),
        ),
        (
            "disposition",
            "material_recoveries.disposition",
            validate.choice_filter(DISPOSITIONS, "disposition"),
        ),
        (
            "status",
            "material_recoveries.status",
            validate.choice_filter(RECOVERY_STATUSES, "status"),
        ),
    ),
    get_recovery,
)


def add_recovery(
    store: Store,
    actor: str,
    *,
    code: str,
    batch_code: str,
    material: str,
    disposition: str,
    mass_grams: int,
    recovered_on: str,
    purity_bp: int | None = None,
    price_cents_per_tonne: int | None = None,
    value_cents: int | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    material = validate.require_choice(material, MATERIALS, "material")
    disposition = validate.require_choice(disposition, DISPOSITIONS, "disposition")
    require_positive(mass_grams, "mass_kg")
    if purity_bp is not None:
        require_bp(purity_bp, "purity")
    if price_cents_per_tonne is not None:
        require_non_negative(price_cents_per_tonne, "price_per_tonne")
    if value_cents is not None:
        require_non_negative(value_cents, "value")
    if price_cents_per_tonne is not None and value_cents is not None:
        raise errors.ValidationError(
            "give either a per-tonne price or a stated value, not both",
            code="value_ambiguous",
        )
    if (material == "hazardous") != (disposition == "hazardous_treatment"):
        raise errors.ValidationError(
            "hazardous material must go to hazardous treatment, and only" " hazardous material may",
            code="hazardous_disposition_mismatch",
        )
    if disposition in ("landfill", "energy_recovery") and purity_bp is not None:
        raise errors.ValidationError(
            f"purity is meaningless for {disposition} streams",
            code="purity_not_applicable",
        )
    recovered = parse_day(recovered_on, "recovered_on")
    note = validate.optional_text(note, "note")
    value = (
        value_cents
        if value_cents is not None
        else mass_value_cents(mass_grams, price_cents_per_tonne or 0)
    )
    with store.transaction():
        batch = batch_row(store, batch_code)
        if batch["status"] not in ("processing", "at_recycler"):
            raise errors.ConflictError(
                f"eol batch {batch_code} is {batch['status']}; recovery is"
                " recorded while it is at the recycler or processing",
                code="batch_not_processing",
            )
        if recovered.isoformat() < str(batch["retired_on"]):
            raise errors.ValidationError(
                f"recovered_on {recovered} precedes retirement"
                f" {batch['retired_on']} of batch {batch_code}",
                code="recovered_before_retirement",
            )
        balance = mass_balance(store, batch["id"])
        accounted = balance["accounted_grams"] + mass_grams
        if accounted > batch_input_grams(batch):
            raise errors.ValidationError(
                f"recovery would account for {format_kg(accounted)} kg of"
                f" batch {batch_code} input"
                f" {format_kg(batch_input_grams(batch))} kg; mass cannot"
                " be created in processing",
                code="mass_balance_exceeded",
            )
        composition = store.fetch_one(
            "SELECT expected_mass_grams FROM batch_compositions"
            " WHERE batch_id = ? AND material = ?",
            (batch["id"], material),
        )
        if composition is not None:
            already = entity.require_written(
                store.fetch_one(
                    "SELECT COALESCE(SUM(mass_grams), 0) AS grams"
                    " FROM material_recoveries WHERE batch_id = ?"
                    " AND material = ? AND status IN ('recorded','verified')",
                    (batch["id"], material),
                )
            )
            material_total = int(already["grams"]) + mass_grams
            if material_total > int(composition["expected_mass_grams"]):
                raise errors.ValidationError(
                    f"{material} recovery {format_kg(material_total)} kg"
                    f" exceeds declared composition"
                    f" {format_kg(int(composition['expected_mass_grams']))} kg"
                    f" in batch {batch_code}",
                    code="composition_exceeded",
                )
        return entity.create_row(
            store,
            actor,
            table="material_recoveries",
            label="material recovery",
            values={
                "code": code,
                "batch_id": batch["id"],
                "material": material,
                "disposition": disposition,
                "mass_grams": mass_grams,
                "purity_bp": purity_bp,
                "price_cents_per_tonne": price_cents_per_tonne,
                "value_cents": value,
                "recovered_on": recovered.isoformat(),
                "status": "recorded",
                "created_by": actor,
                "note": note,
            },
            audit_action="recovery.add",
            entity="material_recovery",
            detail=(
                f"{material} {format_kg(mass_grams)} kg {disposition}"
                f" value {format_cents(value)} from {batch_code}"
            ),
            present_row=lambda s, c: get_recovery(s, c),
        )


def set_recovery_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """recorded -> verified/rejected, both second-person decisions."""
    target = validate.require_choice(status, RECOVERY_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = recovery_row(store, code)
        check_transition(
            "material recovery", code, str(row["status"]), target, RECOVERY_TRANSITIONS
        )
        second_person(
            row, "created_by", actor, "material recovery", code, "recorded", "mark it {target}"
        )
        if day < str(row["recovered_on"]):
            raise errors.ValidationError(
                f"decision on {day} precedes recovery {row['recovered_on']}",
                code="decided_before_recovery",
            )
        apply_status_change(
            store,
            actor,
            table="material_recoveries",
            label="material recovery",
            row=row,
            target=target,
            transitions=RECOVERY_TRANSITIONS,
            audit_action="recovery.status",
            entity="material_recovery",
            extra={"decided_by": actor, "decided_on": day},
        )
        return get_recovery(store, code)
