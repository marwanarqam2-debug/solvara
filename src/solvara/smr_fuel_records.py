"""SMR cores and fuel assemblies.

Split from ``smr_fuel`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``smr_fuel``, which
import surface.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.smr_modules import require_live_module
from solvara.smr_outages import (
    OUTAGE_KINDS as OUTAGE_KINDS,
    OUTAGE_STATUSES as OUTAGE_STATUSES,
    OUTAGE_TRANSITIONS as OUTAGE_TRANSITIONS,
    add_outage as add_outage,
    get_outage as get_outage,
    list_outages as list_outages,
    outage_row as outage_row,
    present_outage as present_outage,
    set_outage_status as set_outage_status,
)
from solvara.store import Row, Store
from solvara.timeutil import day_or_today
from solvara.units import ratio_bp, require_positive

CORE_STATUSES = ("planned", "loaded", "operating", "discharged")
CORE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("loaded",),
    "loaded": ("operating", "discharged"),
    "operating": ("discharged",),
    "discharged": (),
}
ASSEMBLY_STATUSES = ("fresh", "in_core", "spent", "in_cask", "disposed")
ASSEMBLY_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "fresh": ("in_core", "disposed"),
    "in_core": ("spent",),
    "spent": ("in_cask", "disposed"),
    "in_cask": ("disposed",),
    "disposed": (),
}
MAX_ENRICHMENT_BP = 2000

_CORE_SELECT = (
    "SELECT smr_cores.*, smr_modules.code AS module_code,"
    " smr_modules.status AS module_status FROM smr_cores"
    " JOIN smr_modules ON smr_modules.id = smr_cores.module_id"
)
_CORE_SPEC: entity.Spec = (
    "code",
    ("module", "module_code"),
    "cycle_number",
    "target_burnup_mwd_per_tonne",
    "status",
    "loaded_on",
    "discharged_on",
    "created_by",
    *entity.SPEC_TAIL,
)
core_row = entity.row_lookup(_CORE_SELECT, "smr_cores", "core")


def present_core(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _CORE_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM smr_fuel_assemblies WHERE core_id = ?"
            "   AND status = 'in_core') AS in_core,"
            " (SELECT COALESCE(SUM(heavy_metal_grams), 0)"
            "   FROM smr_fuel_assemblies WHERE core_id = ?"
            "   AND status = 'in_core') AS heavy_metal,"
            " (SELECT COALESCE(AVG(burnup_mwd_per_tonne), 0)"
            "   FROM smr_fuel_assemblies WHERE core_id = ?"
            "   AND status IN ('in_core','spent','in_cask')) AS mean_burnup",
            (row["id"], row["id"], row["id"]),
        )
    )
    presented["in_core_assemblies"] = int(totals["in_core"])
    presented["heavy_metal_grams"] = int(totals["heavy_metal"])
    presented["mean_burnup_mwd_per_tonne"] = int(totals["mean_burnup"])
    presented["burnup_bp_of_target"] = ratio_bp(
        int(totals["mean_burnup"]), int(row["target_burnup_mwd_per_tonne"])
    )
    return presented


get_core = entity.derived_presenter(core_row, present_core)
list_cores = entity.presenting_lister(
    "list_cores",
    _CORE_SELECT,
    _CORE_SPEC,
    "smr_cores.cycle_number, smr_cores.code",
    (
        ("module_code", "smr_modules.code", validate.optional_code),
        ("status", "smr_cores.status", validate.choice_filter(CORE_STATUSES, "status")),
    ),
    get_core,
)


def add_core(
    store: Store,
    actor: str,
    *,
    code: str,
    module_code: str,
    cycle_number: int,
    target_burnup_mwd_per_tonne: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    require_positive(cycle_number, "cycle_number")
    require_positive(target_burnup_mwd_per_tonne, "target_burnup")
    note = validate.optional_text(note, "note")
    with store.transaction():
        module = require_live_module(store, module_code)
        existing = store.fetch_one(
            "SELECT code FROM smr_cores WHERE module_id = ? AND cycle_number = ?",
            (module["id"], cycle_number),
        )
        if existing is not None:
            raise errors.ConflictError(
                f"module {module_code} already has cycle {cycle_number}"
                f" core {existing['code']}",
                code="core_cycle_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="smr_cores",
            label="core",
            values={
                "code": code,
                "module_id": module["id"],
                "cycle_number": cycle_number,
                "target_burnup_mwd_per_tonne": target_burnup_mwd_per_tonne,
                "status": "planned",
                "loaded_on": None,
                "discharged_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="smrcore.add",
            entity="smr_core",
            detail=f"cycle {cycle_number} core for {module_code}",
            present_row=lambda s, c: get_core(s, c),
        )


def set_core_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, CORE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = core_row(store, code)
        entity.check_transition("core", code, str(row["status"]), target, CORE_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "loaded":
            if row["module_status"] == "retired":
                raise errors.ConflictError(
                    f"reactor module {row['module_code']} is retired", code="module_retired"
                )
            other = store.fetch_one(
                "SELECT code FROM smr_cores WHERE module_id = ?"
                " AND status IN ('loaded','operating') AND id != ?"
                " ORDER BY code LIMIT 1",
                (row["module_id"], row["id"]),
            )
            if other is not None:
                raise errors.ConflictError(
                    f"module {row['module_code']} already has live core {other['code']}",
                    code="core_already_loaded",
                )
            extra = {"loaded_on": day}
        if target == "operating" and row["module_status"] not in ("commissioning", "operating"):
            raise errors.ConflictError(
                f"core {code} cannot operate while module {row['module_code']}"
                f" is {row['module_status']}",
                code="module_not_operating",
            )
        if target == "discharged":
            if day < str(row["loaded_on"]):
                raise errors.ValidationError(
                    f"discharged_on {day} precedes loaded_on {row['loaded_on']}",
                    code="discharged_before_loaded",
                )
            remaining = store.fetch_one(
                "SELECT code FROM smr_fuel_assemblies WHERE core_id = ?"
                " AND status = 'in_core' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if remaining is not None:
                raise errors.ConflictError(
                    f"core {code} still holds in-core assembly {remaining['code']}",
                    code="core_assemblies_in_core",
                )
            extra = {"discharged_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="smr_cores",
            label="core",
            row=row,
            target=target,
            transitions=CORE_TRANSITIONS,
            audit_action="smrcore.status",
            entity="smr_core",
            extra=extra,
        )
        return get_core(store, code)
