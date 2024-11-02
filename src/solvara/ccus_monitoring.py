"""CCUS monitoring wells and readings.

Split from ccus_storage at the monitoring seam: monitoring wells
hang off a storage site, and readings above the site pressure
limit are flagged, not refused — they are evidence. Re-exported
from ccus_storage so existing imports are unchanged.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, timedelta

from solvara import entity, errors, validate
from solvara.ccus_capture import PLANNED_STATUSES, PLANNED_TRANSITIONS
from solvara.ccus_storage import require_live_storage
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import require_non_negative, require_positive

MONITORING_KINDS = ("pressure", "groundwater", "soil_gas", "temperature")
READING_STATUSES = entity.RECORDED_VERIFIED_STATUSES
READING_TRANSITIONS = entity.RECORDED_VERIFIED_LIFECYCLE


_MONITOR_SELECT = (
    "SELECT ccus_monitoring_wells.*, ccus_storage_sites.code AS storage_code,"
    " ccus_storage_sites.status AS storage_status,"
    " ccus_storage_sites.max_pressure_milli_bar AS storage_max_pressure"
    " FROM ccus_monitoring_wells"
    " JOIN ccus_storage_sites ON ccus_storage_sites.id = ccus_monitoring_wells.storage_id"
)
_MONITOR_SPEC: entity.Spec = (
    "code",
    ("storage", "storage_code"),
    "name",
    "kind",
    "depth_milli_m",
    entity.milli_field("depth_m", "depth_milli_m"),
    "sampling_interval_days",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
monitor_row = entity.row_lookup(_MONITOR_SELECT, "ccus_monitoring_wells", "monitoring well")
require_active_monitor = entity.status_guard(
    monitor_row,
    "monitoring well",
    forbidden={"retired": ("monitoring_well_retired", "is retired")},
    required=("active", "monitoring_well_not_active", "; readings need an active well"),
)


def present_monitor(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _MONITOR_SPEC)
    latest = store.fetch_one(
        "SELECT read_on, pressure_milli_bar FROM ccus_monitoring_readings"
        " WHERE well_id = ? AND status != 'void'"
        " ORDER BY read_on DESC, code DESC LIMIT 1",
        (row["id"],),
    )
    presented["last_reading_on"] = latest["read_on"] if latest else None
    presented["last_pressure_milli_bar"] = int(latest["pressure_milli_bar"]) if latest else None
    presented["pressure_exceedance"] = bool(
        latest and int(latest["pressure_milli_bar"]) > int(row["storage_max_pressure"])
    )
    due = None
    if latest:
        due = (
            date.fromisoformat(str(latest["read_on"]))
            + timedelta(days=int(row["sampling_interval_days"]))
        ).isoformat()
    presented["next_due_on"] = due
    presented["overdue"] = bool(
        row["status"] == "active" and (due is None or due < now_utc().date().isoformat())
    )
    return presented


get_monitor = entity.derived_presenter(monitor_row, present_monitor)
list_monitors = entity.presenting_lister(
    "list_monitors",
    _MONITOR_SELECT,
    _MONITOR_SPEC,
    "ccus_monitoring_wells.code",
    (
        ("storage_code", "ccus_storage_sites.code", validate.optional_code),
        (
            "status",
            "ccus_monitoring_wells.status",
            validate.choice_filter(PLANNED_STATUSES, "status"),
        ),
        ("kind", "ccus_monitoring_wells.kind", validate.choice_filter(MONITORING_KINDS, "kind")),
    ),
    get_monitor,
)


def add_monitor(
    store: Store,
    actor: str,
    *,
    code: str,
    storage_code: str,
    name: str,
    kind: str,
    depth_milli_m: int,
    sampling_interval_days: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, MONITORING_KINDS, "kind")
    require_positive(depth_milli_m, "depth")
    if not 1 <= sampling_interval_days <= 366:
        raise errors.ValidationError(
            "sampling_interval must be 1..366 days", code="sampling_interval_out_of_range"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        storage = require_live_storage(store, storage_code)
        return entity.create_row(
            store,
            actor,
            table="ccus_monitoring_wells",
            label="monitoring well",
            values={
                "code": code,
                "storage_id": storage["id"],
                "name": name,
                "kind": kind,
                "depth_milli_m": depth_milli_m,
                "sampling_interval_days": sampling_interval_days,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="ccusmonwell.add",
            entity="ccus_monitoring_well",
            detail=f"{kind} monitoring well at {storage_code}",
            present_row=lambda s, c: get_monitor(s, c),
        )


def _monitor_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["storage_status"] == "retired":
            raise errors.ConflictError(
                f"storage site {row['storage_code']} is retired", code="storage_site_retired"
            )
        if target == "retired":
            found = store.fetch_one(
                "SELECT code FROM ccus_monitoring_readings WHERE well_id = ?"
                " AND status = 'recorded' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if found is not None:
                raise errors.ConflictError(
                    f"monitoring well {code} still has unverified reading {found['code']}",
                    code="monitor_readings_unverified",
                )

    return guard


set_monitor_status = entity.status_setter(
    PLANNED_STATUSES,
    table="ccus_monitoring_wells",
    label="monitoring well",
    lookup=monitor_row,
    transitions=PLANNED_TRANSITIONS,
    audit_action="ccusmonwell.status",
    entity="ccus_monitoring_well",
    get_one=get_monitor,
    guard_factory=_monitor_guard,
)

_READING_SELECT = (
    "SELECT ccus_monitoring_readings.*, ccus_monitoring_wells.code AS well_code,"
    " ccus_storage_sites.code AS storage_code,"
    " ccus_storage_sites.max_pressure_milli_bar AS storage_max_pressure"
    " FROM ccus_monitoring_readings"
    " JOIN ccus_monitoring_wells"
    "   ON ccus_monitoring_wells.id = ccus_monitoring_readings.well_id"
    " JOIN ccus_storage_sites"
    "   ON ccus_storage_sites.id = ccus_monitoring_wells.storage_id"
)
_READING_SPEC: entity.Spec = (
    "code",
    ("well", "well_code"),
    ("storage", "storage_code"),
    "read_on",
    "pressure_milli_bar",
    entity.milli_field("pressure_bar", "pressure_milli_bar"),
    "co2_bp",
    entity.bp_field("co2_percent", "co2_bp"),
    "temperature_tenths_c",
    entity.tenths_field("temperature_c", "temperature_tenths_c"),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
reading_row = entity.row_lookup(_READING_SELECT, "ccus_monitoring_readings", "monitoring reading")


def present_reading(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _READING_SPEC)
    presented["exceeds_pressure_limit"] = int(row["pressure_milli_bar"]) > int(
        row["storage_max_pressure"]
    )
    presented["pressure_headroom_milli_bar"] = int(row["storage_max_pressure"]) - int(
        row["pressure_milli_bar"]
    )
    return presented


get_reading = entity.derived_presenter(reading_row, present_reading)
list_readings = entity.presenting_lister(
    "list_readings",
    _READING_SELECT,
    _READING_SPEC,
    "ccus_monitoring_readings.read_on, ccus_monitoring_readings.code",
    (
        ("well_code", "ccus_monitoring_wells.code", validate.optional_code),
        ("storage_code", "ccus_storage_sites.code", validate.optional_code),
        (
            "status",
            "ccus_monitoring_readings.status",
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
    well_code: str,
    read_on: str,
    pressure_milli_bar: int,
    co2_bp: int,
    temperature_tenths_c: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(read_on, "read_on").isoformat()
    require_non_negative(pressure_milli_bar, "pressure")
    if not 0 <= co2_bp <= 10000:
        raise errors.ValidationError("co2 must be between 0% and 100%", code="co2_out_of_range")
    if not -200 <= temperature_tenths_c <= 2000:
        raise errors.ValidationError(
            "temperature must be between -20 and 200 C", code="temp_out_of_range"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        well = require_active_monitor(store, well_code)
        existing = store.fetch_one(
            "SELECT code FROM ccus_monitoring_readings"
            " WHERE well_id = ? AND read_on = ? AND status != 'void'",
            (well["id"], day),
        )
        if existing is not None:
            raise errors.ConflictError(
                f"monitoring well {well_code} already has reading {existing['code']} on {day}",
                code="monitoring_reading_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="ccus_monitoring_readings",
            label="monitoring reading",
            values={
                "code": code,
                "well_id": well["id"],
                "read_on": day,
                "pressure_milli_bar": pressure_milli_bar,
                "co2_bp": co2_bp,
                "temperature_tenths_c": temperature_tenths_c,
                "status": "recorded",
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="ccusmonreading.add",
            entity="ccus_monitoring_reading",
            detail=f"reading at {well_code} on {day}",
            present_row=lambda s, c: get_reading(s, c),
        )


_READING_DECISION = entity.DatedDecision(
    anchor_column="read_on",
    audit_action="ccusmonreading.status",
    before_code="verified_before_read",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="ccus_monitoring_reading",
    label="monitoring reading",
    message="monitoring reading {code} was recorded by {actor};" " a second person must verify it",
    on_column="verified_on",
    table="ccus_monitoring_readings",
    transitions=READING_TRANSITIONS,
)


def set_reading_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, READING_STATUSES, "status")
    return entity.second_person_dated_status(
        store,
        actor,
        lookup=reading_row,
        get_one=get_reading,
        code=code,
        target=target,
        on=on,
        decision=_READING_DECISION,
    )
