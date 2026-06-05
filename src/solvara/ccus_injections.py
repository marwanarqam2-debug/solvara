"""CCUS injections and leakage events.

Split from ccus_storage at the ledger seam: injections confirm
second-person only while the well and site are active, the permit
is in force on the injection day, pressure sits inside both well
and site limits, and the site still has room. A leakage event may
not estimate more CO2 than is stored, and closing one is
second-person.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.ccus_storage import (
    require_active_storage,
    require_active_well,
    require_live_storage,
    stored_grams,
)
from solvara.entity_lifecycle import CONFIRMED_LOCKED_LIFECYCLE, CONFIRMED_LOCKED_STATUSES
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import require_positive

INJECTION_STATUSES = CONFIRMED_LOCKED_STATUSES
INJECTION_TRANSITIONS = CONFIRMED_LOCKED_LIFECYCLE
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
