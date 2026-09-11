"""SMR cores and fuel assemblies.

One core per module may be loaded or operating at a time, and a
core discharges only once no assembly remains in it. An assembly
moves fresh -> in_core -> spent -> in_cask -> disposed: loading
needs a loaded/operating core of the same module and a free core
position, discharge records a burnup that may not go backwards,
and cask loading re-checks the cask's assembly capacity and
decay-heat limit whole — an assembly that does not fit is refused,
never clamped or split. Enrichment is capped at 20% (HALEU).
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
from solvara.smr_waste import cask_load, require_loading_cask
from solvara.store import Store
from solvara.units import require_non_negative, require_positive

from solvara.smr_fuel_records import (
    CORE_STATUSES as CORE_STATUSES,
    CORE_TRANSITIONS as CORE_TRANSITIONS,
    ASSEMBLY_STATUSES as ASSEMBLY_STATUSES,
    ASSEMBLY_TRANSITIONS as ASSEMBLY_TRANSITIONS,
    MAX_ENRICHMENT_BP as MAX_ENRICHMENT_BP,
    _CORE_SELECT as _CORE_SELECT,
    _CORE_SPEC as _CORE_SPEC,
    core_row as core_row,
    present_core as present_core,
    get_core as get_core,
    list_cores as list_cores,
    add_core as add_core,
    set_core_status as set_core_status,
)


_ASSEMBLY_SELECT = (
    "SELECT smr_fuel_assemblies.*, smr_modules.code AS module_code,"
    " smr_cores.code AS core_code, smr_waste_casks.code AS cask_code"
    " FROM smr_fuel_assemblies"
    " JOIN smr_modules ON smr_modules.id = smr_fuel_assemblies.module_id"
    " LEFT JOIN smr_cores ON smr_cores.id = smr_fuel_assemblies.core_id"
    " LEFT JOIN smr_waste_casks ON smr_waste_casks.id = smr_fuel_assemblies.cask_id"
)
_ASSEMBLY_SPEC: entity.Spec = (
    "code",
    ("module", "module_code"),
    ("core", "core_code"),
    ("cask", "cask_code"),
    "enrichment_bp",
    entity.bp_field("enrichment_percent", "enrichment_bp"),
    "heavy_metal_grams",
    entity.kg_field("heavy_metal_kg", "heavy_metal_grams"),
    "decay_heat_w",
    "burnup_mwd_per_tonne",
    "position",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
assembly_row = entity.row_lookup(_ASSEMBLY_SELECT, "smr_fuel_assemblies", "fuel assembly")
get_assembly = entity.presenter(assembly_row, _ASSEMBLY_SPEC)
list_assemblies = entity.lister(
    "list_assemblies",
    _ASSEMBLY_SELECT,
    _ASSEMBLY_SPEC,
    "smr_fuel_assemblies.code",
    (
        ("module_code", "smr_modules.code", validate.optional_code),
        ("core_code", "smr_cores.code", validate.optional_code),
        ("cask_code", "smr_waste_casks.code", validate.optional_code),
        (
            "status",
            "smr_fuel_assemblies.status",
            validate.choice_filter(ASSEMBLY_STATUSES, "status"),
        ),
    ),
)


def add_assembly(
    store: Store,
    actor: str,
    *,
    code: str,
    module_code: str,
    enrichment_bp: int,
    heavy_metal_grams: int,
    decay_heat_w: int = 0,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    if not 1 <= enrichment_bp <= MAX_ENRICHMENT_BP:
        raise errors.ValidationError(
            "enrichment must be between 0.01% and 20% (HALEU cap)",
            code="enrichment_out_of_range",
        )
    require_positive(heavy_metal_grams, "heavy_metal")
    require_non_negative(decay_heat_w, "decay_heat")
    note = validate.optional_text(note, "note")
    with store.transaction():
        module = require_live_module(store, module_code)
        return entity.create_row(
            store,
            actor,
            table="smr_fuel_assemblies",
            label="fuel assembly",
            values={
                "code": code,
                "module_id": module["id"],
                "core_id": None,
                "cask_id": None,
                "enrichment_bp": enrichment_bp,
                "heavy_metal_grams": heavy_metal_grams,
                "decay_heat_w": decay_heat_w,
                "burnup_mwd_per_tonne": 0,
                "position": "",
                "status": "fresh",
                "created_by": actor,
                "note": note,
            },
            audit_action="smrfuel.add",
            entity="smr_fuel_assembly",
            detail=f"fresh assembly for {module_code}",
            present_row=lambda s, c: get_assembly(s, c),
        )


def set_assembly_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    core_code: str | None = None,
    cask_code: str | None = None,
    position: str = "",
    burnup_mwd_per_tonne: int | None = None,
) -> Payload:
    target = validate.require_choice(status, ASSEMBLY_STATUSES, "status")
    position = validate.optional_text(position, "position", max_len=32)
    with store.transaction():
        row = assembly_row(store, code)
        entity.check_transition(
            "fuel assembly", code, str(row["status"]), target, ASSEMBLY_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "in_core":
            if not core_code:
                raise errors.ValidationError(
                    "loading an assembly requires --core", code="core_required"
                )
            core = core_row(store, core_code)
            if int(core["module_id"]) != int(row["module_id"]):
                raise errors.ConflictError(
                    f"core {core_code} belongs to module {core['module_code']},"
                    f" not {row['module_code']}",
                    code="core_module_mismatch",
                )
            if core["status"] not in ("loaded", "operating"):
                raise errors.ConflictError(
                    f"core {core_code} is {core['status']}; assemblies load"
                    " into a loaded or operating core",
                    code="core_not_loaded",
                )
            if position:
                taken = store.fetch_one(
                    "SELECT code FROM smr_fuel_assemblies WHERE core_id = ?"
                    " AND position = ? AND status = 'in_core' AND id != ?",
                    (core["id"], position, row["id"]),
                )
                if taken is not None:
                    raise errors.ConflictError(
                        f"core position {position} in {core_code} already holds"
                        f" {taken['code']}",
                        code="core_position_taken",
                    )
            extra = {"core_id": core["id"], "position": position}
        if target == "spent":
            if burnup_mwd_per_tonne is None:
                raise errors.ValidationError(
                    "discharging an assembly requires --burnup-mwd-per-tonne",
                    code="burnup_required",
                )
            require_positive(burnup_mwd_per_tonne, "burnup")
            if burnup_mwd_per_tonne < int(row["burnup_mwd_per_tonne"]):
                raise errors.ValidationError(
                    f"burnup {burnup_mwd_per_tonne} is below recorded"
                    f" {row['burnup_mwd_per_tonne']}; burnup cannot go backwards",
                    code="burnup_backwards",
                )
            extra = {"burnup_mwd_per_tonne": burnup_mwd_per_tonne, "position": ""}
        if target == "in_cask":
            if not cask_code:
                raise errors.ValidationError(
                    "casking an assembly requires --cask", code="cask_required"
                )
            cask = require_loading_cask(store, cask_code)
            if int(cask["module_id"]) != int(row["module_id"]):
                raise errors.ConflictError(
                    f"cask {cask_code} belongs to module {cask['module_code']},"
                    f" not {row['module_code']}",
                    code="cask_module_mismatch",
                )
            loaded, heat = cask_load(store, cask["id"])
            if loaded + 1 > int(cask["capacity_assemblies"]):
                raise errors.ConflictError(
                    f"cask {cask_code} already holds {loaded} of"
                    f" {cask['capacity_assemblies']} assemblies",
                    code="cask_capacity_exceeded",
                )
            if heat + int(row["decay_heat_w"]) > int(cask["heat_limit_w"]):
                raise errors.ConflictError(
                    f"assembly {code} decay heat {row['decay_heat_w']} W would take"
                    f" cask {cask_code} to {heat + int(row['decay_heat_w'])} W,"
                    f" beyond its {cask['heat_limit_w']} W limit",
                    code="cask_heat_exceeded",
                )
            extra = {"cask_id": cask["id"]}
        entity.apply_status_change(
            store,
            actor,
            table="smr_fuel_assemblies",
            label="fuel assembly",
            row=row,
            target=target,
            transitions=ASSEMBLY_TRANSITIONS,
            audit_action="smrfuel.status",
            entity="smr_fuel_assembly",
            extra=extra,
        )
        return get_assembly(store, code)
