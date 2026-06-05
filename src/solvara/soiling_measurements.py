"""Paired clean/soiled yield measurements for soiling stations.

Split from ``soiling`` (stations) at the measurement seam: each
measurement records clean and soiled yield in exact watt-hours,
loss is derived in basis points, and verification is a
second-person decision dated no earlier than the measurement.
"""

from __future__ import annotations

from solvara import entity, errors, soiling, validate
from solvara.entity_decisions import second_person_dated_status
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import format_kwh, require_non_negative, require_positive

MEASUREMENT_METHODS = ("paired_reference", "iv_curve", "optical", "manual")
MEASUREMENT_STATUSES = entity.RECORDED_VERIFIED_STATUSES

MEASUREMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}

_MEASUREMENT_SELECT = (
    "SELECT soiling_measurements.*, soiling_stations.code AS station_code,"
    " soiling_stations.trigger_loss_bp AS trigger_loss_bp,"
    " sites.code AS site_code FROM soiling_measurements"
    " JOIN soiling_stations"
    " ON soiling_stations.id = soiling_measurements.station_id"
    " JOIN sites ON sites.id = soiling_stations.site_id"
)
_MEASUREMENT_SPEC: entity.Spec = (
    "code",
    ("station", "station_code"),
    ("site", "site_code"),
    "recorded_on",
    "clean_yield_wh",
    entity.kwh_field("clean_yield_kwh", "clean_yield_wh"),
    "soiled_yield_wh",
    entity.kwh_field("soiled_yield_kwh", "soiled_yield_wh"),
    "dust_density_milli_g_m2",
    entity.milli_field("dust_density_g_m2", "dust_density_milli_g_m2"),
    "rainfall_milli_mm",
    entity.milli_field("rainfall_mm", "rainfall_milli_mm"),
    "method",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
measurement_row = entity.row_lookup(
    _MEASUREMENT_SELECT, "soiling_measurements", "soiling measurement"
)


def present_measurement(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _MEASUREMENT_SPEC)
    clean = int(row["clean_yield_wh"])
    soiled = int(row["soiled_yield_wh"])
    loss = soiling.loss_bp(clean, soiled)
    presented["soiling_ratio_bp"] = soiling.soiling_ratio_bp(clean, soiled)
    presented["loss_bp"] = loss
    presented["lost_yield_wh"] = clean - soiled
    presented["lost_yield_kwh"] = format_kwh(clean - soiled)
    presented["trigger_loss_bp"] = int(row["trigger_loss_bp"])
    presented["exceeds_trigger"] = loss >= int(row["trigger_loss_bp"])
    return presented


get_measurement = entity.derived_presenter(measurement_row, present_measurement)

list_measurements = entity.presenting_lister(
    "list_measurements",
    _MEASUREMENT_SELECT,
    _MEASUREMENT_SPEC,
    "soiling_measurements.recorded_on, soiling_measurements.code",
    (
        ("station_code", "soiling_stations.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "soiling_measurements.status",
            validate.choice_filter(MEASUREMENT_STATUSES, "status"),
        ),
        (
            "method",
            "soiling_measurements.method",
            validate.choice_filter(MEASUREMENT_METHODS, "method"),
        ),
    ),
    get_measurement,
)


def add_measurement(
    store: Store,
    actor: str,
    *,
    code: str,
    station_code: str,
    recorded_on: str,
    clean_yield_wh: int,
    soiled_yield_wh: int,
    dust_density_milli_g_m2: int,
    rainfall_milli_mm: int,
    method: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(recorded_on, "recorded_on")
    require_positive(clean_yield_wh, "clean_yield")
    require_non_negative(soiled_yield_wh, "soiled_yield")
    if soiled_yield_wh > clean_yield_wh:
        raise errors.ValidationError(
            f"soiled yield {format_kwh(soiled_yield_wh)} kWh exceeds clean yield"
            f" {format_kwh(clean_yield_wh)} kWh; a soiled surface cannot"
            " out-yield its clean reference",
            code="soiled_above_clean",
        )
    require_non_negative(dust_density_milli_g_m2, "dust_density")
    require_non_negative(rainfall_milli_mm, "rainfall")
    method = validate.require_choice(method, MEASUREMENT_METHODS, "method")
    note = validate.optional_text(note, "note")
    with store.transaction():
        station = soiling.require_active_station(store, station_code)
        clash = store.fetch_one(
            "SELECT code FROM soiling_measurements WHERE station_id = ?"
            " AND recorded_on = ? AND method = ? AND status != 'void'"
            " ORDER BY code LIMIT 1",
            (station["id"], day.isoformat(), method),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"station {station_code} already has {method} measurement"
                f" {clash['code']} on {day}",
                code="measurement_duplicate",
            )
        return entity.create_row(
            store,
            actor,
            table="soiling_measurements",
            label="soiling measurement",
            values={
                "code": code,
                "station_id": station["id"],
                "recorded_on": day.isoformat(),
                "clean_yield_wh": clean_yield_wh,
                "soiled_yield_wh": soiled_yield_wh,
                "dust_density_milli_g_m2": dust_density_milli_g_m2,
                "rainfall_milli_mm": rainfall_milli_mm,
                "method": method,
                "status": "recorded",
                "created_by": actor,
                "note": note,
            },
            audit_action="soilmeasure.add",
            entity="soiling_measurement",
            detail=(
                f"{station_code} loss {soiling.loss_bp(clean_yield_wh, soiled_yield_wh)} bp"
                f" on {day} via {method}"
            ),
            present_row=lambda s, c: get_measurement(s, c),
        )


_MEASUREMENT_DECISION = entity.DatedDecision(
    anchor_column="recorded_on",
    audit_action="soilmeasure.status",
    before_code="verified_before_recorded",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="soiling_measurement",
    label="soiling measurement",
    message="soiling measurement {code} was recorded by {actor};" " a second person must verify it",
    on_column="verified_on",
    table="soiling_measurements",
    transitions=MEASUREMENT_TRANSITIONS,
)


def set_measurement_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """recorded -> verified (second person, dated) or void."""
    target = validate.require_choice(status, MEASUREMENT_STATUSES, "status")
    return second_person_dated_status(
        store,
        actor,
        lookup=measurement_row,
        get_one=get_measurement,
        code=code,
        target=target,
        on=on,
        decision=_MEASUREMENT_DECISION,
    )
