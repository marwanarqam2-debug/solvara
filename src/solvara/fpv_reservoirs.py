"""Floating-solar reservoirs and water-level monitoring.

A reservoir carries its surface area, the share of that surface a
floating plant may cover, and the water-level band moorings are
designed for. Array footprints are summed against the coverage cap
in presentation, never stored as a counter, and a level reading
outside the band is flagged as evidence, never refused or clamped:
the water was where it was. Levels verify second-person, one live
record per reservoir per day. Retirement is refused while arrays
or maintenance boats are live on the water.
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive

RESERVOIR_KINDS = (
    "reservoir",
    "lake",
    "pond",
    "quarry",
    "tailings_dam",
    "irrigation",
)
RESERVOIR_STATUSES = ("draft", "active", "suspended", "retired")
RESERVOIR_TRANSITIONS = entity.DRAFT_ACTIVE_LIFECYCLE
LEVEL_STATUSES = ("recorded", "verified", "void")
LEVEL_TRANSITIONS = entity.RECORDED_VERIFIED_LIFECYCLE

_RESERVOIR_SELECT = (
    "SELECT fpv_reservoirs.*, sites.code AS site_code,"
    " sites.status AS site_status FROM fpv_reservoirs"
    " JOIN sites ON sites.id = fpv_reservoirs.site_id"
)
_RESERVOIR_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "kind",
    "surface_area_m2",
    "max_coverage_bp",
    entity.bp_field("max_coverage_percent", "max_coverage_bp"),
    "min_level_milli_m",
    entity.milli_field("min_level_m", "min_level_milli_m"),
    "max_level_milli_m",
    entity.milli_field("max_level_m", "max_level_milli_m"),
    "max_depth_milli_m",
    entity.milli_field("max_depth_m", "max_depth_milli_m"),
    "status",
    "commissioned_on",
    "created_by",
    *entity.SPEC_TAIL,
)
reservoir_row = entity.row_lookup(_RESERVOIR_SELECT, "fpv_reservoirs", "floating reservoir")
require_live_reservoir = entity.status_guard(
    reservoir_row,
    "floating reservoir",
    forbidden={"retired": ("reservoir_retired", "is retired")},
)
require_active_reservoir = entity.status_guard(
    reservoir_row,
    "floating reservoir",
    forbidden={"retired": ("reservoir_retired", "is retired")},
    required=("active", "reservoir_not_active", "; this needs an active reservoir"),
)


def coverage_limit_m2(row: Row) -> int:
    """Footprint cap in m2: the coverage share of the surface, floored."""
    return int(row["surface_area_m2"]) * int(row["max_coverage_bp"]) // 10000


def present_reservoir(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _RESERVOIR_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM fpv_arrays WHERE reservoir_id = ?"
            "   AND status != 'retired') AS arrays,"
            " (SELECT COUNT(*) FROM fpv_arrays WHERE reservoir_id = ?"
            "   AND status = 'active') AS active_arrays,"
            " (SELECT COALESCE(SUM(footprint_m2), 0) FROM fpv_arrays"
            "   WHERE reservoir_id = ? AND status != 'retired') AS footprint,"
            " (SELECT COALESCE(SUM(module_count * module_rated_w), 0)"
            "   FROM fpv_arrays WHERE reservoir_id = ?"
            "   AND status = 'active') AS rated_w,"
            " (SELECT COUNT(*) FROM fpv_boats WHERE reservoir_id = ?"
            "   AND status = 'active') AS active_boats,"
            " (SELECT COUNT(*) FROM fpv_biofouling JOIN fpv_arrays"
            "   ON fpv_arrays.id = fpv_biofouling.array_id"
            "   WHERE fpv_arrays.reservoir_id = ?"
            "   AND fpv_biofouling.status != 'closed') AS open_fouling,"
            " (SELECT COUNT(*) FROM fpv_biofouling JOIN fpv_arrays"
            "   ON fpv_arrays.id = fpv_biofouling.array_id"
            "   WHERE fpv_arrays.reservoir_id = ?"
            "   AND fpv_biofouling.status != 'closed'"
            "   AND fpv_biofouling.severity IN ('major','critical'))"
            "   AS serious_fouling",
            (row["id"],) * 7,
        )
    )
    presented.update(
        entity.int_totals(
            totals,
            "arrays",
            "active_arrays",
            "active_boats",
            "open_fouling",
            "serious_fouling",
        )
    )
    footprint = int(totals["footprint"])
    presented["footprint_m2"] = footprint
    presented["coverage_bp"] = ratio_bp(footprint, int(row["surface_area_m2"]))
    presented["coverage_limit_m2"] = coverage_limit_m2(row)
    presented["coverage_headroom_m2"] = coverage_limit_m2(row) - footprint
    presented["rated_power_w"] = int(totals["rated_w"])
    latest = store.fetch_one(
        "SELECT level_milli_m, recorded_on FROM fpv_water_levels"
        " WHERE reservoir_id = ? AND status = 'verified'"
        " ORDER BY recorded_on DESC, code DESC LIMIT 1",
        (row["id"],),
    )
    if latest is None:
        presented["latest_level_milli_m"] = None
        presented["latest_level_on"] = None
        presented["level_within_band"] = None
    else:
        level = int(latest["level_milli_m"])
        presented["latest_level_milli_m"] = level
        presented["latest_level_on"] = latest["recorded_on"]
        presented["level_within_band"] = (
            int(row["min_level_milli_m"]) <= level <= int(row["max_level_milli_m"])
        )
    return presented


get_reservoir = entity.derived_presenter(reservoir_row, present_reservoir)
list_reservoirs = entity.presenting_lister(
    "list_reservoirs",
    _RESERVOIR_SELECT,
    _RESERVOIR_SPEC,
    "fpv_reservoirs.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "fpv_reservoirs.status",
            validate.choice_filter(RESERVOIR_STATUSES, "status"),
        ),
        ("kind", "fpv_reservoirs.kind", validate.choice_filter(RESERVOIR_KINDS, "kind")),
    ),
    get_reservoir,
)


def add_reservoir(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    kind: str,
    surface_area_m2: int,
    max_coverage_bp: int,
    min_level_milli_m: int,
    max_level_milli_m: int,
    max_depth_milli_m: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, RESERVOIR_KINDS, "kind")
    require_positive(surface_area_m2, "surface_area")
    if not 1 <= max_coverage_bp <= 10000:
        raise errors.ValidationError(
            "max_coverage must be between 0.01% and 100%",
            code="max_coverage_out_of_range",
        )
    require_non_negative(min_level_milli_m, "min_level")
    require_positive(max_level_milli_m, "max_level")
    if min_level_milli_m >= max_level_milli_m:
        raise errors.ValidationError(
            "min_level must be below max_level", code="level_band_inverted"
        )
    require_positive(max_depth_milli_m, "max_depth")
    if max_level_milli_m - min_level_milli_m > max_depth_milli_m:
        raise errors.ValidationError(
            "level band is wider than the maximum depth",
            code="level_band_exceeds_depth",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="fpv_reservoirs",
            label="floating reservoir",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "kind": kind,
                "surface_area_m2": surface_area_m2,
                "max_coverage_bp": max_coverage_bp,
                "min_level_milli_m": min_level_milli_m,
                "max_level_milli_m": max_level_milli_m,
                "max_depth_milli_m": max_depth_milli_m,
                "status": "draft",
                "commissioned_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="fpvreservoir.add",
            entity="fpv_reservoir",
            detail=f"{name} at {site_code}",
            present_row=lambda s, c: get_reservoir(s, c),
        )


def set_reservoir_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, RESERVOIR_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = reservoir_row(store, code)
        entity.check_transition(
            "floating reservoir", code, str(row["status"]), target, RESERVOIR_TRANSITIONS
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
            for sql, label, error in (
                (
                    "SELECT code FROM fpv_arrays WHERE reservoir_id = ?"
                    " AND status != 'retired' ORDER BY code LIMIT 1",
                    "live array",
                    "reservoir_arrays_live",
                ),
                (
                    "SELECT code FROM fpv_boats WHERE reservoir_id = ?"
                    " AND status != 'retired' ORDER BY code LIMIT 1",
                    "live boat",
                    "reservoir_boats_live",
                ),
            ):
                found = store.fetch_one(sql, (row["id"],))
                if found is not None:
                    raise errors.ConflictError(
                        f"floating reservoir {code} still has {label} {found['code']}",
                        code=error,
                    )
        entity.apply_status_change(
            store,
            actor,
            table="fpv_reservoirs",
            label="floating reservoir",
            row=row,
            target=target,
            transitions=RESERVOIR_TRANSITIONS,
            audit_action="fpvreservoir.status",
            entity="fpv_reservoir",
            extra=extra,
        )
        return get_reservoir(store, code)


_LEVEL_SELECT = (
    "SELECT fpv_water_levels.*, fpv_reservoirs.code AS reservoir_code,"
    " fpv_reservoirs.min_level_milli_m AS band_min_milli_m,"
    " fpv_reservoirs.max_level_milli_m AS band_max_milli_m"
    " FROM fpv_water_levels"
    " JOIN fpv_reservoirs ON fpv_reservoirs.id = fpv_water_levels.reservoir_id"
)
_LEVEL_SPEC: entity.Spec = (
    "code",
    ("reservoir", "reservoir_code"),
    "recorded_on",
    "level_milli_m",
    entity.milli_field("level_m", "level_milli_m"),
    "temperature_tenths_c",
    entity.tenths_field("temperature_c", "temperature_tenths_c"),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
level_row = entity.row_lookup(_LEVEL_SELECT, "fpv_water_levels", "water level record")


def present_level(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _LEVEL_SPEC)
    level = int(row["level_milli_m"])
    presented["within_band"] = int(row["band_min_milli_m"]) <= level <= int(row["band_max_milli_m"])
    presented["below_band_milli_m"] = max(0, int(row["band_min_milli_m"]) - level)
    presented["above_band_milli_m"] = max(0, level - int(row["band_max_milli_m"]))
    previous = store.fetch_one(
        "SELECT level_milli_m FROM fpv_water_levels"
        " WHERE reservoir_id = ? AND status = 'verified'"
        " AND recorded_on < ? ORDER BY recorded_on DESC, code DESC LIMIT 1",
        (row["reservoir_id"], row["recorded_on"]),
    )
    presented["change_milli_m"] = (
        None if previous is None else level - int(previous["level_milli_m"])
    )
    return presented


get_level = entity.derived_presenter(level_row, present_level)
list_levels = entity.presenting_lister(
    "list_levels",
    _LEVEL_SELECT,
    _LEVEL_SPEC,
    "fpv_water_levels.recorded_on, fpv_water_levels.code",
    (
        ("reservoir_code", "fpv_reservoirs.code", validate.optional_code),
        ("status", "fpv_water_levels.status", validate.choice_filter(LEVEL_STATUSES, "status")),
    ),
    get_level,
)


def add_level(
    store: Store,
    actor: str,
    *,
    code: str,
    reservoir_code: str,
    recorded_on: str,
    level_milli_m: int,
    temperature_tenths_c: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(recorded_on, "recorded_on").isoformat()
    require_non_negative(level_milli_m, "level")
    if not -100 <= temperature_tenths_c <= 600:
        raise errors.ValidationError(
            "temperature must be between -10.0C and 60.0C",
            code="temperature_out_of_range",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        reservoir = require_live_reservoir(store, reservoir_code)
        existing = store.fetch_one(
            "SELECT code FROM fpv_water_levels WHERE reservoir_id = ?"
            " AND recorded_on = ? AND status != 'void'",
            (reservoir["id"], day),
        )
        if existing is not None:
            raise errors.ConflictError(
                f"reservoir {reservoir_code} already has water level record"
                f" {existing['code']} on {day}",
                code="level_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="fpv_water_levels",
            label="water level record",
            values={
                "code": code,
                "reservoir_id": reservoir["id"],
                "recorded_on": day,
                "level_milli_m": level_milli_m,
                "temperature_tenths_c": temperature_tenths_c,
                "status": "recorded",
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="fpvlevel.add",
            entity="fpv_water_level",
            detail=f"{level_milli_m} milli-m on {reservoir_code} at {day}",
            present_row=lambda s, c: get_level(s, c),
        )


_LEVEL_DECISION = entity.DatedDecision(
    anchor_column="recorded_on",
    audit_action="fpvlevel.status",
    before_code="verified_before_recorded",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="fpv_water_level",
    label="water level record",
    message="water level record {code} was recorded by {actor};"
    " a second person must verify it",
    on_column="verified_on",
    table="fpv_water_levels",
    transitions=LEVEL_TRANSITIONS,
)


def set_level_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, LEVEL_STATUSES, "status")
    return entity.second_person_dated_status(
        store,
        actor,
        lookup=level_row,
        get_one=get_level,
        code=code,
        target=target,
        on=on,
        decision=_LEVEL_DECISION,
    )
