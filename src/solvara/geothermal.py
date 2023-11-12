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
(milli-kg/s, milli-bar, milli-degrees, milli-mg/L).
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import format_milliunits, ratio_bp, require_bp, require_positive

PLANT_KINDS = ("flash", "binary", "dry_steam", "enhanced")
PLANT_STATUSES = ("draft", "active", "suspended", "retired")
WELL_KINDS = ("production", "injection", "monitoring")
WELL_STATUSES = (
    "planned",
    "drilling",
    "completed",
    "active",
    "shut_in",
    "workover",
    "abandoned",
)
PLANT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
# Workover is entered and left only through a workover record, so
# the well can never claim to be under intervention without one.
WELL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("drilling", "abandoned"),
    "drilling": ("completed", "abandoned"),
    "completed": ("active", "shut_in", "abandoned"),
    "active": ("shut_in",),
    "shut_in": ("active", "abandoned"),
    "workover": (),
    "abandoned": (),
}
READY_WELL_STATUSES = ("completed", "active", "shut_in")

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

_WELL_SELECT = (
    "SELECT geo_wells.*, geo_plants.code AS plant_code,"
    " geo_plants.status AS plant_status, sites.code AS site_code"
    " FROM geo_wells JOIN geo_plants ON geo_plants.id = geo_wells.plant_id"
    " JOIN sites ON sites.id = geo_plants.site_id"
)
_WELL_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("site", "site_code"),
    "well_kind",
    "status",
    "depth_milli_m",
    entity.milli_field("depth_m", "depth_milli_m"),
    "max_flow_milli_kg_s",
    entity.milli_field("max_flow_kg_s", "max_flow_milli_kg_s"),
    "design_temp_milli_c",
    entity.milli_field("design_temp_c", "design_temp_milli_c"),
    "drilled_on",
    "completed_on",
    "created_by",
    *entity.SPEC_TAIL,
)
well_row = entity.row_lookup(_WELL_SELECT, "geo_wells", "geothermal well")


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


def present_well(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _WELL_SPEC)
    latest = store.fetch_one(
        "SELECT pressure_milli_bar, temp_milli_c, flow_milli_kg_s, read_at"
        " FROM geo_reservoir_readings WHERE well_id = ? AND status = 'verified'"
        " ORDER BY read_at DESC, id DESC LIMIT 1",
        (row["id"],),
    )
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM geo_reservoir_readings WHERE well_id = ?"
            "   AND status = 'verified') AS readings,"
            " (SELECT COUNT(*) FROM geo_brine_samples WHERE well_id = ?"
            "   AND status = 'verified') AS samples,"
            " (SELECT code FROM geo_workovers WHERE well_id = ?"
            "   AND status IN ('planned','approved','in_progress')"
            "   ORDER BY scheduled_on, code LIMIT 1) AS open_workover",
            (row["id"],) * 3,
        )
    )
    presented["verified_reading_count"] = int(totals["readings"])
    presented["verified_sample_count"] = int(totals["samples"])
    presented["open_workover"] = totals["open_workover"]
    presented["latest_read_at"] = latest["read_at"] if latest else None
    presented["latest_pressure_milli_bar"] = int(latest["pressure_milli_bar"]) if latest else None
    presented["latest_temp_milli_c"] = int(latest["temp_milli_c"]) if latest else None
    presented["latest_flow_milli_kg_s"] = int(latest["flow_milli_kg_s"]) if latest else None
    if latest and int(row["max_flow_milli_kg_s"]) > 0:
        presented["flow_utilisation_bp"] = ratio_bp(
            int(latest["flow_milli_kg_s"]), int(row["max_flow_milli_kg_s"])
        )
    else:
        presented["flow_utilisation_bp"] = None
    return presented


