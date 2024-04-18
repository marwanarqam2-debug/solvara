"""District heating networks.

Substations and heat exchangers live in dh_substations, split at
the customer-connection seam.

A network carries the design promises every later thermal decision
is judged against: capacity, the design supply/return temperature
regime (supply at least 10 C above return, so the network can
actually move heat), maximum pressure, the distribution-loss target
and the heat price customer readings are valued at. Substations
contract capacity against the network; the active contracts may
never sum beyond network capacity, and a substation's design
temperatures must sit inside the network regime. Heat exchangers
hang off a substation and their active ratings may never sum beyond
the substation contract, so a customer cannot draw more than they
contracted through extra iron.

Sources, storage and peak shaving live in ``dh_supply``, customer
meters and readings in ``dh_meters``, regimes, daily records,
isolations and seasonal plans in ``dh_ops``. All quantities are
exact integers: watts, watt-hours, tenths of a degree, milli-bar
and basis points, never floats and never clamped.
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import format_kwh, ratio_bp, require_non_negative, require_positive

GENERATIONS = ("2g", "3g", "4g", "5g")
NETWORK_STATUSES = ("draft", "active", "suspended", "retired")
NETWORK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
# Planned equipment lifecycle shared with exchangers, sources, tanks.
PLANNED_STATUSES = ("planned", "active", "maintenance", "retired")
PLANNED_TRANSITIONS = entity.PLANNED_ACTIVE_LIFECYCLE
SEASONS = ("heating", "shoulder", "summer")


def require_temps(supply_tenths_c: int, return_tenths_c: int, min_delta_tenths: int) -> None:
    """Supply/return pair inside physical bounds with a real delta."""
    for label, temp in (("supply_temp", supply_tenths_c), ("return_temp", return_tenths_c)):
        if not -200 <= temp <= 2000:
            raise errors.ValidationError(
                f"{label} must be between -20 and 200 C", code="temp_out_of_range"
            )
    if supply_tenths_c < return_tenths_c + min_delta_tenths:
        raise errors.ValidationError(
            f"supply temperature must exceed return by at least" f" {min_delta_tenths / 10:g} C",
            code="supply_not_above_return",
        )


def require_within_design(network: Row, supply_tenths_c: int, return_tenths_c: int) -> None:
    """Temperatures inside the network's design regime, never clamped."""
    if supply_tenths_c > int(network["design_supply_tenths_c"]) or return_tenths_c < int(
        network["design_return_tenths_c"]
    ):
        raise errors.ValidationError(
            f"temperatures {supply_tenths_c / 10:g}/{return_tenths_c / 10:g} C sit outside"
            f" network {network['code']} design"
            f" {int(network['design_supply_tenths_c']) / 10:g}"
            f"/{int(network['design_return_tenths_c']) / 10:g} C",
            code="temp_outside_design",
        )


_NETWORK_SELECT = (
    "SELECT dh_networks.*, sites.code AS site_code,"
    " sites.status AS site_status FROM dh_networks"
    " JOIN sites ON sites.id = dh_networks.site_id"
)
_NETWORK_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "generation",
    "capacity_w",
    entity.kw_field("capacity_kw", "capacity_w"),
    "design_supply_tenths_c",
    entity.tenths_field("design_supply_c", "design_supply_tenths_c"),
    "design_return_tenths_c",
    entity.tenths_field("design_return_c", "design_return_tenths_c"),
    "max_pressure_milli_bar",
    entity.milli_field("max_pressure_bar", "max_pressure_milli_bar"),
    "loss_target_bp",
    entity.bp_field("loss_target_percent", "loss_target_bp"),
    "heat_price_micro_cents_per_kwh",
    entity.price_field("heat_price_usd_per_kwh", "heat_price_micro_cents_per_kwh"),
    "status",
    "commissioned_on",
    "created_by",
    *entity.SPEC_TAIL,
)
network_row = entity.row_lookup(_NETWORK_SELECT, "dh_networks", "heat network")

