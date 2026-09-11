"""Combined forecasting and metered output for hybrid plants.

Split from ``hybrid_forecast`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``hybrid_forecast``, which
import surface.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import errors, hybrid, validate
from solvara.entity import SPEC_TAIL, presenting_lister, row_lookup
from solvara.entity_lifecycle import (
    RECORDED_VERIFIED_LIFECYCLE,
    RECORDED_VERIFIED_STATUSES,
    apply_status_change,
    check_transition,
    second_person,
)
from solvara.entity_present import Spec, bp_field, kwh_field, present
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, format_instant, parse_instant
from solvara.units import ratio_bp

FORECAST_STATUSES = RECORDED_VERIFIED_STATUSES
FORECAST_TRANSITIONS = RECORDED_VERIFIED_LIFECYCLE
INTERVAL_STATUSES = RECORDED_VERIFIED_STATUSES
INTERVAL_TRANSITIONS = RECORDED_VERIFIED_LIFECYCLE
MAX_HORIZON_HOURS = 168


def verified_status(
    store: Store,
    actor: str,
    code: str,
    target: str,
    on: str | None,
    *,
    table: str,
    label: str,
    lookup: Callable[[Store, str], Row],
    get_one: Callable[[Store, str], Payload],
    anchor_column: str,
    audit_action: str,
    entity_name: str,
) -> Payload:
    """Recorded/verified/void move; verification is second-person.

    The decision date may not precede the anchored period's day:
    a forecast or interval cannot be verified before it happens.
    """
    target = validate.require_choice(target, FORECAST_STATUSES, "status")
    day = day_or_today(on, "verified_on")
    with store.transaction():
        row = lookup(store, code)
        check_transition(label, code, str(row["status"]), target, FORECAST_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "verified":
            second_person(row, "created_by", actor, label, code, "recorded", "verify it")
            if day < str(row[anchor_column])[:10]:
                raise errors.ValidationError(
                    f"verified_on {day} precedes {anchor_column} {row[anchor_column]}",
                    code="verified_before_period",
                )
            extra = {"verified_by": actor, "verified_on": day}
        apply_status_change(
            store,
            actor,
            table=table,
            label=label,
            row=row,
            target=target,
            transitions=FORECAST_TRANSITIONS,
            audit_action=audit_action,
            entity=entity_name,
            extra=extra,
        )
        return get_one(store, code)


def _hour_aligned(text: str, field: str) -> str:
    moment = parse_instant(text, field)
    if moment.minute or moment.second or moment.microsecond:
        raise errors.ValidationError(
            f"{field} must fall on a clock hour", code="period_not_aligned"
        )
    return format_instant(moment)


def _cap_check(wh: int, capacity_w: int, hours: int, technology: str, plant_code: str) -> None:
    if wh > capacity_w * hours:
        raise errors.ValidationError(
            f"{technology} energy {wh} Wh exceeds active {technology}"
            f" nameplate {capacity_w} W over {hours} h at {plant_code}",
            code="energy_exceeds_nameplate",
        )


_FORECAST_SELECT = (
    "SELECT hyb_forecasts.*, hyb_plants.code AS plant_code,"
    " hyb_plants.interconnection_limit_w AS limit_w,"
    " hyb_plants.allocation_method AS allocation_method FROM hyb_forecasts"
    " JOIN hyb_plants ON hyb_plants.id = hyb_forecasts.plant_id"
)
_FORECAST_SPEC: Spec = (
    "code",
    ("plant", "plant_code"),
    "period_start",
    "horizon_hours",
    "solar_forecast_wh",
    kwh_field("solar_forecast_kwh", "solar_forecast_wh"),
    "wind_forecast_wh",
    kwh_field("wind_forecast_kwh", "wind_forecast_wh"),
    "confidence_bp",
    bp_field("confidence_percent", "confidence_bp"),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *SPEC_TAIL,
)
forecast_row = row_lookup(_FORECAST_SELECT, "hyb_forecasts", "hybrid forecast")


def present_forecast(store: Store, row: Row) -> Payload:
    presented = present(row, _FORECAST_SPEC)
    solar_wh, wind_wh = int(row["solar_forecast_wh"]), int(row["wind_forecast_wh"])
    combined = solar_wh + wind_wh
    horizon = int(row["horizon_hours"])
    exportable = min(combined, int(row["limit_w"]) * horizon)
    capacity = hybrid.active_capacity(store, row["plant_id"])
    nameplate = int(capacity["solar_w"]) + int(capacity["wind_w"])
    presented["combined_wh"] = combined
    presented["exportable_wh"] = exportable
    presented["expected_curtailed_wh"] = combined - exportable
    presented["expected_curtailment_bp"] = ratio_bp(combined - exportable, combined)
    presented["solar_share_bp"] = ratio_bp(solar_wh, combined)
    presented["capacity_factor_bp"] = ratio_bp(combined, nameplate * horizon)
    presented["limit_utilisation_bp"] = ratio_bp(exportable, int(row["limit_w"]) * horizon)
    return presented


def get_forecast(store: Store, code: str) -> Payload:
    return present_forecast(store, forecast_row(store, code))


list_forecasts = presenting_lister(
    "list_forecasts",
    _FORECAST_SELECT,
    _FORECAST_SPEC,
    "hyb_forecasts.period_start, hyb_forecasts.code",
    (
        ("plant_code", "hyb_plants.code", validate.optional_code),
        ("status", "hyb_forecasts.status", validate.choice_filter(FORECAST_STATUSES, "status")),
    ),
    get_forecast,
)
