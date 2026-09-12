"""Combined forecasting and metered output for hybrid plants.

A combined forecast states expected solar and wind energy over one
horizon; the exportable share derives against the shared
interconnection limit, so the expected curtailment (combined energy
the connection cannot carry) is visible before the period runs,
never declared by the forecaster. Each technology's forecast is
capped at its active nameplate over the horizon. Output intervals
record one metered hour the same way: solar and wind generation
plus what actually exported, with clipping derived as the
difference and export refused past the interconnection limit.
Both registers verify second-person.
"""

from __future__ import annotations  # noqa: I001


from solvara import errors, hybrid, validate
from solvara.entity import SPEC_TAIL, create_row, presenting_lister, row_lookup
from solvara.entity_present import Spec, kwh_field, present
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp, require_non_negative

from solvara.hybrid_forecast_records import (
    FORECAST_STATUSES as FORECAST_STATUSES,
    FORECAST_TRANSITIONS as FORECAST_TRANSITIONS,
    INTERVAL_STATUSES as INTERVAL_STATUSES,
    INTERVAL_TRANSITIONS as INTERVAL_TRANSITIONS,
    MAX_HORIZON_HOURS as MAX_HORIZON_HOURS,
    verified_status as verified_status,
    _hour_aligned as _hour_aligned,
    _cap_check as _cap_check,
    _FORECAST_SELECT as _FORECAST_SELECT,
    _FORECAST_SPEC as _FORECAST_SPEC,
    forecast_row as forecast_row,
    present_forecast as present_forecast,
    get_forecast as get_forecast,
    list_forecasts as list_forecasts,
)


