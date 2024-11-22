"""Desalination water offtake contracts and deliveries.

Split from desal_energy at the offtake seam: energy links and
production days stay there; offtake contracts may not contract past
design capacity in total, and deliveries confirm second-person
inside the contract window and price from volume.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.desal_plants import (
    require_live_plant,
)
from solvara.entity_lifecycle import CONFIRMED_VOID_LIFECYCLE
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import half_up_div, ratio_bp, require_non_negative, require_positive

OFFTAKE_KINDS = ("municipal", "industrial", "agricultural", "mining", "utility")
OFFTAKE_STATUSES = ("draft", "active", "suspended", "expired", "terminated")
OFFTAKE_TRANSITIONS = entity.DRAFT_LIFECYCLE
DELIVERY_STATUSES = ("draft", "confirmed", "void")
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


def _offtake_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["plant_status"] != "active":
            raise errors.ConflictError(
                f"desalination plant {row['plant_code']} is"
                f" {row['plant_status']}; offtake {code} activates only"
                " on an active plant",
                code="plant_not_active",
            )
        if target == "terminated":
            found = store.fetch_one(
                "SELECT code FROM des_deliveries WHERE offtake_id = ?"
                " AND status = 'draft' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if found is not None:
                raise errors.ConflictError(
                    f"water offtake {code} still has draft delivery" f" {found['code']}",
                    code="offtake_deliveries_draft",
                )

    return guard


set_offtake_status = entity.status_setter(
    OFFTAKE_STATUSES,
    table="des_offtakes",
    label="water offtake",
    lookup=offtake_row,
    transitions=OFFTAKE_TRANSITIONS,
    audit_action="desofftake.status",
    entity="des_offtake",
    get_one=get_offtake,
    guard_factory=_offtake_guard,
    expires_on=lambda row: str(row["ends_on"]),
)

_DELIVERY_SELECT = (
    "SELECT des_deliveries.*, des_offtakes.code AS offtake_code,"
    " des_offtakes.buyer AS buyer,"
    " des_offtakes.price_cents_per_m3 AS price_cents_per_m3,"
    " des_plants.code AS plant_code FROM des_deliveries"
    " JOIN des_offtakes ON des_offtakes.id = des_deliveries.offtake_id"
    " JOIN des_plants ON des_plants.id = des_offtakes.plant_id"
)
_DELIVERY_SPEC: entity.Spec = (
    "code",
    ("offtake", "offtake_code"),
    ("plant", "plant_code"),
    "buyer",
    "delivered_on",
    "volume_milli_m3",
    entity.milli_field("volume_m3", "volume_milli_m3"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
delivery_row = entity.row_lookup(_DELIVERY_SELECT, "des_deliveries", "water delivery")


def present_delivery(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _DELIVERY_SPEC)
    presented["price_cents_per_m3"] = int(row["price_cents_per_m3"])
    presented["amount_cents"] = half_up_div(
        int(row["volume_milli_m3"]) * int(row["price_cents_per_m3"]), 1000
    )
    return presented


get_delivery = entity.derived_presenter(delivery_row, present_delivery)
list_deliveries = entity.presenting_lister(
    "list_deliveries",
    _DELIVERY_SELECT,
    _DELIVERY_SPEC,
    "des_deliveries.delivered_on, des_deliveries.code",
    (
        ("offtake_code", "des_offtakes.code", validate.optional_code),
        ("plant_code", "des_plants.code", validate.optional_code),
        (
            "status",
            "des_deliveries.status",
            validate.choice_filter(DELIVERY_STATUSES, "status"),
        ),
    ),
    get_delivery,
)


def add_delivery(
    store: Store,
    actor: str,
    *,
    code: str,
    offtake_code: str,
    delivered_on: str,
    volume_milli_m3: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(delivered_on, "delivered_on").isoformat()
    require_positive(volume_milli_m3, "volume")
    note = validate.optional_text(note, "note")
    with store.transaction():
        offtake = require_active_offtake(store, offtake_code)
        if not str(offtake["starts_on"]) <= day < str(offtake["ends_on"]):
            raise errors.ValidationError(
                f"delivered_on {day} is outside offtake {offtake_code}"
                f" window {offtake['starts_on']}..{offtake['ends_on']}",
                code="delivery_outside_window",
            )
        used = entity.require_written(
            store.fetch_one(
                "SELECT COALESCE(SUM(volume_milli_m3), 0) AS volume"
                " FROM des_deliveries WHERE offtake_id = ?"
                " AND delivered_on = ? AND status != 'void'",
                (offtake["id"], day),
            )
        )
        cap = int(offtake["contracted_m3_day"]) * 1000
        if int(used["volume"]) + volume_milli_m3 > cap:
            raise errors.ValidationError(
                f"deliveries {int(used['volume']) + volume_milli_m3}"
                f" milli-m3 on {day} exceed contracted {cap} milli-m3/day",
                code="delivery_exceeds_contracted",
            )
        return entity.create_row(
            store,
            actor,
            table="des_deliveries",
            label="water delivery",
            values={
                "code": code,
                "offtake_id": offtake["id"],
                "delivered_on": day,
                "volume_milli_m3": volume_milli_m3,
                "status": "draft",
                "created_by": actor,
                "confirmed_by": None,
                "confirmed_on": None,
                "note": note,
            },
            audit_action="desdelivery.add",
            entity="des_delivery",
            detail=f"{volume_milli_m3} milli-m3 on {offtake_code} at {day}",
            present_row=lambda s, c: get_delivery(s, c),
        )


_DELIVERY_DECISION = entity.DatedDecision(
    anchor_column="delivered_on",
    audit_action="desdelivery.status",
    before_code="confirmed_before_delivered",
    by_column="confirmed_by",
    date_label="confirmed_on",
    decisive="confirmed",
    entity="des_delivery",
    label="water delivery",
    message="water delivery {code} was recorded by {actor};" " a second person must confirm it",
    on_column="confirmed_on",
    table="des_deliveries",
    transitions=DELIVERY_TRANSITIONS,
)


def set_delivery_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, DELIVERY_STATUSES, "status")
    return entity.second_person_dated_status(
        store,
        actor,
        lookup=delivery_row,
        get_one=get_delivery,
        code=code,
        target=target,
        on=on,
        decision=_DELIVERY_DECISION,
    )