require_live_network = entity.status_guard(
    network_row,
    "heat network",
    forbidden={"retired": ("network_retired", "is retired")},
)
require_active_network = entity.status_guard(
    network_row,
    "heat network",
    forbidden={"retired": ("network_retired", "is retired")},
    required=("active", "network_not_active", "; thermal operations need an active network"),
)


def present_network(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _NETWORK_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM dh_substations WHERE network_id = ?"
            "   AND status != 'retired') AS substations,"
            " (SELECT COALESCE(SUM(contracted_w), 0) FROM dh_substations"
            "   WHERE network_id = ? AND status = 'active') AS contracted_w,"
            " (SELECT COALESCE(SUM(capacity_w), 0) FROM dh_heat_sources"
            "   WHERE network_id = ? AND status = 'active') AS source_w,"
            " (SELECT COALESCE(SUM(capacity_w), 0) FROM dh_heat_sources"
            "   WHERE network_id = ? AND status = 'active'"
            "   AND kind = 'waste_heat') AS waste_heat_w,"
            " (SELECT COALESCE(SUM(capacity_wh), 0) FROM dh_storage_tanks"
            "   WHERE network_id = ? AND status != 'retired') AS storage_wh,"
            " (SELECT COALESCE(SUM(stored_wh), 0) FROM dh_storage_tanks"
            "   WHERE network_id = ? AND status != 'retired') AS stored_wh,"
            " (SELECT COUNT(*) FROM dh_regimes WHERE network_id = ?"
            "   AND status = 'active') AS active_regimes,"
            " (SELECT COUNT(*) FROM dh_isolations WHERE network_id = ?"
            "   AND status IN ('planned','active')) AS open_isolations,"
            " (SELECT COUNT(*) FROM dh_peak_shaves WHERE network_id = ?"
            "   AND status IN ('planned','approved')) AS open_peak_shaves",
            (row["id"],) * 9,
        )
    )
    capacity = int(row["capacity_w"])
    presented["design_delta_tenths_c"] = int(row["design_supply_tenths_c"]) - int(
        row["design_return_tenths_c"]
    )
    presented["substation_count"] = int(totals["substations"])
    presented["contracted_w"] = int(totals["contracted_w"])
    presented["contracted_bp"] = ratio_bp(int(totals["contracted_w"]), capacity)
    presented["source_capacity_w"] = int(totals["source_w"])
    presented["source_cover_bp"] = ratio_bp(int(totals["source_w"]), capacity)
    presented["waste_heat_w"] = int(totals["waste_heat_w"])
    presented["waste_heat_share_bp"] = ratio_bp(
        int(totals["waste_heat_w"]), int(totals["source_w"])
    )
    presented["storage_capacity_wh"] = int(totals["storage_wh"])
    presented["storage_capacity_kwh"] = format_kwh(int(totals["storage_wh"]))
    presented["stored_wh"] = int(totals["stored_wh"])
    presented["stored_kwh"] = format_kwh(int(totals["stored_wh"]))
    presented["storage_fill_bp"] = ratio_bp(int(totals["stored_wh"]), int(totals["storage_wh"]))
    presented["active_regimes"] = int(totals["active_regimes"])
    presented["open_isolations"] = int(totals["open_isolations"])
    presented["open_peak_shaves"] = int(totals["open_peak_shaves"])
    return presented


get_network = entity.derived_presenter(network_row, present_network)
list_networks = entity.presenting_lister(
    "list_networks",
    _NETWORK_SELECT,
    _NETWORK_SPEC,
    "dh_networks.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "dh_networks.status", validate.choice_filter(NETWORK_STATUSES, "status")),
        (
            "generation",
            "dh_networks.generation",
            validate.choice_filter(GENERATIONS, "generation"),
        ),
    ),
    get_network,
)


