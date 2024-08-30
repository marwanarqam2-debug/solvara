"""Second-life battery modules harvested from graded packs.

Split from secondlife_packs at the module seam: modules harvest
only from graded packs, bounded by pack module count and original
capacity, and usable watt-hours come only from a verified capacity
test. Re-exported from secondlife_packs so existing callers keep
one import surface.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp, require_positive

MODULE_STATUSES = (
    "harvested",
    "testing",
    "passed",
    "failed",
    "allocated",
    "installed",
    "recycled",
)
MODULE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "harvested": ("testing", "recycled"),
    "testing": ("harvested", "passed", "failed", "recycled"),
    "passed": ("testing", "recycled"),
    "failed": ("testing", "recycled"),
    "allocated": (),
    "installed": (),
    "recycled": (),
}


_MODULE_SELECT = (
    "SELECT sl_modules.*, sl_packs.code AS pack_code,"
    " sl_packs.status AS pack_status FROM sl_modules"
    " JOIN sl_packs ON sl_packs.id = sl_modules.pack_id"
)
_MODULE_SPEC: entity.Spec = (
    "code",
    ("pack", "pack_code"),
    "position",
    "nominal_wh",
    entity.kwh_field("nominal_kwh", "nominal_wh"),
    "usable_wh",
    entity.kwh_field("usable_kwh", "usable_wh"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
module_row = entity.row_lookup(_MODULE_SELECT, "sl_modules", "battery module")


def present_module(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _MODULE_SPEC)
    presented["soh_bp"] = ratio_bp(int(row["usable_wh"]), int(row["nominal_wh"]))
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM sl_module_tests WHERE module_id = ?"
            "   AND status = 'verified' AND result = 'pass') AS passed,"
            " (SELECT COUNT(*) FROM sl_module_tests WHERE module_id = ?"
            "   AND status = 'verified' AND result = 'fail') AS failed,"
            " (SELECT batch_id FROM sl_batch_modules WHERE module_id = ?)"
            "   AS batch_id",
            (row["id"],) * 3,
        )
    )
    presented["verified_pass_count"] = int(totals["passed"])
    presented["verified_fail_count"] = int(totals["failed"])
    batch = (
        store.fetch_one("SELECT code FROM sl_batches WHERE id = ?", (totals["batch_id"],))
        if totals["batch_id"] is not None
        else None
    )
    presented["batch"] = batch["code"] if batch else None
    return presented


get_module = entity.derived_presenter(module_row, present_module)
list_modules = entity.presenting_lister(
    "list_modules",
    _MODULE_SELECT,
    _MODULE_SPEC,
    "sl_packs.code, sl_modules.position",
    (
        ("pack_code", "sl_packs.code", validate.optional_code),
        ("status", "sl_modules.status", validate.choice_filter(MODULE_STATUSES, "status")),
    ),
    get_module,
)


def add_module(
    store: Store,
    actor: str,
    *,
    code: str,
    pack_code: str,
    position: int,
    nominal_wh: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    require_positive(position, "position")
    require_positive(nominal_wh, "nominal_capacity")
    note = validate.optional_text(note, "note")
    with store.transaction():
        from solvara.secondlife_packs import pack_row

        pack = pack_row(store, pack_code)
        if pack["status"] not in ("graded", "repurposing"):
            raise errors.ConflictError(
                f"retired pack {pack_code} is {pack['status']};"
                " modules harvest only from graded packs",
                code="pack_not_graded",
            )
        if position > int(pack["module_count"]):
            raise errors.ValidationError(
                f"position {position} exceeds pack module count {pack['module_count']}",
                code="position_out_of_range",
            )
        taken = store.fetch_one(
            "SELECT code FROM sl_modules WHERE pack_id = ? AND position = ?",
            (pack["id"], position),
        )
        if taken is not None:
            raise errors.ConflictError(
                f"pack {pack_code} position {position} already holds {taken['code']}",
                code="module_position_taken",
            )
        totals = entity.require_written(
            store.fetch_one(
                "SELECT COUNT(*) AS n, COALESCE(SUM(nominal_wh), 0) AS wh"
                " FROM sl_modules WHERE pack_id = ?",
                (pack["id"],),
            )
        )
        if int(totals["n"]) >= int(pack["module_count"]):
            raise errors.ConflictError(
                f"retired pack {pack_code} already yielded" f" {pack['module_count']} modules",
                code="pack_modules_exhausted",
            )
        if int(totals["wh"]) + nominal_wh > int(pack["original_capacity_wh"]):
            raise errors.ValidationError(
                f"module nominal {nominal_wh} Wh would take harvested nominal"
                f" past pack original {pack['original_capacity_wh']} Wh",
                code="module_nominal_exceeds_pack",
            )
        return entity.create_row(
            store,
            actor,
            table="sl_modules",
            label="battery module",
            values={
                "code": code,
                "pack_id": pack["id"],
                "position": position,
                "nominal_wh": nominal_wh,
                "usable_wh": 0,
                "status": "harvested",
                "created_by": actor,
                "note": note,
            },
            audit_action="slmodule.add",
            entity="sl_module",
            detail=f"position {position} of {pack_code}",
            present_row=lambda s, c: get_module(s, c),
        )


def _module_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "passed" and int(row["usable_wh"]) <= 0:
            raise errors.ConflictError(
                f"battery module {code} has no verified capacity test",
                code="module_not_tested",
            )
        if target == "failed":
            failed = store.fetch_one(
                "SELECT code FROM sl_module_tests WHERE module_id = ?"
                " AND status = 'verified' AND result = 'fail' LIMIT 1",
                (row["id"],),
            )
            if failed is None:
                raise errors.ConflictError(
                    f"battery module {code} has no verified failing test",
                    code="module_not_failed",
                )

    return guard


set_module_status = entity.status_setter(
    MODULE_STATUSES,
    table="sl_modules",
    label="battery module",
    lookup=module_row,
    transitions=MODULE_TRANSITIONS,
    audit_action="slmodule.status",
    entity="sl_module",
    get_one=get_module,
    guard_factory=_module_guard,
)
