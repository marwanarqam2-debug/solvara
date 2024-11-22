"""Subsea inspections and marine-growth cleaning.

Inspections cover the mooring lines and subsea cables as well as
the device itself: scheduled against a live device (and, for
mooring and cable kinds, against a matching cable or line on that
device), completed second-person with a pass/attention/fail result,
the marine-growth coverage and any cable exposure in exact units,
a finding whenever the result is not a pass, and the next due date.
Growth at or above the device's cleaning trigger is flagged on the
inspection itself, so the cleaning-due report reads the device's
own promise back.

Cleaning is planned, approved second-person and completed by a
third hand with growth before/after, removed mass, cost and
downtime; growth after may not exceed growth before, so a cleaning
that made fouling worse cannot be recorded as done.
"""

from __future__ import annotations

from solvara import entity, errors, tidal, validate
from solvara.entity_lifecycle import (
    apply_status_change,
    check_transition,
    require_second_person,
)
from solvara.entity_present import (
    Spec,
    bp_field,
    derived_presenter,
    milli_field,
    present,
)
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.tidal_cleaning import CLEANING_METHODS as CLEANING_METHODS
from solvara.tidal_cleaning import CLEANING_STATUSES as CLEANING_STATUSES
from solvara.tidal_cleaning import CLEANING_TRANSITIONS as CLEANING_TRANSITIONS
from solvara.tidal_cleaning import add_cleaning as add_cleaning
from solvara.tidal_cleaning import cleaning_row as cleaning_row
from solvara.tidal_cleaning import get_cleaning as get_cleaning
from solvara.tidal_cleaning import list_cleanings as list_cleanings
from solvara.tidal_cleaning import present_cleaning as present_cleaning
from solvara.tidal_cleaning import set_cleaning_status as set_cleaning_status
from solvara.timeutil import parse_day
from solvara.units import (
    require_bp,
    require_non_negative,
)

INSPECTION_KINDS = ("mooring", "cable", "connector", "foundation", "scour", "device")
INSPECTION_METHODS = ("rov", "diver", "sonar", "visual")
INSPECTION_STATUSES = ("scheduled", "completed", "cancelled")
INSPECTION_RESULTS = ("pass", "attention", "fail")
INSPECTION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "scheduled": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
_INSPECTION_SELECT = (
    "SELECT subsea_inspections.*, tidal_devices.code AS device_code,"
    " tidal_devices.cleaning_trigger_bp AS cleaning_trigger_bp,"
    " tidal_cables.code AS cable_code, sites.code AS site_code"
    " FROM subsea_inspections"
    " JOIN tidal_devices ON tidal_devices.id = subsea_inspections.device_id"
    " JOIN sites ON sites.id = tidal_devices.site_id"
    " LEFT JOIN tidal_cables ON tidal_cables.id = subsea_inspections.cable_id"
)
_INSPECTION_SPEC: Spec = (
    "code",
    ("device", "device_code"),
    ("site", "site_code"),
    ("cable", "cable_code"),
    "kind",
    "method",
    "scheduled_on",
    "status",
    "created_by",
    "completed_by",
    "completed_on",
    "result",
    "marine_growth_bp",
    bp_field("marine_growth_percent", "marine_growth_bp", optional=True),
    "exposure_milli_m",
    milli_field("exposure_m", "exposure_milli_m", optional=True),
    "next_due_on",
    "finding",
    *entity.SPEC_TAIL,
)
inspection_row = entity.row_lookup(_INSPECTION_SELECT, "subsea_inspections", "subsea inspection")


def present_inspection(_store: Store, row: Row) -> Payload:
    presented = present(row, _INSPECTION_SPEC)
    growth = row["marine_growth_bp"]
    presented["cleaning_trigger_bp"] = int(row["cleaning_trigger_bp"])
    presented["growth_exceeds_trigger"] = bool(
        growth is not None and int(growth) >= int(row["cleaning_trigger_bp"])
    )
    return presented


get_inspection = derived_presenter(inspection_row, present_inspection)

