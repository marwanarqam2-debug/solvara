"""Geothermal plants and wells: the reservoir-facing register.

A plant carries the promises the rest of the domain is judged
against — rated electric and thermal capacity, design brine flow,
the reinjection target, the minimum reservoir pressure, and the
brine chemistry limits (silica, scaling index). Wells are
production, injection or monitoring; only the first two flow.
Activation needs a completed production and injection pair, and
the active flow capacity of either kind may not exceed the plant
design flow, so the register can never promise more brine than
the plant was built to handle. All quantities are exact integers
(milli-kg/s, milli-bar, milli-degrees, milli-mg/L). Wells live in
``geo_wells`` and are re-exported here.
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.geo_wells import READY_WELL_STATUSES as READY_WELL_STATUSES
from solvara.geo_wells import WELL_KINDS as WELL_KINDS
from solvara.geo_wells import WELL_STATUSES as WELL_STATUSES
from solvara.geo_wells import WELL_TRANSITIONS as WELL_TRANSITIONS
from solvara.geo_wells import add_well as add_well
from solvara.geo_wells import get_well as get_well
from solvara.geo_wells import list_wells as list_wells
from solvara.geo_wells import present_well as present_well
from solvara.geo_wells import set_well_status as set_well_status
from solvara.geo_wells import well_row as well_row
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp, require_bp, require_positive

PLANT_KINDS = ("flash", "binary", "dry_steam", "enhanced")
PLANT_STATUSES = ("draft", "active", "suspended", "retired")
PLANT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}

_PLANT_SELECT = (
    "SELECT geo_plants.*, sites.code AS site_code,"
    " sites.status AS site_status FROM geo_plants"
    " JOIN sites ON sites.id = geo_plants.site_id"
)
_PLANT_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "plant_kind",
    "status",
    "rated_power_w",
    entity.kw_field("rated_kw", "rated_power_w"),
    "thermal_capacity_w",
    entity.kw_field("thermal_capacity_kw", "thermal_capacity_w"),
    "design_flow_milli_kg_s",
    entity.milli_field("design_flow_kg_s", "design_flow_milli_kg_s"),
    "reinjection_target_bp",
    entity.bp_field("reinjection_target_percent", "reinjection_target_bp"),
    "min_pressure_milli_bar",
    entity.milli_field("min_pressure_bar", "min_pressure_milli_bar"),
    "max_silica_milli_mg_l",
    entity.milli_field("max_silica_mg_l", "max_silica_milli_mg_l"),
    "scaling_limit_milli",
    entity.milli_field("scaling_limit", "scaling_limit_milli"),
    "created_by",
    *entity.SPEC_TAIL,
)
plant_row = entity.row_lookup(_PLANT_SELECT, "geo_plants", "geothermal plant")


def require_live_plant(store: Store, code: str) -> Row:
    plant = plant_row(store, code)
    if plant["status"] == "retired":
        raise errors.ConflictError(f"geothermal plant {code} is retired", code="plant_retired")
    return plant


def require_active_plant(store: Store, code: str) -> Row:
    plant = require_live_plant(store, code)
    if plant["status"] != "active":
        raise errors.ConflictError(
            f"geothermal plant {code} is {plant['status']}; operation needs an active plant",
            code="plant_not_active",
        )
    return plant


def present_plant(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _PLANT_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM geo_wells WHERE plant_id = ?) AS wells,"
            " (SELECT COUNT(*) FROM geo_wells WHERE plant_id = ?"
            "   AND status = 'active') AS active_wells,"
            " (SELECT COALESCE(SUM(max_flow_milli_kg_s), 0) FROM geo_wells"
            "   WHERE plant_id = ? AND status = 'active'"
            "   AND well_kind = 'production') AS production_flow,"
            " (SELECT COALESCE(SUM(max_flow_milli_kg_s), 0) FROM geo_wells"
            "   WHERE plant_id = ? AND status = 'active'"
            "   AND well_kind = 'injection') AS injection_flow,"
            " (SELECT COUNT(*) FROM geo_workovers w JOIN geo_wells gw"
            "   ON gw.id = w.well_id WHERE gw.plant_id = ?"
            "   AND w.status IN ('planned','approved','in_progress'))"
            "   AS open_workovers,"
            " (SELECT COALESCE(SUM(amount_cents), 0) FROM geo_heat_sales"
            "   WHERE plant_id = ? AND status = 'confirmed')"
            "   AS heat_outstanding_cents",
            (row["id"],) * 6,
        )
    )
    design = int(row["design_flow_milli_kg_s"])
    presented["well_count"] = int(totals["wells"])
    presented["active_well_count"] = int(totals["active_wells"])
    presented["active_production_flow_milli_kg_s"] = int(totals["production_flow"])
    presented["active_injection_flow_milli_kg_s"] = int(totals["injection_flow"])
    presented["production_flow_share_bp"] = ratio_bp(int(totals["production_flow"]), design)
    presented["injection_flow_share_bp"] = ratio_bp(int(totals["injection_flow"]), design)
    presented["open_workover_count"] = int(totals["open_workovers"])
    presented["heat_outstanding_cents"] = int(totals["heat_outstanding_cents"])
    return presented


get_plant = entity.derived_presenter(plant_row, present_plant)
list_plants = entity.presenting_lister(
    "list_plants",
    _PLANT_SELECT,
    _PLANT_SPEC,
    "geo_plants.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "geo_plants.status", validate.choice_filter(PLANT_STATUSES, "status")),
        (
            "plant_kind",
            "geo_plants.plant_kind",
            validate.choice_filter(PLANT_KINDS, "plant_kind"),
        ),
    ),
    get_plant,
)


def add_plant(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    plant_kind: str,
    rated_power_w: int,
    thermal_capacity_w: int,
    design_flow_milli_kg_s: int,
    reinjection_target_bp: int,
    min_pressure_milli_bar: int,
    max_silica_milli_mg_l: int,
    scaling_limit_milli: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    plant_kind = validate.require_choice(plant_kind, PLANT_KINDS, "plant_kind")
    require_positive(rated_power_w, "rated_kw")
    require_positive(thermal_capacity_w, "thermal_capacity_kw")
    if rated_power_w >= thermal_capacity_w:
        raise errors.ValidationError(
            "rated electric power must be below thermal capacity;"
            " conversion efficiency cannot reach 100%",
            code="efficiency_impossible",
        )
    require_positive(design_flow_milli_kg_s, "design_flow_kg_s")
    require_bp(reinjection_target_bp, "reinjection_target", positive=True)
    require_positive(min_pressure_milli_bar, "min_pressure_bar")
    require_positive(max_silica_milli_mg_l, "max_silica_mg_l")
    if not -5000 <= scaling_limit_milli <= 5000:
        raise errors.ValidationError(
            "scaling_limit must be between -5 and 5", code="scaling_out_of_range"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="geo_plants",
            label="geothermal plant",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "plant_kind": plant_kind,
                "status": "draft",
                "rated_power_w": rated_power_w,
                "thermal_capacity_w": thermal_capacity_w,
                "design_flow_milli_kg_s": design_flow_milli_kg_s,
                "reinjection_target_bp": reinjection_target_bp,
                "min_pressure_milli_bar": min_pressure_milli_bar,
                "max_silica_milli_mg_l": max_silica_milli_mg_l,
                "scaling_limit_milli": scaling_limit_milli,
                "created_by": actor,
                "note": note,
            },
            audit_action="geoplant.add",
            entity="geo_plant",
            detail=f"{plant_kind} plant at {site_code}",
            present_row=lambda s, c: get_plant(s, c),
        )


def set_plant_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, PLANT_STATUSES, "status")

    def guard(row: Row) -> None:
        if target == "active":
            if row["site_status"] == "decommissioned":
                raise errors.ConflictError(
                    f"site {row['site_code']} is decommissioned", code="site_closed"
                )
            for kind in ("production", "injection"):
                ready = store.fetch_one(
                    "SELECT code FROM geo_wells WHERE plant_id = ? AND well_kind = ?"
                    " AND status IN ('completed','active','shut_in') LIMIT 1",
                    (row["id"], kind),
                )
                if ready is None:
                    raise errors.ConflictError(
                        f"plant {code} has no completed {kind} well",
                        code=f"no_{kind}_well",
                    )
        if target == "retired":
            for sql, label, error in (
                (
                    "SELECT code FROM geo_wells WHERE plant_id = ?"
                    " AND status IN ('active','workover') ORDER BY code LIMIT 1",
                    "active well",
                    "plant_wells_active",
                ),
                (
                    "SELECT code FROM geo_heat_sales WHERE plant_id = ?"
                    " AND status IN ('draft','confirmed') ORDER BY code LIMIT 1",
                    "unsettled heat sale",
                    "plant_heat_unsettled",
                ),
                (
                    "SELECT code FROM geo_reinjection_records WHERE plant_id = ?"
                    " AND status = 'draft' ORDER BY code LIMIT 1",
                    "draft reinjection record",
                    "plant_reinjection_draft",
                ),
            ):
                found = store.fetch_one(sql, (row["id"],))
                if found is not None:
                    raise errors.ConflictError(
                        f"geothermal plant {code} still has {label} {found['code']}",
                        code=error,
                    )

    return entity.lifecycle_status(
        store,
        actor,
        table="geo_plants",
        label="geothermal plant",
        lookup=plant_row,
        code=code,
        target=target,
        transitions=PLANT_TRANSITIONS,
        audit_action="geoplant.status",
        entity="geo_plant",
        present_row=lambda s, c, _row: get_plant(s, c),
        guard=guard,
    )
