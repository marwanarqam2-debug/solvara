"""Direct-use heat loads and cascading use.

Greenhouse, aquaculture, bathing and other loads draw on one
exchanger in cascade order: the return of a hotter load feeds the
supply of the next, so design temperatures must fall monotonically
down the chain and each cascade order is held by one live load.
A link names the hand-off between two loads on the same exchanger
at a transfer temperature the upstream return can actually reach
and the downstream supply can actually use. Peak demand of one
load may not exceed the exchanger rating; peaks are not summed,
because cascaded heat is reused, not consumed twice.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.geoheat_wells import require_live_exchanger
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp, require_positive

LOAD_KINDS = (
    "greenhouse",
    "aquaculture",
    "bathing",
    "district_heating",
    "process",
    "snow_melting",
)
LOAD_STATUSES = ("draft", "active", "suspended", "retired")
LOAD_TRANSITIONS = entity.DRAFT_ACTIVE_LIFECYCLE
LINK_STATUSES = ("planned", "active", "maintenance", "retired")
LINK_TRANSITIONS = entity.PLANNED_ACTIVE_LIFECYCLE

_LOAD_SELECT = (
    "SELECT gh_loads.*, gh_exchangers.code AS exchanger_code,"
    " gh_exchangers.status AS exchanger_status,"
    " gh_exchangers.rated_thermal_w AS exchanger_rated_w,"
    " gh_exchangers.secondary_out_tenths_c AS secondary_out_tenths_c,"
    " gh_wells.code AS well_code, sites.code AS site_code FROM gh_loads"
    " JOIN gh_exchangers ON gh_exchangers.id = gh_loads.exchanger_id"
    " JOIN gh_wells ON gh_wells.id = gh_exchangers.well_id"
    " JOIN sites ON sites.id = gh_wells.site_id"
)
_LOAD_SPEC: entity.Spec = (
    "code",
    ("exchanger", "exchanger_code"),
    ("well", "well_code"),
    ("site", "site_code"),
    "name",
    "kind",
    "cascade_order",
    "design_supply_tenths_c",
    entity.tenths_field("design_supply_c", "design_supply_tenths_c"),
    "design_return_tenths_c",
    entity.tenths_field("design_return_c", "design_return_tenths_c"),
    "min_supply_tenths_c",
    entity.tenths_field("min_supply_c", "min_supply_tenths_c"),
    "peak_thermal_w",
    entity.kw_field("peak_thermal_kw", "peak_thermal_w"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
load_row = entity.row_lookup(_LOAD_SELECT, "gh_loads", "heat load")
require_live_load = entity.status_guard(
    load_row, "heat load", forbidden={"retired": ("load_retired", "is retired")}
)
require_active_load = entity.status_guard(
    load_row,
    "heat load",
    forbidden={"retired": ("load_retired", "is retired")},
    required=("active", "load_not_active", "; this needs an active load"),
)


def _check_temp(value: int, field: str) -> None:
    if not 0 <= value <= 2500:
        raise errors.ValidationError(
            f"{field} must be between 0 and 250.0 C", code="temperature_out_of_range"
        )


def present_load(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _LOAD_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM gh_contracts WHERE load_id = ?"
            "   AND status = 'active') AS active_contracts,"
            " (SELECT COALESCE(SUM(contracted_thermal_w), 0) FROM gh_contracts"
            "   WHERE load_id = ? AND status = 'active') AS contracted_w,"
            " (SELECT COALESCE(SUM(gh_deliveries.heat_wh), 0) FROM gh_deliveries"
            "   JOIN gh_contracts ON gh_contracts.id = gh_deliveries.contract_id"
            "   WHERE gh_contracts.load_id = ?"
            "   AND gh_deliveries.status IN ('confirmed','locked')) AS heat_wh,"
            " (SELECT COUNT(*) FROM gh_cascade_links"
            "   WHERE downstream_load_id = ? AND status = 'active')"
            "   AS active_upstream_links,"
            " (SELECT COUNT(*) FROM gh_cascade_links"
            "   WHERE upstream_load_id = ? AND status = 'active')"
            "   AS active_downstream_links",
            (row["id"],) * 5,
        )
    )
    presented.update(
        entity.int_totals(
            totals, "active_contracts", "active_upstream_links", "active_downstream_links"
        )
    )
    presented["active_contracted_w"] = int(totals["contracted_w"])
    presented["contracted_share_bp"] = ratio_bp(
        int(totals["contracted_w"]), int(row["peak_thermal_w"])
    )
    presented["confirmed_heat_wh"] = int(totals["heat_wh"])
    presented["design_drop_tenths_c"] = int(row["design_supply_tenths_c"]) - int(
        row["design_return_tenths_c"]
    )
    presented["supply_headroom_tenths_c"] = int(row["secondary_out_tenths_c"]) - int(
        row["design_supply_tenths_c"]
    )
    return presented


get_load = entity.derived_presenter(load_row, present_load)
list_loads = entity.presenting_lister(
    "list_loads",
    _LOAD_SELECT,
    _LOAD_SPEC,
    "gh_exchangers.code, gh_loads.cascade_order, gh_loads.code",
    (
        ("exchanger_code", "gh_exchangers.code", validate.optional_code),
        ("well_code", "gh_wells.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "gh_loads.status", validate.choice_filter(LOAD_STATUSES, "status")),
        ("kind", "gh_loads.kind", validate.choice_filter(LOAD_KINDS, "kind")),
    ),
    get_load,
)


def add_load(
    store: Store,
    actor: str,
    *,
    code: str,
    exchanger_code: str,
    name: str,
    kind: str,
    cascade_order: int,
    design_supply_tenths_c: int,
    design_return_tenths_c: int,
    min_supply_tenths_c: int,
    peak_thermal_w: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, LOAD_KINDS, "kind")
    if not 1 <= cascade_order <= 20:
        raise errors.ValidationError(
            "cascade_order must be between 1 and 20", code="cascade_order_out_of_range"
        )
    for value, field in (
        (design_supply_tenths_c, "design_supply"),
        (design_return_tenths_c, "design_return"),
        (min_supply_tenths_c, "min_supply"),
    ):
        _check_temp(value, field)
    if design_return_tenths_c >= design_supply_tenths_c:
        raise errors.ValidationError(
            "design_return must be below design_supply", code="return_not_below_supply"
        )
    if min_supply_tenths_c > design_supply_tenths_c:
        raise errors.ValidationError(
            "min_supply may not exceed design_supply", code="min_supply_above_design"
        )
    require_positive(peak_thermal_w, "peak_thermal")
    note = validate.optional_text(note, "note")
    with store.transaction():
        exchanger = require_live_exchanger(store, exchanger_code)
        if peak_thermal_w > int(exchanger["rated_thermal_w"]):
            raise errors.ValidationError(
                f"peak {peak_thermal_w} W exceeds exchanger {exchanger_code}"
                f" rating {exchanger['rated_thermal_w']} W",
                code="peak_exceeds_exchanger",
            )
        if design_supply_tenths_c > int(exchanger["secondary_out_tenths_c"]):
            raise errors.ValidationError(
                "design_supply exceeds the exchanger secondary outlet",
                code="supply_exceeds_exchanger",
            )
        siblings = store.fetch_all(
            "SELECT code, cascade_order, design_supply_tenths_c,"
            " design_return_tenths_c FROM gh_loads"
            " WHERE exchanger_id = ? AND status != 'retired'",
            (exchanger["id"],),
        )
        for other in siblings:
            if int(other["cascade_order"]) == cascade_order:
                raise errors.ConflictError(
                    f"exchanger {exchanger_code} cascade order {cascade_order}"
                    f" already held by {other['code']}",
                    code="cascade_order_taken",
                )
            if (
                int(other["cascade_order"]) < cascade_order
                and int(other["design_return_tenths_c"]) < design_supply_tenths_c
            ):
                raise errors.ValidationError(
                    f"upstream load {other['code']} returns below this supply;"
                    " cascade temperatures must fall down the chain",
                    code="cascade_temperature_inverted",
                )
            if (
                int(other["cascade_order"]) > cascade_order
                and design_return_tenths_c < int(other["design_supply_tenths_c"])
            ):
                raise errors.ValidationError(
                    f"this return is below downstream load {other['code']} supply;"
                    " cascade temperatures must fall down the chain",
                    code="cascade_temperature_inverted",
                )
        return entity.create_row(
            store,
            actor,
            table="gh_loads",
            label="heat load",
            values={
                "code": code,
                "exchanger_id": exchanger["id"],
                "name": name,
                "kind": kind,
                "cascade_order": cascade_order,
                "design_supply_tenths_c": design_supply_tenths_c,
                "design_return_tenths_c": design_return_tenths_c,
                "min_supply_tenths_c": min_supply_tenths_c,
                "peak_thermal_w": peak_thermal_w,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="ghload.add",
            entity="gh_load",
            detail=f"{kind} load order {cascade_order} on {exchanger_code}",
            present_row=lambda s, c: get_load(s, c),
        )


def _load_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["exchanger_status"] != "active":
            raise errors.ConflictError(
                f"heat load {code} exchanger is {row['exchanger_status']};"
                " activation needs an active exchanger",
                code="exchanger_not_active",
            )
        if target == "retired":
            contract = store.fetch_one(
                "SELECT code FROM gh_contracts WHERE load_id = ?"
                " AND status IN ('draft','active','suspended')"
                " ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if contract is not None:
                raise errors.ConflictError(
                    f"heat load {code} still has live contract {contract['code']}",
                    code="load_contracts_live",
                )
            link = store.fetch_one(
                "SELECT code FROM gh_cascade_links"
                " WHERE (upstream_load_id = ? OR downstream_load_id = ?)"
                " AND status != 'retired' ORDER BY code LIMIT 1",
                (row["id"], row["id"]),
            )
            if link is not None:
                raise errors.ConflictError(
                    f"heat load {code} still has live cascade link {link['code']}",
                    code="load_links_live",
                )

    return guard


set_load_status = entity.status_setter(
    LOAD_STATUSES,
    table="gh_loads",
    label="heat load",
    lookup=load_row,
    transitions=LOAD_TRANSITIONS,
    audit_action="ghload.status",
    entity="gh_load",
    get_one=get_load,
    guard_factory=_load_guard,
)
