"""Salt caverns and their injection/withdrawal ledger.

A cavern carries working capacity above an unusable cushion, daily
injection and withdrawal rate caps, and a pressure window every
move is judged against. Inventory is derived, never stored as a
counter: confirmed/locked injections minus confirmed/locked
withdrawals minus leakage estimates, so the ledger and the
headline can never disagree. Moves confirm second-person only
while the cavern is active, the day's confirmed total of that kind
plus this move fits the rate cap, pressure sits inside the window,
and inventory stays between cushion and total capacity; every
bound is refused whole, never clamped.
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.h2net_pipeline import require_live_pipeline
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import format_kg, ratio_bp, require_non_negative, require_positive

CAVERN_STATUSES = ("draft", "active", "suspended", "retired")
CAVERN_TRANSITIONS = entity.DRAFT_ACTIVE_LIFECYCLE
MOVE_KINDS = ("injection", "withdrawal")
MOVE_STATUSES = ("draft", "confirmed", "locked")
MOVE_TRANSITIONS = entity.CONFIRMED_LOCKED_LIFECYCLE


def inventory_grams(store: Store, cavern_id: object) -> int:
    """Net cavern inventory: confirmed moves minus leakage estimates."""
    row = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COALESCE(SUM(CASE kind WHEN 'injection'"
            "     THEN quantity_grams ELSE -quantity_grams END), 0)"
            "   FROM h2n_cavern_moves WHERE cavern_id = ?"
            "   AND status IN ('confirmed','locked')) AS moved,"
            " (SELECT COALESCE(SUM(estimated_grams), 0) FROM h2n_leaks"
            "   WHERE cavern_id = ?) AS leaked",
            (cavern_id, cavern_id),
        )
    )
    return int(row["moved"]) - int(row["leaked"])


_CAVERN_SELECT = (
    "SELECT h2n_caverns.*, sites.code AS site_code,"
    " sites.status AS site_status, h2n_pipelines.code AS pipeline_code,"
    " h2n_pipelines.status AS pipeline_status FROM h2n_caverns"
    " JOIN sites ON sites.id = h2n_caverns.site_id"
    " LEFT JOIN h2n_pipelines ON h2n_pipelines.id = h2n_caverns.pipeline_id"
)
_CAVERN_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    ("pipeline", "pipeline_code"),
    "name",
    "working_capacity_grams",
    entity.kg_field("working_capacity_kg", "working_capacity_grams"),
    "cushion_grams",
    entity.kg_field("cushion_kg", "cushion_grams"),
    "max_injection_grams_per_day",
    entity.kg_field("max_injection_kg_per_day", "max_injection_grams_per_day"),
    "max_withdrawal_grams_per_day",
    entity.kg_field("max_withdrawal_kg_per_day", "max_withdrawal_grams_per_day"),
    "min_pressure_milli_bar",
    entity.milli_field("min_pressure_bar", "min_pressure_milli_bar"),
    "max_pressure_milli_bar",
    entity.milli_field("max_pressure_bar", "max_pressure_milli_bar"),
    "depth_milli_m",
    entity.milli_field("depth_m", "depth_milli_m"),
    "status",
    "commissioned_on",
    "created_by",
    *entity.SPEC_TAIL,
)
cavern_row = entity.row_lookup(_CAVERN_SELECT, "h2n_caverns", "salt cavern")
require_live_cavern = entity.status_guard(
    cavern_row,
    "salt cavern",
    forbidden={"retired": ("cavern_retired", "is retired")},
)
require_active_cavern = entity.status_guard(
    cavern_row,
    "salt cavern",
    forbidden={"retired": ("cavern_retired", "is retired")},
    required=("active", "cavern_not_active", "; moves need an active cavern"),
)


def present_cavern(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _CAVERN_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COALESCE(SUM(quantity_grams), 0) FROM h2n_cavern_moves"
            "   WHERE cavern_id = ? AND kind = 'injection'"
            "   AND status IN ('confirmed','locked')) AS injected,"
            " (SELECT COALESCE(SUM(quantity_grams), 0) FROM h2n_cavern_moves"
            "   WHERE cavern_id = ? AND kind = 'withdrawal'"
            "   AND status IN ('confirmed','locked')) AS withdrawn,"
            " (SELECT COUNT(*) FROM h2n_cavern_moves WHERE cavern_id = ?"
            "   AND status = 'draft') AS draft_moves,"
            " (SELECT COUNT(*) FROM h2n_leaks WHERE cavern_id = ?"
            "   AND status != 'closed') AS open_leaks,"
            " (SELECT COUNT(*) FROM h2n_leaks WHERE cavern_id = ?"
            "   AND status != 'closed'"
            "   AND severity IN ('major','critical')) AS serious_leaks",
            (row["id"],) * 5,
        )
    )
    inventory = inventory_grams(store, row["id"])
    total_capacity = int(row["working_capacity_grams"]) + int(row["cushion_grams"])
    working = inventory - int(row["cushion_grams"])
    presented["total_capacity_grams"] = total_capacity
    presented["inventory_grams"] = inventory
    presented["inventory_kg"] = format_kg(inventory)
    presented["working_inventory_grams"] = working
    presented["working_inventory_kg"] = format_kg(working)
    presented["fill_bp"] = ratio_bp(inventory, total_capacity)
    presented["working_fill_bp"] = ratio_bp(working, int(row["working_capacity_grams"]))
    presented["headroom_grams"] = total_capacity - inventory
    presented["below_cushion"] = inventory < int(row["cushion_grams"])
    presented["injected_grams"] = int(totals["injected"])
    presented["withdrawn_grams"] = int(totals["withdrawn"])
    presented["draft_moves"] = int(totals["draft_moves"])
    presented["open_leaks"] = int(totals["open_leaks"])
    presented["serious_leaks"] = int(totals["serious_leaks"])
    return presented


get_cavern = entity.derived_presenter(cavern_row, present_cavern)
list_caverns = entity.presenting_lister(
    "list_caverns",
    _CAVERN_SELECT,
    _CAVERN_SPEC,
    "h2n_caverns.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("pipeline_code", "h2n_pipelines.code", validate.optional_code),
        ("status", "h2n_caverns.status", validate.choice_filter(CAVERN_STATUSES, "status")),
    ),
    get_cavern,
)


def add_cavern(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    pipeline_code: str | None,
    name: str,
    working_capacity_grams: int,
    cushion_grams: int,
    max_injection_grams_per_day: int,
    max_withdrawal_grams_per_day: int,
    min_pressure_milli_bar: int,
    max_pressure_milli_bar: int,
    depth_milli_m: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    require_positive(working_capacity_grams, "working_capacity")
    require_non_negative(cushion_grams, "cushion")
    require_positive(max_injection_grams_per_day, "max_injection")
    require_positive(max_withdrawal_grams_per_day, "max_withdrawal")
    require_positive(min_pressure_milli_bar, "min_pressure")
    require_positive(max_pressure_milli_bar, "max_pressure")
    if min_pressure_milli_bar >= max_pressure_milli_bar:
        raise errors.ValidationError(
            "min_pressure must be below max_pressure", code="pressure_window_inverted"
        )
    require_positive(depth_milli_m, "depth")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        pipeline = require_live_pipeline(store, pipeline_code) if pipeline_code else None
        return entity.create_row(
            store,
            actor,
            table="h2n_caverns",
            label="salt cavern",
            values={
                "code": code,
                "site_id": site["id"],
                "pipeline_id": pipeline["id"] if pipeline else None,
                "name": name,
                "working_capacity_grams": working_capacity_grams,
                "cushion_grams": cushion_grams,
                "max_injection_grams_per_day": max_injection_grams_per_day,
                "max_withdrawal_grams_per_day": max_withdrawal_grams_per_day,
                "min_pressure_milli_bar": min_pressure_milli_bar,
                "max_pressure_milli_bar": max_pressure_milli_bar,
                "depth_milli_m": depth_milli_m,
                "status": "draft",
                "commissioned_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="h2cavern.add",
            entity="h2n_cavern",
            detail=f"{name} at {site_code}",
            present_row=lambda s, c: get_cavern(s, c),
        )


def set_cavern_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, CAVERN_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = cavern_row(store, code)
        entity.check_transition("salt cavern", code, str(row["status"]), target, CAVERN_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "active":
            if row["site_status"] == "decommissioned":
                raise errors.ConflictError(
                    f"site {row['site_code']} is decommissioned", code="site_closed"
                )
            if row["pipeline_status"] == "retired":
                raise errors.ConflictError(
                    f"hydrogen pipeline {row['pipeline_code']} is retired",
                    code="pipeline_retired",
                )
            if row["commissioned_on"] is None:
                extra = {"commissioned_on": day}
        if target == "retired":
            for sql, label, error in (
                (
                    "SELECT code FROM h2n_cavern_moves WHERE cavern_id = ?"
                    " AND status = 'draft' ORDER BY code LIMIT 1",
                    "draft move",
                    "cavern_moves_draft",
                ),
                (
                    "SELECT code FROM h2n_leaks WHERE cavern_id = ?"
                    " AND status != 'closed' ORDER BY code LIMIT 1",
                    "open leak",
                    "cavern_leaks_open",
                ),
            ):
                found = store.fetch_one(sql, (row["id"],))
                if found is not None:
                    raise errors.ConflictError(
                        f"salt cavern {code} still has {label} {found['code']}",
                        code=error,
                    )
            inventory = inventory_grams(store, row["id"])
            if inventory > int(row["cushion_grams"]):
                raise errors.ConflictError(
                    f"salt cavern {code} still holds {inventory} g above its"
                    f" {row['cushion_grams']} g cushion",
                    code="cavern_inventory_remaining",
                )
        entity.apply_status_change(
            store,
            actor,
            table="h2n_caverns",
            label="salt cavern",
            row=row,
            target=target,
            transitions=CAVERN_TRANSITIONS,
            audit_action="h2cavern.status",
            entity="h2n_cavern",
            extra=extra,
        )
        return get_cavern(store, code)


_MOVE_SELECT = (
    "SELECT h2n_cavern_moves.*, h2n_caverns.code AS cavern_code"
    " FROM h2n_cavern_moves"
    " JOIN h2n_caverns ON h2n_caverns.id = h2n_cavern_moves.cavern_id"
)
_MOVE_SPEC: entity.Spec = (
    "code",
    ("cavern", "cavern_code"),
    "kind",
    "quantity_grams",
    entity.kg_field("quantity_kg", "quantity_grams"),
    "occurred_on",
    "pressure_milli_bar",
    entity.milli_field("pressure_bar", "pressure_milli_bar"),
    *entity.CONFIRMED_SPEC_TAIL,
)
move_row = entity.row_lookup(_MOVE_SELECT, "h2n_cavern_moves", "cavern move")
get_move = entity.presenter(move_row, _MOVE_SPEC)
list_moves = entity.lister(
    "list_moves",
    _MOVE_SELECT,
    _MOVE_SPEC,
    "h2n_cavern_moves.occurred_on, h2n_cavern_moves.code",
    (
        ("cavern_code", "h2n_caverns.code", validate.optional_code),
        ("status", "h2n_cavern_moves.status", validate.choice_filter(MOVE_STATUSES, "status")),
        ("kind", "h2n_cavern_moves.kind", validate.choice_filter(MOVE_KINDS, "kind")),
    ),
)


def _check_move(
    store: Store,
    cavern: Row,
    kind: str,
    quantity_grams: int,
    pressure_milli_bar: int,
    day: str,
    *,
    exclude_code: str | None = None,
) -> None:
    """Rate, pressure and inventory guards for one cavern move."""
    if (
        not int(cavern["min_pressure_milli_bar"])
        <= pressure_milli_bar
        <= int(cavern["max_pressure_milli_bar"])
    ):
        raise errors.ValidationError(
            f"pressure {pressure_milli_bar} milli-bar is outside cavern"
            f" {cavern['code']} window {cavern['min_pressure_milli_bar']}-"
            f"{cavern['max_pressure_milli_bar']} milli-bar",
            code="move_pressure_outside_window",
        )
    cap_column = (
        "max_injection_grams_per_day" if kind == "injection" else "max_withdrawal_grams_per_day"
    )
    same_day = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(quantity_grams), 0) AS total"
            " FROM h2n_cavern_moves WHERE cavern_id = ? AND kind = ?"
            " AND occurred_on = ? AND status IN ('confirmed','locked')"
            " AND code != ?",
            (cavern["id"], kind, day, exclude_code or ""),
        )
    )
    if int(same_day["total"]) + quantity_grams > int(cavern[cap_column]):
        raise errors.ValidationError(
            f"{kind} of {quantity_grams} g on {day} would take cavern"
            f" {cavern['code']} to {int(same_day['total']) + quantity_grams} g,"
            f" above its {cavern[cap_column]} g/day cap",
            code="move_exceeds_rate_cap",
        )
    inventory = inventory_grams(store, cavern["id"])
    if kind == "injection":
        total_capacity = int(cavern["working_capacity_grams"]) + int(cavern["cushion_grams"])
        if inventory + quantity_grams > total_capacity:
            raise errors.ConflictError(
                f"injection of {quantity_grams} g would exceed cavern"
                f" {cavern['code']} capacity ({inventory} of {total_capacity} g held)",
                code="cavern_capacity_exceeded",
            )
    elif inventory - quantity_grams < int(cavern["cushion_grams"]):
        raise errors.ConflictError(
            f"withdrawal of {quantity_grams} g would take cavern {cavern['code']}"
            f" to {inventory - quantity_grams} g, below its"
            f" {cavern['cushion_grams']} g cushion",
            code="withdrawal_below_cushion",
        )


def add_move(
    store: Store,
    actor: str,
    *,
    code: str,
    cavern_code: str,
    kind: str,
    quantity_grams: int,
    occurred_on: str,
    pressure_milli_bar: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, MOVE_KINDS, "kind")
    require_positive(quantity_grams, "quantity")
    day = parse_day(occurred_on, "occurred_on").isoformat()
    require_positive(pressure_milli_bar, "pressure")
    note = validate.optional_text(note, "note")
    with store.transaction():
        cavern = require_active_cavern(store, cavern_code)
        _check_move(store, cavern, kind, quantity_grams, pressure_milli_bar, day)
        return entity.create_row(
            store,
            actor,
            table="h2n_cavern_moves",
            label="cavern move",
            values={
                "code": code,
                "cavern_id": cavern["id"],
                "kind": kind,
                "quantity_grams": quantity_grams,
                "occurred_on": day,
                "pressure_milli_bar": pressure_milli_bar,
                "status": "draft",
                "created_by": actor,
                "confirmed_by": None,
                "confirmed_on": None,
                "note": note,
            },
            audit_action="h2cavernmove.add",
            entity="h2n_cavern_move",
            detail=f"{kind} {quantity_grams} g at {cavern_code} on {day}",
            present_row=lambda s, c: get_move(s, c),
        )


def set_move_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> confirmed (second person, re-checked) -> locked."""
    target = validate.require_choice(status, MOVE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = move_row(store, code)
        entity.check_transition("cavern move", code, str(row["status"]), target, MOVE_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "confirmed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"cavern move {code} was recorded by {actor};" " a second person must confirm it",
            )
            if day < str(row["occurred_on"]):
                raise errors.ValidationError(
                    f"confirmed_on {day} precedes occurred_on {row['occurred_on']}",
                    code="confirmed_before_occurred",
                )
            cavern = require_active_cavern(store, str(row["cavern_code"]))
            _check_move(
                store,
                cavern,
                str(row["kind"]),
                int(row["quantity_grams"]),
                int(row["pressure_milli_bar"]),
                str(row["occurred_on"]),
                exclude_code=code,
            )
            extra = {"confirmed_by": actor, "confirmed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="h2n_cavern_moves",
            label="cavern move",
            row=row,
            target=target,
            transitions=MOVE_TRANSITIONS,
            audit_action="h2cavernmove.status",
            entity="h2n_cavern_move",
            extra=extra,
        )
        return get_move(store, code)
