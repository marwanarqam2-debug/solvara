"""CCUS daily capture records.

Split from ccus_capture at the record seam: a record states
flue-gas CO2 and captured CO2 exactly — captured may not exceed
flue gas or the unit's daily design capacity — and confirmation
is second-person, locking final. Re-exported from ccus_capture
so existing imports are unchanged.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.ccus_capture import require_active_unit
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import half_up_div, ratio_bp, require_non_negative, require_positive

RECORD_STATUSES = entity.CONFIRMED_LOCKED_STATUSES
RECORD_TRANSITIONS = entity.CONFIRMED_LOCKED_LIFECYCLE


_RECORD_SELECT = (
    "SELECT ccus_capture_records.*, ccus_capture_units.code AS unit_code,"
    " ccus_capture_units.capture_target_bp AS target_bp,"
    " ccus_capture_units.capacity_grams_per_day AS capacity_grams_per_day"
    " FROM ccus_capture_records"
    " JOIN ccus_capture_units ON ccus_capture_units.id = ccus_capture_records.unit_id"
)
_RECORD_SPEC: entity.Spec = (
    "code",
    ("unit", "unit_code"),
    "period_on",
    "flue_grams",
    entity.tonnes_field("flue_tonnes", "flue_grams"),
    "captured_grams",
    entity.tonnes_field("captured_tonnes", "captured_grams"),
    "energy_wh",
    entity.kwh_field("energy_kwh", "energy_wh"),
    "solvent_grams",
    entity.tonnes_field("solvent_tonnes", "solvent_grams"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
record_row = entity.row_lookup(_RECORD_SELECT, "ccus_capture_records", "capture record")


def present_record(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _RECORD_SPEC)
    rate = ratio_bp(int(row["captured_grams"]), int(row["flue_grams"]))
    presented["capture_rate_bp"] = rate
    presented["meets_target"] = rate is not None and rate >= int(row["target_bp"])
    presented["utilisation_bp"] = ratio_bp(
        int(row["captured_grams"]), int(row["capacity_grams_per_day"])
    )
    # Watt-hours per tonne captured, exact integer division half-up.
    presented["energy_wh_per_tonne"] = (
        half_up_div(int(row["energy_wh"]) * 1_000_000, int(row["captured_grams"]))
        if int(row["captured_grams"]) > 0
        else None
    )
    return presented


get_record = entity.derived_presenter(record_row, present_record)
list_records = entity.presenting_lister(
    "list_records",
    _RECORD_SELECT,
    _RECORD_SPEC,
    "ccus_capture_records.period_on, ccus_capture_records.code",
    (
        ("unit_code", "ccus_capture_units.code", validate.optional_code),
        (
            "status",
            "ccus_capture_records.status",
            validate.choice_filter(RECORD_STATUSES, "status"),
        ),
    ),
    get_record,
)


def add_record(
    store: Store,
    actor: str,
    *,
    code: str,
    unit_code: str,
    period_on: str,
    flue_grams: int,
    captured_grams: int,
    energy_wh: int,
    solvent_grams: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(period_on, "period_on").isoformat()
    require_positive(flue_grams, "flue")
    require_non_negative(captured_grams, "captured")
    require_non_negative(energy_wh, "energy")
    require_non_negative(solvent_grams, "solvent")
    if captured_grams > flue_grams:
        raise errors.ValidationError(
            f"captured {captured_grams} g exceeds flue-gas CO2 {flue_grams} g",
            code="captured_exceeds_flue",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        unit = require_active_unit(store, unit_code)
        if captured_grams > int(unit["capacity_grams_per_day"]):
            raise errors.ValidationError(
                f"captured {captured_grams} g exceeds unit {unit_code} daily"
                f" capacity {unit['capacity_grams_per_day']} g",
                code="captured_exceeds_capacity",
            )
        existing = store.fetch_one(
            "SELECT code FROM ccus_capture_records WHERE unit_id = ? AND period_on = ?",
            (unit["id"], day),
        )
        if existing is not None:
            raise errors.ConflictError(
                f"capture unit {unit_code} already has record {existing['code']} on {day}",
                code="capture_record_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="ccus_capture_records",
            label="capture record",
            values={
                "code": code,
                "unit_id": unit["id"],
                "period_on": day,
                "flue_grams": flue_grams,
                "captured_grams": captured_grams,
                "energy_wh": energy_wh,
                "solvent_grams": solvent_grams,
                "status": "draft",
                "created_by": actor,
                "confirmed_by": None,
                "confirmed_on": None,
                "note": note,
            },
            audit_action="ccuscapture.add",
            entity="ccus_capture_record",
            detail=f"{captured_grams} g captured at {unit_code} on {day}",
            present_row=lambda s, c: get_record(s, c),
        )


def set_record_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> confirmed (second person) -> locked."""
    target = validate.require_choice(status, RECORD_STATUSES, "status")
    return entity.confirmed_lifecycle(
        store,
        actor,
        lookup=record_row,
        code=code,
        target=target,
        transitions=RECORD_TRANSITIONS,
        table="ccus_capture_records",
        label="capture record",
        entity="ccus_capture_record",
        audit_action="ccuscapture.status",
        present_row=get_record,
        period_column="period_on",
        period_label="period_on",
        on=on,
    )
