"""Desalination water offtake contracts and deliveries.

Split from ``desal_offtake`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``desal_offtake``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.desal_plants import (
    require_live_plant,
)
from solvara.entity_lifecycle import (
    CONFIRMED_VOID_LIFECYCLE,
    CONFIRMED_VOID_STATUSES,
    DRAFT_LIFECYCLE,
    DRAFT_STATUSES,
)
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import half_up_div, ratio_bp, require_non_negative, require_positive

OFFTAKE_KINDS = ("municipal", "industrial", "agricultural", "mining", "utility")
OFFTAKE_STATUSES = DRAFT_STATUSES
OFFTAKE_TRANSITIONS = DRAFT_LIFECYCLE
DELIVERY_STATUSES = CONFIRMED_VOID_STATUSES
DELIVERY_TRANSITIONS = CONFIRMED_VOID_LIFECYCLE


_OFFTAKE_SELECT = (
    "SELECT des_offtakes.*, des_plants.code AS plant_code,"
    " des_plants.status AS plant_status FROM des_offtakes"
    " JOIN des_plants ON des_plants.id = des_offtakes.plant_id"
)
_OFFTAKE_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    "buyer",
    "kind",
    "contracted_m3_day",
    "price_cents_per_m3",
    entity.cents_field("price_usd_per_m3", "price_cents_per_m3"),
    "starts_on",
    "ends_on",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
offtake_row = entity.row_lookup(_OFFTAKE_SELECT, "des_offtakes", "water offtake")
require_active_offtake = entity.status_guard(
    offtake_row,
    "water offtake",
    required=("active", "offtake_not_active", "; this needs an active offtake"),
)


def present_offtake(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _OFFTAKE_SPEC)
    days = (parse_day(str(row["ends_on"])) - parse_day(str(row["starts_on"]))).days
    presented["contract_days"] = days
    presented["contracted_total_milli_m3"] = int(row["contracted_m3_day"]) * days * 1000
    totals = entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS deliveries,"
            " COALESCE(SUM(volume_milli_m3), 0) AS volume"
            " FROM des_deliveries WHERE offtake_id = ?"
            " AND status = 'confirmed'",
            (row["id"],),
        )
    )
    volume = int(totals["volume"])
    presented["confirmed_deliveries"] = int(totals["deliveries"])
    presented["delivered_milli_m3"] = volume
    presented["delivered_bp"] = ratio_bp(volume, int(presented["contracted_total_milli_m3"]))
    presented["delivered_value_cents"] = half_up_div(volume * int(row["price_cents_per_m3"]), 1000)
    return presented


get_offtake = entity.derived_presenter(offtake_row, present_offtake)
list_offtakes = entity.presenting_lister(
    "list_offtakes",
    _OFFTAKE_SELECT,
    _OFFTAKE_SPEC,
    "des_offtakes.starts_on, des_offtakes.code",
    (
        ("plant_code", "des_plants.code", validate.optional_code),
        (
            "status",
            "des_offtakes.status",
            validate.choice_filter(OFFTAKE_STATUSES, "status"),
        ),
        ("kind", "des_offtakes.kind", validate.choice_filter(OFFTAKE_KINDS, "kind")),
    ),
    get_offtake,
)


def add_offtake(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    buyer: str,
    kind: str,
    contracted_m3_day: int,
    price_cents_per_m3: int,
    starts_on: str,
    ends_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    buyer = validate.require_name(buyer, "buyer")
    kind = validate.require_choice(kind, OFFTAKE_KINDS, "kind")
    require_positive(contracted_m3_day, "contracted")
    require_non_negative(price_cents_per_m3, "price")
    start = parse_day(starts_on, "starts_on")
    end = parse_day(ends_on, "ends_on")
    if end <= start:
        raise errors.ValidationError(
            f"ends_on {end} must follow starts_on {start}", code="bad_period"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = require_live_plant(store, plant_code)
        overlap = store.fetch_one(
            "SELECT code FROM des_offtakes WHERE plant_id = ? AND buyer = ?"
            " AND status IN ('draft','active','suspended')"
            " AND starts_on < ? AND ? < ends_on ORDER BY code LIMIT 1",
            (plant["id"], buyer, end.isoformat(), start.isoformat()),
        )
        if overlap is not None:
            raise errors.ConflictError(
                f"offtake {overlap['code']} already covers {buyer}" " in this window",
                code="offtake_overlap",
            )
        used = entity.require_written(
            store.fetch_one(
                "SELECT COALESCE(SUM(contracted_m3_day), 0) AS contracted"
                " FROM des_offtakes WHERE plant_id = ?"
                " AND status IN ('draft','active','suspended')"
                " AND starts_on < ? AND ? < ends_on",
                (plant["id"], end.isoformat(), start.isoformat()),
            )
        )
        if int(used["contracted"]) + contracted_m3_day > int(plant["design_capacity_m3_day"]):
            raise errors.ValidationError(
                f"contracted {int(used['contracted']) + contracted_m3_day}"
                f" m3/day exceeds plant {plant_code} design"
                f" {plant['design_capacity_m3_day']} m3/day",
                code="offtake_exceeds_plant",
            )
        return entity.create_row(
            store,
            actor,
            table="des_offtakes",
            label="water offtake",
            values={
                "code": code,
                "plant_id": plant["id"],
                "buyer": buyer,
                "kind": kind,
                "contracted_m3_day": contracted_m3_day,
                "price_cents_per_m3": price_cents_per_m3,
                "starts_on": start.isoformat(),
                "ends_on": end.isoformat(),
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="desofftake.add",
            entity="des_offtake",
            detail=f"{buyer} on {plant_code}",
            present_row=lambda s, c: get_offtake(s, c),
        )
