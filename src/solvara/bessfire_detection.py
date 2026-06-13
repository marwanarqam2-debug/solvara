"""Thermal-runaway detection events and off-gas monitoring.

A thermal event records what the detection chain saw: source,
rack, peak cell temperature and rate of rise. The classification
(watch/alarm/runaway) derives from those two numbers and a
severity filed below the derived floor is refused, so a runaway
cannot be paperworked down to minor. Gas readings record one
sensor's concentration against its alarm threshold; exceedance
and the ratio to threshold derive in presentation and the reading
is never edited down to the threshold. Both registers verify
second-person, final.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.bessfire_enclosures import require_live_enclosure
from solvara.entity_decisions import second_person_dated_status
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive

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


def _verified_decision(
    *, table: str, label: str, entity_name: str, action: str, anchor: str
) -> entity.DatedDecision:
    return entity.DatedDecision(
        anchor_column=anchor,
        audit_action=action,
        before_code="verified_before_recorded",
        by_column="verified_by",
        date_label="verified_on",
        decisive="verified",
        entity=entity_name,
        label=label,
        message=f"{label} {{code}} was recorded by {{actor}}; a second person must verify it",
        on_column="verified_on",
        table=table,
        transitions=RECORD_TRANSITIONS,
    )


_THERMAL_DECISION = _verified_decision(
    table="bf_thermal_events",
    label="thermal event",
    entity_name="bf_thermal_event",
    action="bfthermal.status",
    anchor="detected_on",
)


def set_thermal_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, RECORD_STATUSES, "status")
    day_or_today(on, "on")
    return second_person_dated_status(
        store,
        actor,
        lookup=thermal_row,
        get_one=get_thermal,
        code=code,
        target=target,
        on=on,
        decision=_THERMAL_DECISION,
    )


_GAS_SELECT = (
    "SELECT bf_gas_readings.*, bf_enclosures.code AS enclosure_code"
    " FROM bf_gas_readings"
    " JOIN bf_enclosures ON bf_enclosures.id = bf_gas_readings.enclosure_id"
)
_GAS_SPEC: entity.Spec = (
    "code",
    ("enclosure", "enclosure_code"),
    "gas",
    "sensor",
    "sampled_on",
    "concentration_ppm",
    "threshold_ppm",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
gas_row = entity.row_lookup(_GAS_SELECT, "bf_gas_readings", "gas reading")


def present_gas(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _GAS_SPEC)
    concentration = int(row["concentration_ppm"])
    threshold = int(row["threshold_ppm"])
    presented["exceeds_threshold"] = concentration > threshold
    presented["headroom_ppm"] = threshold - concentration
    presented["threshold_ratio_bp"] = ratio_bp(concentration, threshold)
    return presented


get_gas = entity.derived_presenter(gas_row, present_gas)
list_gas = entity.presenting_lister(
    "list_gas",
    _GAS_SELECT,
    _GAS_SPEC,
    "bf_gas_readings.sampled_on, bf_gas_readings.code",
    (
        ("enclosure_code", "bf_enclosures.code", validate.optional_code),
        ("gas", "bf_gas_readings.gas", validate.choice_filter(GASES, "gas")),
        ("status", "bf_gas_readings.status", validate.choice_filter(RECORD_STATUSES, "status")),
    ),
    get_gas,
)


def add_gas(
    store: Store,
    actor: str,
    *,
    code: str,
    enclosure_code: str,
    gas: str,
    sensor: str,
    sampled_on: str,
    concentration_ppm: int,
    threshold_ppm: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    gas = validate.require_choice(gas, GASES, "gas")
    sensor = validate.require_name(sensor, "sensor")
    day = parse_day(sampled_on, "sampled_on").isoformat()
    require_non_negative(concentration_ppm, "concentration")
    require_positive(threshold_ppm, "threshold")
    note = validate.optional_text(note, "note")
    with store.transaction():
        enclosure = require_live_enclosure(store, enclosure_code)
        if day < str(enclosure["commissioned_on"]):
            raise errors.ValidationError(
                f"sampled_on {day} precedes enclosure commissioning"
                f" {enclosure['commissioned_on']}",
                code="sampled_before_commissioning",
            )
        clash = store.fetch_one(
            "SELECT code FROM bf_gas_readings WHERE enclosure_id = ?"
            " AND sensor = ? AND gas = ? AND sampled_on = ?"
            " AND status != 'void' ORDER BY code LIMIT 1",
            (enclosure["id"], sensor, gas, day),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"sensor {sensor} already has a {gas} reading" f" {clash['code']} on {day}",
                code="gas_reading_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="bf_gas_readings",
            label="gas reading",
            values={
                "code": code,
                "enclosure_id": enclosure["id"],
                "gas": gas,
                "sensor": sensor,
                "sampled_on": day,
                "concentration_ppm": concentration_ppm,
                "threshold_ppm": threshold_ppm,
                "status": "recorded",
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="bfgas.add",
            entity="bf_gas_reading",
            detail=f"{gas} {concentration_ppm}ppm on {enclosure_code}",
            present_row=lambda s, c: get_gas(s, c),
        )


_GAS_DECISION = _verified_decision(
    table="bf_gas_readings",
    label="gas reading",
    entity_name="bf_gas_reading",
    action="bfgas.status",
    anchor="sampled_on",
)


def set_gas_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, RECORD_STATUSES, "status")
    day_or_today(on, "on")
    return second_person_dated_status(
        store,
        actor,
        lookup=gas_row,
        get_one=get_gas,
        code=code,
        target=target,
        on=on,
        decision=_GAS_DECISION,
    )
