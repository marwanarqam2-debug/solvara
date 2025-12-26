"""SMR radiation readings against monitor limits.

Split from ``smr_safety`` at the reading seam: a reading above the
monitor limit is flagged as evidence rather than refused,
verification is second-person, and one live reading per monitor
per day keeps the ledger unambiguous. Re-exported from
``smr_safety`` so existing callers keep one import surface.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import require_non_negative

READING_STATUSES = entity.RECORDED_VERIFIED_STATUSES
READING_TRANSITIONS = entity.RECORDED_VERIFIED_LIFECYCLE

_READING_SELECT = (
    "SELECT smr_radiation_readings.*, smr_radiation_monitors.code AS monitor_code,"
    " smr_radiation_monitors.limit_micro_sv_per_hour AS limit_micro_sv_per_hour,"
    " smr_modules.code AS module_code FROM smr_radiation_readings"
    " JOIN smr_radiation_monitors"
    " ON smr_radiation_monitors.id = smr_radiation_readings.monitor_id"
    " JOIN smr_modules ON smr_modules.id = smr_radiation_monitors.module_id"
)
_READING_SPEC: entity.Spec = (
    "code",
    ("monitor", "monitor_code"),
    ("module", "module_code"),
    "read_on",
    "dose_rate_micro_sv_per_hour",
    "limit_micro_sv_per_hour",
    "status",
    "verified_by",
    "verified_on",
    "created_by",
    *entity.SPEC_TAIL,
)
reading_row = entity.row_lookup(_READING_SELECT, "smr_radiation_readings", "radiation reading")


def present_reading(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _READING_SPEC)
    presented["exceeds_limit"] = int(row["dose_rate_micro_sv_per_hour"]) > int(
        row["limit_micro_sv_per_hour"]
    )
    return presented


get_reading = entity.derived_presenter(reading_row, present_reading)
list_readings = entity.presenting_lister(
    "list_readings",
    _READING_SELECT,
    _READING_SPEC,
    "smr_radiation_readings.read_on, smr_radiation_readings.code",
    (
        ("monitor_code", "smr_radiation_monitors.code", validate.optional_code),
        ("module_code", "smr_modules.code", validate.optional_code),
        (
            "status",
            "smr_radiation_readings.status",
            validate.choice_filter(READING_STATUSES, "status"),
        ),
    ),
    get_reading,
)


def add_reading(
    store: Store,
    actor: str,
    *,
    code: str,
    monitor_code: str,
    read_on: str,
    dose_rate_micro_sv_per_hour: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(read_on, "read_on").isoformat()
    require_non_negative(dose_rate_micro_sv_per_hour, "dose_rate")
    note = validate.optional_text(note, "note")
    with store.transaction():
        from solvara.smr_safety import require_active_monitor

        monitor = require_active_monitor(store, monitor_code)
        existing = store.fetch_one(
            "SELECT code FROM smr_radiation_readings WHERE monitor_id = ?"
            " AND read_on = ? AND status != 'void'",
            (monitor["id"], day),
        )
        if existing is not None:
            raise errors.ConflictError(
                f"monitor {monitor_code} already has reading {existing['code']} on {day}",
                code="radiation_reading_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="smr_radiation_readings",
            label="radiation reading",
            values={
                "code": code,
                "monitor_id": monitor["id"],
                "read_on": day,
                "dose_rate_micro_sv_per_hour": dose_rate_micro_sv_per_hour,
                "status": "recorded",
                "verified_by": None,
                "verified_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="smrrad.add",
            entity="smr_radiation_reading",
            detail=f"reading at {monitor_code} on {day}",
            present_row=lambda s, c: get_reading(s, c),
        )


def set_reading_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """recorded -> verified (second person) / void."""
    target = validate.require_choice(status, READING_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = reading_row(store, code)
        entity.check_transition(
            "radiation reading", code, str(row["status"]), target, READING_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"radiation reading {code} was recorded by {actor};"
                " a second person must verify it",
            )
            if day < str(row["read_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes read_on {row['read_on']}",
                    code="verified_before_read",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="smr_radiation_readings",
            label="radiation reading",
            row=row,
            target=target,
            transitions=READING_TRANSITIONS,
            audit_action="smrrad.status",
            entity="smr_radiation_reading",
            extra=extra,
        )
        return get_reading(store, code)
