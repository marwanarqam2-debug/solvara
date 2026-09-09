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

from __future__ import annotations  # noqa: I001

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import require_positive

from solvara.geoheat_loads_records import (
    LOAD_KINDS as LOAD_KINDS,
    LOAD_STATUSES as LOAD_STATUSES,
    LOAD_TRANSITIONS as LOAD_TRANSITIONS,
    LINK_STATUSES as LINK_STATUSES,
    LINK_TRANSITIONS as LINK_TRANSITIONS,
    _LOAD_SELECT as _LOAD_SELECT,
    _LOAD_SPEC as _LOAD_SPEC,
    load_row as load_row,
    require_live_load as require_live_load,
    require_active_load as require_active_load,
    _check_temp as _check_temp,
    present_load as present_load,
    get_load as get_load,
    list_loads as list_loads,
    add_load as add_load,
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


_LINK_SELECT = (
    "SELECT gh_cascade_links.*, up.code AS upstream_code,"
    " up.status AS upstream_status, up.cascade_order AS upstream_order,"
    " up.design_return_tenths_c AS upstream_return_tenths_c,"
    " down.code AS downstream_code, down.status AS downstream_status,"
    " down.cascade_order AS downstream_order,"
    " down.design_supply_tenths_c AS downstream_supply_tenths_c,"
    " gh_exchangers.code AS exchanger_code FROM gh_cascade_links"
    " JOIN gh_loads up ON up.id = gh_cascade_links.upstream_load_id"
    " JOIN gh_loads down ON down.id = gh_cascade_links.downstream_load_id"
    " JOIN gh_exchangers ON gh_exchangers.id = up.exchanger_id"
)
_LINK_SPEC: entity.Spec = (
    "code",
    ("upstream", "upstream_code"),
    "upstream_order",
    ("downstream", "downstream_code"),
    "downstream_order",
    ("exchanger", "exchanger_code"),
    "transfer_temp_tenths_c",
    entity.tenths_field("transfer_temp_c", "transfer_temp_tenths_c"),
    "max_flow_milli_kg_s",
    entity.milli_field("max_flow_kg_s", "max_flow_milli_kg_s"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
link_row = entity.row_lookup(_LINK_SELECT, "gh_cascade_links", "cascade link")


def present_link(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _LINK_SPEC)
    presented["order_gap"] = int(row["downstream_order"]) - int(row["upstream_order"])
    presented["upstream_margin_tenths_c"] = int(row["upstream_return_tenths_c"]) - int(
        row["transfer_temp_tenths_c"]
    )
    presented["downstream_margin_tenths_c"] = int(row["transfer_temp_tenths_c"]) - int(
        row["downstream_supply_tenths_c"]
    )
    return presented


get_link = entity.derived_presenter(link_row, present_link)
list_links = entity.presenting_lister(
    "list_links",
    _LINK_SELECT,
    _LINK_SPEC,
    "gh_exchangers.code, up.cascade_order, gh_cascade_links.code",
    (
        ("upstream_code", "up.code", validate.optional_code),
        ("downstream_code", "down.code", validate.optional_code),
        ("exchanger_code", "gh_exchangers.code", validate.optional_code),
        ("status", "gh_cascade_links.status", validate.choice_filter(LINK_STATUSES, "status")),
    ),
    get_link,
)


def add_link(
    store: Store,
    actor: str,
    *,
    code: str,
    upstream_code: str,
    downstream_code: str,
    transfer_temp_tenths_c: int,
    max_flow_milli_kg_s: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    _check_temp(transfer_temp_tenths_c, "transfer_temp")
    require_positive(max_flow_milli_kg_s, "max_flow")
    note = validate.optional_text(note, "note")
    with store.transaction():
        upstream = require_live_load(store, upstream_code)
        downstream = require_live_load(store, downstream_code)
        if upstream["id"] == downstream["id"]:
            raise errors.ValidationError(
                "a cascade link needs two different loads", code="cascade_self_link"
            )
        if upstream["exchanger_id"] != downstream["exchanger_id"]:
            raise errors.ValidationError(
                "cascade loads must share one exchanger", code="cascade_exchanger_mismatch"
            )
        if int(downstream["cascade_order"]) <= int(upstream["cascade_order"]):
            raise errors.ValidationError(
                "downstream cascade order must follow upstream",
                code="cascade_order_inverted",
            )
        if transfer_temp_tenths_c > int(upstream["design_return_tenths_c"]):
            raise errors.ValidationError(
                "transfer_temp exceeds the upstream return temperature",
                code="transfer_above_return",
            )
        if transfer_temp_tenths_c < int(downstream["design_supply_tenths_c"]):
            raise errors.ValidationError(
                "transfer_temp is below the downstream supply temperature",
                code="transfer_below_supply",
            )
        clash = store.fetch_one(
            "SELECT code FROM gh_cascade_links WHERE status != 'retired'"
            " AND (downstream_load_id = ? OR upstream_load_id = ?)"
            " ORDER BY code LIMIT 1",
            (downstream["id"], upstream["id"]),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"cascade chain already linked by {clash['code']};"
                " one live hand-off per load end",
                code="cascade_link_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="gh_cascade_links",
            label="cascade link",
            values={
                "code": code,
                "upstream_load_id": upstream["id"],
                "downstream_load_id": downstream["id"],
                "transfer_temp_tenths_c": transfer_temp_tenths_c,
                "max_flow_milli_kg_s": max_flow_milli_kg_s,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="ghcascade.add",
            entity="gh_cascade_link",
            detail=f"{upstream_code} -> {downstream_code}",
            present_row=lambda s, c: get_link(s, c),
        )


def _link_guard(_store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and (
            row["upstream_status"] != "active" or row["downstream_status"] != "active"
        ):
            raise errors.ConflictError(
                f"cascade link {code} loads are {row['upstream_status']}/"
                f"{row['downstream_status']}; activation needs both active",
                code="load_not_active",
            )

    return guard


set_link_status = entity.status_setter(
    LINK_STATUSES,
    table="gh_cascade_links",
    label="cascade link",
    lookup=link_row,
    transitions=LINK_TRANSITIONS,
    audit_action="ghcascade.status",
    entity="gh_cascade_link",
    get_one=get_link,
    guard_factory=_link_guard,
)
