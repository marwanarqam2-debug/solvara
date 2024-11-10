"""Desalination plants, intakes and outfalls.

A plant carries its design permeate capacity, recovery target,
specific-energy target and brine salinity cap; nothing derived is
stored as a counter. Intakes and outfalls live in ``desal_gear``
and are re-exported below. Retirement is refused while trains,
intakes, outfalls, tanks, energy links or offtakes are still live
on the plant.
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today
from solvara.units import ratio_bp, require_positive

PLANT_KINDS = (
    "seawater_ro",
    "brackish_ro",
    "thermal_med",
    "thermal_msf",
    "electrodialysis",
)
FEED_SOURCES = ("sea", "estuary", "borehole", "river", "wastewater")
PLANT_STATUSES = ("draft", "active", "suspended", "retired")
PLANT_TRANSITIONS = entity.DRAFT_ACTIVE_LIFECYCLE
INTAKE_KINDS = ("open_ocean", "subsurface", "beach_well", "estuary", "riverside")
OUTFALL_KINDS = (
    "diffuser",
    "single_port",
    "channel",
    "evaporation_pond",
    "deep_well",
)
GEAR_STATUSES = ("planned", "active", "maintenance", "retired")
GEAR_TRANSITIONS = entity.PLANNED_ACTIVE_LIFECYCLE

_FEED_BY_KIND = {
    "seawater_ro": ("sea", "estuary"),
    "brackish_ro": ("estuary", "borehole", "river", "wastewater"),
    "thermal_med": ("sea", "estuary"),
    "thermal_msf": ("sea", "estuary"),
    "electrodialysis": ("estuary", "borehole", "river", "wastewater"),
}

_PLANT_SELECT = (
    "SELECT des_plants.*, sites.code AS site_code,"
    " sites.status AS site_status FROM des_plants"
    " JOIN sites ON sites.id = des_plants.site_id"
)
_PLANT_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "kind",
    "feed_source",
    "design_capacity_m3_day",
    "recovery_target_bp",
    entity.bp_field("recovery_target_percent", "recovery_target_bp"),
    "sec_target_milli_kwh_m3",
    entity.milli_field("sec_target_kwh_m3", "sec_target_milli_kwh_m3"),
    "max_brine_salinity_mg_l",
    "status",
    "commissioned_on",
    "created_by",
    *entity.SPEC_TAIL,
)
plant_row = entity.row_lookup(_PLANT_SELECT, "des_plants", "desalination plant")
require_live_plant = entity.status_guard(
    plant_row,
    "desalination plant",
    forbidden={"retired": ("plant_retired", "is retired")},
)
require_active_plant = entity.status_guard(
    plant_row,
    "desalination plant",
    forbidden={"retired": ("plant_retired", "is retired")},
    required=("active", "plant_not_active", "; this needs an active plant"),
)


def present_plant(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _PLANT_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM des_trains WHERE plant_id = ?"
            "   AND status = 'active') AS active_trains,"
            " (SELECT COALESCE(SUM(capacity_m3_day), 0) FROM des_trains"
            "   WHERE plant_id = ? AND status != 'retired')"
            "   AS train_capacity,"
            " (SELECT COALESCE(SUM(max_flow_m3_day), 0) FROM des_intakes"
            "   WHERE plant_id = ? AND status = 'active') AS intake_flow,"
            " (SELECT COALESCE(SUM(max_brine_m3_day), 0)"
            "   FROM des_outfalls WHERE plant_id = ?"
            "   AND status = 'active') AS outfall_capacity,"
            " (SELECT COALESCE(SUM(level_milli_m3), 0) FROM des_tanks"
            "   WHERE plant_id = ? AND status != 'retired') AS stored,"
            " (SELECT COALESCE(SUM(capacity_milli_m3), 0) FROM des_tanks"
            "   WHERE plant_id = ? AND status != 'retired')"
            "   AS storage_capacity,"
            " (SELECT COALESCE(SUM(contracted_m3_day), 0)"
            "   FROM des_offtakes WHERE plant_id = ?"
            "   AND status = 'active') AS contracted,"
            " (SELECT COUNT(*) FROM des_quality WHERE plant_id = ?"
            "   AND status = 'verified' AND point IN"
            "   ('permeate','product','distribution')"
            "   AND (tds_mg_l > 500 OR ph_tenths < 65 OR ph_tenths > 85))"
            "   AS quality_failures",
            (row["id"],) * 8,
        )
    )
    presented.update(
        entity.int_totals(
            totals,
            "active_trains",
            "quality_failures",
        )
    )
    presented["train_capacity_m3_day"] = int(totals["train_capacity"])
    presented["train_cover_bp"] = ratio_bp(
        int(totals["train_capacity"]), int(row["design_capacity_m3_day"])
    )
    presented["active_intake_flow_m3_day"] = int(totals["intake_flow"])
    presented["active_outfall_capacity_m3_day"] = int(totals["outfall_capacity"])
    presented["stored_milli_m3"] = int(totals["stored"])
    presented["storage_capacity_milli_m3"] = int(totals["storage_capacity"])
    presented["storage_fill_bp"] = ratio_bp(int(totals["stored"]), int(totals["storage_capacity"]))
    presented["contracted_m3_day"] = int(totals["contracted"])
    presented["contracted_bp"] = ratio_bp(
        int(totals["contracted"]), int(row["design_capacity_m3_day"])
    )
    return presented


get_plant = entity.derived_presenter(plant_row, present_plant)
list_plants = entity.presenting_lister(
    "list_plants",
    _PLANT_SELECT,
    _PLANT_SPEC,
    "des_plants.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "des_plants.status", validate.choice_filter(PLANT_STATUSES, "status")),
        ("kind", "des_plants.kind", validate.choice_filter(PLANT_KINDS, "kind")),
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
    kind: str,
    feed_source: str,
    design_capacity_m3_day: int,
    recovery_target_bp: int,
    sec_target_milli_kwh_m3: int,
    max_brine_salinity_mg_l: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, PLANT_KINDS, "kind")
    feed_source = validate.require_choice(feed_source, FEED_SOURCES, "feed_source")
    if feed_source not in _FEED_BY_KIND[kind]:
        raise errors.ValidationError(
            f"{kind} plants do not take {feed_source} feed",
            code="feed_kind_mismatch",
        )
    require_positive(design_capacity_m3_day, "design_capacity")
    if not 1 <= recovery_target_bp <= 9500:
        raise errors.ValidationError(
            "recovery_target must be between 0.01% and 95%",
            code="recovery_target_out_of_range",
        )
    require_positive(sec_target_milli_kwh_m3, "sec_target")
    require_positive(max_brine_salinity_mg_l, "max_brine_salinity")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="des_plants",
            label="desalination plant",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "kind": kind,
                "feed_source": feed_source,
                "design_capacity_m3_day": design_capacity_m3_day,
                "recovery_target_bp": recovery_target_bp,
                "sec_target_milli_kwh_m3": sec_target_milli_kwh_m3,
                "max_brine_salinity_mg_l": max_brine_salinity_mg_l,
                "status": "draft",
                "commissioned_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="desplant.add",
            entity="des_plant",
            detail=f"{name} at {site_code}",
            present_row=lambda s, c: get_plant(s, c),
        )


def set_plant_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, PLANT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = plant_row(store, code)
        entity.check_transition(
            "desalination plant", code, str(row["status"]), target, PLANT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "active":
            if row["site_status"] == "decommissioned":
                raise errors.ConflictError(
                    f"site {row['site_code']} is decommissioned", code="site_closed"
                )
            if row["commissioned_on"] is None:
                extra = {"commissioned_on": day}
        if target == "retired":
            for table, label in (
                ("des_trains", "train"),
                ("des_intakes", "intake"),
                ("des_outfalls", "outfall"),
                ("des_tanks", "tank"),
                ("des_energy_links", "energy link"),
            ):
                found = store.fetch_one(
                    f"SELECT code FROM {table} WHERE plant_id = ?"  # noqa: S608
                    " AND status != 'retired' ORDER BY code LIMIT 1",
                    (row["id"],),
                )
                if found is not None:
                    raise errors.ConflictError(
                        f"desalination plant {code} still has live {label}" f" {found['code']}",
                        code="plant_gear_live",
                    )
            found = store.fetch_one(
                "SELECT code FROM des_offtakes WHERE plant_id = ?"
                " AND status IN ('draft','active','suspended')"
                " ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if found is not None:
                raise errors.ConflictError(
                    f"desalination plant {code} still has live offtake" f" {found['code']}",
                    code="plant_offtake_live",
                )
        entity.apply_status_change(
            store,
            actor,
            table="des_plants",
            label="desalination plant",
            row=row,
            target=target,
            transitions=PLANT_TRANSITIONS,
            audit_action="desplant.status",
            entity="des_plant",
            extra=extra,
        )
        return get_plant(store, code)


# Intakes and outfalls live in desal_gear; re-exported here so
# existing callers keep one import surface. The import sits at the
# bottom because desal_gear reads the gear constants and the live
# plant guard defined above.
from solvara.desal_gear import (  # noqa: E402,F401
    add_intake,
    add_outfall,
    get_intake,
    get_outfall,
    intake_row,
    list_intakes,
    list_outfalls,
    outfall_row,
    require_live_outfall,
    set_intake_status,
    set_outfall_status,
)