get_well = entity.derived_presenter(well_row, present_well)
list_wells = entity.presenting_lister(
    "list_wells",
    _WELL_SELECT,
    _WELL_SPEC,
    "geo_wells.code",
    (
        ("plant_code", "geo_plants.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "geo_wells.status", validate.choice_filter(WELL_STATUSES, "status")),
        ("well_kind", "geo_wells.well_kind", validate.choice_filter(WELL_KINDS, "well_kind")),
    ),
    get_well,
)


def add_well(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    well_kind: str,
    depth_milli_m: int,
    max_flow_milli_kg_s: int,
    design_temp_milli_c: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    well_kind = validate.require_choice(well_kind, WELL_KINDS, "well_kind")
    require_positive(depth_milli_m, "depth_m")
    if well_kind == "monitoring" and max_flow_milli_kg_s != 0:
        raise errors.ValidationError(
            "a monitoring well does not flow; max_flow must be 0",
            code="monitoring_flow",
        )
    if well_kind != "monitoring":
        require_positive(max_flow_milli_kg_s, "max_flow_kg_s")
    if not 0 <= design_temp_milli_c <= 400_000:
        raise errors.ValidationError(
            "design_temp_c must be between 0 and 400", code="temp_out_of_range"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = require_live_plant(store, plant_code)
        if max_flow_milli_kg_s > int(plant["design_flow_milli_kg_s"]):
            raise errors.ValidationError(
                f"well max flow {format_milliunits(max_flow_milli_kg_s)} kg/s exceeds"
                f" plant design flow"
                f" {format_milliunits(int(plant['design_flow_milli_kg_s']))} kg/s",
                code="well_exceeds_design_flow",
            )
        return entity.create_row(
            store,
            actor,
            table="geo_wells",
            label="geothermal well",
            values={
                "code": code,
                "plant_id": plant["id"],
                "well_kind": well_kind,
                "status": "planned",
                "depth_milli_m": depth_milli_m,
                "max_flow_milli_kg_s": max_flow_milli_kg_s,
                "design_temp_milli_c": design_temp_milli_c,
                "drilled_on": None,
                "completed_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="geowell.add",
            entity="geo_well",
            detail=f"{well_kind} well on {plant_code}",
            present_row=lambda s, c: get_well(s, c),
        )


def set_well_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, WELL_STATUSES, "status")
    day = parse_day(on, "on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = well_row(store, code)
        entity.check_transition(
            "geothermal well", code, str(row["status"]), target, WELL_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "drilling":
            extra = {"drilled_on": day}
        elif target == "completed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"well {code} was registered by {actor};"
                " a second person must sign off completion",
            )
            if row["drilled_on"] and day < str(row["drilled_on"]):
                raise errors.ValidationError(
                    f"completed_on {day} precedes drilled_on {row['drilled_on']}",
                    code="completed_before_drilled",
                )
            extra = {"completed_on": day}
        elif target == "active":
            plant = require_active_plant(store, str(row["plant_code"]))
            if row["well_kind"] != "monitoring":
                others = entity.require_written(
                    store.fetch_one(
                        "SELECT COALESCE(SUM(max_flow_milli_kg_s), 0) AS flow"
                        " FROM geo_wells WHERE plant_id = ? AND well_kind = ?"
                        " AND status = 'active' AND id != ?",
                        (plant["id"], row["well_kind"], row["id"]),
                    )
                )
                if int(others["flow"]) + int(row["max_flow_milli_kg_s"]) > int(
                    plant["design_flow_milli_kg_s"]
                ):
                    raise errors.ConflictError(
                        f"active {row['well_kind']} flow would exceed plant"
                        f" {row['plant_code']} design flow",
                        code="design_flow_exceeded",
                    )
        elif target == "abandoned":
            open_wo = store.fetch_one(
                "SELECT code FROM geo_workovers WHERE well_id = ?"
                " AND status IN ('planned','approved','in_progress') LIMIT 1",
                (row["id"],),
            )
            if open_wo is not None:
                raise errors.ConflictError(
                    f"well {code} still has open workover {open_wo['code']}",
                    code="well_workover_open",
                )
        entity.apply_status_change(
            store,
            actor,
            table="geo_wells",
            label="geothermal well",
            row=row,
            target=target,
            transitions=WELL_TRANSITIONS,
            audit_action="geowell.status",
            entity="geo_well",
            extra=extra,
        )
        return get_well(store, code)
