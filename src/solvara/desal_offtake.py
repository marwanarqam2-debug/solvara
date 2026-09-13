"""Desalination water offtake contracts and deliveries.

Split from desal_energy at the offtake seam: energy links and
production days stay there; offtake contracts may not contract past
design capacity in total, and deliveries confirm second-person
inside the contract window and price from volume.
"""

from __future__ import annotations  # noqa: I001

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.entity_decisions import dated_status_setter
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import half_up_div, require_positive

from solvara.desal_offtake_records import (
    OFFTAKE_KINDS as OFFTAKE_KINDS,
    OFFTAKE_STATUSES as OFFTAKE_STATUSES,
    OFFTAKE_TRANSITIONS as OFFTAKE_TRANSITIONS,
    DELIVERY_STATUSES as DELIVERY_STATUSES,
    DELIVERY_TRANSITIONS as DELIVERY_TRANSITIONS,
    _OFFTAKE_SELECT as _OFFTAKE_SELECT,
    _OFFTAKE_SPEC as _OFFTAKE_SPEC,
    offtake_row as offtake_row,
    require_active_offtake as require_active_offtake,
    present_offtake as present_offtake,
    get_offtake as get_offtake,
    list_offtakes as list_offtakes,
    add_offtake as add_offtake,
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


set_delivery_status = dated_status_setter(
    DELIVERY_STATUSES, lookup=delivery_row, get_one=get_delivery, decision=_DELIVERY_DECISION
)
