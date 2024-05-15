"""Customer heat meters.

A heat meter sits on a substation with a unique serial and an exact
multiplier; one substation may carry several meters (heating and
hot water), but a serial belongs to one meter only. Readings live
in dh_readings, re-exported here so existing imports are unchanged.
"""

from __future__ import annotations

from solvara import dh_substations, entity, errors, validate
from solvara.dh_readings import READING_STATUSES as READING_STATUSES
from solvara.dh_readings import READING_TRANSITIONS as READING_TRANSITIONS
from solvara.dh_readings import add_reading as add_reading
from solvara.dh_readings import get_reading as get_reading
from solvara.dh_readings import list_readings as list_readings
from solvara.dh_readings import present_reading as present_reading
from solvara.dh_readings import reading_row as reading_row
from solvara.dh_readings import set_reading_status as set_reading_status
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import format_kwh, require_positive

METER_KINDS = ("ultrasonic", "electromagnetic", "mechanical")
METER_STATUSES = ("active", "faulty", "retired")
METER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("faulty", "retired"),
    "faulty": ("active", "retired"),
    "retired": (),
}

_METER_SELECT = (
    "SELECT dh_heat_meters.*, dh_substations.code AS substation_code,"
    " dh_networks.code AS network_code FROM dh_heat_meters"
    " JOIN dh_substations ON dh_substations.id = dh_heat_meters.substation_id"
    " JOIN dh_networks ON dh_networks.id = dh_substations.network_id"
)
_METER_SPEC: entity.Spec = (
    "code",
    ("substation", "substation_code"),
    ("network", "network_code"),
    "serial",
    "kind",
    "multiplier",
    "installed_on",
    "status",
    "retired_on",
    "created_by",
    *entity.SPEC_TAIL,
)
meter_row = entity.row_lookup(_METER_SELECT, "dh_heat_meters", "heat meter")


def present_meter(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _METER_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM dh_meter_readings WHERE meter_id = ?"
            "   AND status != 'void') AS readings,"
            " (SELECT COUNT(*) FROM dh_meter_readings WHERE meter_id = ?"
            "   AND status = 'verified') AS verified,"
            " (SELECT cumulative_wh FROM dh_meter_readings WHERE meter_id = ?"
            "   AND status != 'void' ORDER BY read_on DESC, id DESC LIMIT 1)"
            "   AS last_cumulative_wh,"
            " (SELECT MAX(read_on) FROM dh_meter_readings WHERE meter_id = ?"
            "   AND status != 'void') AS last_read_on",
            (row["id"],) * 4,
        )
    )
    presented["reading_count"] = int(totals["readings"])
    presented["verified_count"] = int(totals["verified"])
    presented["unverified_count"] = int(totals["readings"]) - int(totals["verified"])
    last = totals["last_cumulative_wh"]
    presented["last_cumulative_wh"] = int(last) if last is not None else None
    presented["last_cumulative_kwh"] = format_kwh(int(last)) if last is not None else None
    presented["last_read_on"] = totals["last_read_on"]
    return presented


get_meter = entity.derived_presenter(meter_row, present_meter)
list_meters = entity.presenting_lister(
    "list_meters",
    _METER_SELECT,
    _METER_SPEC,
    "dh_heat_meters.code",
    (
        ("substation_code", "dh_substations.code", validate.optional_code),
        ("network_code", "dh_networks.code", validate.optional_code),
        ("status", "dh_heat_meters.status", validate.choice_filter(METER_STATUSES, "status")),
        ("kind", "dh_heat_meters.kind", validate.choice_filter(METER_KINDS, "kind")),
    ),
    get_meter,
)


def add_meter(
    store: Store,
    actor: str,
    *,
    code: str,
    substation_code: str,
    serial: str,
    kind: str,
    multiplier: int,
    installed_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    serial = validate.require_name(serial, "serial", max_len=64)
    kind = validate.require_choice(kind, METER_KINDS, "kind")
    require_positive(multiplier, "multiplier")
    day = parse_day(installed_on, "installed_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        substation = dh_substations.require_live_substation(store, substation_code)
        clash = store.fetch_one("SELECT code FROM dh_heat_meters WHERE serial = ?", (serial,))
        if clash is not None:
            raise errors.ConflictError(
                f"serial {serial} already belongs to heat meter {clash['code']}",
                code="serial_duplicate",
            )
        return entity.create_row(
            store,
            actor,
            table="dh_heat_meters",
            label="heat meter",
            values={
                "code": code,
                "substation_id": substation["id"],
                "serial": serial,
                "kind": kind,
                "multiplier": multiplier,
                "installed_on": day,
                "status": "active",
                "retired_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="dhmeter.add",
            entity="dh_heat_meter",
            detail=f"{kind} meter at {substation_code}",
            present_row=lambda s, c: get_meter(s, c),
        )


def set_meter_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, METER_STATUSES, "status")
    day = parse_day(on, "on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = meter_row(store, code)
        entity.check_transition("heat meter", code, str(row["status"]), target, METER_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "retired":
            if day < str(row["installed_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes installed_on {row['installed_on']}",
                    code="retired_before_installed",
                )
            unverified = store.fetch_one(
                "SELECT code FROM dh_meter_readings WHERE meter_id = ?"
                " AND status = 'recorded' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if unverified is not None:
                raise errors.ConflictError(
                    f"heat meter {code} still has unverified reading {unverified['code']}",
                    code="meter_readings_unverified",
                )
            extra = {"retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="dh_heat_meters",
            label="heat meter",
            row=row,
            target=target,
            transitions=METER_TRANSITIONS,
            audit_action="dhmeter.status",
            entity="dh_heat_meter",
            extra=extra,
        )
        return get_meter(store, code)
