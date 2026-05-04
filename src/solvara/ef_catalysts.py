"""Synthesis catalysts: charge, activation, degradation, changeout.

A catalyst charge is installed in one loop with its kind (iron or
ruthenium for ammonia, copper-zinc for methanol, nickel for
methanation, cobalt or zeolite for Fischer-Tropsch), supplier,
design life in days and initial activity. Activation is
second-person and dated, needs the loop running, and only one
charge may be active in a loop at a time — the partial unique
index backs the guard, so two beds can never both claim to be the
working catalyst. A charge then degrades, is spent, and is
removed; presentation derives its replacement-due date from
installation plus design life so changeout planning never relies
on someone remembering the arithmetic.
"""

from __future__ import annotations

from solvara import ef_plants, entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day, today_iso
from solvara.units import ratio_bp, require_bp, require_positive
from solvara.validity import horizon_day

CATALYST_KINDS = ("iron", "ruthenium", "copper_zinc", "nickel", "cobalt", "zeolite")
CATALYST_STATUSES = ("installed", "active", "degraded", "spent", "removed")
CATALYST_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "installed": ("active", "removed"),
    "active": ("degraded", "spent", "removed"),
    "degraded": ("spent", "removed"),
    "spent": ("removed",),
    "removed": (),
}

_CATALYST_SELECT = (
    "SELECT ef_catalysts.*, ef_loops.code AS loop_code,"
    " ef_loops.status AS loop_status, ef_plants.code AS plant_code,"
    " ef_plants.product AS product FROM ef_catalysts"
    " JOIN ef_loops ON ef_loops.id = ef_catalysts.loop_id"
    " JOIN ef_plants ON ef_plants.id = ef_loops.plant_id"
)
_CATALYST_SPEC: entity.Spec = (
    "code",
    ("loop", "loop_code"),
    ("plant", "plant_code"),
    "product",
    "kind",
    "supplier",
    "installed_on",
    "design_life_days",
    "initial_activity_bp",
    entity.bp_field("initial_activity_percent", "initial_activity_bp"),
    "status",
    "activated_by",
    "activated_on",
    "created_by",
    *entity.SPEC_TAIL,
)
catalyst_row = entity.row_lookup(_CATALYST_SELECT, "ef_catalysts", "catalyst")


def present_catalyst(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _CATALYST_SPEC)
    installed = parse_day(str(row["installed_on"]), "installed_on")
    design_life_days = int(row["design_life_days"])
    age_days = (parse_day(today_iso(), "today") - installed).days
    presented["replacement_due_on"] = horizon_day(installed, design_life_days).isoformat()
    presented["age_days"] = age_days
    presented["remaining_life_days"] = design_life_days - age_days
    presented["life_used_bp"] = ratio_bp(max(0, age_days), design_life_days)
    presented["replacement_due"] = bool(
        row["status"] in ("installed", "active", "degraded") and age_days > design_life_days
    )
    return presented


get_catalyst = entity.derived_presenter(catalyst_row, present_catalyst)
list_catalysts = entity.presenting_lister(
    "list_catalysts",
    _CATALYST_SELECT,
    _CATALYST_SPEC,
    "ef_catalysts.installed_on, ef_catalysts.code",
    (
        ("loop_code", "ef_loops.code", validate.optional_code),
        ("plant_code", "ef_plants.code", validate.optional_code),
        ("kind", "ef_catalysts.kind", validate.choice_filter(CATALYST_KINDS, "kind")),
        (
            "status",
            "ef_catalysts.status",
            validate.choice_filter(CATALYST_STATUSES, "status"),
        ),
    ),
    get_catalyst,
)


def add_catalyst(
    store: Store,
    actor: str,
    *,
    code: str,
    loop_code: str,
    kind: str,
    supplier: str,
    installed_on: str,
    design_life_days: int,
    initial_activity_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, CATALYST_KINDS, "kind")
    supplier = validate.require_name(supplier, "supplier")
    installed = parse_day(installed_on, "installed_on")
    require_positive(design_life_days, "design_life_days")
    require_bp(initial_activity_bp, "initial_activity", positive=True)
    note = validate.optional_text(note, "note")
    with store.transaction():
        loop = ef_plants.require_live_loop(store, loop_code)
        return entity.create_row(
            store,
            actor,
            table="ef_catalysts",
            label="catalyst",
            values={
                "code": code,
                "loop_id": loop["id"],
                "kind": kind,
                "supplier": supplier,
                "installed_on": installed.isoformat(),
                "design_life_days": design_life_days,
                "initial_activity_bp": initial_activity_bp,
                "status": "installed",
                "activated_by": None,
                "activated_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="efcatalyst.add",
            entity="ef_catalyst",
            detail=f"{kind} catalyst from {supplier} in {loop_code}",
            present_row=lambda s, c: get_catalyst(s, c),
        )


def set_catalyst_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """installed -> active (second person) -> degraded/spent/removed."""
    target = validate.require_choice(status, CATALYST_STATUSES, "status")
    day = day_or_today(on)
    with store.transaction():
        row = catalyst_row(store, code)
        entity.check_transition("catalyst", code, str(row["status"]), target, CATALYST_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "active":
            entity.second_person(
                row, "created_by", actor, "catalyst", code, "installed", "activate it"
            )
            if day < str(row["installed_on"]):
                raise errors.ValidationError(
                    f"activated_on {day} precedes installed_on {row['installed_on']}",
                    code="activated_before_installed",
                )
            if row["loop_status"] != "active":
                raise errors.ConflictError(
                    f"synthesis loop {row['loop_code']} is {row['loop_status']};"
                    " activation needs a running loop",
                    code="loop_not_active",
                )
            other = store.fetch_one(
                "SELECT code FROM ef_catalysts WHERE loop_id = ?"
                " AND status = 'active' AND id != ? ORDER BY code LIMIT 1",
                (row["loop_id"], row["id"]),
            )
            if other is not None:
                raise errors.ConflictError(
                    f"loop {row['loop_code']} already has active catalyst" f" {other['code']}",
                    code="catalyst_already_active",
                )
            extra = {"activated_by": actor, "activated_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ef_catalysts",
            label="catalyst",
            row=row,
            target=target,
            transitions=CATALYST_TRANSITIONS,
            audit_action="efcatalyst.status",
            entity="ef_catalyst",
            extra=extra,
        )
        return get_catalyst(store, code)
