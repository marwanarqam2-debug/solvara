"""Thermal-runaway detection events and off-gas monitoring.

Split from ``bessfire_detection`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``bessfire_detection``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.bessfire_enclosures import require_live_enclosure
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import require_non_negative

THERMAL_SOURCES = ("cell_sensor", "bms", "thermal_camera", "gas_sensor", "manual")
SEVERITIES = ("minor", "major", "critical")
RECORD_STATUSES = entity.RECORDED_VERIFIED_STATUSES
RECORD_TRANSITIONS = entity.RECORDED_VERIFIED_LIFECYCLE
GASES = ("hydrogen", "carbon_monoxide", "hydrogen_fluoride", "voc", "methane")
# Classification floors, tenths of a degree (rate per minute).
RUNAWAY_PEAK_TENTHS_C = 1500
RUNAWAY_RISE_TENTHS_C_MIN = 100
ALARM_PEAK_TENTHS_C = 800
ALARM_RISE_TENTHS_C_MIN = 20
_SEVERITY_FLOOR = {"watch": "minor", "alarm": "major", "runaway": "critical"}


def classification(peak_tenths_c: int, rise_tenths_c_min: int) -> str:
    """Derived thermal classification from peak and rate of rise."""
    if peak_tenths_c >= RUNAWAY_PEAK_TENTHS_C or rise_tenths_c_min >= RUNAWAY_RISE_TENTHS_C_MIN:
        return "runaway"
    if peak_tenths_c >= ALARM_PEAK_TENTHS_C or rise_tenths_c_min >= ALARM_RISE_TENTHS_C_MIN:
        return "alarm"
    return "watch"


_THERMAL_SELECT = (
    "SELECT bf_thermal_events.*, bf_enclosures.code AS enclosure_code"
    " FROM bf_thermal_events"
    " JOIN bf_enclosures ON bf_enclosures.id = bf_thermal_events.enclosure_id"
)
_THERMAL_SPEC: entity.Spec = (
    "code",
    ("enclosure", "enclosure_code"),
    "source",
    "detected_on",
    "rack_ref",
    "peak_temp_tenths_c",
    entity.tenths_field("peak_temp_c", "peak_temp_tenths_c"),
    "rise_tenths_c_min",
    entity.tenths_field("rise_c_min", "rise_tenths_c_min"),
    "severity",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
thermal_row = entity.row_lookup(_THERMAL_SELECT, "bf_thermal_events", "thermal event")


def present_thermal(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _THERMAL_SPEC)
    presented["classification"] = classification(
        int(row["peak_temp_tenths_c"]), int(row["rise_tenths_c_min"])
    )
    return presented


get_thermal = entity.derived_presenter(thermal_row, present_thermal)
list_thermal = entity.presenting_lister(
    "list_thermal",
    _THERMAL_SELECT,
    _THERMAL_SPEC,
    "bf_thermal_events.detected_on, bf_thermal_events.code",
    (
        ("enclosure_code", "bf_enclosures.code", validate.optional_code),
        ("source", "bf_thermal_events.source", validate.choice_filter(THERMAL_SOURCES, "source")),
        ("severity", "bf_thermal_events.severity", validate.choice_filter(SEVERITIES, "severity")),
        ("status", "bf_thermal_events.status", validate.choice_filter(RECORD_STATUSES, "status")),
    ),
    get_thermal,
)


def add_thermal(
    store: Store,
    actor: str,
    *,
    code: str,
    enclosure_code: str,
    source: str,
    detected_on: str,
    rack_ref: str,
    peak_temp_tenths_c: int,
    rise_tenths_c_min: int,
    severity: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    source = validate.require_choice(source, THERMAL_SOURCES, "source")
    severity = validate.require_choice(severity, SEVERITIES, "severity")
    day = parse_day(detected_on, "detected_on").isoformat()
    rack_ref = validate.require_name(rack_ref, "rack_ref")
    if not -400 <= peak_temp_tenths_c <= 4000:
        raise errors.ValidationError(
            "peak_temp must be between -40.0C and 400.0C",
            code="peak_temp_out_of_range",
        )
    require_non_negative(rise_tenths_c_min, "rise")
    derived = classification(peak_temp_tenths_c, rise_tenths_c_min)
    floor = _SEVERITY_FLOOR[derived]
    if SEVERITIES.index(severity) < SEVERITIES.index(floor):
        raise errors.ValidationError(
            f"a {derived} event is at least {floor}; severity {severity}"
            " understates the detection and is refused",
            code="severity_below_floor",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        enclosure = require_live_enclosure(store, enclosure_code)
        if day < str(enclosure["commissioned_on"]):
            raise errors.ValidationError(
                f"detected_on {day} precedes enclosure commissioning"
                f" {enclosure['commissioned_on']}",
                code="detected_before_commissioning",
            )
        clash = store.fetch_one(
            "SELECT code FROM bf_thermal_events WHERE enclosure_id = ?"
            " AND rack_ref = ? AND detected_on = ? AND status != 'void'"
            " ORDER BY code LIMIT 1",
            (enclosure["id"], rack_ref, day),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"enclosure {enclosure_code} rack {rack_ref} already has"
                f" thermal event {clash['code']} on {day}",
                code="thermal_event_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="bf_thermal_events",
            label="thermal event",
            values={
                "code": code,
                "enclosure_id": enclosure["id"],
                "source": source,
                "detected_on": day,
                "rack_ref": rack_ref,
                "peak_temp_tenths_c": peak_temp_tenths_c,
                "rise_tenths_c_min": rise_tenths_c_min,
                "severity": severity,
                "status": "recorded",
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="bfthermal.add",
            entity="bf_thermal_event",
            detail=f"{derived} on {enclosure_code} {rack_ref}",
            present_row=lambda s, c: get_thermal(s, c),
        )
