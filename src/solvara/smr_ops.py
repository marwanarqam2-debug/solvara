"""SMR operator shifts and daily generation records.

A shift names a licensed operator and role for a half-open window
of at most sixteen hours; the operator's licence must cover the
whole shift and one operator may not hold overlapping live shifts.
A generation record states one module-day exactly: exported energy
may not exceed generated, generated may not exceed electric power
times twenty-four hours, and capacity factor is derived from the
confirmed record — nothing is clamped to fit the nameplate.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.entity_decisions import confirmed_lifecycle
from solvara.entity_lifecycle import (
    CONFIRMED_LOCKED_LIFECYCLE,
    apply_status_change,
    check_transition,
)
from solvara.entity_present import (
    Spec,
    derived_presenter,
    kwh_field,
    present,
)
from solvara.render import Payload
from solvara.smr_modules import module_row, require_live_module
from solvara.store import Row, Store
from solvara.timeutil import (
    day_or_today,
    format_instant,
    parse_day,
    parse_instant,
    period_seconds,
)
from solvara.units import ratio_bp, require_non_negative

SHIFT_ROLES = ("senior_operator", "reactor_operator", "shift_technical_advisor")
SHIFT_STATUSES = ("planned", "completed", "cancelled")
SHIFT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
MAX_SHIFT_SECONDS = 16 * 3600
GENERATION_STATUSES = ("draft", "confirmed", "locked")
GENERATION_TRANSITIONS = CONFIRMED_LOCKED_LIFECYCLE

_SHIFT_SELECT = (
    "SELECT smr_operator_shifts.*, smr_modules.code AS module_code"
    " FROM smr_operator_shifts"
    " JOIN smr_modules ON smr_modules.id = smr_operator_shifts.module_id"
)
_SHIFT_SPEC: Spec = (
    "code",
    ("module", "module_code"),
    "operator",
    "role",
    "starts_at",
    "ends_at",
    "licence_expires_on",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
shift_row = entity.row_lookup(_SHIFT_SELECT, "smr_operator_shifts", "operator shift")


def present_shift(_store: Store, row: Row) -> Payload:
    presented = present(row, _SHIFT_SPEC)
    seconds = period_seconds(
        parse_instant(str(row["starts_at"])), parse_instant(str(row["ends_at"]))
    )
    presented["duration_minutes"] = seconds // 60
    return presented


get_shift = derived_presenter(shift_row, present_shift)
list_shifts = entity.presenting_lister(
    "list_shifts",
    _SHIFT_SELECT,
    _SHIFT_SPEC,
    "smr_operator_shifts.starts_at, smr_operator_shifts.code",
    (
        ("module_code", "smr_modules.code", validate.optional_code),
        ("operator", "smr_operator_shifts.operator", validate.name_filter("operator")),
        ("status", "smr_operator_shifts.status", validate.choice_filter(SHIFT_STATUSES, "status")),
        ("role", "smr_operator_shifts.role", validate.choice_filter(SHIFT_ROLES, "role")),
    ),
    get_shift,
)


def add_shift(
    store: Store,
    actor: str,
    *,
    code: str,
    module_code: str,
    operator: str,
    role: str,
    starts_at: str,
    ends_at: str,
    licence_expires_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    operator = validate.require_name(operator, "operator")
    role = validate.require_choice(role, SHIFT_ROLES, "role")
    starts = parse_instant(starts_at, "starts_at")
    ends = parse_instant(ends_at, "ends_at")
    if ends <= starts:
        raise errors.ValidationError("ends_at must be after starts_at", code="bad_period")
    if period_seconds(starts, ends) > MAX_SHIFT_SECONDS:
        raise errors.ValidationError("a shift may not exceed sixteen hours", code="shift_too_long")
    licence_expires = parse_day(licence_expires_on, "licence_expires_on").isoformat()
    if licence_expires < ends.date().isoformat():
        raise errors.ValidationError(
            f"operator licence expires {licence_expires} before the shift"
            f" ends {ends.date().isoformat()}",
            code="operator_licence_expired",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        module = require_live_module(store, module_code)
        overlap = store.fetch_one(
            "SELECT code FROM smr_operator_shifts WHERE operator = ?"
            " AND status = 'planned' AND starts_at < ? AND ? < ends_at"
            " ORDER BY code LIMIT 1",
            (operator, format_instant(ends), format_instant(starts)),
        )
        if overlap is not None:
            raise errors.ConflictError(
                f"operator {operator} already holds overlapping shift {overlap['code']}",
                code="shift_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="smr_operator_shifts",
            label="operator shift",
            values={
                "code": code,
                "module_id": module["id"],
                "operator": operator,
                "role": role,
                "starts_at": format_instant(starts),
                "ends_at": format_instant(ends),
                "licence_expires_on": licence_expires,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="smrshift.add",
            entity="smr_operator_shift",
            detail=f"{role} shift for {module_code}",
            present_row=lambda s, c: get_shift(s, c),
        )


def set_shift_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, SHIFT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = shift_row(store, code)
        check_transition("operator shift", code, str(row["status"]), target, SHIFT_TRANSITIONS)
        if target == "completed" and day < str(row["ends_at"])[:10]:
            raise errors.ValidationError(
                f"shift {code} ends {row['ends_at']}; it cannot complete on {day}",
                code="shift_not_ended",
            )
        apply_status_change(
            store,
            actor,
            table="smr_operator_shifts",
            label="operator shift",
            row=row,
            target=target,
            transitions=SHIFT_TRANSITIONS,
            audit_action="smrshift.status",
            entity="smr_operator_shift",
        )
        return get_shift(store, code)


_GENERATION_SELECT = (
    "SELECT smr_generation_records.*, smr_modules.code AS module_code,"
    " smr_modules.electric_power_w AS electric_power_w"
    " FROM smr_generation_records"
    " JOIN smr_modules ON smr_modules.id = smr_generation_records.module_id"
)
_GENERATION_SPEC: Spec = (
    "code",
    ("module", "module_code"),
    "period_on",
    "generated_wh",
    kwh_field("generated_kwh", "generated_wh"),
    "exported_wh",
    kwh_field("exported_kwh", "exported_wh"),
    "status",
    "confirmed_by",
    "confirmed_on",
    "created_by",
    *entity.SPEC_TAIL,
)
generation_row = entity.row_lookup(
    _GENERATION_SELECT, "smr_generation_records", "generation record"
)


def present_generation(_store: Store, row: Row) -> Payload:
    presented = present(row, _GENERATION_SPEC)
    presented["house_load_wh"] = int(row["generated_wh"]) - int(row["exported_wh"])
    presented["capacity_factor_bp"] = ratio_bp(
        int(row["generated_wh"]), int(row["electric_power_w"]) * 24
    )
    presented["export_bp"] = ratio_bp(int(row["exported_wh"]), int(row["generated_wh"]))
    return presented


get_generation = derived_presenter(generation_row, present_generation)
list_generation = entity.presenting_lister(
    "list_generation",
    _GENERATION_SELECT,
    _GENERATION_SPEC,
    "smr_generation_records.period_on, smr_generation_records.code",
    (
        ("module_code", "smr_modules.code", validate.optional_code),
        (
            "status",
            "smr_generation_records.status",
            validate.choice_filter(GENERATION_STATUSES, "status"),
        ),
    ),
    get_generation,
)


def add_generation(
    store: Store,
    actor: str,
    *,
    code: str,
    module_code: str,
    period_on: str,
    generated_wh: int,
    exported_wh: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(period_on, "period_on").isoformat()
    require_non_negative(generated_wh, "generated")
    require_non_negative(exported_wh, "exported")
    if exported_wh > generated_wh:
        raise errors.ValidationError(
            f"exported {exported_wh} Wh exceeds generated {generated_wh} Wh",
            code="exported_exceeds_generated",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        module = module_row(store, module_code)
        if module["status"] not in ("operating", "shutdown"):
            raise errors.ConflictError(
                f"reactor module {module_code} is {module['status']}; generation"
                " records need an operating or shutdown module",
                code="module_not_operating",
            )
        capacity_wh = int(module["electric_power_w"]) * 24
        if generated_wh > capacity_wh:
            raise errors.ValidationError(
                f"generated {generated_wh} Wh exceeds one day at electric"
                f" power {capacity_wh} Wh",
                code="generated_exceeds_capacity",
            )
        existing = store.fetch_one(
            "SELECT code FROM smr_generation_records WHERE module_id = ? AND period_on = ?",
            (module["id"], day),
        )
        if existing is not None:
            raise errors.ConflictError(
                f"module {module_code} already has generation record"
                f" {existing['code']} on {day}",
                code="generation_record_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="smr_generation_records",
            label="generation record",
            values={
                "code": code,
                "module_id": module["id"],
                "period_on": day,
                "generated_wh": generated_wh,
                "exported_wh": exported_wh,
                "status": "draft",
                "confirmed_by": None,
                "confirmed_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="smrgen.add",
            entity="smr_generation_record",
            detail=f"{generated_wh} Wh generated at {module_code} on {day}",
            present_row=lambda s, c: get_generation(s, c),
        )


def set_generation_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> confirmed (second person) -> locked."""
    target = validate.require_choice(status, GENERATION_STATUSES, "status")
    return confirmed_lifecycle(
        store,
        actor,
        lookup=generation_row,
        code=code,
        target=target,
        transitions=GENERATION_TRANSITIONS,
        table="smr_generation_records",
        label="generation record",
        entity="smr_generation_record",
        audit_action="smrgen.status",
        present_row=get_generation,
        period_column="period_on",
        period_label="period_on",
        on=on,
    )
