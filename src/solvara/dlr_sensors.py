"""Line sensors: the instruments a dynamic rating stands on.

Weather stations, conductor-temperature, sag/tension, current,
vibration and ice sensors watch individual spans. A sensor may go
active only while its calibration is still in date — an expired
instrument feeding a rating is worse than no instrument, because
the rating looks measured when it is not. The capacity report
counts active, in-calibration sensors per line.
"""

from __future__ import annotations

from solvara import dlr_lines as lines
from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day, today_iso
from solvara.units import require_bp

SENSOR_KINDS = (
    "weather_station",
    "conductor_temperature",
    "sag_tension",
    "current",
    "vibration",
    "ice",
)
SENSOR_STATUSES = ("planned", "active", "maintenance", "retired")
SENSOR_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("active", "retired"),
    "active": ("maintenance", "retired"),
    "maintenance": ("active", "retired"),
    "retired": (),
}

_SELECT = (
    "SELECT dlr_sensors.*, dlr_lines.code AS line_code,"
    " dlr_lines.status AS line_status FROM dlr_sensors"
    " JOIN dlr_lines ON dlr_lines.id = dlr_sensors.line_id"
)
_SPEC: entity.Spec = (
    "code",
    ("line", "line_code"),
    "line_status",
    "kind",
    "span_ref",
    "installed_on",
    "calibration_due_on",
    "accuracy_bp",
    entity.bp_field("accuracy_percent", "accuracy_bp"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
sensor_row = entity.row_lookup(_SELECT, "dlr_sensors", "line sensor", "dlr_sensor_not_found")
get_sensor = entity.presenter(sensor_row, _SPEC)
list_sensors = entity.lister(
    "list_sensors",
    _SELECT,
    _SPEC,
    "dlr_sensors.calibration_due_on, dlr_sensors.code",
    (
        ("line_code", "dlr_lines.code", validate.optional_code),
        ("status", "dlr_sensors.status", validate.choice_filter(SENSOR_STATUSES, "status")),
        ("kind", "dlr_sensors.kind", validate.choice_filter(SENSOR_KINDS, "kind")),
    ),
)


def add_sensor(
    store: Store,
    actor: str,
    *,
    code: str,
    line_code: str,
    kind: str,
    span_ref: str,
    installed_on: str,
    calibration_due_on: str,
    accuracy_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, SENSOR_KINDS, "kind")
    span_ref = validate.require_name(span_ref, "span_ref")
    installed = parse_day(installed_on, "installed_on").isoformat()
    calibration_due = parse_day(calibration_due_on, "calibration_due_on").isoformat()
    if calibration_due <= installed:
        raise errors.ValidationError(
            "calibration_due_on must fall after installed_on",
            code="dlr_calibration_window_invalid",
        )
    require_bp(accuracy_bp, "accuracy", positive=True)
    note = validate.optional_text(note, "note")
    with store.transaction():
        line = lines.require_line(store, line_code)
        return entity.create_row(
            store,
            actor,
            table="dlr_sensors",
            label="line sensor",
            values={
                "code": code,
                "line_id": line["id"],
                "kind": kind,
                "span_ref": span_ref,
                "installed_on": installed,
                "calibration_due_on": calibration_due,
                "accuracy_bp": accuracy_bp,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="dlrsensor.add",
            entity="dlr_sensor",
            detail=f"{line_code} {kind} span {span_ref}",
            lookup=sensor_row,
            spec=_SPEC,
        )


def set_sensor_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, SENSOR_STATUSES, "status")

    def guard(row: Row) -> None:
        if target == "active" and str(row["calibration_due_on"]) < today_iso():
            raise errors.ConflictError(
                f"line sensor {code} calibration expired"
                f" {row['calibration_due_on']}",
                code="dlr_sensor_calibration_expired",
            )

    return entity.lifecycle_status(
        store,
        actor,
        table="dlr_sensors",
        label="line sensor",
        lookup=sensor_row,
        code=code,
        target=target,
        transitions=SENSOR_TRANSITIONS,
        audit_action="dlrsensor.status",
        entity="dlr_sensor",
        spec=_SPEC,
        guard=guard,
    )
