"""Energy coupling, daily production and water offtake.

An energy link contracts power and a daily energy cap no larger
than a day at that power. A production day records feed, permeate
and brine with total and renewable energy; recovery, specific
energy and renewable share derive in presentation, permeate is
refused past train or plant capacity and energy past the link cap,
and confirmation is second-person. Offtake contracts may not
contract past design capacity in total; deliveries confirm
second-person inside the contract window and price from volume.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.desal_plants import (
    GEAR_STATUSES,
    GEAR_TRANSITIONS,
    require_active_plant,
    require_live_plant,
)
from solvara.desal_trains import require_active_train
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import half_up_div, ratio_bp, require_non_negative, require_positive

LINK_SOURCES = ("solar_pv", "wind", "csp", "battery", "grid", "hybrid")
PRODUCTION_STATUSES = ("draft", "confirmed", "locked")
PRODUCTION_TRANSITIONS = entity.CONFIRMED_LOCKED_LIFECYCLE
OFFTAKE_KINDS = ("municipal", "industrial", "agricultural", "mining", "utility")
OFFTAKE_STATUSES = ("draft", "active", "suspended", "expired", "terminated")
OFFTAKE_TRANSITIONS = entity.DRAFT_LIFECYCLE
DELIVERY_STATUSES = ("draft", "confirmed", "void")
DELIVERY_TRANSITIONS = entity.CONFIRMED_VOID_LIFECYCLE

_LINK_SELECT = (
    "SELECT des_energy_links.*, des_plants.code AS plant_code,"
    " des_plants.status AS plant_status FROM des_energy_links"
    " JOIN des_plants ON des_plants.id = des_energy_links.plant_id"
)
_LINK_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    "name",
    "source",
    "contracted_power_w",
    entity.kw_field("contracted_power_kw", "contracted_power_w"),
    "max_daily_energy_wh",
    entity.kwh_field("max_daily_energy_kwh", "max_daily_energy_wh"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
link_row = entity.row_lookup(_LINK_SELECT, "des_energy_links", "energy link")
require_active_link = entity.status_guard(
    link_row,
    "energy link",
    forbidden={"retired": ("link_retired", "is retired")},
    required=("active", "link_not_active", "; this needs an active energy link"),
)


def present_link(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _LINK_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS days,"
            " COALESCE(SUM(energy_wh), 0) AS energy,"
            " COALESCE(SUM(renewable_wh), 0) AS renewable"
            " FROM des_production WHERE energy_link_id = ?"
            " AND status IN ('confirmed','locked')",
            (row["id"],),
        )
    )
    presented["confirmed_days"] = int(totals["days"])
    presented["confirmed_energy_wh"] = int(totals["energy"])
    presented["confirmed_renewable_wh"] = int(totals["renewable"])
    presented["renewable_share_bp"] = ratio_bp(int(totals["renewable"]), int(totals["energy"]))
    return presented


get_link = entity.derived_presenter(link_row, present_link)
list_links = entity.presenting_lister(
    "list_links",
    _LINK_SELECT,
    _LINK_SPEC,
    "des_energy_links.code",
    (
        ("plant_code", "des_plants.code", validate.optional_code),
        (
            "status",
            "des_energy_links.status",
            validate.choice_filter(GEAR_STATUSES, "status"),
        ),
        ("source", "des_energy_links.source", validate.choice_filter(LINK_SOURCES, "source")),
    ),
    get_link,
)


def add_link(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    name: str,
    source: str,
    contracted_power_w: int,
    max_daily_energy_wh: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    source = validate.require_choice(source, LINK_SOURCES, "source")
    require_positive(contracted_power_w, "contracted_power")
    require_positive(max_daily_energy_wh, "max_daily_energy")
    if max_daily_energy_wh > contracted_power_w * 24:
        raise errors.ValidationError(
            "max_daily_energy exceeds one day at contracted power",
            code="daily_energy_exceeds_power",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = require_live_plant(store, plant_code)
        return entity.create_row(
            store,
            actor,
            table="des_energy_links",
            label="energy link",
            values={
                "code": code,
                "plant_id": plant["id"],
                "name": name,
                "source": source,
                "contracted_power_w": contracted_power_w,
                "max_daily_energy_wh": max_daily_energy_wh,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="deslink.add",
            entity="des_energy_link",
            detail=f"{name} on {plant_code}",
            present_row=lambda s, c: get_link(s, c),
        )


def _link_guard(_store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["plant_status"] != "active":
            raise errors.ConflictError(
                f"desalination plant {row['plant_code']} is"
                f" {row['plant_status']}; energy link {code} activates"
                " only on an active plant",
                code="plant_not_active",
            )

    return guard


set_link_status = entity.status_setter(
    GEAR_STATUSES,
    table="des_energy_links",
    label="energy link",
    lookup=link_row,
    transitions=GEAR_TRANSITIONS,
    audit_action="deslink.status",
    entity="des_energy_link",
    get_one=get_link,
    guard_factory=_link_guard,
)

_PROD_SELECT = (
    "SELECT des_production.*, des_plants.code AS plant_code,"
    " des_plants.recovery_target_bp AS recovery_target_bp,"
    " des_plants.sec_target_milli_kwh_m3 AS sec_target_milli_kwh_m3,"
    " des_trains.code AS train_code,"
    " des_energy_links.code AS energy_link_code FROM des_production"
    " JOIN des_plants ON des_plants.id = des_production.plant_id"
    " LEFT JOIN des_trains ON des_trains.id = des_production.train_id"
    " LEFT JOIN des_energy_links"
    " ON des_energy_links.id = des_production.energy_link_id"
)
_PROD_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("train", "train_code"),
    ("energy_link", "energy_link_code"),
    "period_on",
    "feed_milli_m3",
    entity.milli_field("feed_m3", "feed_milli_m3"),
    "permeate_milli_m3",
    entity.milli_field("permeate_m3", "permeate_milli_m3"),
    "brine_milli_m3",
    entity.milli_field("brine_m3", "brine_milli_m3"),
    "energy_wh",
    entity.kwh_field("energy_kwh", "energy_wh"),
    "renewable_wh",
    entity.kwh_field("renewable_kwh", "renewable_wh"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
production_row = entity.row_lookup(_PROD_SELECT, "des_production", "production record")


def present_production(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _PROD_SPEC)
    recovery = ratio_bp(int(row["permeate_milli_m3"]), int(row["feed_milli_m3"]))
    presented["recovery_bp"] = recovery
    presented["recovery_target_bp"] = int(row["recovery_target_bp"])
    presented["recovery_vs_target_bp"] = (
        None if recovery is None else recovery - int(row["recovery_target_bp"])
    )
    sec = half_up_div(int(row["energy_wh"]) * 1000, int(row["permeate_milli_m3"]))
    presented["sec_milli_kwh_m3"] = sec
    presented["sec_target_milli_kwh_m3"] = int(row["sec_target_milli_kwh_m3"])
    presented["sec_over_target"] = sec > int(row["sec_target_milli_kwh_m3"])
    presented["renewable_share_bp"] = ratio_bp(int(row["renewable_wh"]), int(row["energy_wh"]))
    presented["unaccounted_milli_m3"] = (
        int(row["feed_milli_m3"]) - int(row["permeate_milli_m3"]) - int(row["brine_milli_m3"])
    )
    return presented


get_production = entity.derived_presenter(production_row, present_production)
list_production = entity.presenting_lister(
    "list_production",
    _PROD_SELECT,
    _PROD_SPEC,
    "des_production.period_on, des_production.code",
    (
        ("plant_code", "des_plants.code", validate.optional_code),
        ("train_code", "des_trains.code", validate.optional_code),
        (
            "status",
            "des_production.status",
            validate.choice_filter(PRODUCTION_STATUSES, "status"),
        ),
    ),
    get_production,
)


def add_production(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    train_code: str | None = None,
    energy_link_code: str | None = None,
    period_on: str,
    feed_milli_m3: int,
    permeate_milli_m3: int,
    brine_milli_m3: int,
    energy_wh: int,
    renewable_wh: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(period_on, "period_on").isoformat()
    require_positive(feed_milli_m3, "feed")
    require_positive(permeate_milli_m3, "permeate")
    require_non_negative(brine_milli_m3, "brine")
    require_non_negative(energy_wh, "energy")
    require_non_negative(renewable_wh, "renewable")
    if permeate_milli_m3 + brine_milli_m3 > feed_milli_m3:
        raise errors.ValidationError(
            "permeate plus brine exceeds feed; water is not created",
            code="production_mass_balance",
        )
    if renewable_wh > energy_wh:
        raise errors.ValidationError(
            "renewable energy exceeds total energy",
            code="renewable_exceeds_energy",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = require_active_plant(store, plant_code)
        capacity = int(plant["design_capacity_m3_day"])
        train_id: object = None
        if train_code is not None:
            train = require_active_train(store, train_code)
            if int(train["plant_id"]) != int(plant["id"]):
                raise errors.ConflictError(
                    f"train {train_code} belongs to plant"
                    f" {train['plant_code']}, not {plant_code}",
                    code="train_plant_mismatch",
                )
            capacity = int(train["capacity_m3_day"])
            train_id = train["id"]
        if permeate_milli_m3 > capacity * 1000:
            raise errors.ValidationError(
                f"permeate {permeate_milli_m3} milli-m3 exceeds daily"
                f" capacity {capacity * 1000} milli-m3",
                code="permeate_exceeds_capacity",
            )
        link_id: object = None
        if energy_link_code is not None:
            link = require_active_link(store, energy_link_code)
            if int(link["plant_id"]) != int(plant["id"]):
                raise errors.ConflictError(
                    f"energy link {energy_link_code} belongs to plant"
                    f" {link['plant_code']}, not {plant_code}",
                    code="link_plant_mismatch",
                )
            if energy_wh > int(link["max_daily_energy_wh"]):
                raise errors.ValidationError(
                    f"energy {energy_wh} Wh exceeds link"
                    f" {energy_link_code} daily cap"
                    f" {link['max_daily_energy_wh']} Wh",
                    code="energy_exceeds_link",
                )
            link_id = link["id"]
        existing = store.fetch_one(
            "SELECT code FROM des_production WHERE period_on = ?"
            " AND ((train_id IS NULL AND ? IS NULL AND plant_id = ?)"
            " OR train_id = ?)",
            (day, train_id, plant["id"], train_id),
        )
        if existing is not None:
            raise errors.ConflictError(
                f"production record {existing['code']} already covers"
                f" {day} for this plant/train",
                code="production_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="des_production",
            label="production record",
            values={
                "code": code,
                "plant_id": plant["id"],
                "train_id": train_id,
                "energy_link_id": link_id,
                "period_on": day,
                "feed_milli_m3": feed_milli_m3,
                "permeate_milli_m3": permeate_milli_m3,
                "brine_milli_m3": brine_milli_m3,
                "energy_wh": energy_wh,
                "renewable_wh": renewable_wh,
                "status": "draft",
                "created_by": actor,
                "confirmed_by": None,
                "confirmed_on": None,
                "note": note,
            },
            audit_action="desprod.add",
            entity="des_production",
            detail=f"{permeate_milli_m3} milli-m3 on {plant_code} at {day}",
            present_row=lambda s, c: get_production(s, c),
        )


def set_production_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, PRODUCTION_STATUSES, "status")
    return entity.confirmed_lifecycle(
        store,
        actor,
        lookup=production_row,
        code=code,
        target=target,
        transitions=PRODUCTION_TRANSITIONS,
        table="des_production",
        label="production record",
        entity="des_production",
        audit_action="desprod.status",
        present_row=get_production,
        period_column="period_on",
        period_label="period_on",
        on=on,
    )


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
