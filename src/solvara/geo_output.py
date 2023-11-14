"""Geothermal output and heat sales.

An output record states what a plant actually generated in a
period — electric and thermal watt-hours — and can never exceed
nameplate capacity over the period, so capacity factor is a
derived fact, not an assertion. Heat sales draw against one
confirmed output record: cumulative non-void sales may not exceed
the heat that record confirmed, pricing is exact micro-cents per
kWh, confirmation is a second person and settlement a third hand.
"""

from __future__ import annotations

from datetime import date

from solvara import entity, errors, geothermal, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import energy_value_cents, ratio_bp, require_non_negative, require_positive

OUTPUT_STATUSES = ("draft", "confirmed", "void")
SALE_STATUSES = ("draft", "confirmed", "settled", "void")
_OUTPUT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed", "void"),
    "confirmed": (),
    "void": (),
}
_SALE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed", "void"),
    "confirmed": ("settled", "void"),
    "settled": (),
    "void": (),
}

_OUTPUT_SELECT = (
    "SELECT geo_output_records.*, geo_plants.code AS plant_code,"
    " geo_plants.rated_power_w AS plant_rated_w,"
    " geo_plants.thermal_capacity_w AS plant_thermal_w,"
    " sites.code AS site_code FROM geo_output_records"
    " JOIN geo_plants ON geo_plants.id = geo_output_records.plant_id"
    " JOIN sites ON sites.id = geo_plants.site_id"
)
_OUTPUT_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("site", "site_code"),
    "period_start",
    "period_end",
    "electric_wh",
    entity.kwh_field("electric_kwh", "electric_wh"),
    "heat_wh",
    entity.kwh_field("heat_kwh", "heat_wh"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
output_row = entity.row_lookup(_OUTPUT_SELECT, "geo_output_records", "geothermal output")


def _period_hours(row: Row) -> int:
    start = date.fromisoformat(str(row["period_start"]))
    end = date.fromisoformat(str(row["period_end"]))
    return (end - start).days * 24


def present_output(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _OUTPUT_SPEC)
    hours = _period_hours(row)
    presented["period_hours"] = hours
    presented["capacity_factor_bp"] = ratio_bp(
        int(row["electric_wh"]), int(row["plant_rated_w"]) * hours
    )
    presented["thermal_factor_bp"] = ratio_bp(
        int(row["heat_wh"]), int(row["plant_thermal_w"]) * hours
    )
    sold = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(heat_wh), 0) AS sold,"
            " COALESCE(SUM(amount_cents), 0) AS amount FROM geo_heat_sales"
            " WHERE output_id = ? AND status != 'void'",
            (row["id"],),
        )
    )
    presented["heat_sold_wh"] = int(sold["sold"])
    presented["heat_unsold_wh"] = int(row["heat_wh"]) - int(sold["sold"])
    presented["heat_sold_cents"] = int(sold["amount"])
    return presented


get_output = entity.derived_presenter(output_row, present_output)
list_outputs = entity.presenting_lister(
    "list_outputs",
    _OUTPUT_SELECT,
    _OUTPUT_SPEC,
    "geo_output_records.period_start, geo_output_records.code",
    (
        ("plant_code", "geo_plants.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "geo_output_records.status",
            validate.choice_filter(OUTPUT_STATUSES, "status"),
        ),
    ),
    get_output,
)


