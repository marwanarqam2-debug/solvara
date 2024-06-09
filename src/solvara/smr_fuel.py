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

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.smr_modules import require_live_module
from solvara.smr_waste import cask_load, require_loading_cask
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day, today_iso
from solvara.units import ratio_bp, require_non_negative, require_positive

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


OUTAGE_KINDS = ("refuelling", "maintenance", "forced", "regulatory")
OUTAGE_STATUSES = ("planned", "approved", "in_progress", "completed", "cancelled")
OUTAGE_TRANSITIONS = entity.PLANNED_WORK_LIFECYCLE

_OUTAGE_SELECT = (
    "SELECT smr_outages.*, smr_modules.code AS module_code,"
    " smr_modules.status AS module_status,"
    " smr_modules.refuel_interval_days AS refuel_interval_days"
    " FROM smr_outages"
    " JOIN smr_modules ON smr_modules.id = smr_outages.module_id"
)
_OUTAGE_SPEC: entity.Spec = (
    "code",
    ("module", "module_code"),
    "kind",
    "starts_on",
    "ends_on",
    "actual_ends_on",
    "approved_by",
    "approved_on",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
outage_row = entity.row_lookup(_OUTAGE_SELECT, "smr_outages", "outage")


def present_outage(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _OUTAGE_SPEC)
    starts = parse_day(str(row["starts_on"]))
    ends = parse_day(str(row["ends_on"]))
    presented["planned_days"] = (ends - starts).days
    presented["overdue"] = str(row["status"]) == "in_progress" and str(row["ends_on"]) < today_iso()
    return presented


get_outage = entity.derived_presenter(outage_row, present_outage)
list_outages = entity.presenting_lister(
    "list_outages",
    _OUTAGE_SELECT,
    _OUTAGE_SPEC,
    "smr_outages.starts_on, smr_outages.code",
    (
        ("module_code", "smr_modules.code", validate.optional_code),
        ("status", "smr_outages.status", validate.choice_filter(OUTAGE_STATUSES, "status")),
        ("kind", "smr_outages.kind", validate.choice_filter(OUTAGE_KINDS, "kind")),
    ),
    get_outage,
)


def add_outage(
    store: Store,
    actor: str,
    *,
    code: str,
    module_code: str,
    kind: str,
    starts_on: str,
    ends_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, OUTAGE_KINDS, "kind")
    starts = parse_day(starts_on, "starts_on").isoformat()
    ends = parse_day(ends_on, "ends_on").isoformat()
    if ends <= starts:
        raise errors.ValidationError(
            f"ends_on {ends} must be after starts_on {starts}", code="outage_window_invalid"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        module = require_live_module(store, module_code)
        overlap = store.fetch_one(
            "SELECT code FROM smr_outages WHERE module_id = ?"
            " AND status IN ('planned','approved','in_progress')"
            " AND starts_on < ? AND ? < ends_on ORDER BY code LIMIT 1",
            (module["id"], ends, starts),
        )
        if overlap is not None:
            raise errors.ConflictError(
                f"outage {code} overlaps live outage {overlap['code']}" f" on module {module_code}",
                code="outage_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="smr_outages",
            label="outage",
            values={
                "code": code,
                "module_id": module["id"],
                "kind": kind,
                "starts_on": starts,
                "ends_on": ends,
                "actual_ends_on": None,
                "approved_by": None,
                "approved_on": None,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="smroutage.add",
            entity="smr_outage",
            detail=f"{kind} outage for {module_code}",
            present_row=lambda s, c: get_outage(s, c),
        )


def set_outage_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """planned -> approved (second person) -> in_progress -> completed."""
    target = validate.require_choice(status, OUTAGE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = outage_row(store, code)
        entity.check_transition("outage", code, str(row["status"]), target, OUTAGE_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "approved":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"outage {code} was recorded by {actor};" " a second person must approve it",
            )
            extra = {"approved_by": actor, "approved_on": day}
        if target == "in_progress" and day < str(row["starts_on"]):
            raise errors.ValidationError(
                f"outage {code} starts {row['starts_on']}; it cannot start on {day}",
                code="outage_not_started",
            )
        if target == "completed":
            if day < str(row["starts_on"]):
                raise errors.ValidationError(
                    f"actual end {day} precedes starts_on {row['starts_on']}",
                    code="outage_end_before_start",
                )
            extra = {"actual_ends_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="smr_outages",
            label="outage",
            row=row,
            target=target,
            transitions=OUTAGE_TRANSITIONS,
            audit_action="smroutage.status",
            entity="smr_outage",
            extra=extra,
        )
        return get_outage(store, code)
