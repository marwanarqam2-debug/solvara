"""SMR safety-system tests and radiation monitoring.

One scheduled test per module and safety system at a time; passing
or failing is a second-person dated decision, and a scheduled test
past its due date is overdue evidence, derived at presentation.
Radiation monitors carry a dose-rate limit and sampling interval;
a reading above the limit is flagged as evidence rather than
refused, verification is second-person, and one live reading per
monitor per day keeps the ledger unambiguous.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.smr_modules import require_live_module
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day, today_iso
from solvara.units import require_non_negative, require_positive

SAFETY_SYSTEMS = (
    "reactor_trip",
    "containment",
    "emergency_cooling",
    "diesel_generator",
    "ventilation",
    "fire_protection",
)
TEST_STATUSES = ("scheduled", "passed", "failed", "cancelled")
TEST_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "scheduled": ("passed", "failed", "cancelled"),
    "passed": (),
    "failed": (),
    "cancelled": (),
}
MONITOR_KINDS = ("area", "stack", "liquid_effluent", "groundwater")
MONITOR_STATUSES = ("planned", "active", "maintenance", "retired")
MONITOR_TRANSITIONS = entity.PLANNED_ACTIVE_LIFECYCLE
READING_STATUSES = ("recorded", "verified", "void")
READING_TRANSITIONS = entity.RECORDED_VERIFIED_LIFECYCLE

_TEST_SELECT = (
    "SELECT smr_safety_tests.*, smr_modules.code AS module_code"
    " FROM smr_safety_tests"
    " JOIN smr_modules ON smr_modules.id = smr_safety_tests.module_id"
)
_TEST_SPEC: entity.Spec = (
    "code",
    ("module", "module_code"),
    "system",
    "criterion",
    "interval_days",
    "due_on",
    "performed_by",
    "performed_on",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
test_row = entity.row_lookup(_TEST_SELECT, "smr_safety_tests", "safety test")


def present_test(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _TEST_SPEC)
    overdue = str(row["status"]) == "scheduled" and str(row["due_on"]) < today_iso()
    presented["overdue"] = overdue
    presented["days_overdue"] = (
        (parse_day(today_iso()) - parse_day(str(row["due_on"]))).days if overdue else 0
    )
    presented["next_due_on"] = (
        (
            parse_day(str(row["performed_on"])) + timedelta(days=int(row["interval_days"]))
        ).isoformat()
        if row["performed_on"]
        else None
    )
    return presented


get_test = entity.derived_presenter(test_row, present_test)
list_tests = entity.presenting_lister(
    "list_tests",
    _TEST_SELECT,
    _TEST_SPEC,
    "smr_safety_tests.due_on, smr_safety_tests.code",
    (
        ("module_code", "smr_modules.code", validate.optional_code),
        ("status", "smr_safety_tests.status", validate.choice_filter(TEST_STATUSES, "status")),
        ("system", "smr_safety_tests.system", validate.choice_filter(SAFETY_SYSTEMS, "system")),
    ),
    get_test,
)


def add_test(
    store: Store,
    actor: str,
    *,
    code: str,
    module_code: str,
    system: str,
    criterion: str,
    interval_days: int,
    due_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    system = validate.require_choice(system, SAFETY_SYSTEMS, "system")
    criterion = validate.require_name(criterion, "criterion")
    if not 1 <= interval_days <= 3660:
        raise errors.ValidationError(
            "interval_days must be between 1 and 3660", code="interval_out_of_range"
        )
    due = parse_day(due_on, "due_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        module = require_live_module(store, module_code)
        existing = store.fetch_one(
            "SELECT code FROM smr_safety_tests WHERE module_id = ? AND system = ?"
            " AND status = 'scheduled' ORDER BY code LIMIT 1",
            (module["id"], system),
        )
        if existing is not None:
            raise errors.ConflictError(
                f"module {module_code} already has scheduled {system} test" f" {existing['code']}",
                code="safety_test_scheduled",
            )
        return entity.create_row(
            store,
            actor,
            table="smr_safety_tests",
            label="safety test",
            values={
                "code": code,
                "module_id": module["id"],
                "system": system,
                "criterion": criterion,
                "interval_days": interval_days,
                "due_on": due,
                "performed_by": None,
                "performed_on": None,
                "status": "scheduled",
                "created_by": actor,
                "note": note,
            },
            audit_action="smrsafety.add",
            entity="smr_safety_test",
            detail=f"{system} test for {module_code}",
            present_row=lambda s, c: get_test(s, c),
        )


def set_test_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """scheduled -> passed/failed (second person) / cancelled."""
    target = validate.require_choice(status, TEST_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = test_row(store, code)
        entity.check_transition("safety test", code, str(row["status"]), target, TEST_TRANSITIONS)
        extra: dict[str, object] = {}
        if target in ("passed", "failed"):
            entity.require_second_person(
                row["created_by"],
                actor,
                f"safety test {code} was recorded by {actor};"
                " a second person must record the result",
            )
            extra = {"performed_by": actor, "performed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="smr_safety_tests",
            label="safety test",
            row=row,
            target=target,
            transitions=TEST_TRANSITIONS,
            audit_action="smrsafety.status",
            entity="smr_safety_test",
            extra=extra,
        )
        return get_test(store, code)


_MONITOR_SELECT = (
    "SELECT smr_radiation_monitors.*, smr_modules.code AS module_code,"
    " smr_modules.status AS module_status FROM smr_radiation_monitors"
    " JOIN smr_modules ON smr_modules.id = smr_radiation_monitors.module_id"
)
_MONITOR_SPEC: entity.Spec = (
    "code",
    ("module", "module_code"),
    "name",
    "kind",
    "limit_micro_sv_per_hour",
    "sampling_interval_days",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
monitor_row = entity.row_lookup(_MONITOR_SELECT, "smr_radiation_monitors", "radiation monitor")
require_active_monitor = entity.status_guard(
    monitor_row,
    "radiation monitor",
    forbidden={"retired": ("monitor_retired", "is retired")},
    required=("active", "monitor_not_active", "; readings need an active monitor"),
)


def present_monitor(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _MONITOR_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT MAX(read_on) FROM smr_radiation_readings"
            "   WHERE monitor_id = ? AND status != 'void') AS last_reading,"
            " (SELECT COUNT(*) FROM smr_radiation_readings"
            "   WHERE monitor_id = ? AND status != 'void'"
            "   AND dose_rate_micro_sv_per_hour > ?) AS exceedances,"
            " (SELECT MAX(dose_rate_micro_sv_per_hour)"
            "   FROM smr_radiation_readings WHERE monitor_id = ?"
            "   AND status != 'void') AS max_dose",
            (row["id"], row["id"], row["limit_micro_sv_per_hour"], row["id"]),
        )
    )
    last = totals["last_reading"]
    presented["last_reading_on"] = last
    presented["exceedance_count"] = int(totals["exceedances"])
    presented["max_dose_rate_micro_sv_per_hour"] = totals["max_dose"]
    next_due = (
        (parse_day(str(last)) + timedelta(days=int(row["sampling_interval_days"]))).isoformat()
        if last
        else None
    )
    presented["next_due_on"] = next_due
    presented["overdue"] = bool(
        str(row["status"]) == "active" and next_due is not None and next_due < today_iso()
    )
    return presented


get_monitor = entity.derived_presenter(monitor_row, present_monitor)
list_monitors = entity.presenting_lister(
    "list_monitors",
    _MONITOR_SELECT,
    _MONITOR_SPEC,
    "smr_radiation_monitors.code",
    (
        ("module_code", "smr_modules.code", validate.optional_code),
        (
            "status",
            "smr_radiation_monitors.status",
            validate.choice_filter(MONITOR_STATUSES, "status"),
        ),
        ("kind", "smr_radiation_monitors.kind", validate.choice_filter(MONITOR_KINDS, "kind")),
    ),
    get_monitor,
)


def add_monitor(
    store: Store,
    actor: str,
    *,
    code: str,
    module_code: str,
    name: str,
    kind: str,
    limit_micro_sv_per_hour: int,
    sampling_interval_days: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, MONITOR_KINDS, "kind")
    require_positive(limit_micro_sv_per_hour, "limit")
    if not 1 <= sampling_interval_days <= 366:
        raise errors.ValidationError(
            "sampling_interval_days must be between 1 and 366",
            code="interval_out_of_range",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        module = require_live_module(store, module_code)
        return entity.create_row(
            store,
            actor,
            table="smr_radiation_monitors",
            label="radiation monitor",
            values={
                "code": code,
                "module_id": module["id"],
                "name": name,
                "kind": kind,
                "limit_micro_sv_per_hour": limit_micro_sv_per_hour,
                "sampling_interval_days": sampling_interval_days,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="smrradmon.add",
            entity="smr_radiation_monitor",
            detail=f"{kind} monitor for {module_code}",
            present_row=lambda s, c: get_monitor(s, c),
        )


def _monitor_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["module_status"] == "retired":
            raise errors.ConflictError(
                f"reactor module {row['module_code']} is retired", code="module_retired"
            )
        if target == "retired":
            found = store.fetch_one(
                "SELECT code FROM smr_radiation_readings WHERE monitor_id = ?"
                " AND status = 'recorded' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if found is not None:
                raise errors.ConflictError(
                    f"radiation monitor {code} still has unverified reading {found['code']}",
                    code="monitor_readings_unverified",
                )

    return guard


set_monitor_status = entity.status_setter(
    MONITOR_STATUSES,
    table="smr_radiation_monitors",
    label="radiation monitor",
    lookup=monitor_row,
    transitions=MONITOR_TRANSITIONS,
    audit_action="smrradmon.status",
    entity="smr_radiation_monitor",
    get_one=get_monitor,
    guard_factory=_monitor_guard,
)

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
