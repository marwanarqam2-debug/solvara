"""District heating networks, substations and heat exchangers.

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

from collections.abc import Callable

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
SUBSTATION_KINDS = ("customer", "booster", "pumping")
# Planned equipment lifecycle shared with exchangers, sources, tanks.
PLANNED_STATUSES = ("planned", "active", "maintenance", "retired")
PLANNED_TRANSITIONS = entity.PLANNED_ACTIVE_LIFECYCLE
EXCHANGER_KINDS = ("plate", "shell_tube", "brazed_plate")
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


_SUBSTATION_SELECT = (
    "SELECT dh_substations.*, dh_networks.code AS network_code,"
    " dh_networks.status AS network_status,"
    " dh_networks.capacity_w AS network_capacity_w FROM dh_substations"
    " JOIN dh_networks ON dh_networks.id = dh_substations.network_id"
)
_SUBSTATION_SPEC: entity.Spec = (
    "code",
    ("network", "network_code"),
    "name",
    "kind",
    "contracted_w",
    entity.kw_field("contracted_kw", "contracted_w"),
    "design_supply_tenths_c",
    entity.tenths_field("design_supply_c", "design_supply_tenths_c"),
    "design_return_tenths_c",
    entity.tenths_field("design_return_c", "design_return_tenths_c"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
substation_row = entity.row_lookup(_SUBSTATION_SELECT, "dh_substations", "heat substation")

require_live_substation = entity.status_guard(
    substation_row,
    "heat substation",
    forbidden={"retired": ("substation_retired", "is retired")},
)
require_active_substation = entity.status_guard(
    substation_row,
    "heat substation",
    forbidden={"retired": ("substation_retired", "is retired")},
    required=(
        "active",
        "substation_not_active",
        "; heat delivery needs an active substation",
    ),
)


def present_substation(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SUBSTATION_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM dh_exchangers WHERE substation_id = ?"
            "   AND status = 'active') AS exchangers,"
            " (SELECT COALESCE(SUM(rated_w), 0) FROM dh_exchangers"
            "   WHERE substation_id = ? AND status = 'active') AS exchanger_w,"
            " (SELECT COUNT(*) FROM dh_heat_meters WHERE substation_id = ?"
            "   AND status != 'retired') AS meters,"
            " (SELECT COUNT(*) FROM dh_isolations"
            "   WHERE (substation_id = ? OR (substation_id IS NULL"
            "     AND network_id = ?)) AND status = 'active') AS isolations",
            (row["id"], row["id"], row["id"], row["id"], row["network_id"]),
        )
    )
    presented["active_exchangers"] = int(totals["exchangers"])
    presented["exchanger_rated_w"] = int(totals["exchanger_w"])
    presented["exchanger_cover_bp"] = ratio_bp(int(totals["exchanger_w"]), int(row["contracted_w"]))
    presented["meter_count"] = int(totals["meters"])
    presented["active_isolations"] = int(totals["isolations"])
    presented["isolated"] = int(totals["isolations"]) > 0
    return presented


get_substation = entity.derived_presenter(substation_row, present_substation)
list_substations = entity.presenting_lister(
    "list_substations",
    _SUBSTATION_SELECT,
    _SUBSTATION_SPEC,
    "dh_substations.code",
    (
        ("network_code", "dh_networks.code", validate.optional_code),
        ("status", "dh_substations.status", validate.choice_filter(PLANNED_STATUSES, "status")),
        ("kind", "dh_substations.kind", validate.choice_filter(SUBSTATION_KINDS, "kind")),
    ),
    get_substation,
)


def add_substation(
    store: Store,
    actor: str,
    *,
    code: str,
    network_code: str,
    name: str,
    kind: str,
    contracted_w: int,
    design_supply_tenths_c: int,
    design_return_tenths_c: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, SUBSTATION_KINDS, "kind")
    require_positive(contracted_w, "contracted")
    require_temps(design_supply_tenths_c, design_return_tenths_c, 50)
    note = validate.optional_text(note, "note")
    with store.transaction():
        network = require_live_network(store, network_code)
        require_within_design(network, design_supply_tenths_c, design_return_tenths_c)
        if contracted_w > int(network["capacity_w"]):
            raise errors.ValidationError(
                f"contracted {contracted_w} W exceeds network {network_code} capacity"
                f" {network['capacity_w']} W",
                code="contracted_exceeds_capacity",
            )
        return entity.create_row(
            store,
            actor,
            table="dh_substations",
            label="heat substation",
            values={
                "code": code,
                "network_id": network["id"],
                "name": name,
                "kind": kind,
                "contracted_w": contracted_w,
                "design_supply_tenths_c": design_supply_tenths_c,
                "design_return_tenths_c": design_return_tenths_c,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="dhsubstation.add",
            entity="dh_substation",
            detail=f"{kind} substation on {network_code}",
            present_row=lambda s, c: get_substation(s, c),
        )


def _substation_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active":
            if row["network_status"] != "active":
                raise errors.ConflictError(
                    f"heat network {row['network_code']} is {row['network_status']};"
                    " substation activation needs an active network",
                    code="network_not_active",
                )
            total = entity.require_written(
                store.fetch_one(
                    "SELECT COALESCE(SUM(contracted_w), 0) AS w FROM dh_substations"
                    " WHERE network_id = ? AND status = 'active' AND id != ?",
                    (row["network_id"], row["id"]),
                )
            )["w"]
            if int(total) + int(row["contracted_w"]) > int(row["network_capacity_w"]):
                raise errors.ConflictError(
                    f"active contracts would reach {int(total) + int(row['contracted_w'])} W,"
                    f" beyond network {row['network_code']} capacity"
                    f" {row['network_capacity_w']} W",
                    code="contracted_exceeds_capacity",
                )
            isolated = store.fetch_one(
                "SELECT code FROM dh_isolations WHERE status = 'active'"
                " AND (substation_id = ? OR (substation_id IS NULL AND network_id = ?))"
                " ORDER BY code LIMIT 1",
                (row["id"], row["network_id"]),
            )
            if isolated is not None:
                raise errors.ConflictError(
                    f"heat substation {code} is under active isolation {isolated['code']}",
                    code="substation_isolated",
                )
        if target == "retired":
            for sql, label, error in (
                (
                    "SELECT code FROM dh_exchangers WHERE substation_id = ?"
                    " AND status != 'retired' ORDER BY code LIMIT 1",
                    "live heat exchanger",
                    "substation_exchangers_live",
                ),
                (
                    "SELECT code FROM dh_heat_meters WHERE substation_id = ?"
                    " AND status != 'retired' ORDER BY code LIMIT 1",
                    "live heat meter",
                    "substation_meters_live",
                ),
            ):
                found = store.fetch_one(sql, (row["id"],))
                if found is not None:
                    raise errors.ConflictError(
                        f"heat substation {code} still has {label} {found['code']}",
                        code=error,
                    )

    return guard


set_substation_status = entity.status_setter(
    PLANNED_STATUSES,
    table="dh_substations",
    label="heat substation",
    lookup=substation_row,
    transitions=PLANNED_TRANSITIONS,
    audit_action="dhsubstation.status",
    entity="dh_substation",
    get_one=get_substation,
    guard_factory=_substation_guard,
)

_EXCHANGER_SELECT = (
    "SELECT dh_exchangers.*, dh_substations.code AS substation_code,"
    " dh_substations.contracted_w AS contracted_w,"
    " dh_networks.code AS network_code FROM dh_exchangers"
    " JOIN dh_substations ON dh_substations.id = dh_exchangers.substation_id"
    " JOIN dh_networks ON dh_networks.id = dh_substations.network_id"
)
_EXCHANGER_SPEC: entity.Spec = (
    "code",
    ("substation", "substation_code"),
    ("network", "network_code"),
    "kind",
    "rated_w",
    entity.kw_field("rated_kw", "rated_w"),
    "approach_tenths_c",
    entity.tenths_field("approach_c", "approach_tenths_c"),
    "efficiency_bp",
    entity.bp_field("efficiency_percent", "efficiency_bp"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
exchanger_row = entity.row_lookup(_EXCHANGER_SELECT, "dh_exchangers", "heat exchanger")
get_exchanger = entity.presenter(exchanger_row, _EXCHANGER_SPEC)
list_exchangers = entity.lister(
    "list_exchangers",
    _EXCHANGER_SELECT,
    _EXCHANGER_SPEC,
    "dh_exchangers.code",
    (
        ("substation_code", "dh_substations.code", validate.optional_code),
        ("network_code", "dh_networks.code", validate.optional_code),
        ("status", "dh_exchangers.status", validate.choice_filter(PLANNED_STATUSES, "status")),
        ("kind", "dh_exchangers.kind", validate.choice_filter(EXCHANGER_KINDS, "kind")),
    ),
)


def add_exchanger(
    store: Store,
    actor: str,
    *,
    code: str,
    substation_code: str,
    kind: str,
    rated_w: int,
    approach_tenths_c: int,
    efficiency_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, EXCHANGER_KINDS, "kind")
    require_positive(rated_w, "rated")
    if not 1 <= approach_tenths_c <= 500:
        raise errors.ValidationError(
            "approach must be between 0.1 and 50 C", code="approach_out_of_range"
        )
    if not 5000 <= efficiency_bp <= 10000:
        raise errors.ValidationError(
            "efficiency must be between 50% and 100%", code="efficiency_out_of_range"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        substation = require_live_substation(store, substation_code)
        if rated_w > int(substation["contracted_w"]):
            raise errors.ValidationError(
                f"rated {rated_w} W exceeds substation {substation_code} contract"
                f" {substation['contracted_w']} W",
                code="exchanger_exceeds_contract",
            )
        return entity.create_row(
            store,
            actor,
            table="dh_exchangers",
            label="heat exchanger",
            values={
                "code": code,
                "substation_id": substation["id"],
                "kind": kind,
                "rated_w": rated_w,
                "approach_tenths_c": approach_tenths_c,
                "efficiency_bp": efficiency_bp,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="dhexchanger.add",
            entity="dh_exchanger",
            detail=f"{kind} exchanger at {substation_code}",
            present_row=lambda s, c: get_exchanger(s, c),
        )


def _exchanger_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active":
            total = entity.require_written(
                store.fetch_one(
                    "SELECT COALESCE(SUM(rated_w), 0) AS w FROM dh_exchangers"
                    " WHERE substation_id = ? AND status = 'active' AND id != ?",
                    (row["substation_id"], row["id"]),
                )
            )["w"]
            if int(total) + int(row["rated_w"]) > int(row["contracted_w"]):
                raise errors.ConflictError(
                    f"active exchangers would reach {int(total) + int(row['rated_w'])} W,"
                    f" beyond substation {row['substation_code']} contract"
                    f" {row['contracted_w']} W",
                    code="exchanger_exceeds_contract",
                )

    return guard


set_exchanger_status = entity.status_setter(
    PLANNED_STATUSES,
    table="dh_exchangers",
    label="heat exchanger",
    lookup=exchanger_row,
    transitions=PLANNED_TRANSITIONS,
    audit_action="dhexchanger.status",
    entity="dh_exchanger",
    get_one=get_exchanger,
    guard_factory=_exchanger_guard,
)
