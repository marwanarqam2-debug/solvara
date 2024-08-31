"""Wind turbine blade register and blade inspections.

A blade belongs to one wind-turbine asset at a rotor position
(1-3, one live blade per position); its length bounds every radial
measurement taken on it later, and its design life plus install
date fix the design end the life-extension work argues from.
Inspections are drone, rope-access, platform, ground or internal:
a drone flight above its wind limit and a lone rope worker are
refused whole rather than recorded as if they happened, coverage
is never clamped, and verification is second-person.
"""

from __future__ import annotations

from solvara import assets, entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import add_months, day_or_today, parse_day
from solvara.units import require_non_negative, require_positive

BLADE_STATUSES = ("planned", "active", "maintenance", "retired")
BLADE_TRANSITIONS = entity.PLANNED_ACTIVE_LIFECYCLE
INSPECTION_METHODS = ("drone", "rope", "platform", "ground", "internal")
INSPECTION_STATUSES = ("recorded", "verified", "void")
INSPECTION_TRANSITIONS = entity.RECORDED_VERIFIED_LIFECYCLE
# Drone inspection wind limit: 15.0 m/s in tenths.
DRONE_WIND_LIMIT_TENTHS_MS = 150

_BLADE_SELECT = (
    "SELECT wr_blades.*, assets.code AS asset_code,"
    " assets.kind AS asset_kind, assets.status AS asset_status,"
    " sites.code AS site_code, sites.status AS site_status"
    " FROM wr_blades JOIN assets ON assets.id = wr_blades.asset_id"
    " JOIN sites ON sites.id = assets.site_id"
)
_BLADE_SPEC: entity.Spec = (
    "code",
    ("asset", "asset_code"),
    ("site", "site_code"),
    "position",
    "serial",
    "model",
    "length_milli_m",
    entity.milli_field("length_m", "length_milli_m"),
    "root_diameter_milli_m",
    entity.milli_field("root_diameter_m", "root_diameter_milli_m"),
    "mass_kg",
    "design_life_years",
    "installed_on",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
blade_row = entity.row_lookup(_BLADE_SELECT, "wr_blades", "blade")
require_live_blade = entity.status_guard(
    blade_row,
    "blade",
    forbidden={"retired": ("blade_retired", "is retired")},
)
require_active_blade = entity.status_guard(
    blade_row,
    "blade",
    forbidden={"retired": ("blade_retired", "is retired")},
    required=("active", "blade_not_active", "; this needs an active blade"),
)


def design_end_on(row: Row) -> str:
    """Install date plus design life: the date extension argues from."""
    installed = parse_day(str(row["installed_on"]), "installed_on")
    return add_months(installed, int(row["design_life_years"]) * 12).isoformat()


def present_blade(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _BLADE_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM wr_inspections WHERE blade_id = ?"
            "   AND status = 'verified') AS verified_inspections,"
            " (SELECT COUNT(*) FROM wr_damage WHERE blade_id = ?"
            "   AND status != 'closed') AS open_damage,"
            " (SELECT COUNT(*) FROM wr_damage WHERE blade_id = ?"
            "   AND status != 'closed'"
            "   AND severity IN ('major','critical')) AS serious_damage,"
            " (SELECT COUNT(*) FROM wr_repair_jobs"
            "   JOIN wr_damage ON wr_damage.id = wr_repair_jobs.damage_id"
            "   WHERE wr_damage.blade_id = ?"
            "   AND wr_repair_jobs.status IN ('planned','in_progress'))"
            "   AS open_jobs,"
            " (SELECT COUNT(*) FROM wr_warranties WHERE blade_id = ?"
            "   AND status = 'active') AS active_warranties,"
            " (SELECT COALESCE(SUM(actual_cents), 0) FROM wr_repair_jobs"
            "   JOIN wr_damage ON wr_damage.id = wr_repair_jobs.damage_id"
            "   WHERE wr_damage.blade_id = ?"
            "   AND wr_repair_jobs.status = 'completed') AS repair_spend",
            (row["id"],) * 6,
        )
    )
    presented.update(
        entity.int_totals(
            totals,
            "verified_inspections",
            "open_damage",
            "serious_damage",
            "open_jobs",
            "active_warranties",
        )
    )
    presented["repair_spend_cents"] = int(totals["repair_spend"])
    presented["design_end_on"] = design_end_on(row)
    latest = store.fetch_one(
        "SELECT inspected_on, method FROM wr_inspections"
        " WHERE blade_id = ? AND status = 'verified'"
        " ORDER BY inspected_on DESC, code DESC LIMIT 1",
        (row["id"],),
    )
    presented["latest_inspection_on"] = None if latest is None else latest["inspected_on"]
    presented["latest_inspection_method"] = None if latest is None else latest["method"]
    lep = store.fetch_one(
        "SELECT code, product, applied_on, warranty_months FROM wr_lep"
        " WHERE blade_id = ? AND status = 'verified'"
        " ORDER BY applied_on DESC, code DESC LIMIT 1",
        (row["id"],),
    )
    if lep is None:
        presented["lep_code"] = None
        presented["lep_product"] = None
        presented["lep_warranty_ends_on"] = None
    else:
        presented["lep_code"] = lep["code"]
        presented["lep_product"] = lep["product"]
        presented["lep_warranty_ends_on"] = add_months(
            parse_day(str(lep["applied_on"]), "applied_on"),
            int(lep["warranty_months"]),
        ).isoformat()
    assessment = store.fetch_one(
        "SELECT code, recommendation, extension_tenths_years"
        " FROM wr_life_assessments WHERE blade_id = ?"
        " AND status IN ('confirmed','locked')"
        " ORDER BY assessed_on DESC, code DESC LIMIT 1",
        (row["id"],),
    )
    presented["latest_assessment"] = None if assessment is None else assessment["code"]
    presented["latest_recommendation"] = (
        None if assessment is None else assessment["recommendation"]
    )
    presented["extension_tenths_years"] = (
        0 if assessment is None else int(assessment["extension_tenths_years"])
    )
    presented["extended_end_on"] = add_months(
        parse_day(design_end_on(row), "design_end_on"),
        presented["extension_tenths_years"] * 12 // 10,
    ).isoformat()
    return presented


