"""Intake batches of end-of-life PV modules.

One row is one delivery weighed in at an operating plant: the
source it came from, module chemistry (mono- and
poly-crystalline silicon, CdTe and CIGS thin film, perovskite),
module count, intake mass and the hazardous fraction the
source declared. Average module mass must sit in the 5-60 kg
band real modules occupy, declared hazardous mass may not
exceed fifteen percent of intake, and one batch may not
exceed the plant storage envelope. Batches move received ->
accepted, quarantined or rejected; quarantine can still be
accepted or rejected, and acceptance is second-person, dated
no earlier than receipt. An accepted batch closes as processed
only once verified recovery runs cover at least ninety-five
percent of its intake mass, so modules cannot leave the books
undismantled. One live batch per plant, source and date.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import pvre_plants as plants
from solvara.entity_decisions import second_person_dated_status
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive

MODULE_KINDS = (
    "mono_crystalline",
    "poly_crystalline",
    "thin_film_cdte",
    "thin_film_cigs",
    "perovskite",
)
BATCH_STATUSES = ("received", "quarantined", "accepted", "processed", "rejected")
BATCH_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "received": ("accepted", "quarantined", "rejected"),
    "quarantined": ("accepted", "rejected"),
    "accepted": ("processed",),
    "processed": (),
    "rejected": (),
}
MIN_MODULE_G = 5000
MAX_MODULE_G = 60_000
MAX_DECLARED_HAZARDOUS_BP = 1500
PROCESSED_COVER_BP = 9500

_SELECT = (
    "SELECT pvre_batches.*, pvre_plants.code AS plant_code,"
    " pvre_plants.status AS plant_status,"
    " sites.code AS site_code FROM pvre_batches"
    " JOIN pvre_plants ON pvre_plants.id = pvre_batches.plant_id"
    " JOIN sites ON sites.id = pvre_plants.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("site", "site_code"),
    "source_ref",
    "module_kind",
    "received_on",
    "module_count",
    "intake_g",
    entity.tonnes_field("intake_tonnes", "intake_g"),
    "hazardous_declared_g",
    entity.tonnes_field("hazardous_declared_tonnes", "hazardous_declared_g"),
    "status",
    "created_by",
    "accepted_by",
    "accepted_on",
    *entity.SPEC_TAIL,
)
batch_row = entity.row_lookup(_SELECT, "pvre_batches", "intake batch", "pvre_batch_not_found")


def run_totals(store: Store, batch_id: object) -> Row:
    """Run counts and input mass from live and verified rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " COALESCE(SUM(status = 'verified'), 0) AS verified_runs,"
            " COALESCE(SUM(status = 'recorded'), 0) AS unverified_runs,"
            " COALESCE(SUM(CASE WHEN status <> 'void' THEN input_g END), 0)"
            "   AS run_input_g,"
            " COALESCE(SUM(CASE WHEN status = 'verified' THEN input_g END), 0)"
            "   AS verified_input_g"
            " FROM pvre_runs WHERE batch_id = ?",
            (batch_id,),
        )
    )


