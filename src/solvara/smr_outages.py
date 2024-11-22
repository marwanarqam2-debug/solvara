"""SMR outages, split from smr_fuel.

Refuelling, maintenance, forced and regulatory outages move
planned -> approved -> in_progress -> completed; re-exported
from smr_fuel.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.entity_lifecycle import PLANNED_WORK_LIFECYCLE
from solvara.render import Payload
from solvara.smr_modules import require_live_module
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day, today_iso

OUTAGE_KINDS = ("refuelling", "maintenance", "forced", "regulatory")
OUTAGE_STATUSES = ("planned", "approved", "in_progress", "completed", "cancelled")
OUTAGE_TRANSITIONS = PLANNED_WORK_LIFECYCLE

_OUTAGE_SELECT = (
    "SELECT smr_outages.*, smr_modules.code AS module_code,"
    " smr_modules.status AS module_status,"
    " smr_modules.refuel_interval_days AS refuel_interval_days"
    " FROM smr_outages"
    " JOIN smr_modules ON smr_modules.id = smr_outages.module_id"
)
_OUTAGE_SPEC: entity.Spec = (
    "code",
    ("module", "module_code"),
    "kind",
    "starts_on",
    "ends_on",
    "actual_ends_on",
    "approved_by",
    "approved_on",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
outage_row = entity.row_lookup(_OUTAGE_SELECT, "smr_outages", "outage")


def present_outage(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _OUTAGE_SPEC)
    starts = parse_day(str(row["starts_on"]))
    ends = parse_day(str(row["ends_on"]))
    presented["planned_days"] = (ends - starts).days
    presented["overdue"] = str(row["status"]) == "in_progress" and str(row["ends_on"]) < today_iso()
    return presented


get_outage = entity.derived_presenter(outage_row, present_outage)
list_outages = entity.presenting_lister(
    "list_outages",
    _OUTAGE_SELECT,
    _OUTAGE_SPEC,
    "smr_outages.starts_on, smr_outages.code",
    (
        ("module_code", "smr_modules.code", validate.optional_code),
        ("status", "smr_outages.status", validate.choice_filter(OUTAGE_STATUSES, "status")),
        ("kind", "smr_outages.kind", validate.choice_filter(OUTAGE_KINDS, "kind")),
    ),
    get_outage,
)


def add_outage(
    store: Store,
    actor: str,
    *,
    code: str,
    module_code: str,
    kind: str,
    starts_on: str,
    ends_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, OUTAGE_KINDS, "kind")
    starts = parse_day(starts_on, "starts_on").isoformat()
    ends = parse_day(ends_on, "ends_on").isoformat()
    if ends <= starts:
        raise errors.ValidationError(
            f"ends_on {ends} must be after starts_on {starts}", code="outage_window_invalid"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        module = require_live_module(store, module_code)
        overlap = store.fetch_one(
            "SELECT code FROM smr_outages WHERE module_id = ?"
            " AND status IN ('planned','approved','in_progress')"
            " AND starts_on < ? AND ? < ends_on ORDER BY code LIMIT 1",
            (module["id"], ends, starts),
        )
        if overlap is not None:
            raise errors.ConflictError(
                f"outage {code} overlaps live outage {overlap['code']}" f" on module {module_code}",
                code="outage_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="smr_outages",
            label="outage",
            values={
                "code": code,
                "module_id": module["id"],
                "kind": kind,
                "starts_on": starts,
                "ends_on": ends,
                "actual_ends_on": None,
                "approved_by": None,
                "approved_on": None,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="smroutage.add",
            entity="smr_outage",
            detail=f"{kind} outage for {module_code}",
            present_row=lambda s, c: get_outage(s, c),
        )


def set_outage_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """planned -> approved (second person) -> in_progress -> completed."""
    target = validate.require_choice(status, OUTAGE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = outage_row(store, code)
        entity.check_transition("outage", code, str(row["status"]), target, OUTAGE_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "approved":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"outage {code} was recorded by {actor};" " a second person must approve it",
            )
            extra = {"approved_by": actor, "approved_on": day}
        if target == "in_progress" and day < str(row["starts_on"]):
            raise errors.ValidationError(
                f"outage {code} starts {row['starts_on']}; it cannot start on {day}",
                code="outage_not_started",
            )
        if target == "completed":
            if day < str(row["starts_on"]):
                raise errors.ValidationError(
                    f"actual end {day} precedes starts_on {row['starts_on']}",
                    code="outage_end_before_start",
                )
            extra = {"actual_ends_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="smr_outages",
            label="outage",
            row=row,
            target=target,
            transitions=OUTAGE_TRANSITIONS,
            audit_action="smroutage.status",
            entity="smr_outage",
            extra=extra,
        )
        return get_outage(store, code)
