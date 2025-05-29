"""Daily nexus balances: storage, flows and energy for one day.

A balance snapshots a system on a day -- litres in storage,
inflow, irrigation applied, rainfall captured and evaporation
lost, against the energy spent and its solar share. One live
balance per system per day. Only a verified balance counts in
reporting, and verification is second-person, so the operator
who recorded the day cannot also certify it. Net flow, storage
fill, solar share and the irrigation depth over the irrigated
area derive from the stored litres, never from typed figures.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import avnx_systems as systems
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import half_up_div, ratio_bp, require_non_negative

BALANCE_STATUSES = ("recorded", "verified", "void")
BALANCE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}

_SELECT = (
    "SELECT avnx_balances.*, avnx_systems.code AS system_code,"
    " avnx_systems.status AS system_status,"
    " avnx_systems.storage_capacity_litres AS storage_capacity_litres,"
    " avnx_systems.daily_budget_litres AS daily_budget_litres,"
    " avnx_systems.irrigated_area_milli_ha AS irrigated_area_milli_ha,"
    " avnx_systems.target_solar_share_bp AS target_solar_share_bp"
    " FROM avnx_balances"
    " JOIN avnx_systems ON avnx_systems.id = avnx_balances.system_id"
)
_SPEC: entity.Spec = (
    "code",
    ("system", "system_code"),
    "system_status",
    "recorded_on",
    "storage_litres",
    "inflow_litres",
    "irrigation_litres",
    "rainfall_litres",
    "evaporation_litres",
    "energy_wh",
    entity.kwh_field("energy_kwh", "energy_wh"),
    "solar_wh",
    entity.kwh_field("solar_kwh", "solar_wh"),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
balance_row = entity.row_lookup(_SELECT, "avnx_balances", "nexus balance", "avnx_balance_not_found")


def present_balance(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    energy = int(row["energy_wh"])
    solar = int(row["solar_wh"])
    irrigation = int(row["irrigation_litres"])
    presented["net_flow_litres"] = (
        int(row["inflow_litres"])
        + int(row["rainfall_litres"])
        - irrigation
        - int(row["evaporation_litres"])
    )
    presented["storage_fill_bp"] = ratio_bp(
        int(row["storage_litres"]), int(row["storage_capacity_litres"])
    )
    presented["solar_share_bp"] = ratio_bp(solar, energy)
    presented["grid_wh"] = energy - solar
    presented["budget_share_bp"] = ratio_bp(irrigation, int(row["daily_budget_litres"]))
    presented["over_budget"] = irrigation > int(row["daily_budget_litres"])
    # 1 mm over 1 ha is 10000 litres; milli-mm = litres * 100 / area_milli_ha.
    presented["irrigation_depth_milli_mm"] = half_up_div(
        irrigation * 100, int(row["irrigated_area_milli_ha"])
    )
    presented["meets_solar_target"] = (
        energy == 0 or (ratio_bp(solar, energy) or 0) >= int(row["target_solar_share_bp"])
    )
    return presented


get_balance = entity.derived_presenter(balance_row, present_balance)
list_balances = entity.presenting_lister(
    "list_balances",
    _SELECT,
    _SPEC,
    "avnx_balances.recorded_on, avnx_balances.code",
    (
        ("system_code", "avnx_systems.code", validate.optional_code),
        ("status", "avnx_balances.status", validate.choice_filter(BALANCE_STATUSES, "status")),
    ),
    get_balance,
)


def add_balance(
    store: Store,
    actor: str,
    *,
    code: str,
    system_code: str,
    recorded_on: str,
    storage_litres: int,
    inflow_litres: int,
    irrigation_litres: int,
    rainfall_litres: int,
    evaporation_litres: int,
    energy_wh: int,
    solar_wh: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    recorded = parse_day(recorded_on, "recorded_on").isoformat()
    for value, label in (
        (storage_litres, "storage"),
        (inflow_litres, "inflow"),
        (irrigation_litres, "irrigation"),
        (rainfall_litres, "rainfall"),
        (evaporation_litres, "evaporation"),
        (energy_wh, "energy"),
        (solar_wh, "solar_energy"),
    ):
        require_non_negative(value, label)
    if solar_wh > energy_wh:
        raise errors.ValidationError(
            "solar energy exceeds total energy", code="avnx_solar_above_energy"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        system = systems.require_system(store, system_code)
        if system["status"] == "draft":
            raise errors.ConflictError(
                f"nexus system {system_code} is still draft; balances"
                " start once it is commissioned",
                code="avnx_system_not_active",
            )
        if storage_litres > int(system["storage_capacity_litres"]):
            raise errors.ValidationError(
                "stored water exceeds the storage capacity",
                code="avnx_storage_above_capacity",
            )
        clash = store.fetch_one(
            "SELECT code FROM avnx_balances WHERE system_id = ?"
            " AND recorded_on = ? AND status <> 'void'",
            (system["id"], recorded),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"balance {clash['code']} already covers {system_code} on {recorded}",
                code="avnx_balance_day_taken",
            )
        return entity.create_row(
            store,
            actor,
            table="avnx_balances",
            label="nexus balance",
            values={
                "code": code,
                "system_id": system["id"],
                "recorded_on": recorded,
                "storage_litres": storage_litres,
                "inflow_litres": inflow_litres,
                "irrigation_litres": irrigation_litres,
                "rainfall_litres": rainfall_litres,
                "evaporation_litres": evaporation_litres,
                "energy_wh": energy_wh,
                "solar_wh": solar_wh,
                "status": "recorded",
                "created_by": actor,
                "note": note,
            },
            audit_action="avnxbalance.add",
            entity="avnx_balance",
            detail=f"{system_code} irrigation {irrigation_litres}L on {recorded}",
            present_row=lambda s, c: get_balance(s, c),
        )


_BALANCE_DECISION = entity.DatedDecision(
    anchor_column="recorded_on",
    audit_action="avnxbalance.status",
    before_code="avnx_verified_before_balance",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="avnx_balance",
    label="nexus balance",
    message="nexus balance {code} was recorded by {actor}; a second person must verify it",
    on_column="verified_on",
    table="avnx_balances",
    transitions=BALANCE_TRANSITIONS,
)


def set_balance_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, BALANCE_STATUSES, "status")
    return entity.second_person_dated_status(
        store,
        actor,
        lookup=balance_row,
        get_one=get_balance,
        code=code,
        target=target,
        on=on,
        decision=_BALANCE_DECISION,
    )


def latest_verified(store: Store, system_id: int) -> Row | None:
    """Newest verified balance for a system, if any."""
    return store.fetch_one(
        "SELECT * FROM avnx_balances"
        " WHERE system_id = ? AND status = 'verified'"
        " ORDER BY recorded_on DESC, id DESC LIMIT 1",
        (system_id,),
    )