list_inspections = entity.presenting_lister(
    "list_inspections",
    _INSPECTION_SELECT,
    _INSPECTION_SPEC,
    "subsea_inspections.scheduled_on, subsea_inspections.code",
    (
        ("device_code", "tidal_devices.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("cable_code", "tidal_cables.code", validate.optional_code),
        (
            "status",
            "subsea_inspections.status",
            validate.choice_filter(INSPECTION_STATUSES, "status"),
        ),
        ("kind", "subsea_inspections.kind", validate.choice_filter(INSPECTION_KINDS, "kind")),
        (
            "result",
            "subsea_inspections.result",
            validate.choice_filter(INSPECTION_RESULTS, "result"),
        ),
    ),
    get_inspection,
)


def _resolve_cable(store: Store, device: Row, kind: str, cable_code: str | None) -> int | None:
    if kind in ("mooring", "cable") and cable_code is None:
        raise errors.ValidationError(
            f"a {kind} inspection must name the {'mooring line' if kind == 'mooring' else 'cable'}",
            code="inspection_cable_required",
        )
    if cable_code is None:
        return None
    cable = tidal.cable_row(store, cable_code)
    if int(cable["device_id"]) != int(device["id"]):
        raise errors.ConflictError(
            f"cable {cable_code} is not on device {device['code']}",
            code="cable_device_mismatch",
        )
    if cable["status"] == "retired":
        raise errors.ConflictError(f"cable {cable_code} is retired", code="cable_retired")
    if kind == "mooring" and cable["kind"] != "mooring_line":
        raise errors.ConflictError(
            f"a mooring inspection needs a mooring line, not a {cable['kind']}",
            code="inspection_cable_kind",
        )
    if kind == "cable" and cable["kind"] == "mooring_line":
        raise errors.ConflictError(
            "a cable inspection needs a cable, not a mooring line",
            code="inspection_cable_kind",
        )
    return int(cable["id"])


def add_inspection(
    store: Store,
    actor: str,
    *,
    code: str,
    device_code: str,
    kind: str,
    method: str,
    scheduled_on: str,
    cable_code: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, INSPECTION_KINDS, "kind")
    method = validate.require_choice(method, INSPECTION_METHODS, "method")
    day = parse_day(scheduled_on, "scheduled_on")
    note = validate.optional_text(note, "note")
    with store.transaction():
        device = tidal.require_live_device(store, device_code)
        cable_id = _resolve_cable(store, device, kind, cable_code)
        return entity.create_row(
            store,
            actor,
            table="subsea_inspections",
            label="subsea inspection",
            values={
                "code": code,
                "device_id": device["id"],
                "cable_id": cable_id,
                "kind": kind,
                "method": method,
                "scheduled_on": day.isoformat(),
                "status": "scheduled",
                "created_by": actor,
                "note": note,
            },
            audit_action="subseainspect.add",
            entity="subsea_inspection",
            detail=f"{kind} inspection of {device_code} on {day} via {method}",
            present_row=lambda s, c: get_inspection(s, c),
        )


def set_inspection_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    result: str | None = None,
    marine_growth_bp: int | None = None,
    exposure_milli_m: int | None = None,
    next_due_on: str | None = None,
    finding: str = "",
) -> Payload:
    """scheduled -> completed (second person, findings) or cancelled."""
    target = validate.require_choice(status, INSPECTION_STATUSES, "status")
    with store.transaction():
        row = inspection_row(store, code)
        check_transition(
            "subsea inspection", code, str(row["status"]), target, INSPECTION_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "completed":
            require_second_person(
                row["created_by"],
                actor,
                f"subsea inspection {code} was scheduled by {actor};"
                " a second person must complete it",
            )
            if result is None or marine_growth_bp is None or exposure_milli_m is None:
                raise errors.ValidationError(
                    "completing an inspection needs result, marine growth and exposure",
                    code="findings_required",
                )
            checked = validate.require_choice(result, INSPECTION_RESULTS, "result")
            require_bp(marine_growth_bp, "marine_growth")
            require_non_negative(exposure_milli_m, "exposure")
            if exposure_milli_m and row["kind"] not in ("mooring", "cable"):
                raise errors.ValidationError(
                    "exposure belongs to mooring and cable inspections",
                    code="exposure_not_applicable",
                )
            finding = validate.optional_text(finding, "finding")
            if checked != "pass" and not finding:
                raise errors.ValidationError(
                    f"a {checked} inspection must state its finding", code="finding_required"
                )
            day = parse_day(on, "completed_on") if on else parse_day(str(row["scheduled_on"]))
            if day < parse_day(str(row["scheduled_on"])):
                raise errors.ValidationError(
                    "completed_on precedes the scheduled date", code="completed_before_scheduled"
                )
            if next_due_on is None:
                raise errors.ValidationError(
                    "completing an inspection needs its next due date", code="next_due_required"
                )
            due = parse_day(next_due_on, "next_due_on")
            if due <= day:
                raise errors.ValidationError(
                    "next_due_on must be after completion", code="next_due_not_after"
                )
            extra = {
                "completed_by": actor,
                "completed_on": day.isoformat(),
                "result": checked,
                "marine_growth_bp": marine_growth_bp,
                "exposure_milli_m": exposure_milli_m,
                "next_due_on": due.isoformat(),
                "finding": finding,
            }
        apply_status_change(
            store,
            actor,
            table="subsea_inspections",
            label="subsea inspection",
            row=row,
            target=target,
            transitions=INSPECTION_TRANSITIONS,
            audit_action="subseainspect.status",
            entity="subsea_inspection",
            extra=extra,
        )
        return get_inspection(store, code)
