"""Retrofit packages bundling approved measures.

Split from ``retrofit_packages`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``retrofit_packages``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.render import Payload
from solvara.retrofit_buildings import require_live_building
from solvara.store import Row, Store
from solvara.units import ratio_bp, require_bp, require_non_negative

PACKAGE_STATUSES = ("draft", "approved", "in_progress", "completed", "cancelled")
PACKAGE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "cancelled"),
    "approved": ("in_progress", "cancelled"),
    "in_progress": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}


_PACKAGE_SELECT = (
    "SELECT retrofit_packages.*, retrofit_buildings.code AS building_code,"
    " retrofit_buildings.baseline_energy_wh AS building_baseline_wh"
    " FROM retrofit_packages"
    " JOIN retrofit_buildings"
    "   ON retrofit_buildings.id = retrofit_packages.building_id"
)
_PACKAGE_SPEC: entity.Spec = (
    "code",
    ("building", "building_code"),
    "name",
    "target_saving_bp",
    entity.bp_field("target_saving_percent", "target_saving_bp"),
    "budget_cents",
    entity.cents_field("budget_usd", "budget_cents"),
    "status",
    "approved_by",
    "approved_on",
    "completed_on",
    "created_by",
    *entity.SPEC_TAIL,
)
package_row = entity.row_lookup(_PACKAGE_SELECT, "retrofit_packages", "retrofit package")


def package_totals(store: Store, package_id: int) -> Row:
    """Bundled measure count, estimated cost and annual saving."""
    return entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS measures,"
            " COALESCE(SUM(retrofit_measures.est_cost_cents), 0) AS est_cost_cents,"
            " COALESCE(SUM(retrofit_measures.est_annual_saving_wh), 0)"
            "   AS est_annual_saving_wh"
            " FROM retrofit_package_measures"
            " JOIN retrofit_measures"
            "   ON retrofit_measures.id = retrofit_package_measures.measure_id"
            " WHERE retrofit_package_measures.package_id = ?",
            (package_id,),
        )
    )


def present_package(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _PACKAGE_SPEC)
    totals = package_totals(store, int(row["id"]))
    presented["measures"] = int(totals["measures"])
    presented["est_cost_cents"] = int(totals["est_cost_cents"])
    presented["est_annual_saving_wh"] = int(totals["est_annual_saving_wh"])
    presented["est_saving_bp"] = ratio_bp(
        presented["est_annual_saving_wh"], int(row["building_baseline_wh"])
    )
    presented["budget_headroom_cents"] = int(row["budget_cents"]) - presented["est_cost_cents"]
    presented["over_budget"] = presented["budget_headroom_cents"] < 0
    presented["meets_target"] = bool(
        presented["est_saving_bp"] is not None
        and presented["est_saving_bp"] >= int(row["target_saving_bp"])
    )
    lines = store.fetch_all(
        "SELECT retrofit_measures.code AS measure,"
        " retrofit_measures.kind AS kind,"
        " retrofit_measures.status AS measure_status,"
        " retrofit_package_measures.sequence AS sequence"
        " FROM retrofit_package_measures"
        " JOIN retrofit_measures"
        "   ON retrofit_measures.id = retrofit_package_measures.measure_id"
        " WHERE retrofit_package_measures.package_id = ?"
        " ORDER BY retrofit_package_measures.sequence",
        (row["id"],),
    )
    presented["measure_lines"] = [dict(line) for line in lines]
    return presented


get_package = entity.derived_presenter(package_row, present_package)
list_packages = entity.presenting_lister(
    "list_packages",
    _PACKAGE_SELECT,
    _PACKAGE_SPEC,
    "retrofit_packages.code",
    (
        ("building_code", "retrofit_buildings.code", validate.optional_code),
        (
            "status",
            "retrofit_packages.status",
            validate.choice_filter(PACKAGE_STATUSES, "status"),
        ),
    ),
    get_package,
)


def add_package(
    store: Store,
    actor: str,
    *,
    code: str,
    building_code: str,
    name: str,
    target_saving_bp: int,
    budget_cents: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    require_bp(target_saving_bp, "target_saving", positive=True)
    require_non_negative(budget_cents, "budget")
    note = validate.optional_text(note, "note")
    with store.transaction():
        building = require_live_building(store, building_code)
        return entity.create_row(
            store,
            actor,
            table="retrofit_packages",
            label="retrofit package",
            values={
                "code": code,
                "building_id": building["id"],
                "name": name,
                "target_saving_bp": target_saving_bp,
                "budget_cents": budget_cents,
                "status": "draft",
                "approved_by": None,
                "approved_on": None,
                "completed_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="rbpackage.add",
            entity="retrofit_package",
            detail=f"package {name} for {building_code}",
            present_row=lambda s, c: get_package(s, c),
        )
