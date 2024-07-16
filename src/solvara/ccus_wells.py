"""CCUS injection wells.

Split from ccus_storage at the well seam: wells hang off a
storage site, bounded by its pressure limit and aggregate
injection-rate cap, and activate only on a live site. Re-exported
from ccus_storage so existing imports are unchanged.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.ccus_capture import PLANNED_STATUSES, PLANNED_TRANSITIONS
from solvara.ccus_storage import require_live_storage
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import format_tonnes, require_positive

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
