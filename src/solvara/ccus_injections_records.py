"""CCUS injections and leakage events.

Split from ``ccus_injections`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``ccus_injections``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.ccus_storage import (
    require_active_storage,
    require_active_well,
    stored_grams,
)
from solvara.entity_lifecycle import CONFIRMED_LOCKED_LIFECYCLE, CONFIRMED_LOCKED_STATUSES
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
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
