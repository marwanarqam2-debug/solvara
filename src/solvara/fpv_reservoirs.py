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

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, sites, validate
from solvara.entity_decisions import dated_status_setter
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import require_non_negative, require_positive

from solvara.fpv_reservoirs_records import (
    RESERVOIR_KINDS as RESERVOIR_KINDS,
    RESERVOIR_STATUSES as RESERVOIR_STATUSES,
    RESERVOIR_TRANSITIONS as RESERVOIR_TRANSITIONS,
    LEVEL_STATUSES as LEVEL_STATUSES,
    LEVEL_TRANSITIONS as LEVEL_TRANSITIONS,
    _RESERVOIR_SELECT as _RESERVOIR_SELECT,
    _RESERVOIR_SPEC as _RESERVOIR_SPEC,
    reservoir_row as reservoir_row,
    require_live_reservoir as require_live_reservoir,
    require_active_reservoir as require_active_reservoir,
    coverage_limit_m2 as coverage_limit_m2,
    present_reservoir as present_reservoir,
    get_reservoir as get_reservoir,
    list_reservoirs as list_reservoirs,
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
            sites.check_site_open(row["site_status"], row["site_code"])
            if row["commissioned_on"] is None:
                extra = {"commissioned_on": day}
        if target == "retired":
            blockers = (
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
            )
            entity.require_no_blockers(store, row, "floating reservoir", blockers)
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
    message="water level record {code} was recorded by {actor};" " a second person must verify it",
    on_column="verified_on",
    table="fpv_water_levels",
    transitions=LEVEL_TRANSITIONS,
)


set_level_status = dated_status_setter(
    LEVEL_STATUSES, lookup=level_row, get_one=get_level, decision=_LEVEL_DECISION
)