def add_network(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    generation: str,
    capacity_w: int,
    design_supply_tenths_c: int,
    design_return_tenths_c: int,
    max_pressure_milli_bar: int,
    loss_target_bp: int,
    heat_price_micro_cents_per_kwh: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    generation = validate.require_choice(generation, GENERATIONS, "generation")
    require_positive(capacity_w, "capacity")
    require_temps(design_supply_tenths_c, design_return_tenths_c, 100)
    if not 200 <= design_supply_tenths_c <= 2000 or not 0 <= design_return_tenths_c <= 1500:
        raise errors.ValidationError(
            "design supply must be 20..200 C and design return 0..150 C",
            code="temp_out_of_range",
        )
    require_positive(max_pressure_milli_bar, "max_pressure")
    if not 1 <= loss_target_bp <= 5000:
        raise errors.ValidationError(
            "loss_target must be between 0.01% and 50%", code="loss_target_out_of_range"
        )
    require_non_negative(heat_price_micro_cents_per_kwh, "heat_price")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="dh_networks",
            label="heat network",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "generation": generation,
                "capacity_w": capacity_w,
                "design_supply_tenths_c": design_supply_tenths_c,
                "design_return_tenths_c": design_return_tenths_c,
                "max_pressure_milli_bar": max_pressure_milli_bar,
                "loss_target_bp": loss_target_bp,
                "heat_price_micro_cents_per_kwh": heat_price_micro_cents_per_kwh,
                "status": "draft",
                "commissioned_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="dhnetwork.add",
            entity="dh_network",
            detail=f"{generation} network at {site_code}",
            present_row=lambda s, c: get_network(s, c),
        )


def set_network_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, NETWORK_STATUSES, "status")
    day = parse_day(on, "on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = network_row(store, code)
        entity.check_transition(
            "heat network", code, str(row["status"]), target, NETWORK_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "active":
            if row["site_status"] == "decommissioned":
                raise errors.ConflictError(
                    f"site {row['site_code']} is decommissioned", code="site_closed"
                )
            if row["commissioned_on"] is None:
                extra = {"commissioned_on": day}
        if target == "retired":
            for sql, label, error in (
                (
                    "SELECT code FROM dh_substations WHERE network_id = ?"
                    " AND status != 'retired' ORDER BY code LIMIT 1",
                    "live substation",
                    "network_substations_live",
                ),
                (
                    "SELECT code FROM dh_heat_sources WHERE network_id = ?"
                    " AND status != 'retired' ORDER BY code LIMIT 1",
                    "live heat source",
                    "network_sources_live",
                ),
                (
                    "SELECT code FROM dh_storage_tanks WHERE network_id = ?"
                    " AND status != 'retired' ORDER BY code LIMIT 1",
                    "live storage tank",
                    "network_tanks_live",
                ),
                (
                    "SELECT code FROM dh_regimes WHERE network_id = ?"
                    " AND status = 'active' ORDER BY code LIMIT 1",
                    "active temperature regime",
                    "network_regimes_active",
                ),
                (
                    "SELECT code FROM dh_isolations WHERE network_id = ?"
                    " AND status IN ('planned','active') ORDER BY code LIMIT 1",
                    "open isolation",
                    "network_isolations_open",
                ),
                (
                    "SELECT code FROM dh_peak_shaves WHERE network_id = ?"
                    " AND status IN ('planned','approved') ORDER BY code LIMIT 1",
                    "open peak shave",
                    "network_peak_shaves_open",
                ),
            ):
                found = store.fetch_one(sql, (row["id"],))
                if found is not None:
                    raise errors.ConflictError(
                        f"heat network {code} still has {label} {found['code']}", code=error
                    )
        entity.apply_status_change(
            store,
            actor,
            table="dh_networks",
            label="heat network",
            row=row,
            target=target,
            transitions=NETWORK_TRANSITIONS,
            audit_action="dhnetwork.status",
            entity="dh_network",
            extra=extra,
        )
        return get_network(store, code)
