"""CCUS storage sites, injection and monitoring wells.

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
are flagged, not refused — they are evidence. Injection and
leakage registers live in ccus_injections; monitoring wells
and readings live in ccus_monitoring, re-exported at the foot
of this module.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, sites, validate
from solvara.ccus_capture import PLANNED_STATUSES, PLANNED_TRANSITIONS
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import format_tonnes, ratio_bp, require_positive

GEOLOGIES = ("saline_aquifer", "depleted_gas", "depleted_oil", "basalt", "coal_seam")
STORAGE_STATUSES = ("draft", "active", "suspended", "retired")
STORAGE_TRANSITIONS = entity.DRAFT_ACTIVE_LIFECYCLE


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


from solvara.ccus_monitoring import MONITORING_KINDS as MONITORING_KINDS  # noqa: E402
from solvara.ccus_monitoring import READING_STATUSES as READING_STATUSES  # noqa: E402
from solvara.ccus_monitoring import READING_TRANSITIONS as READING_TRANSITIONS  # noqa: E402
from solvara.ccus_monitoring import add_monitor as add_monitor  # noqa: E402
from solvara.ccus_monitoring import add_reading as add_reading  # noqa: E402
from solvara.ccus_monitoring import get_monitor as get_monitor  # noqa: E402
from solvara.ccus_monitoring import get_reading as get_reading  # noqa: E402
from solvara.ccus_monitoring import list_monitors as list_monitors  # noqa: E402
from solvara.ccus_monitoring import list_readings as list_readings  # noqa: E402
from solvara.ccus_monitoring import monitor_row as monitor_row  # noqa: E402
from solvara.ccus_monitoring import present_monitor as present_monitor  # noqa: E402
from solvara.ccus_monitoring import present_reading as present_reading  # noqa: E402
from solvara.ccus_monitoring import reading_row as reading_row  # noqa: E402
from solvara.ccus_monitoring import require_active_monitor as require_active_monitor  # noqa: E402
from solvara.ccus_monitoring import set_monitor_status as set_monitor_status  # noqa: E402
from solvara.ccus_monitoring import set_reading_status as set_reading_status  # noqa: E402