def present_batch(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    runs = run_totals(store, row["id"])
    intake = int(row["intake_g"])
    presented["avg_module_g"] = intake // int(row["module_count"])
    presented["hazardous_declared_bp"] = ratio_bp(int(row["hazardous_declared_g"]), intake)
    presented["remaining_g"] = intake - int(runs["run_input_g"])
    presented["verified_cover_bp"] = ratio_bp(int(runs["verified_input_g"]), intake)
    presented["plant_status"] = row["plant_status"]
    presented.update(
        entity.int_totals(
            runs, "verified_runs", "unverified_runs", "run_input_g", "verified_input_g"
        )
    )
    return presented


get_batch = entity.derived_presenter(batch_row, present_batch)
list_batches = entity.presenting_lister(
    "list_batches",
    _SELECT,
    _SPEC,
    "pvre_batches.received_on, pvre_batches.code",
    (
        ("plant_code", "pvre_plants.code", validate.optional_code),
        (
            "module_kind",
            "pvre_batches.module_kind",
            validate.choice_filter(MODULE_KINDS, "module_kind"),
        ),
        ("status", "pvre_batches.status", validate.choice_filter(BATCH_STATUSES, "status")),
    ),
    get_batch,
)


def add_batch(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    source_ref: str,
    module_kind: str,
    received_on: str,
    module_count: int,
    intake_g: int,
    hazardous_declared_g: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    source_ref = validate.require_name(source_ref, "source_ref", max_len=80)
    module_kind = validate.require_choice(module_kind, MODULE_KINDS, "module_kind")
    require_positive(module_count, "module_count")
    require_positive(intake_g, "intake")
    require_non_negative(hazardous_declared_g, "hazardous_declared")
    if not MIN_MODULE_G * module_count <= intake_g <= MAX_MODULE_G * module_count:
        raise errors.ValidationError(
            "average module mass must sit between 5 and 60 kg",
            code="pvre_module_mass_out_of_range",
        )
    declared_bp = ratio_bp(hazardous_declared_g, intake_g)
    if declared_bp is not None and declared_bp > MAX_DECLARED_HAZARDOUS_BP:
        raise errors.ValidationError(
            "declared hazardous fraction exceeds fifteen percent of intake",
            code="pvre_declared_hazardous_too_high",
        )
    received = parse_day(received_on, "received_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = plants.require_open_plant(store, plant_code)
        if plant["status"] != "operating":
            raise errors.ConflictError(
                f"PV recycling plant {plant_code} is {plant['status']};"
                " intake needs an operating plant",
                code="pvre_plant_not_operating",
            )
        if received < str(plant["starts_on"]):
            raise errors.ValidationError(
                f"received_on {received} precedes plant starts_on {plant['starts_on']}",
                code="pvre_batch_before_plant_start",
            )
        if intake_g > int(plant["storage_capacity_g"]):
            raise errors.ConflictError(
                f"batch exceeds the storage envelope at {plant_code}",
                code="pvre_batch_above_storage",
            )
        clash = store.fetch_one(
            "SELECT code FROM pvre_batches WHERE plant_id = ?"
            " AND source_ref = ? AND received_on = ? AND status <> 'rejected'"
            " ORDER BY code LIMIT 1",
            (plant["id"], source_ref, received),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"batch {clash['code']} already covers {source_ref}"
                f" at {plant_code} on {received}",
                code="pvre_batch_duplicate",
            )
        return entity.create_row(
            store,
            actor,
            table="pvre_batches",
            label="intake batch",
            values={
                "code": code,
                "plant_id": plant["id"],
                "source_ref": source_ref,
                "module_kind": module_kind,
                "received_on": received,
                "module_count": module_count,
                "intake_g": intake_g,
                "hazardous_declared_g": hazardous_declared_g,
                "status": "received",
                "accepted_by": None,
                "accepted_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="pvrebatch.add",
            entity="pvre_batch",
            detail=f"{source_ref} {module_kind} {intake_g}g at {plant_code}",
            present_row=lambda s, c: get_batch(s, c),
        )


_BATCH_DECISION = entity.DatedDecision(
    anchor_column="received_on",
    audit_action="pvrebatch.status",
    before_code="pvre_batch_accepted_before_received",
    by_column="accepted_by",
    date_label="accepted_on",
    decisive="accepted",
    entity="pvre_batch",
    label="intake batch",
    message="intake batch {code} was recorded by {actor}; a second person must accept it",
    on_column="accepted_on",
    table="pvre_batches",
    transitions=BATCH_TRANSITIONS,
)


def set_batch_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, BATCH_STATUSES, "status")
    if target == "processed":
        with store.transaction():
            row = batch_row(store, code)
            entity.check_transition(
                "intake batch", code, str(row["status"]), target, BATCH_TRANSITIONS
            )
            runs = run_totals(store, row["id"])
            cover_bp = ratio_bp(int(runs["verified_input_g"]), int(row["intake_g"]))
            if cover_bp is None or cover_bp < PROCESSED_COVER_BP:
                raise errors.ConflictError(
                    f"intake batch {code} verified runs cover {cover_bp}bp"
                    " of intake; ninety-five percent must be dismantled"
                    " before it closes as processed",
                    code="pvre_batch_not_fully_processed",
                )
    return second_person_dated_status(
        store,
        actor,
        lookup=batch_row,
        get_one=get_batch,
        code=code,
        target=target,
        on=on,
        decision=_BATCH_DECISION,
    )
