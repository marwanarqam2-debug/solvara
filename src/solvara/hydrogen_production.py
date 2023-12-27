"""Daily hydrogen production records per electrolyser.

Split from ``hydrogen`` (electrolysers) at the production seam:
specific consumption is derived exactly and stored, physically
implausible values are refused at entry, and records move
draft -> confirmed (second person) -> locked.
"""

from __future__ import annotations

from solvara import entity, hydrogen
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import format_milliunits, half_up_div, ratio_bp, require_positive
from solvara.validate import (
    optional_choice,
    optional_code,
    optional_text,
    require_choice,
    require_code,
)

PRODUCTION_STATUSES = ("draft", "confirmed", "locked")

PRODUCTION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed",),
    "confirmed": ("locked",),
    "locked": (),
}

_PRODUCTION_SELECT = (
    "SELECT hydrogen_production.*, electrolysers.code AS electrolyser_code,"
    " electrolysers.technology AS technology,"
    " electrolysers.efficiency_bp AS efficiency_bp,"
    " electrolysers.rated_capacity_kw AS rated_capacity_kw,"
    " sites.code AS site_code FROM hydrogen_production"
    " JOIN electrolysers ON electrolysers.id = hydrogen_production.electrolyser_id"
    " JOIN sites ON sites.id = electrolysers.site_id"
)
_PRODUCTION_SPEC: entity.Spec = (
    "code",
    ("electrolyser", "electrolyser_code"),
    ("site", "site_code"),
    "technology",
    "period_on",
    "operating_hours_milli",
    entity.milli_field("operating_hours", "operating_hours_milli"),
    "electricity_kwh",
    entity.milli_field("electricity_mwh", "electricity_kwh"),
    "hydrogen_kg_milli",
    entity.milli_field("hydrogen_kg", "hydrogen_kg_milli"),
    "water_litres",
    "specific_milli_kwh_per_kg",
    entity.milli_field("specific_kwh_per_kg", "specific_milli_kwh_per_kg"),
    *entity.CONFIRMED_SPEC_TAIL,
)
production_row = entity.row_lookup(_PRODUCTION_SELECT, "hydrogen_production", "hydrogen production")


def present_production(row: Row) -> Payload:
    presented = entity.present(row, _PRODUCTION_SPEC)
    expected = hydrogen.expected_specific_milli(int(row["efficiency_bp"]))
    actual = int(row["specific_milli_kwh_per_kg"])
    presented["expected_specific_milli_kwh_per_kg"] = expected
    presented["deviation_bp"] = hydrogen.deviation_bp(actual, expected)
    presented["water_litres_per_kg_milli"] = half_up_div(
        int(row["water_litres"]) * 1_000_000, int(row["hydrogen_kg_milli"])
    )
    presented["capacity_factor_bp"] = ratio_bp(
        int(row["electricity_kwh"]) * 1_000,
        int(row["rated_capacity_kw"]) * int(row["operating_hours_milli"]),
    )
    return presented


def get_production(store: Store, code: str) -> Payload:
    return present_production(production_row(store, code))


def list_production(
    store: Store,
    *,
    electrolyser_code: str | None = None,
    site_code: str | None = None,
    status: str | None = None,
    period_on: str | None = None,
) -> list[Payload]:
    rows = entity.list_filtered(
        store,
        _PRODUCTION_SELECT,
        _PRODUCTION_SPEC,
        "hydrogen_production.period_on, hydrogen_production.code",
        (
            ("electrolysers.code", optional_code(electrolyser_code)),
            ("sites.code", optional_code(site_code)),
            (
                "hydrogen_production.status",
                optional_choice(status, PRODUCTION_STATUSES, "status"),
            ),
            (
                "hydrogen_production.period_on",
                parse_day(period_on, "period_on").isoformat() if period_on else None,
            ),
        ),
    )
    return [get_production(store, str(row["code"])) for row in rows]


