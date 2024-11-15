"""Desalination plants, intakes and outfalls.

A plant carries its design permeate capacity, recovery target,
specific-energy target and brine salinity cap; nothing derived is
stored as a counter. Intakes and outfalls register on a live plant
and activate only on an active one, their live flow totals refused
whole past what the plant design can feed or discharge. Retirement
is refused while trains, intakes, outfalls, tanks, energy links or
offtakes are still live on the plant.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, sites, sqlident, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today
from solvara.units import ratio_bp, require_non_negative, require_positive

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
                    sqlident.first_child_code_sql(
                        table, "plant_id", ("retired",), negate_status=True
                    ),
                    (row["id"], "retired"),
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


def _gear_guard(label: str) -> Callable[[Store, str, str], Callable[[Row], None]]:
    def factory(_store: Store, code: str, target: str) -> Callable[[Row], None]:
        def guard(row: Row) -> None:
            if target == "active" and row["plant_status"] != "active":
                raise errors.ConflictError(
                    f"desalination plant {row['plant_code']} is"
                    f" {row['plant_status']}; {label} {code} activates"
                    " only on an active plant",
                    code="plant_not_active",
                )

        return guard

    return factory


_INTAKE_SELECT = (
    "SELECT des_intakes.*, des_plants.code AS plant_code,"
    " des_plants.status AS plant_status FROM des_intakes"
    " JOIN des_plants ON des_plants.id = des_intakes.plant_id"
)
_INTAKE_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    "name",
    "kind",
    "max_flow_m3_day",
    "screen_tenths_mm",
    entity.tenths_field("screen_mm", "screen_tenths_mm"),
    "depth_milli_m",
    entity.milli_field("depth_m", "depth_milli_m"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
intake_row = entity.row_lookup(_INTAKE_SELECT, "des_intakes", "intake")
get_intake = entity.presenter(intake_row, _INTAKE_SPEC)
list_intakes = entity.lister(
    "list_intakes",
    _INTAKE_SELECT,
    _INTAKE_SPEC,
    "des_intakes.code",
    (
        ("plant_code", "des_plants.code", validate.optional_code),
        ("status", "des_intakes.status", validate.choice_filter(GEAR_STATUSES, "status")),
        ("kind", "des_intakes.kind", validate.choice_filter(INTAKE_KINDS, "kind")),
    ),
)


def add_intake(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    name: str,
    kind: str,
    max_flow_m3_day: int,
    screen_tenths_mm: int,
    depth_milli_m: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, INTAKE_KINDS, "kind")
    require_positive(max_flow_m3_day, "max_flow")
    if not 1 <= screen_tenths_mm <= 1000:
        raise errors.ValidationError(
            "screen must be between 0.1mm and 100mm", code="screen_out_of_range"
        )
    require_non_negative(depth_milli_m, "depth")
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = require_live_plant(store, plant_code)
        used = entity.require_written(
            store.fetch_one(
                "SELECT COALESCE(SUM(max_flow_m3_day), 0) AS flow"
                " FROM des_intakes WHERE plant_id = ?"
                " AND status != 'retired'",
                (plant["id"],),
            )
        )
        # Feed flow is permeate over recovery; four times design
        # capacity bounds any plausible recovery above 25%.
        cap = int(plant["design_capacity_m3_day"]) * 4
        if int(used["flow"]) + max_flow_m3_day > cap:
            raise errors.ValidationError(
                f"intake flow {int(used['flow']) + max_flow_m3_day} m3/day"
                f" exceeds plant {plant_code} feed bound {cap} m3/day",
                code="intake_flow_exceeds_plant",
            )
        return entity.create_row(
            store,
            actor,
            table="des_intakes",
            label="intake",
            values={
                "code": code,
                "plant_id": plant["id"],
                "name": name,
                "kind": kind,
                "max_flow_m3_day": max_flow_m3_day,
                "screen_tenths_mm": screen_tenths_mm,
                "depth_milli_m": depth_milli_m,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="desintake.add",
            entity="des_intake",
            detail=f"{name} on {plant_code}",
            lookup=intake_row,
            spec=_INTAKE_SPEC,
        )


set_intake_status = entity.status_setter(
    GEAR_STATUSES,
    table="des_intakes",
    label="intake",
    lookup=intake_row,
    transitions=GEAR_TRANSITIONS,
    audit_action="desintake.status",
    entity="des_intake",
    get_one=get_intake,
    guard_factory=_gear_guard("intake"),
)

_OUTFALL_SELECT = (
    "SELECT des_outfalls.*, des_plants.code AS plant_code,"
    " des_plants.status AS plant_status FROM des_outfalls"
    " JOIN des_plants ON des_plants.id = des_outfalls.plant_id"
)
_OUTFALL_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    "name",
    "kind",
    "max_brine_m3_day",
    "diffuser_ports",
    "min_dilution_tenths",
    entity.tenths_field("min_dilution", "min_dilution_tenths"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
outfall_row = entity.row_lookup(_OUTFALL_SELECT, "des_outfalls", "outfall")
require_live_outfall = entity.status_guard(
    outfall_row,
    "outfall",
    forbidden={"retired": ("outfall_retired", "is retired")},
)
get_outfall = entity.presenter(outfall_row, _OUTFALL_SPEC)
list_outfalls = entity.lister(
    "list_outfalls",
    _OUTFALL_SELECT,
    _OUTFALL_SPEC,
    "des_outfalls.code",
    (
        ("plant_code", "des_plants.code", validate.optional_code),
        ("status", "des_outfalls.status", validate.choice_filter(GEAR_STATUSES, "status")),
        ("kind", "des_outfalls.kind", validate.choice_filter(OUTFALL_KINDS, "kind")),
    ),
)


def add_outfall(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    name: str,
    kind: str,
    max_brine_m3_day: int,
    diffuser_ports: int,
    min_dilution_tenths: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, OUTFALL_KINDS, "kind")
    require_positive(max_brine_m3_day, "max_brine")
    require_non_negative(diffuser_ports, "diffuser_ports")
    if kind == "diffuser" and diffuser_ports == 0:
        raise errors.ValidationError(
            "a diffuser outfall needs at least one port",
            code="diffuser_ports_required",
        )
    if kind != "diffuser" and diffuser_ports != 0:
        raise errors.ValidationError(
            "only diffuser outfalls carry diffuser ports",
            code="diffuser_ports_not_applicable",
        )
    if not 10 <= min_dilution_tenths <= 1000:
        raise errors.ValidationError(
            "min_dilution must be between 1.0 and 100.0",
            code="dilution_out_of_range",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = require_live_plant(store, plant_code)
        used = entity.require_written(
            store.fetch_one(
                "SELECT COALESCE(SUM(max_brine_m3_day), 0) AS brine"
                " FROM des_outfalls WHERE plant_id = ?"
                " AND status != 'retired'",
                (plant["id"],),
            )
        )
        cap = int(plant["design_capacity_m3_day"]) * 2
        if int(used["brine"]) + max_brine_m3_day > cap:
            raise errors.ValidationError(
                f"outfall brine {int(used['brine']) + max_brine_m3_day}"
                f" m3/day exceeds plant {plant_code} bound {cap} m3/day",
                code="outfall_capacity_exceeds_plant",
            )
        return entity.create_row(
            store,
            actor,
            table="des_outfalls",
            label="outfall",
            values={
                "code": code,
                "plant_id": plant["id"],
                "name": name,
                "kind": kind,
                "max_brine_m3_day": max_brine_m3_day,
                "diffuser_ports": diffuser_ports,
                "min_dilution_tenths": min_dilution_tenths,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="desoutfall.add",
            entity="des_outfall",
            detail=f"{name} on {plant_code}",
            lookup=outfall_row,
            spec=_OUTFALL_SPEC,
        )


set_outfall_status = entity.status_setter(
    GEAR_STATUSES,
    table="des_outfalls",
    label="outfall",
    lookup=outfall_row,
    transitions=GEAR_TRANSITIONS,
    audit_action="desoutfall.status",
    entity="des_outfall",
    get_one=get_outfall,
    guard_factory=_gear_guard("outfall"),
)