get_blade = entity.derived_presenter(blade_row, present_blade)
list_blades = entity.presenting_lister(
    "list_blades",
    _BLADE_SELECT,
    _BLADE_SPEC,
    "wr_blades.code",
    (
        ("asset_code", "assets.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "wr_blades.status", validate.choice_filter(BLADE_STATUSES, "status")),
    ),
    get_blade,
)


def add_blade(
    store: Store,
    actor: str,
    *,
    code: str,
    asset_code: str,
    position: int,
    serial: str,
    model: str,
    length_milli_m: int,
    root_diameter_milli_m: int,
    mass_kg: int,
    design_life_years: int,
    installed_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    serial = validate.require_name(serial, "serial")
    model = validate.require_name(model, "model")
    if position not in (1, 2, 3):
        raise errors.ValidationError(
            "position must be 1, 2 or 3", code="position_out_of_range"
        )
    require_positive(length_milli_m, "length")
    require_positive(root_diameter_milli_m, "root_diameter")
    if root_diameter_milli_m >= length_milli_m:
        raise errors.ValidationError(
            "root_diameter must be below length", code="root_diameter_too_wide"
        )
    require_positive(mass_kg, "mass")
    if not 1 <= design_life_years <= 60:
        raise errors.ValidationError(
            "design_life_years must be between 1 and 60",
            code="design_life_out_of_range",
        )
    installed = parse_day(installed_on, "installed_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        asset = assets.get_asset_row(store, asset_code)
        if asset["kind"] != "wind_turbine":
            raise errors.ValidationError(
                f"asset {asset_code} is a {asset['kind']}, not a wind_turbine",
                code="asset_not_turbine",
            )
        if asset["status"] == "decommissioned":
            raise errors.ConflictError(
                f"asset {asset_code} is decommissioned", code="asset_closed"
            )
        clash = store.fetch_one(
            "SELECT code FROM wr_blades WHERE asset_id = ? AND position = ?"
            " AND status != 'retired'",
            (asset["id"], position),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"turbine {asset_code} position {position} already holds"
                f" blade {clash['code']}",
                code="blade_position_taken",
            )
        return entity.create_row(
            store,
            actor,
            table="wr_blades",
            label="blade",
            values={
                "code": code,
                "asset_id": asset["id"],
                "position": position,
                "serial": serial,
                "model": model,
                "length_milli_m": length_milli_m,
                "root_diameter_milli_m": root_diameter_milli_m,
                "mass_kg": mass_kg,
                "design_life_years": design_life_years,
                "installed_on": installed,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="blade.add",
            entity="blade",
            detail=f"position {position} on {asset_code}",
            present_row=lambda s, c: get_blade(s, c),
        )


def set_blade_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, BLADE_STATUSES, "status")

    def guard(row: Row) -> None:
        if target == "active" and row["asset_status"] == "decommissioned":
            raise errors.ConflictError(
                f"asset {row['asset_code']} is decommissioned", code="asset_closed"
            )
        if target == "active" and row["site_status"] == "decommissioned":
            raise errors.ConflictError(
                f"site {row['site_code']} is decommissioned", code="site_closed"
            )
        if target == "retired":
            for sql, label, error in (
                (
                    "SELECT code FROM wr_damage WHERE blade_id = ?"
                    " AND status != 'closed' ORDER BY code LIMIT 1",
                    "open damage",
                    "blade_damage_open",
                ),
                (
                    "SELECT wr_repair_jobs.code AS code FROM wr_repair_jobs"
                    " JOIN wr_damage ON wr_damage.id = wr_repair_jobs.damage_id"
                    " WHERE wr_damage.blade_id = ?"
                    " AND wr_repair_jobs.status IN ('planned','in_progress')"
                    " ORDER BY wr_repair_jobs.code LIMIT 1",
                    "open repair job",
                    "blade_jobs_open",
                ),
                (
                    "SELECT code FROM wr_warranties WHERE blade_id = ?"
                    " AND status = 'active' ORDER BY code LIMIT 1",
                    "active warranty",
                    "blade_warranty_active",
                ),
            ):
                found = store.fetch_one(sql, (row["id"],))
                if found is not None:
                    raise errors.ConflictError(
                        f"blade {code} still has {label} {found['code']}",
                        code=error,
                    )

    return entity.lifecycle_status(
        store,
        actor,
        table="wr_blades",
        label="blade",
        lookup=blade_row,
        code=code,
        target=target,
        transitions=BLADE_TRANSITIONS,
        audit_action="blade.status",
        entity="blade",
        present_row=lambda s, c, _row: get_blade(s, c),
        guard=guard,
    )


_INSPECTION_SELECT = (
    "SELECT wr_inspections.*, wr_blades.code AS blade_code,"
    " assets.code AS asset_code FROM wr_inspections"
    " JOIN wr_blades ON wr_blades.id = wr_inspections.blade_id"
    " JOIN assets ON assets.id = wr_blades.asset_id"
)
_INSPECTION_SPEC: entity.Spec = (
    "code",
    ("blade", "blade_code"),
    ("asset", "asset_code"),
    "method",
    "inspected_on",
    "inspector",
    "coverage_bp",
    entity.bp_field("coverage_percent", "coverage_bp"),
    "findings_count",
    "wind_tenths_ms",
    entity.tenths_field("wind_ms", "wind_tenths_ms"),
    "crew_count",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
inspection_row = entity.row_lookup(_INSPECTION_SELECT, "wr_inspections", "blade inspection")
get_inspection = entity.presenter(inspection_row, _INSPECTION_SPEC)
list_inspections = entity.lister(
    "list_inspections",
    _INSPECTION_SELECT,
    _INSPECTION_SPEC,
    "wr_inspections.inspected_on, wr_inspections.code",
    (
        ("blade_code", "wr_blades.code", validate.optional_code),
        ("method", "wr_inspections.method", validate.choice_filter(INSPECTION_METHODS, "method")),
        (
            "status",
            "wr_inspections.status",
            validate.choice_filter(INSPECTION_STATUSES, "status"),
        ),
    ),
)


def add_inspection(
    store: Store,
    actor: str,
    *,
    code: str,
    blade_code: str,
    method: str,
    inspected_on: str,
    inspector: str,
    coverage_bp: int,
    findings_count: int,
    wind_tenths_ms: int,
    crew_count: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    method = validate.require_choice(method, INSPECTION_METHODS, "method")
    day = parse_day(inspected_on, "inspected_on").isoformat()
    inspector = validate.require_name(inspector, "inspector")
    if not 1 <= coverage_bp <= 10000:
        raise errors.ValidationError(
            "coverage must be between 0.01% and 100%",
            code="coverage_out_of_range",
        )
    require_non_negative(findings_count, "findings_count")
    require_non_negative(wind_tenths_ms, "wind")
    require_positive(crew_count, "crew_count")
    if method == "drone" and wind_tenths_ms > DRONE_WIND_LIMIT_TENTHS_MS:
        raise errors.ValidationError(
            "drone inspection wind exceeds the 15.0 m/s flight limit;"
            " the flight is refused, not recorded as flown",
            code="drone_wind_limit",
        )
    if method == "rope" and crew_count < 2:
        raise errors.ValidationError(
            "rope-access inspection needs a crew of at least 2",
            code="rope_crew_too_small",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        blade = require_live_blade(store, blade_code)
        if day < str(blade["installed_on"]):
            raise errors.ValidationError(
                f"inspected_on {day} precedes blade installation"
                f" {blade['installed_on']}",
                code="inspected_before_install",
            )
        clash = store.fetch_one(
            "SELECT code FROM wr_inspections WHERE blade_id = ?"
            " AND inspected_on = ? AND method = ? AND status != 'void'",
            (blade["id"], day, method),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"blade {blade_code} already has {method} inspection"
                f" {clash['code']} on {day}",
                code="inspection_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="wr_inspections",
            label="blade inspection",
            values={
                "code": code,
                "blade_id": blade["id"],
                "method": method,
                "inspected_on": day,
                "inspector": inspector,
                "coverage_bp": coverage_bp,
                "findings_count": findings_count,
                "wind_tenths_ms": wind_tenths_ms,
                "crew_count": crew_count,
                "status": "recorded",
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="bladeinspect.add",
            entity="blade_inspection",
            detail=f"{method} on {blade_code} at {day}",
            lookup=inspection_row,
            spec=_INSPECTION_SPEC,
        )


_INSPECTION_DECISION = entity.DatedDecision(
    anchor_column="inspected_on",
    audit_action="bladeinspect.status",
    before_code="verified_before_inspected",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="blade_inspection",
    label="blade inspection",
    message="blade inspection {code} was recorded by {actor};"
    " a second person must verify it",
    on_column="verified_on",
    table="wr_inspections",
    transitions=INSPECTION_TRANSITIONS,
)


def set_inspection_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, INSPECTION_STATUSES, "status")
    # Validate the date shape even for void, like other dated decisions.
    day_or_today(on, "on")
    return entity.second_person_dated_status(
        store,
        actor,
        lookup=inspection_row,
        get_one=get_inspection,
        code=code,
        target=target,
        on=on,
        decision=_INSPECTION_DECISION,
    )