def add_output(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    period_start: str,
    period_end: str,
    electric_wh: int,
    heat_wh: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    start = parse_day(period_start, "period_start")
    end = parse_day(period_end, "period_end")
    if end <= start:
        raise errors.ValidationError(
            f"period_end {end} must be after period_start {start}", code="bad_period"
        )
    require_non_negative(electric_wh, "electric_kwh")
    require_non_negative(heat_wh, "heat_kwh")
    if electric_wh + heat_wh == 0:
        raise errors.ValidationError(
            "an output period with no generation records nothing", code="zero_output"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = geothermal.require_active_plant(store, plant_code)
        hours = (end - start).days * 24
        if electric_wh > int(plant["rated_power_w"]) * hours:
            raise errors.ValidationError(
                "electric output exceeds rated power over the period",
                code="output_exceeds_rated",
            )
        if heat_wh > int(plant["thermal_capacity_w"]) * hours:
            raise errors.ValidationError(
                "heat output exceeds thermal capacity over the period",
                code="heat_exceeds_capacity",
            )
        clash = store.fetch_one(
            "SELECT code FROM geo_output_records WHERE plant_id = ?"
            " AND status != 'void' AND period_start < ? AND ? < period_end"
            " ORDER BY code LIMIT 1",
            (plant["id"], end.isoformat(), start.isoformat()),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"output period overlaps record {clash['code']} on plant {plant_code}",
                code="output_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="geo_output_records",
            label="geothermal output",
            values={
                "code": code,
                "plant_id": plant["id"],
                "period_start": start.isoformat(),
                "period_end": end.isoformat(),
                "electric_wh": electric_wh,
                "heat_wh": heat_wh,
                "status": "draft",
                "created_by": actor,
                "confirmed_by": None,
                "confirmed_on": None,
                "note": note,
            },
            audit_action="geooutput.add",
            entity="geo_output_record",
            detail=f"{start}..{end} on {plant_code}",
            present_row=lambda s, c: get_output(s, c),
        )


def set_output_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, OUTPUT_STATUSES, "status")
    day = parse_day(on, "on").isoformat() if on else None
    with store.transaction():
        row = output_row(store, code)
        entity.check_transition(
            "geothermal output", code, str(row["status"]), target, _OUTPUT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "confirmed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"output record {code} was recorded by {actor};" " a second person must confirm it",
            )
            confirmed_on = day or str(row["period_end"])
            if confirmed_on < str(row["period_end"]):
                raise errors.ValidationError(
                    f"confirmed_on {confirmed_on} precedes period_end {row['period_end']}",
                    code="confirmed_before_period_end",
                )
            extra = {"confirmed_by": actor, "confirmed_on": confirmed_on}
        if target == "void":
            sale = store.fetch_one(
                "SELECT code FROM geo_heat_sales WHERE output_id = ?"
                " AND status != 'void' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if sale is not None:
                raise errors.ConflictError(
                    f"output {code} still has heat sale {sale['code']}",
                    code="output_has_sales",
                )
        entity.apply_status_change(
            store,
            actor,
            table="geo_output_records",
            label="geothermal output",
            row=row,
            target=target,
            transitions=_OUTPUT_TRANSITIONS,
            audit_action="geooutput.status",
            entity="geo_output_record",
            extra=extra,
        )
        return get_output(store, code)


_SALE_SELECT = (
    "SELECT geo_heat_sales.*, geo_plants.code AS plant_code,"
    " geo_output_records.code AS output_code,"
    " geo_output_records.heat_wh AS output_heat_wh,"
    " geo_output_records.status AS output_status,"
    " sites.code AS site_code FROM geo_heat_sales"
    " JOIN geo_plants ON geo_plants.id = geo_heat_sales.plant_id"
    " JOIN geo_output_records ON geo_output_records.id = geo_heat_sales.output_id"
    " JOIN sites ON sites.id = geo_plants.site_id"
)
_SALE_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("output", "output_code"),
    ("site", "site_code"),
    "buyer",
    "heat_wh",
    entity.kwh_field("heat_kwh", "heat_wh"),
    "price_micro_cents_per_kwh",
    entity.price_field("price_usd_per_kwh", "price_micro_cents_per_kwh"),
    "amount_cents",
    entity.cents_field("amount_usd", "amount_cents"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    "settled_by",
    "settled_on",
    *entity.SPEC_TAIL,
)
sale_row = entity.row_lookup(_SALE_SELECT, "geo_heat_sales", "heat sale")


def present_sale(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SALE_SPEC)
    presented["share_of_output_bp"] = ratio_bp(int(row["heat_wh"]), int(row["output_heat_wh"]))
    return presented


get_sale = entity.derived_presenter(sale_row, present_sale)
list_sales = entity.presenting_lister(
    "list_sales",
    _SALE_SELECT,
    _SALE_SPEC,
    "geo_heat_sales.code",
    (
        ("plant_code", "geo_plants.code", validate.optional_code),
        ("output_code", "geo_output_records.code", validate.optional_code),
        ("status", "geo_heat_sales.status", validate.choice_filter(SALE_STATUSES, "status")),
        ("buyer", "geo_heat_sales.buyer", validate.name_filter("buyer", max_len=120)),
    ),
    get_sale,
)


def add_sale(
    store: Store,
    actor: str,
    *,
    code: str,
    output_code: str,
    buyer: str,
    heat_wh: int,
    price_micro_cents_per_kwh: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    buyer = validate.require_name(buyer, "buyer", max_len=120)
    require_positive(heat_wh, "heat_kwh")
    require_non_negative(price_micro_cents_per_kwh, "price")
    note = validate.optional_text(note, "note")
    with store.transaction():
        output = output_row(store, output_code)
        if output["status"] != "confirmed":
            raise errors.ConflictError(
                f"output {output_code} is {output['status']};"
                " heat can only be sold against confirmed output",
                code="output_not_confirmed",
            )
        geothermal.require_live_plant(store, str(output["plant_code"]))
        sold = entity.require_written(
            store.fetch_one(
                "SELECT COALESCE(SUM(heat_wh), 0) AS sold FROM geo_heat_sales"
                " WHERE output_id = ? AND status != 'void'",
                (output["id"],),
            )
        )
        if int(sold["sold"]) + heat_wh > int(output["heat_wh"]):
            raise errors.ConflictError(
                f"heat sales against {output_code} would exceed its confirmed heat",
                code="heat_oversold",
            )
        amount = energy_value_cents(heat_wh, price_micro_cents_per_kwh)
        return entity.create_row(
            store,
            actor,
            table="geo_heat_sales",
            label="heat sale",
            values={
                "code": code,
                "plant_id": output["plant_id"],
                "output_id": output["id"],
                "buyer": buyer,
                "heat_wh": heat_wh,
                "price_micro_cents_per_kwh": price_micro_cents_per_kwh,
                "amount_cents": amount,
                "status": "draft",
                "created_by": actor,
                "confirmed_by": None,
                "confirmed_on": None,
                "settled_by": None,
                "settled_on": None,
                "note": note,
            },
            audit_action="geoheatsale.add",
            entity="geo_heat_sale",
            detail=f"{heat_wh} Wh to {buyer} against {output_code}",
            present_row=lambda s, c: get_sale(s, c),
        )


def set_sale_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, SALE_STATUSES, "status")
    day = parse_day(on, "on").isoformat() if on else None
    with store.transaction():
        row = sale_row(store, code)
        entity.check_transition("heat sale", code, str(row["status"]), target, _SALE_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "confirmed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"heat sale {code} was recorded by {actor}; a second person must confirm it",
            )
            extra = {"confirmed_by": actor, "confirmed_on": day or now_utc().date().isoformat()}
        if target == "settled":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"heat sale {code} was recorded by {actor}; a second person must settle it",
            )
            entity.require_second_person(
                row["confirmed_by"],
                actor,
                f"heat sale {code} was confirmed by {actor}; settlement needs a third hand",
            )
            settled_on = day or str(row["confirmed_on"])
            if settled_on < str(row["confirmed_on"]):
                raise errors.ValidationError(
                    f"settled_on {settled_on} precedes confirmed_on {row['confirmed_on']}",
                    code="settled_before_confirmed",
                )
            extra = {"settled_by": actor, "settled_on": settled_on}
        entity.apply_status_change(
            store,
            actor,
            table="geo_heat_sales",
            label="heat sale",
            row=row,
            target=target,
            transitions=_SALE_TRANSITIONS,
            audit_action="geoheatsale.status",
            entity="geo_heat_sale",
            extra=extra,
        )
        return get_sale(store, code)