def add_production(
    store: Store,
    actor: str,
    *,
    code: str,
    electrolyser_code: str,
    period_on: str,
    operating_hours_milli: int,
    electricity_kwh: int,
    hydrogen_kg_milli: int,
    water_litres: int,
    note: str = "",
) -> Payload:
    code = require_code(code)
    period = parse_day(period_on, "period_on")
    if not 1 <= operating_hours_milli <= 24_000:
        raise ValidationError(
            f"operating_hours must be within one day (0..24):"
            f" {format_milliunits(operating_hours_milli)}",
            code="operating_hours_out_of_range",
        )
    require_positive(electricity_kwh, "electricity")
    require_positive(hydrogen_kg_milli, "hydrogen_kg")
    require_positive(water_litres, "water_litres")
    specific = hydrogen.specific_milli(electricity_kwh, hydrogen_kg_milli)
    if not hydrogen.MIN_SPECIFIC_MILLI <= specific <= hydrogen.MAX_SPECIFIC_MILLI:
        raise ValidationError(
            f"specific consumption {format_milliunits(specific)} kWh/kg is"
            f" outside the physical band"
            f" {format_milliunits(hydrogen.MIN_SPECIFIC_MILLI)}.."
            f"{format_milliunits(hydrogen.MAX_SPECIFIC_MILLI)} kWh/kg",
            code="specific_consumption_out_of_band",
        )
    if water_litres * 1000 < hydrogen.MIN_WATER_LITRES_PER_KG * hydrogen_kg_milli:
        raise ValidationError(
            f"water {water_litres} litres is below"
            f" {hydrogen.MIN_WATER_LITRES_PER_KG} litres per kg for"
            f" {format_milliunits(hydrogen_kg_milli)} kg produced",
            code="water_below_stoichiometric",
        )
    note = optional_text(note, "note")
    with store.transaction():
        unit = hydrogen.electrolyser_row(store, electrolyser_code)
        if unit["status"] != "operational":
            raise ConflictError(
                f"electrolyser {electrolyser_code} is {unit['status']};"
                " only operational units record production",
                code="electrolyser_not_operational",
            )
        if unit["commissioned_on"] and period.isoformat() < str(unit["commissioned_on"]):
            raise ValidationError(
                f"period_on {period} precedes commissioning"
                f" {unit['commissioned_on']} of {electrolyser_code}",
                code="production_before_commissioning",
            )
        # Electricity cannot exceed rated capacity over the hours run.
        if electricity_kwh * 1000 > int(unit["rated_capacity_kw"]) * operating_hours_milli:
            raise ValidationError(
                f"electricity {electricity_kwh} kWh exceeds"
                f" {unit['rated_capacity_kw']} kW over"
                f" {format_milliunits(operating_hours_milli)} hours",
                code="electricity_above_capacity",
            )
        clash = store.fetch_one(
            "SELECT code FROM hydrogen_production" " WHERE electrolyser_id = ? AND period_on = ?",
            (unit["id"], period.isoformat()),
        )
        if clash is not None:
            raise ConflictError(
                f"electrolyser {electrolyser_code} already has production"
                f" {clash['code']} for {period}",
                code="production_period_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="hydrogen_production",
            label="hydrogen production",
            values={
                "code": code,
                "electrolyser_id": unit["id"],
                "period_on": period.isoformat(),
                "operating_hours_milli": operating_hours_milli,
                "electricity_kwh": electricity_kwh,
                "hydrogen_kg_milli": hydrogen_kg_milli,
                "water_litres": water_litres,
                "specific_milli_kwh_per_kg": specific,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="hydrogen.production_add",
            entity="hydrogen_production",
            detail=(
                f"{format_milliunits(hydrogen_kg_milli)} kg on {period}"
                f" at {format_milliunits(specific)} kWh/kg"
            ),
            present_row=lambda s, c: get_production(s, c),
        )


def set_production_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> confirmed (second person) -> locked."""
    return entity.confirmed_lifecycle(
        store,
        actor,
        lookup=production_row,
        code=code,
        target=require_choice(status, PRODUCTION_STATUSES, "status"),
        transitions=PRODUCTION_TRANSITIONS,
        table="hydrogen_production",
        label="hydrogen production",
        entity="hydrogen_production",
        audit_action="hydrogen.production_status",
        present_row=get_production,
        period_column="period_on",
        period_label="production period",
        on=on,
    )
