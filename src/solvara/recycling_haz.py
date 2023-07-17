"""Hazardous fractions: lead, cadmium, oils, resin dust and kin.

A hazardous lot is a segregated fraction of a batch that needs
licensed handling. Lots are identified, contained, moved in transit
only under a hazardous-licensed contract, then treated or disposed
by a second person — disposal additionally needs a certificate
reference. Cumulative lot mass may never exceed the batch input,
and an open lot blocks batch closing, so hazardous material cannot
be left behind in a closed mass balance. Storage age is derived
from the identification date for the overdue report.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.recycling import batch_input_grams
from solvara.recycling_batches import batch_row
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import format_kg, ratio_bp, require_positive

HAZARD_CLASSES = (
    "lead",
    "cadmium",
    "selenium",
    "oil",
    "resin_dust",
    "battery_electrolyte",
    "other",
)
CONTAINMENTS = ("sealed_container", "drum", "ibc", "bunded_area", "other")
HAZARD_STATUSES = (
    "identified",
    "contained",
    "in_transit",
    "treated",
    "disposed",
    "quarantined",
)
HAZARD_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "identified": ("contained", "quarantined"),
    "contained": ("in_transit", "treated", "disposed", "quarantined"),
    "in_transit": ("treated", "disposed", "quarantined"),
    "quarantined": ("contained",),
    "treated": (),
    "disposed": (),
}
OPEN_HAZARD_STATUSES = ("identified", "contained", "in_transit", "quarantined")

_HAZARD_SELECT = (
    "SELECT hazardous_lots.*, eol_batches.code AS batch_code,"
    " sites.code AS site_code,"
    " recycling_contracts.code AS contract_code,"
    " recycling_contracts.hazardous_licensed AS contract_licensed"
    " FROM hazardous_lots"
    " JOIN eol_batches ON eol_batches.id = hazardous_lots.batch_id"
    " JOIN sites ON sites.id = eol_batches.site_id"
    " LEFT JOIN recycling_contracts"
    "   ON recycling_contracts.id = eol_batches.contract_id"
)
_HAZARD_SPEC: entity.Spec = (
    "code",
    ("batch", "batch_code"),
    ("site", "site_code"),
    ("contract", "contract_code"),
    "hazard_class",
    "mass_grams",
    entity.kg_field("mass_kg", "mass_grams"),
    "containment",
    "storage_location",
    "identified_on",
    "status",
    "created_by",
    "closed_by",
    "closed_on",
    "disposal_ref",
    *entity.SPEC_TAIL,
)
hazard_row = entity.row_lookup(_HAZARD_SELECT, "hazardous_lots", "hazardous lot")


def present_hazard(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _HAZARD_SPEC)
    batch = batch_row(store, str(row["batch_code"]))
    presented["share_of_input_bp"] = ratio_bp(int(row["mass_grams"]), batch_input_grams(batch))
    presented["open"] = row["status"] in OPEN_HAZARD_STATUSES
    presented["contract_licensed"] = (
        bool(row["contract_licensed"]) if row["contract_licensed"] is not None else None
    )
    end = row["closed_on"] or now_utc().date().isoformat()
    presented["storage_days"] = (parse_day(str(end)) - parse_day(str(row["identified_on"]))).days
    return presented


get_hazard = entity.derived_presenter(hazard_row, present_hazard)

list_hazards = entity.presenting_lister(
    "list_hazards",
    _HAZARD_SELECT,
    _HAZARD_SPEC,
    "hazardous_lots.identified_on, hazardous_lots.code",
    (
        ("batch_code", "eol_batches.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "hazard_class",
            "hazardous_lots.hazard_class",
            validate.choice_filter(HAZARD_CLASSES, "hazard_class"),
        ),
        (
            "status",
            "hazardous_lots.status",
            validate.choice_filter(HAZARD_STATUSES, "status"),
        ),
    ),
    get_hazard,
)


def add_hazard(
    store: Store,
    actor: str,
    *,
    code: str,
    batch_code: str,
    hazard_class: str,
    mass_grams: int,
    containment: str,
    storage_location: str,
    identified_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    hazard_class = validate.require_choice(hazard_class, HAZARD_CLASSES, "hazard_class")
    containment = validate.require_choice(containment, CONTAINMENTS, "containment")
    storage_location = validate.require_name(storage_location, "storage_location", max_len=120)
    require_positive(mass_grams, "mass_kg")
    identified = parse_day(identified_on, "identified_on")
    note = validate.optional_text(note, "note")
    with store.transaction():
        batch = batch_row(store, batch_code)
        if batch["status"] in ("closed", "cancelled"):
            raise errors.ConflictError(
                f"eol batch {batch_code} is {batch['status']};" " no new hazardous lots",
                code="batch_frozen",
            )
        if identified.isoformat() < str(batch["retired_on"]):
            raise errors.ValidationError(
                f"identified_on {identified} precedes retirement"
                f" {batch['retired_on']} of batch {batch_code}",
                code="identified_before_retirement",
            )
        existing = entity.require_written(
            store.fetch_one(
                "SELECT COALESCE(SUM(mass_grams), 0) AS grams"
                " FROM hazardous_lots WHERE batch_id = ?",
                (batch["id"],),
            )
        )
        total = int(existing["grams"]) + mass_grams
        if total > batch_input_grams(batch):
            raise errors.ValidationError(
                f"hazardous lots would total {format_kg(total)} kg of"
                f" batch {batch_code} input"
                f" {format_kg(batch_input_grams(batch))} kg",
                code="hazardous_exceeds_input",
            )
        return entity.create_row(
            store,
            actor,
            table="hazardous_lots",
            label="hazardous lot",
            values={
                "code": code,
                "batch_id": batch["id"],
                "hazard_class": hazard_class,
                "mass_grams": mass_grams,
                "containment": containment,
                "storage_location": storage_location,
                "identified_on": identified.isoformat(),
                "status": "identified",
                "created_by": actor,
                "note": note,
            },
            audit_action="hazlot.add",
            entity="hazardous_lot",
            detail=(
                f"{hazard_class} {format_kg(mass_grams)} kg in"
                f" {containment} at {storage_location} from {batch_code}"
            ),
            present_row=lambda s, c: get_hazard(s, c),
        )


def set_hazard_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    disposal_ref: str = "",
) -> Payload:
    """identified -> contained -> in_transit -> treated/disposed.

    Transit needs a hazardous-licensed contract on the batch;
    treatment and disposal are second-person, and disposal needs a
    certificate reference.
    """
    target = validate.require_choice(status, HAZARD_STATUSES, "status")
    day = parse_day(on, "on").isoformat() if on else now_utc().date().isoformat()
    disposal_ref = validate.optional_text(disposal_ref, "disposal_ref", max_len=80)
    with store.transaction():
        row = hazard_row(store, code)
        entity.check_transition(
            "hazardous lot", code, str(row["status"]), target, HAZARD_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "in_transit":
            if row["contract_code"] is None:
                raise errors.ConflictError(
                    f"hazardous lot {code} batch {row['batch_code']} has no"
                    " recycler contract assigned",
                    code="contract_required",
                )
            if not row["contract_licensed"]:
                raise errors.ConflictError(
                    f"contract {row['contract_code']} is not"
                    " hazardous-licensed; the lot cannot travel under it",
                    code="contract_not_hazardous_licensed",
                )
        if target in ("treated", "disposed"):
            entity.require_second_person(
                row["created_by"],
                actor,
                f"hazardous lot {code} was identified by {actor};"
                f" a second person must mark it {target}",
            )
            if day < str(row["identified_on"]):
                raise errors.ValidationError(
                    f"{target} on {day} precedes identification" f" {row['identified_on']}",
                    code="closed_before_identified",
                )
            if target == "disposed" and not disposal_ref:
                raise errors.ValidationError(
                    "disposal needs a certificate reference (--disposal-ref)",
                    code="disposal_ref_required",
                )
            extra = {"closed_by": actor, "closed_on": day, "disposal_ref": disposal_ref}
        entity.apply_status_change(
            store,
            actor,
            table="hazardous_lots",
            label="hazardous lot",
            row=row,
            target=target,
            transitions=HAZARD_TRANSITIONS,
            audit_action="hazlot.status",
            entity="hazardous_lot",
            extra=extra,
        )
        return get_hazard(store, code)
