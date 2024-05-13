"""CCUS storage sites, injection and monitoring wells, leakage.

A storage site carries total capacity, the aggregate injection-rate
cap its active wells may not sum beyond, the maximum reservoir
pressure every injection and monitoring reading is judged against,
and the permit expiry activation is refused past. Stored CO2 is
derived, never stored as a counter: confirmed/locked injections
minus leakage-event estimates, so the ledger and the headline can
never disagree. Injections confirm second-person only while the
well and site are active, the permit is in force on the injection
day, pressure sits inside both well and site limits, and the site
still has room. Monitoring readings above the site pressure limit
are flagged, not refused — they are evidence. A leakage event may
not estimate more CO2 than is stored, and closing one is
second-person.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, timedelta

from solvara import entity, errors, sites, validate
from solvara.ccus_capture import PLANNED_STATUSES, PLANNED_TRANSITIONS
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, now_utc, parse_day
from solvara.units import format_tonnes, ratio_bp, require_non_negative, require_positive

GEOLOGIES = ("saline_aquifer", "depleted_gas", "depleted_oil", "basalt", "coal_seam")
STORAGE_STATUSES = ("draft", "active", "suspended", "retired")
STORAGE_TRANSITIONS = entity.DRAFT_ACTIVE_LIFECYCLE
MONITORING_KINDS = ("pressure", "groundwater", "soil_gas", "temperature")
READING_STATUSES = ("recorded", "verified", "void")
READING_TRANSITIONS = entity.RECORDED_VERIFIED_LIFECYCLE
INJECTION_STATUSES = ("draft", "confirmed", "locked")
INJECTION_TRANSITIONS = entity.CONFIRMED_LOCKED_LIFECYCLE
LEAK_SOURCES = ("injection_well", "monitoring_well", "caprock", "pipeline", "unknown")
LEAK_SEVERITIES = ("minor", "major", "critical")
LEAK_STATUSES = ("reported", "investigating", "contained", "remediated", "closed")
LEAK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "reported": ("investigating", "contained"),
    "investigating": ("contained",),
    "contained": ("remediated",),
    "remediated": ("closed",),
    "closed": (),
}
OPEN_LEAK_STATUSES = ("reported", "investigating", "contained", "remediated")


def stored_grams(store: Store, storage_id: object) -> int:
    """Net stored CO2: confirmed injections minus leakage estimates."""
    row = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COALESCE(SUM(quantity_grams), 0) FROM ccus_injections"
            "   JOIN ccus_injection_wells"
            "     ON ccus_injection_wells.id = ccus_injections.well_id"
            "   WHERE ccus_injection_wells.storage_id = ?"
            "   AND ccus_injections.status IN ('confirmed','locked')) AS injected,"
            " (SELECT COALESCE(SUM(estimated_grams), 0)"
            "   FROM ccus_leakage_events WHERE storage_id = ?) AS leaked",
            (storage_id, storage_id),
        )
    )
    return int(row["injected"]) - int(row["leaked"])


_STORAGE_SELECT = (
    "SELECT ccus_storage_sites.*, sites.code AS site_code,"
    " sites.status AS site_status FROM ccus_storage_sites"
    " JOIN sites ON sites.id = ccus_storage_sites.site_id"
)
_STORAGE_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "geology",
    "capacity_grams",
    entity.tonnes_field("capacity_tonnes", "capacity_grams"),
    "max_injection_grams_per_day",
    entity.tonnes_field("max_injection_tonnes_per_day", "max_injection_grams_per_day"),
    "max_pressure_milli_bar",
    entity.milli_field("max_pressure_bar", "max_pressure_milli_bar"),
    "permit_expires_on",
    "status",
    "commissioned_on",
    "created_by",
    *entity.SPEC_TAIL,
)
storage_row = entity.row_lookup(_STORAGE_SELECT, "ccus_storage_sites", "storage site")
require_live_storage = entity.status_guard(
    storage_row,
    "storage site",
    forbidden={"retired": ("storage_site_retired", "is retired")},
)
require_active_storage = entity.status_guard(
    storage_row,
    "storage site",
    forbidden={"retired": ("storage_site_retired", "is retired")},
    required=("active", "storage_site_not_active", "; injection needs an active storage site"),
)


def present_storage(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _STORAGE_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM ccus_injection_wells WHERE storage_id = ?"
            "   AND status = 'active') AS wells,"
            " (SELECT COALESCE(SUM(max_rate_grams_per_day), 0)"
            "   FROM ccus_injection_wells WHERE storage_id = ?"
            "   AND status = 'active') AS rate,"
            " (SELECT COUNT(*) FROM ccus_monitoring_wells WHERE storage_id = ?"
            "   AND status = 'active') AS monitors,"
            " (SELECT COUNT(*) FROM ccus_leakage_events WHERE storage_id = ?"
            "   AND status != 'closed') AS open_leaks,"
            " (SELECT COUNT(*) FROM ccus_leakage_events WHERE storage_id = ?"
            "   AND status != 'closed' AND severity IN ('major','critical'))"
            "   AS serious_leaks",
            (row["id"],) * 5,
        )
    )
    stored = stored_grams(store, row["id"])
    presented["stored_grams"] = stored
    presented["stored_tonnes"] = format_tonnes(stored)
    presented["fill_bp"] = ratio_bp(stored, int(row["capacity_grams"]))
    presented["headroom_grams"] = int(row["capacity_grams"]) - stored
    presented["active_injection_wells"] = int(totals["wells"])
    presented["active_rate_grams_per_day"] = int(totals["rate"])
    presented["rate_cover_bp"] = ratio_bp(
        int(totals["rate"]), int(row["max_injection_grams_per_day"])
    )
    presented["active_monitoring_wells"] = int(totals["monitors"])
    presented["open_leakage_events"] = int(totals["open_leaks"])
    presented["open_serious_leaks"] = int(totals["serious_leaks"])
    return presented


get_storage = entity.derived_presenter(storage_row, present_storage)
list_storage = entity.presenting_lister(
    "list_storage",
    _STORAGE_SELECT,
    _STORAGE_SPEC,
    "ccus_storage_sites.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "ccus_storage_sites.status",
            validate.choice_filter(STORAGE_STATUSES, "status"),
        ),
        ("geology", "ccus_storage_sites.geology", validate.choice_filter(GEOLOGIES, "geology")),
    ),
    get_storage,
)


def add_storage(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    geology: str,
    capacity_grams: int,
    max_injection_grams_per_day: int,
    max_pressure_milli_bar: int,
    permit_expires_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    geology = validate.require_choice(geology, GEOLOGIES, "geology")
    require_positive(capacity_grams, "capacity")
    require_positive(max_injection_grams_per_day, "max_injection")
    require_positive(max_pressure_milli_bar, "max_pressure")
    permit = parse_day(permit_expires_on, "permit_expires_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="ccus_storage_sites",
            label="storage site",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "geology": geology,
                "capacity_grams": capacity_grams,
                "max_injection_grams_per_day": max_injection_grams_per_day,
                "max_pressure_milli_bar": max_pressure_milli_bar,
                "permit_expires_on": permit,
                "status": "draft",
                "commissioned_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="ccusstorage.add",
            entity="ccus_storage_site",
            detail=f"{geology} storage at {site_code}",
            present_row=lambda s, c: get_storage(s, c),
        )


def set_storage_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, STORAGE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = storage_row(store, code)
        entity.check_transition(
            "storage site", code, str(row["status"]), target, STORAGE_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "active":
            if row["site_status"] == "decommissioned":
                raise errors.ConflictError(
                    f"site {row['site_code']} is decommissioned", code="site_closed"
                )
            if day > str(row["permit_expires_on"]):
                raise errors.ConflictError(
                    f"storage permit for {code} expired on {row['permit_expires_on']}",
                    code="storage_permit_expired",
                )
            if row["commissioned_on"] is None:
                extra = {"commissioned_on": day}
        if target == "retired":
            for sql, label, error in (
                (
                    "SELECT code FROM ccus_injection_wells WHERE storage_id = ?"
                    " AND status != 'retired' ORDER BY code LIMIT 1",
                    "live injection well",
                    "storage_wells_live",
                ),
                (
                    "SELECT code FROM ccus_monitoring_wells WHERE storage_id = ?"
                    " AND status != 'retired' ORDER BY code LIMIT 1",
                    "live monitoring well",
                    "storage_monitors_live",
                ),
                (
                    "SELECT code FROM ccus_leakage_events WHERE storage_id = ?"
                    " AND status != 'closed' ORDER BY code LIMIT 1",
                    "open leakage event",
                    "storage_leaks_open",
                ),
                (
                    "SELECT code FROM ccus_transport_routes WHERE storage_id = ?"
                    " AND status != 'retired' ORDER BY code LIMIT 1",
                    "live transport route",
                    "storage_routes_live",
                ),
            ):
                found = store.fetch_one(sql, (row["id"],))
                if found is not None:
                    raise errors.ConflictError(
                        f"storage site {code} still has {label} {found['code']}", code=error
                    )
        entity.apply_status_change(
            store,
            actor,
            table="ccus_storage_sites",
            label="storage site",
            row=row,
            target=target,
            transitions=STORAGE_TRANSITIONS,
            audit_action="ccusstorage.status",
            entity="ccus_storage_site",
            extra=extra,
        )
        return get_storage(store, code)


_WELL_SELECT = (
    "SELECT ccus_injection_wells.*, ccus_storage_sites.code AS storage_code,"
    " ccus_storage_sites.status AS storage_status,"
    " ccus_storage_sites.max_injection_grams_per_day AS storage_rate_cap,"
    " ccus_storage_sites.max_pressure_milli_bar AS storage_max_pressure"
    " FROM ccus_injection_wells"
    " JOIN ccus_storage_sites ON ccus_storage_sites.id = ccus_injection_wells.storage_id"
)
_WELL_SPEC: entity.Spec = (
    "code",
    ("storage", "storage_code"),
    "name",
    "max_rate_grams_per_day",
    entity.tonnes_field("max_rate_tonnes_per_day", "max_rate_grams_per_day"),
    "max_pressure_milli_bar",
    entity.milli_field("max_pressure_bar", "max_pressure_milli_bar"),
    "depth_milli_m",
    entity.milli_field("depth_m", "depth_milli_m"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
well_row = entity.row_lookup(_WELL_SELECT, "ccus_injection_wells", "injection well")
require_active_well = entity.status_guard(
    well_row,
    "injection well",
    forbidden={"retired": ("injection_well_retired", "is retired")},
    required=("active", "injection_well_not_active", "; injection needs an active well"),
)


def present_well(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _WELL_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(quantity_grams), 0) AS injected,"
            " COUNT(*) AS records FROM ccus_injections"
            " WHERE well_id = ? AND status IN ('confirmed','locked')",
            (row["id"],),
        )
    )
    presented["injected_grams"] = int(totals["injected"])
    presented["injected_tonnes"] = format_tonnes(int(totals["injected"]))
    presented["confirmed_injections"] = int(totals["records"])
    return presented


get_well = entity.derived_presenter(well_row, present_well)
list_wells = entity.presenting_lister(
    "list_wells",
    _WELL_SELECT,
    _WELL_SPEC,
    "ccus_injection_wells.code",
    (
        ("storage_code", "ccus_storage_sites.code", validate.optional_code),
        (
            "status",
            "ccus_injection_wells.status",
            validate.choice_filter(PLANNED_STATUSES, "status"),
        ),
    ),
    get_well,
)


def add_well(
    store: Store,
    actor: str,
    *,
    code: str,
    storage_code: str,
    name: str,
    max_rate_grams_per_day: int,
    max_pressure_milli_bar: int,
    depth_milli_m: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    require_positive(max_rate_grams_per_day, "max_rate")
    require_positive(max_pressure_milli_bar, "max_pressure")
    require_positive(depth_milli_m, "depth")
    note = validate.optional_text(note, "note")
    with store.transaction():
        storage = require_live_storage(store, storage_code)
        if max_rate_grams_per_day > int(storage["max_injection_grams_per_day"]):
            raise errors.ValidationError(
                f"max_rate exceeds storage {storage_code} injection cap"
                f" {storage['max_injection_grams_per_day']} g/day",
                code="well_rate_exceeds_storage_cap",
            )
        if max_pressure_milli_bar > int(storage["max_pressure_milli_bar"]):
            raise errors.ValidationError(
                f"max_pressure exceeds storage {storage_code} pressure limit"
                f" {storage['max_pressure_milli_bar']} milli-bar",
                code="well_pressure_exceeds_storage_limit",
            )
        return entity.create_row(
            store,
            actor,
            table="ccus_injection_wells",
            label="injection well",
            values={
                "code": code,
                "storage_id": storage["id"],
                "name": name,
                "max_rate_grams_per_day": max_rate_grams_per_day,
                "max_pressure_milli_bar": max_pressure_milli_bar,
                "depth_milli_m": depth_milli_m,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="ccuswell.add",
            entity="ccus_injection_well",
            detail=f"injection well at {storage_code}",
            present_row=lambda s, c: get_well(s, c),
        )


def _well_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active":
            if row["storage_status"] != "active":
                raise errors.ConflictError(
                    f"storage site {row['storage_code']} is {row['storage_status']};"
                    " well activation needs an active storage site",
                    code="storage_site_not_active",
                )
            total = entity.require_written(
                store.fetch_one(
                    "SELECT COALESCE(SUM(max_rate_grams_per_day), 0) AS rate"
                    " FROM ccus_injection_wells WHERE storage_id = ?"
                    " AND status = 'active' AND id != ?",
                    (row["storage_id"], row["id"]),
                )
            )["rate"]
            if int(total) + int(row["max_rate_grams_per_day"]) > int(row["storage_rate_cap"]):
                raise errors.ConflictError(
                    f"active well rates would reach"
                    f" {int(total) + int(row['max_rate_grams_per_day'])} g/day, beyond"
                    f" storage {row['storage_code']} cap {row['storage_rate_cap']} g/day",
                    code="well_rate_exceeds_storage_cap",
                )
        if target == "retired":
            found = store.fetch_one(
                "SELECT code FROM ccus_injections WHERE well_id = ?"
                " AND status = 'draft' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if found is not None:
                raise errors.ConflictError(
                    f"injection well {code} still has draft injection {found['code']}",
                    code="well_injections_draft",
                )

    return guard


set_well_status = entity.status_setter(
    PLANNED_STATUSES,
    table="ccus_injection_wells",
    label="injection well",
    lookup=well_row,
    transitions=PLANNED_TRANSITIONS,
    audit_action="ccuswell.status",
    entity="ccus_injection_well",
    get_one=get_well,
    guard_factory=_well_guard,
)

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


_INJECTION_SELECT = (
    "SELECT ccus_injections.*, ccus_injection_wells.code AS well_code,"
    " ccus_storage_sites.code AS storage_code,"
    " ccus_storage_sites.id AS storage_id"
    " FROM ccus_injections"
    " JOIN ccus_injection_wells ON ccus_injection_wells.id = ccus_injections.well_id"
    " JOIN ccus_storage_sites"
    "   ON ccus_storage_sites.id = ccus_injection_wells.storage_id"
)
_INJECTION_SPEC: entity.Spec = (
    "code",
    ("well", "well_code"),
    ("storage", "storage_code"),
    "injected_on",
    "quantity_grams",
    entity.tonnes_field("quantity_tonnes", "quantity_grams"),
    "pressure_milli_bar",
    entity.milli_field("pressure_bar", "pressure_milli_bar"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
injection_row = entity.row_lookup(_INJECTION_SELECT, "ccus_injections", "injection")
get_injection = entity.presenter(injection_row, _INJECTION_SPEC)
list_injections = entity.lister(
    "list_injections",
    _INJECTION_SELECT,
    _INJECTION_SPEC,
    "ccus_injections.injected_on, ccus_injections.code",
    (
        ("well_code", "ccus_injection_wells.code", validate.optional_code),
        ("storage_code", "ccus_storage_sites.code", validate.optional_code),
        (
            "status",
            "ccus_injections.status",
            validate.choice_filter(INJECTION_STATUSES, "status"),
        ),
    ),
)


def _check_injection(
    store: Store, well: Row, quantity_grams: int, pressure_milli_bar: int, day: str
) -> None:
    """Rate, pressure, permit and capacity guards for one injection day."""
    storage = require_active_storage(store, str(well["storage_code"]))
    if day > str(storage["permit_expires_on"]):
        raise errors.ValidationError(
            f"injected_on {day} is after storage permit expiry" f" {storage['permit_expires_on']}",
            code="injection_after_permit_expiry",
        )
    if quantity_grams > int(well["max_rate_grams_per_day"]):
        raise errors.ValidationError(
            f"quantity {quantity_grams} g exceeds well {well['code']} daily"
            f" rate {well['max_rate_grams_per_day']} g",
            code="injection_exceeds_well_rate",
        )
    if pressure_milli_bar > int(well["max_pressure_milli_bar"]):
        raise errors.ValidationError(
            f"pressure {pressure_milli_bar} milli-bar exceeds well {well['code']}"
            f" limit {well['max_pressure_milli_bar']} milli-bar",
            code="injection_pressure_exceeds_well_limit",
        )
    if pressure_milli_bar > int(storage["max_pressure_milli_bar"]):
        raise errors.ValidationError(
            f"pressure {pressure_milli_bar} milli-bar exceeds storage"
            f" {well['storage_code']} limit {storage['max_pressure_milli_bar']} milli-bar",
            code="injection_pressure_exceeds_storage_limit",
        )
    stored = stored_grams(store, storage["id"])
    if stored + quantity_grams > int(storage["capacity_grams"]):
        raise errors.ConflictError(
            f"injection of {quantity_grams} g would exceed storage"
            f" {well['storage_code']} capacity ({stored} of"
            f" {storage['capacity_grams']} g stored)",
            code="storage_capacity_exceeded",
        )


def add_injection(
    store: Store,
    actor: str,
    *,
    code: str,
    well_code: str,
    injected_on: str,
    quantity_grams: int,
    pressure_milli_bar: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(injected_on, "injected_on").isoformat()
    require_positive(quantity_grams, "quantity")
    require_positive(pressure_milli_bar, "pressure")
    note = validate.optional_text(note, "note")
    with store.transaction():
        well = require_active_well(store, well_code)
        _check_injection(store, well, quantity_grams, pressure_milli_bar, day)
        existing = store.fetch_one(
            "SELECT code FROM ccus_injections WHERE well_id = ? AND injected_on = ?",
            (well["id"], day),
        )
        if existing is not None:
            raise errors.ConflictError(
                f"injection well {well_code} already has injection" f" {existing['code']} on {day}",
                code="injection_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="ccus_injections",
            label="injection",
            values={
                "code": code,
                "well_id": well["id"],
                "injected_on": day,
                "quantity_grams": quantity_grams,
                "pressure_milli_bar": pressure_milli_bar,
                "status": "draft",
                "created_by": actor,
                "confirmed_by": None,
                "confirmed_on": None,
                "note": note,
            },
            audit_action="ccusinjection.add",
            entity="ccus_injection",
            detail=f"{quantity_grams} g via {well_code} on {day}",
            present_row=lambda s, c: get_injection(s, c),
        )


def set_injection_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> confirmed (second person, re-checked) -> locked."""
    target = validate.require_choice(status, INJECTION_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = injection_row(store, code)
        entity.check_transition(
            "injection", code, str(row["status"]), target, INJECTION_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "confirmed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"injection {code} was recorded by {actor};" " a second person must confirm it",
            )
            if day < str(row["injected_on"]):
                raise errors.ValidationError(
                    f"confirmed_on {day} precedes injected_on {row['injected_on']}",
                    code="confirmed_before_injected",
                )
            well = require_active_well(store, str(row["well_code"]))
            _check_injection(
                store,
                well,
                int(row["quantity_grams"]),
                int(row["pressure_milli_bar"]),
                str(row["injected_on"]),
            )
            extra = {"confirmed_by": actor, "confirmed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ccus_injections",
            label="injection",
            row=row,
            target=target,
            transitions=INJECTION_TRANSITIONS,
            audit_action="ccusinjection.status",
            entity="ccus_injection",
            extra=extra,
        )
        return get_injection(store, code)


_LEAK_SELECT = (
    "SELECT ccus_leakage_events.*, ccus_storage_sites.code AS storage_code"
    " FROM ccus_leakage_events"
    " JOIN ccus_storage_sites ON ccus_storage_sites.id = ccus_leakage_events.storage_id"
)
_LEAK_SPEC: entity.Spec = (
    "code",
    ("storage", "storage_code"),
    "source",
    "detected_on",
    "estimated_grams",
    entity.tonnes_field("estimated_tonnes", "estimated_grams"),
    "severity",
    "status",
    "contained_on",
    "closed_by",
    "closed_on",
    "created_by",
    *entity.SPEC_TAIL,
)
leak_row = entity.row_lookup(_LEAK_SELECT, "ccus_leakage_events", "leakage event")


def present_leak(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _LEAK_SPEC)
    stored = stored_grams(store, row["storage_id"])
    presented["stored_grams"] = stored
    presented["open"] = row["status"] != "closed"
    return presented


get_leak = entity.derived_presenter(leak_row, present_leak)
list_leaks = entity.presenting_lister(
    "list_leaks",
    _LEAK_SELECT,
    _LEAK_SPEC,
    "ccus_leakage_events.detected_on, ccus_leakage_events.code",
    (
        ("storage_code", "ccus_storage_sites.code", validate.optional_code),
        ("status", "ccus_leakage_events.status", validate.choice_filter(LEAK_STATUSES, "status")),
        (
            "severity",
            "ccus_leakage_events.severity",
            validate.choice_filter(LEAK_SEVERITIES, "severity"),
        ),
    ),
    get_leak,
)


def add_leak(
    store: Store,
    actor: str,
    *,
    code: str,
    storage_code: str,
    source: str,
    detected_on: str,
    estimated_grams: int,
    severity: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    source = validate.require_choice(source, LEAK_SOURCES, "source")
    severity = validate.require_choice(severity, LEAK_SEVERITIES, "severity")
    day = parse_day(detected_on, "detected_on").isoformat()
    require_positive(estimated_grams, "estimated")
    note = validate.optional_text(note, "note")
    with store.transaction():
        storage = require_live_storage(store, storage_code)
        stored = stored_grams(store, storage["id"])
        if estimated_grams > stored:
            raise errors.ValidationError(
                f"estimated leakage {estimated_grams} g exceeds stored CO2"
                f" {stored} g at {storage_code}",
                code="leakage_exceeds_stored",
            )
        return entity.create_row(
            store,
            actor,
            table="ccus_leakage_events",
            label="leakage event",
            values={
                "code": code,
                "storage_id": storage["id"],
                "source": source,
                "detected_on": day,
                "estimated_grams": estimated_grams,
                "severity": severity,
                "status": "reported",
                "contained_on": None,
                "closed_by": None,
                "closed_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="ccusleak.add",
            entity="ccus_leakage_event",
            detail=f"{severity} leakage at {storage_code} on {day}",
            present_row=lambda s, c: get_leak(s, c),
        )


def set_leak_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, LEAK_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = leak_row(store, code)
        entity.check_transition("leakage event", code, str(row["status"]), target, LEAK_TRANSITIONS)
        if day < str(row["detected_on"]):
            raise errors.ValidationError(
                f"on {day} precedes detected_on {row['detected_on']}",
                code="leak_status_before_detected",
            )
        extra: dict[str, object] = {}
        if target == "contained":
            extra = {"contained_on": day}
        if target == "closed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"leakage event {code} was reported by {actor};" " a second person must close it",
            )
            extra = {"closed_by": actor, "closed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ccus_leakage_events",
            label="leakage event",
            row=row,
            target=target,
            transitions=LEAK_TRANSITIONS,
            audit_action="ccusleak.status",
            entity="ccus_leakage_event",
            extra=extra,
        )
        return get_leak(store, code)
