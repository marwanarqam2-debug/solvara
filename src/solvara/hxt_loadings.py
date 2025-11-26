"""Cargo loadings at a hydrogen export terminal: the mass balance.

One row closes one vessel loading at one operating terminal:
the nominated cargo, what was actually loaded, product received
from conversion over the loading window, boil-off lost, and
tank storage at both ends. The balance must close -- loaded
plus boil-off plus closing storage may not exceed received
plus opening storage, and the residual unexplained loss may
not exceed two percent of everything that came in, so product
cannot quietly leave off the books beside the metered
boil-off. Loaded may overshoot the nomination by at most two
percent (a vessel takes what the arm delivers, within
tolerance), may not exceed a week of design throughput or the
usable tank farm, and received product may not exceed a week
of conversion capacity. Boil-off over the window is judged
against the terminal daily limit over seven days. Storage
levels are capped by the live tank farm, and cumulative
verified loadings may not pass the annual export cap. One
live loading per terminal, vessel and date; verification is
second-person, dated no earlier than the loading.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import hxt_terminals as terminals
from solvara.entity_decisions import dated_status_setter
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive

LOADING_STATUSES = ("recorded", "verified", "void")
LOADING_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
WINDOW_DAYS = 7
MAX_LOSS_BP = 200
MAX_NOMINATION_OVERSHOOT_BP = 10_200

_SELECT = (
    "SELECT hxt_loadings.*, hxt_terminals.code AS terminal_code,"
    " hxt_terminals.status AS terminal_status,"
    " hxt_terminals.product AS terminal_product,"
    " sites.code AS site_code FROM hxt_loadings"
    " JOIN hxt_terminals ON hxt_terminals.id = hxt_loadings.terminal_id"
    " JOIN sites ON sites.id = hxt_terminals.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("terminal", "terminal_code"),
    ("site", "site_code"),
    "vessel_ref",
    "loaded_on",
    "nominated_g",
    entity.tonnes_field("nominated_tonnes", "nominated_g"),
    "loaded_g",
    entity.tonnes_field("loaded_tonnes", "loaded_g"),
    "received_g",
    entity.tonnes_field("received_tonnes", "received_g"),
    "boiloff_g",
    entity.tonnes_field("boiloff_tonnes", "boiloff_g"),
    "storage_start_g",
    entity.tonnes_field("storage_start_tonnes", "storage_start_g"),
    "storage_end_g",
    entity.tonnes_field("storage_end_tonnes", "storage_end_g"),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
loading_row = entity.row_lookup(
    _SELECT, "hxt_loadings", "hydrogen export loading", "hxt_loading_not_found"
)


def present_loading(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    loaded = int(row["loaded_g"])
    boiloff = int(row["boiloff_g"])
    losses = (
        int(row["received_g"])
        + int(row["storage_start_g"])
        - loaded
        - boiloff
        - int(row["storage_end_g"])
    )
    presented["losses_g"] = losses
    presented["loss_bp"] = ratio_bp(losses, int(row["received_g"]) + int(row["storage_start_g"]))
    presented["fill_bp"] = ratio_bp(loaded, int(row["nominated_g"]))
    presented["shortfall_g"] = int(row["nominated_g"]) - loaded
    presented["boiloff_bp_of_start"] = ratio_bp(boiloff, int(row["storage_start_g"]))
    presented["storage_delta_g"] = int(row["storage_end_g"]) - int(row["storage_start_g"])
    presented["terminal_status"] = row["terminal_status"]
    presented["terminal_product"] = row["terminal_product"]
    return presented


get_loading = entity.derived_presenter(loading_row, present_loading)
list_loadings = entity.presenting_lister(
    "list_loadings",
    _SELECT,
    _SPEC,
    "hxt_loadings.loaded_on, hxt_loadings.code",
    (
        ("terminal_code", "hxt_terminals.code", validate.optional_code),
        ("status", "hxt_loadings.status", validate.choice_filter(LOADING_STATUSES, "status")),
    ),
    get_loading,
)


def add_loading(
    store: Store,
    actor: str,
    *,
    code: str,
    terminal_code: str,
    vessel_ref: str,
    loaded_on: str,
    nominated_g: int,
    loaded_g: int,
    received_g: int,
    boiloff_g: int,
    storage_start_g: int,
    storage_end_g: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    vessel_ref = validate.require_name(vessel_ref, "vessel_ref", max_len=80)
    require_positive(nominated_g, "nominated")
    for value, field in (
        (loaded_g, "loaded"),
        (received_g, "received"),
        (boiloff_g, "boiloff"),
        (storage_start_g, "storage_start"),
        (storage_end_g, "storage_end"),
    ):
        require_non_negative(value, field)
    fill_bp = ratio_bp(loaded_g, nominated_g)
    if fill_bp is not None and fill_bp > MAX_NOMINATION_OVERSHOOT_BP:
        raise errors.ValidationError(
            f"loaded cargo is {fill_bp}bp of the nomination;" " two percent over is the tolerance",
            code="hxt_loading_above_nomination",
        )
    loaded_day = parse_day(loaded_on, "loaded_on").isoformat()
    losses = received_g + storage_start_g - loaded_g - boiloff_g - storage_end_g
    if losses < 0:
        raise errors.ValidationError(
            "loaded plus boil-off plus closing storage exceeds"
            " received plus opening storage; the balance cannot close",
            code="hxt_loading_balance_negative_loss",
        )
    input_g = received_g + storage_start_g
    if input_g and losses * 10_000 > input_g * MAX_LOSS_BP:
        raise errors.ValidationError(
            "unexplained losses exceed two percent of product in",
            code="hxt_loading_losses_too_high",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        terminal = terminals.require_open_terminal(store, terminal_code)
        if terminal["status"] != "operating":
            raise errors.ConflictError(
                f"hydrogen export terminal {terminal_code} is"
                f" {terminal['status']}; loadings need an operating terminal",
                code="hxt_terminal_not_operating",
            )
        if loaded_day < str(terminal["starts_on"]):
            raise errors.ValidationError(
                f"loaded_on {loaded_day} precedes terminal" f" starts_on {terminal['starts_on']}",
                code="hxt_loading_before_terminal_start",
            )
        clash = store.fetch_one(
            "SELECT code FROM hxt_loadings WHERE terminal_id = ?"
            " AND vessel_ref = ? AND loaded_on = ? AND status <> 'void'"
            " ORDER BY code LIMIT 1",
            (terminal["id"], vessel_ref, loaded_day),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"loading {clash['code']} already covers {vessel_ref}"
                f" at {terminal_code} on {loaded_day}",
                code="hxt_loading_duplicate",
            )
        totals = terminals.tank_totals(store, terminal["id"])
        if storage_start_g > int(totals["tank_capacity_g"]) or storage_end_g > int(
            totals["tank_capacity_g"]
        ):
            raise errors.ConflictError(
                "storage level exceeds the live tank farm" f" at {terminal_code}",
                code="hxt_loading_storage_above_tanks",
            )
        if loaded_g > int(totals["usable_g"]):
            raise errors.ConflictError(
                "loaded cargo exceeds usable tank capacity" f" at {terminal_code}",
                code="hxt_loading_above_usable",
            )
        if loaded_g > int(terminal["design_throughput_g_day"]) * WINDOW_DAYS:
            raise errors.ConflictError(
                "loaded cargo exceeds a week of design throughput",
                code="hxt_loading_above_throughput",
            )
        if received_g > int(terminal["conversion_capacity_g_day"]) * WINDOW_DAYS:
            raise errors.ConflictError(
                "received product exceeds a week of conversion capacity",
                code="hxt_loading_received_above_conversion",
            )
        if (
            storage_start_g
            and boiloff_g * 10_000
            > storage_start_g * int(terminal["boiloff_limit_bp"]) * WINDOW_DAYS
        ):
            raise errors.ConflictError(
                "boil-off exceeds the terminal daily limit over" " the loading window",
                code="hxt_loading_boiloff_above_limit",
            )
        exported = entity.require_written(
            store.fetch_one(
                "SELECT COALESCE(SUM(loaded_g), 0) AS loaded_g"
                " FROM hxt_loadings WHERE terminal_id = ?"
                " AND status <> 'void'",
                (terminal["id"],),
            )
        )
        if int(exported["loaded_g"]) + loaded_g > int(terminal["annual_export_cap_g"]):
            raise errors.ConflictError(
                "cumulative loadings would pass the annual export cap" f" at {terminal_code}",
                code="hxt_loading_above_annual_cap",
            )
        return entity.create_row(
            store,
            actor,
            table="hxt_loadings",
            label="hydrogen export loading",
            values={
                "code": code,
                "terminal_id": terminal["id"],
                "vessel_ref": vessel_ref,
                "loaded_on": loaded_day,
                "nominated_g": nominated_g,
                "loaded_g": loaded_g,
                "received_g": received_g,
                "boiloff_g": boiloff_g,
                "storage_start_g": storage_start_g,
                "storage_end_g": storage_end_g,
                "status": "recorded",
                "verified_by": None,
                "verified_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="hxtload.add",
            entity="hxt_loading",
            detail=f"{vessel_ref} {loaded_day} loaded {loaded_g}g",
            present_row=lambda s, c: get_loading(s, c),
        )


_LOADING_DECISION = entity.DatedDecision(
    anchor_column="loaded_on",
    audit_action="hxtload.status",
    before_code="hxt_loading_verified_before_loaded",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="hxt_loading",
    label="hydrogen export loading",
    message="hydrogen export loading {code} was recorded by {actor};"
    " a second person must verify it",
    on_column="verified_on",
    table="hxt_loadings",
    transitions=LOADING_TRANSITIONS,
)
set_loading_status = dated_status_setter(
    LOADING_STATUSES, lookup=loading_row, get_one=get_loading, decision=_LOADING_DECISION
)
