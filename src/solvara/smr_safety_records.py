"""SMR safety-system tests and radiation monitoring.

Split from ``smr_safety`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``smr_safety``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.entity_lifecycle import PLANNED_ACTIVE_LIFECYCLE
from solvara.render import Payload
from solvara.smr_modules import require_live_module
from solvara.store import Row, Store
from solvara.timeutil import parse_day, today_iso
from solvara.validity import horizon_day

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
MONITOR_STATUSES = entity.PLANNED_STATUSES
MONITOR_TRANSITIONS = PLANNED_ACTIVE_LIFECYCLE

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
        horizon_day(parse_day(str(row["performed_on"])), int(row["interval_days"])).isoformat()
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