def add_forecast(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    period_start: str,
    horizon_hours: int,
    solar_forecast_wh: int,
    wind_forecast_wh: int,
    confidence_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    stamp = _hour_aligned(period_start, "period_start")
    if not 1 <= horizon_hours <= MAX_HORIZON_HOURS:
        raise errors.ValidationError(
            f"horizon_hours must be between 1 and {MAX_HORIZON_HOURS}",
            code="horizon_out_of_range",
        )
    require_non_negative(solar_forecast_wh, "solar_forecast")
    require_non_negative(wind_forecast_wh, "wind_forecast")
    if solar_forecast_wh + wind_forecast_wh == 0:
        raise errors.ValidationError(
            "a combined forecast of zero energy carries no information",
            code="forecast_empty",
        )
    if not 1 <= confidence_bp <= 10_000:
        raise errors.ValidationError(
            "confidence must be between 0.01% and 100%", code="confidence_out_of_range"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = hybrid.require_active_plant(store, plant_code)
        capacity = hybrid.active_capacity(store, plant["id"])
        _cap_check(solar_forecast_wh, int(capacity["solar_w"]), horizon_hours, "solar", plant_code)
        _cap_check(wind_forecast_wh, int(capacity["wind_w"]), horizon_hours, "wind", plant_code)
        existing = store.fetch_one(
            "SELECT code FROM hyb_forecasts WHERE plant_id = ? AND period_start = ?"
            " AND horizon_hours = ? AND status != 'void'",
            (plant["id"], stamp, horizon_hours),
        )
        if existing is not None:
            raise errors.ConflictError(
                f"plant {plant_code} already has forecast {existing['code']}"
                f" for {stamp} over {horizon_hours} h",
                code="forecast_exists",
            )
        return create_row(
            store,
            actor,
            table="hyb_forecasts",
            label="hybrid forecast",
            values={
                "code": code,
                "plant_id": plant["id"],
                "period_start": stamp,
                "horizon_hours": horizon_hours,
                "solar_forecast_wh": solar_forecast_wh,
                "wind_forecast_wh": wind_forecast_wh,
                "confidence_bp": confidence_bp,
                "status": "recorded",
                "created_by": actor,
                "note": note,
            },
            audit_action="hybforecast.add",
            entity="hyb_forecast",
            detail=f"{stamp} +{horizon_hours}h on {plant_code}",
            present_row=lambda s, c: get_forecast(s, c),
        )


def set_forecast_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    return verified_status(
        store,
        actor,
        code,
        status,
        on,
        table="hyb_forecasts",
        label="hybrid forecast",
        lookup=forecast_row,
        get_one=get_forecast,
        anchor_column="period_start",
        audit_action="hybforecast.status",
        entity_name="hyb_forecast",
    )


_INTERVAL_SELECT = (
    "SELECT hyb_intervals.*, hyb_plants.code AS plant_code,"
    " hyb_plants.interconnection_limit_w AS limit_w,"
    " hyb_plants.allocation_method AS allocation_method FROM hyb_intervals"
    " JOIN hyb_plants ON hyb_plants.id = hyb_intervals.plant_id"
)
_INTERVAL_SPEC: Spec = (
    "code",
    ("plant", "plant_code"),
    "interval_start",
    "solar_output_wh",
    kwh_field("solar_output_kwh", "solar_output_wh"),
    "wind_output_wh",
    kwh_field("wind_output_kwh", "wind_output_wh"),
    "exported_wh",
    kwh_field("exported_kwh", "exported_wh"),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *SPEC_TAIL,
)
interval_row = row_lookup(_INTERVAL_SELECT, "hyb_intervals", "hybrid output interval")


def present_interval(store: Store, row: Row) -> Payload:
    presented = present(row, _INTERVAL_SPEC)
    solar_wh, wind_wh = int(row["solar_output_wh"]), int(row["wind_output_wh"])
    generated = solar_wh + wind_wh
    exported = int(row["exported_wh"])
    capacity = hybrid.active_capacity(store, row["plant_id"])
    nameplate = int(capacity["solar_w"]) + int(capacity["wind_w"])
    presented["generated_wh"] = generated
    presented["clipped_wh"] = generated - exported
    presented["clipping_bp"] = ratio_bp(generated - exported, generated)
    presented["solar_share_bp"] = ratio_bp(solar_wh, generated)
    presented["capacity_factor_bp"] = ratio_bp(generated, nameplate)
    presented["limit_utilisation_bp"] = ratio_bp(exported, int(row["limit_w"]))
    return presented


def get_interval(store: Store, code: str) -> Payload:
    return present_interval(store, interval_row(store, code))


list_intervals = presenting_lister(
    "list_intervals",
    _INTERVAL_SELECT,
    _INTERVAL_SPEC,
    "hyb_intervals.interval_start, hyb_intervals.code",
    (
        ("plant_code", "hyb_plants.code", validate.optional_code),
        ("status", "hyb_intervals.status", validate.choice_filter(INTERVAL_STATUSES, "status")),
    ),
    get_interval,
)


def add_interval(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    interval_start: str,
    solar_output_wh: int,
    wind_output_wh: int,
    exported_wh: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    stamp = _hour_aligned(interval_start, "interval_start")
    require_non_negative(solar_output_wh, "solar_output")
    require_non_negative(wind_output_wh, "wind_output")
    require_non_negative(exported_wh, "exported")
    if exported_wh > solar_output_wh + wind_output_wh:
        raise errors.ValidationError(
            "exported energy exceeds solar plus wind generation",
            code="export_exceeds_generation",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = hybrid.require_active_plant(store, plant_code)
        if exported_wh > int(plant["interconnection_limit_w"]):
            raise errors.ValidationError(
                f"exported {exported_wh} Wh in one hour exceeds plant"
                f" {plant_code} interconnection limit"
                f" {plant['interconnection_limit_w']} W",
                code="export_exceeds_limit",
            )
        capacity = hybrid.active_capacity(store, plant["id"])
        _cap_check(solar_output_wh, int(capacity["solar_w"]), 1, "solar", plant_code)
        _cap_check(wind_output_wh, int(capacity["wind_w"]), 1, "wind", plant_code)
        existing = store.fetch_one(
            "SELECT code FROM hyb_intervals WHERE plant_id = ? AND interval_start = ?"
            " AND status != 'void'",
            (plant["id"], stamp),
        )
        if existing is not None:
            raise errors.ConflictError(
                f"plant {plant_code} already has interval {existing['code']} for {stamp}",
                code="interval_exists",
            )
        return create_row(
            store,
            actor,
            table="hyb_intervals",
            label="hybrid output interval",
            values={
                "code": code,
                "plant_id": plant["id"],
                "interval_start": stamp,
                "solar_output_wh": solar_output_wh,
                "wind_output_wh": wind_output_wh,
                "exported_wh": exported_wh,
                "status": "recorded",
                "created_by": actor,
                "note": note,
            },
            audit_action="hybinterval.add",
            entity="hyb_interval",
            detail=f"{stamp} on {plant_code}",
            present_row=lambda s, c: get_interval(s, c),
        )


def set_interval_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    return verified_status(
        store,
        actor,
        code,
        status,
        on,
        table="hyb_intervals",
        label="hybrid output interval",
        lookup=interval_row,
        get_one=get_interval,
        anchor_column="interval_start",
        audit_action="hybinterval.status",
        entity_name="hyb_interval",
    )
