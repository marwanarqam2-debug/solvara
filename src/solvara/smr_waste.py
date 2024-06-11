"""SMR spent-fuel waste casks.

A cask carries an assembly capacity and a decay-heat limit; both
are re-checked when an assembly is loaded into it (see
``smr_fuel``), so the loaded count and heat presented here are
derived from the assemblies actually in the cask and can never
disagree with the fuel register. Sealing is second-person and
needs at least one assembly; shipping needs a destination.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.smr_modules import require_live_module
from solvara.store import Row, Store
from solvara.timeutil import day_or_today
from solvara.units import ratio_bp, require_positive

CASK_KINDS = ("dry_storage", "transport")
CASK_STATUSES = ("planned", "loading", "sealed", "stored", "shipped", "disposed")
CASK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("loading", "disposed"),
    "loading": ("sealed",),
    "sealed": ("stored",),
    "stored": ("shipped", "disposed"),
    "shipped": ("disposed",),
    "disposed": (),
}

_CASK_SELECT = (
    "SELECT smr_waste_casks.*, smr_modules.code AS module_code,"
    " smr_modules.status AS module_status FROM smr_waste_casks"
    " JOIN smr_modules ON smr_modules.id = smr_waste_casks.module_id"
)
_CASK_SPEC: entity.Spec = (
    "code",
    ("module", "module_code"),
    "name",
    "kind",
    "capacity_assemblies",
    "heat_limit_w",
    entity.kw_field("heat_limit_kw", "heat_limit_w"),
    "destination",
    "sealed_by",
    "sealed_on",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
cask_row = entity.row_lookup(_CASK_SELECT, "smr_waste_casks", "waste cask")
require_loading_cask = entity.status_guard(
    cask_row,
    "waste cask",
    forbidden={"disposed": ("cask_disposed", "is disposed")},
    required=("loading", "cask_not_loading", "; assemblies load only into a loading cask"),
)


def cask_load(store: Store, cask_id: object) -> tuple[int, int]:
    """(assemblies in cask, total decay heat W) from the fuel register."""
    row = entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS n, COALESCE(SUM(decay_heat_w), 0) AS heat"
            " FROM smr_fuel_assemblies WHERE cask_id = ? AND status = 'in_cask'",
            (cask_id,),
        )
    )
    return int(row["n"]), int(row["heat"])


def present_cask(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _CASK_SPEC)
    loaded, heat = cask_load(store, row["id"])
    presented["loaded_assemblies"] = loaded
    presented["decay_heat_w"] = heat
    presented["fill_bp"] = ratio_bp(loaded, int(row["capacity_assemblies"]))
    presented["heat_bp"] = ratio_bp(heat, int(row["heat_limit_w"]))
    presented["headroom_assemblies"] = int(row["capacity_assemblies"]) - loaded
    return presented


get_cask = entity.derived_presenter(cask_row, present_cask)
list_casks = entity.presenting_lister(
    "list_casks",
    _CASK_SELECT,
    _CASK_SPEC,
    "smr_waste_casks.code",
    (
        ("module_code", "smr_modules.code", validate.optional_code),
        ("status", "smr_waste_casks.status", validate.choice_filter(CASK_STATUSES, "status")),
        ("kind", "smr_waste_casks.kind", validate.choice_filter(CASK_KINDS, "kind")),
    ),
    get_cask,
)


def add_cask(
    store: Store,
    actor: str,
    *,
    code: str,
    module_code: str,
    name: str,
    kind: str,
    capacity_assemblies: int,
    heat_limit_w: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, CASK_KINDS, "kind")
    require_positive(capacity_assemblies, "capacity_assemblies")
    require_positive(heat_limit_w, "heat_limit")
    note = validate.optional_text(note, "note")
    with store.transaction():
        module = require_live_module(store, module_code)
        return entity.create_row(
            store,
            actor,
            table="smr_waste_casks",
            label="waste cask",
            values={
                "code": code,
                "module_id": module["id"],
                "name": name,
                "kind": kind,
                "capacity_assemblies": capacity_assemblies,
                "heat_limit_w": heat_limit_w,
                "destination": "",
                "sealed_by": None,
                "sealed_on": None,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="smrcask.add",
            entity="smr_waste_cask",
            detail=f"{kind} cask for {module_code}",
            present_row=lambda s, c: get_cask(s, c),
        )


def set_cask_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    destination: str = "",
) -> Payload:
    target = validate.require_choice(status, CASK_STATUSES, "status")
    day = day_or_today(on, "on")
    destination = validate.optional_text(destination, "destination", max_len=160)
    with store.transaction():
        row = cask_row(store, code)
        entity.check_transition("waste cask", code, str(row["status"]), target, CASK_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "sealed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"waste cask {code} was recorded by {actor};" " a second person must seal it",
            )
            loaded, _heat = cask_load(store, row["id"])
            if loaded == 0:
                raise errors.ConflictError(
                    f"waste cask {code} holds no assemblies and cannot seal",
                    code="cask_empty",
                )
            extra = {"sealed_by": actor, "sealed_on": day}
        if target == "shipped":
            if not destination:
                raise errors.ValidationError(
                    "shipping a cask requires --destination", code="destination_required"
                )
            extra = {"destination": destination}
        if target == "disposed" and str(row["status"]) == "planned":
            loaded, _heat = cask_load(store, row["id"])
            if loaded > 0:  # pragma: no cover - loading precedes any load
                raise errors.ConflictError(
                    f"waste cask {code} still holds {loaded} assemblies",
                    code="cask_not_empty",
                )
        entity.apply_status_change(
            store,
            actor,
            table="smr_waste_casks",
            label="waste cask",
            row=row,
            target=target,
            transitions=CASK_TRANSITIONS,
            audit_action="smrcask.status",
            entity="smr_waste_cask",
            extra=extra,
        )
        return get_cask(store, code)
