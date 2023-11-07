"""Personnel transfers and persons-on-board (POB) tracking.

A transfer moves one named person on or off a vessel: embarking
technicians onto a CTV/SOV for a turbine visit, or disembarking
them back to port. The manifest is derived, never stored — POB is
completed embarkations minus completed disembarkations, and a
person is on board exactly when their latest completed transfer is
an embarkation. The guards keep that derivation honest: nobody
embarks twice without disembarking, nobody disembarks who is not on
board, nobody holds two live transfers, and boarding or completing
an embarkation may never take POB past the vessel's capacity.

Method must suit the vessel (gangway from an SOV/jackup, boat
landing from a CTV/SOV, crane only from jackup/supply, helicopter
except from a guard vessel), an asset named for the visit must be a
wind turbine at the vessel's site, and a transfer riding a weather
window needs that window confirmed ``go``, for the same vessel or
site, covering the scheduled time.
"""

from __future__ import annotations

from solvara import entity, errors, marine, marine_weather, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, parse_instant

PERSON_ROLES = ("technician", "supervisor", "medic", "visitor", "crew")
DIRECTIONS = ("embark", "disembark")
METHODS = ("boat_landing", "gangway", "helicopter", "crane")
TRANSFER_STATUSES = ("planned", "boarded", "completed", "cancelled", "aborted")
TRANSFER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("boarded", "cancelled"),
    "boarded": ("completed", "aborted", "cancelled"),
    "completed": (),
    "cancelled": (),
    "aborted": (),
}
# Transfer methods each vessel kind can actually work.
METHODS_BY_KIND: dict[str, tuple[str, ...]] = {
    "ctv": ("boat_landing", "helicopter"),
    "sov": ("boat_landing", "gangway", "helicopter"),
    "jackup": ("gangway", "helicopter", "crane"),
    "guard": ("boat_landing",),
    "supply": ("helicopter", "crane"),
}

_SELECT = (
    "SELECT marine_transfers.*, marine_vessels.code AS vessel_code,"
    " marine_vessels.vessel_kind AS vessel_kind,"
    " marine_vessels.pob_capacity AS pob_capacity,"
    " sites.code AS site_code, assets.code AS asset_code,"
    " marine_weather_windows.code AS window_code"
    " FROM marine_transfers"
    " JOIN marine_vessels ON marine_vessels.id = marine_transfers.vessel_id"
    " JOIN sites ON sites.id = marine_transfers.site_id"
    " LEFT JOIN assets ON assets.id = marine_transfers.asset_id"
    " LEFT JOIN marine_weather_windows"
    " ON marine_weather_windows.id = marine_transfers.window_id"
)
_SPEC: entity.Spec = (
    "code",
    ("vessel", "vessel_code"),
    ("site", "site_code"),
    ("asset", "asset_code"),
    ("window", "window_code"),
    "person_name",
    "person_role",
    "direction",
    "method",
    "scheduled_at",
    "status",
    "created_by",
    "completed_by",
    "completed_at",
    *entity.SPEC_TAIL,
)
transfer_row = entity.row_lookup(_SELECT, "marine_transfers", "marine transfer")


def person_on_board(store: Store, vessel_id: object, person_name: str) -> bool:
    """True when the person's latest completed transfer embarked them."""
    row = store.fetch_one(
        "SELECT direction FROM marine_transfers"
        " WHERE vessel_id = ? AND lower(person_name) = lower(?)"
        " AND status = 'completed'"
        " ORDER BY completed_at DESC, id DESC LIMIT 1",
        (vessel_id, person_name),
    )
    return row is not None and row["direction"] == "embark"


def onboard_persons(store: Store, vessel_id: object) -> list[str]:
    """Names currently on board, from each person's latest movement."""
    rows = store.fetch_all(
        "SELECT person_name, direction FROM marine_transfers"
        " WHERE vessel_id = ? AND status = 'completed'"
        " ORDER BY completed_at, id",
        (vessel_id,),
    )
    latest: dict[str, tuple[str, str]] = {}
    for row in rows:
        latest[str(row["person_name"]).lower()] = (str(row["person_name"]), str(row["direction"]))
    return sorted(name for name, direction in latest.values() if direction == "embark")


def present_transfer(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    pob = marine.pob_count(store, row["vessel_id"])
    presented["vessel_pob"] = pob
    presented["vessel_pob_capacity"] = int(row["pob_capacity"])
    presented["person_on_board"] = person_on_board(store, row["vessel_id"], str(row["person_name"]))
    return presented


get_transfer = entity.derived_presenter(transfer_row, present_transfer)

list_transfers = entity.presenting_lister(
    "list_transfers",
    _SELECT,
    _SPEC,
    "marine_transfers.scheduled_at, marine_transfers.code",
    (
        ("vessel_code", "marine_vessels.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("asset_code", "assets.code", validate.optional_code),
        (
            "status",
            "marine_transfers.status",
            validate.choice_filter(TRANSFER_STATUSES, "status"),
        ),
        (
            "direction",
            "marine_transfers.direction",
            validate.choice_filter(DIRECTIONS, "direction"),
        ),
        ("person_name", "marine_transfers.person_name", validate.name_filter("person")),
    ),
    get_transfer,
)


def _resolve_asset(store: Store, asset_code: str | None, vessel: Row) -> int | None:
    if asset_code is None:
        return None
    asset = store.fetch_one(
        "SELECT id, site_id, kind, status FROM assets WHERE code = ?",
        (validate.require_code(asset_code, "asset"),),
    )
    if asset is None:
        raise errors.NotFoundError(f"asset not found: {asset_code}", code="asset_not_found")
    if int(asset["site_id"]) != int(vessel["site_id"]):
        raise errors.ConflictError(
            f"asset {asset_code} is not at vessel {vessel['code']}'s site"
            f" {vessel['site_code']}",
            code="asset_site_mismatch",
        )
    if asset["kind"] != "wind_turbine":
        raise errors.ConflictError(
            f"asset {asset_code} is a {asset['kind']}; marine transfers visit wind turbines",
            code="asset_not_turbine",
        )
    if asset["status"] == "decommissioned":
        raise errors.ConflictError(
            f"asset {asset_code} is decommissioned", code="asset_decommissioned"
        )
    return int(asset["id"])


def _resolve_window(
    store: Store, window_code: str | None, vessel: Row, scheduled: str
) -> int | None:
    if window_code is None:
        return None
    window = marine_weather.window_row(store, window_code)
    if window["status"] != "go":
        raise errors.ConflictError(
            f"weather window {window_code} is {window['status']};"
            " transfers ride only a confirmed go window",
            code="window_not_go",
        )
    if window["vessel_id"] is not None and int(window["vessel_id"]) != int(vessel["id"]):
        raise errors.ConflictError(
            f"weather window {window_code} was decided for vessel"
            f" {window['vessel_code']}, not {vessel['code']}",
            code="window_vessel_mismatch",
        )
    if int(window["site_id"]) != int(vessel["site_id"]):
        raise errors.ConflictError(
            f"weather window {window_code} is for site {window['site_code']},"
            f" not {vessel['site_code']}",
            code="window_site_mismatch",
        )
    if not str(window["starts_at"]) <= scheduled < str(window["ends_at"]):
        raise errors.ConflictError(
            f"transfer at {scheduled} falls outside weather window"
            f" {window_code} {window['starts_at']}..{window['ends_at']}",
            code="transfer_outside_window",
        )
    return int(window["id"])


def add_transfer(
    store: Store,
    actor: str,
    *,
    code: str,
    vessel_code: str,
    person_name: str,
    person_role: str,
    direction: str,
    method: str,
    scheduled_at: str,
    asset_code: str | None = None,
    window_code: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    person_name = validate.require_name(person_name, "person", max_len=120)
    person_role = validate.require_choice(person_role, PERSON_ROLES, "person_role")
    direction = validate.require_choice(direction, DIRECTIONS, "direction")
    method = validate.require_choice(method, METHODS, "method")
    scheduled = format_instant(parse_instant(scheduled_at, "scheduled_at"))
    note = validate.optional_text(note, "note")
    with store.transaction():
        vessel = marine.require_active_vessel(store, vessel_code)
        if method not in METHODS_BY_KIND[str(vessel["vessel_kind"])]:
            raise errors.ConflictError(
                f"a {vessel['vessel_kind']} vessel cannot work {method} transfers;"
                f" it works {', '.join(METHODS_BY_KIND[str(vessel['vessel_kind'])])}",
                code="method_not_for_vessel",
            )
        asset_id = _resolve_asset(store, asset_code, vessel)
        window_id = _resolve_window(store, window_code, vessel, scheduled)
        live = store.fetch_one(
            "SELECT code FROM marine_transfers"
            " WHERE lower(person_name) = lower(?)"
            " AND status IN ('planned','boarded') ORDER BY code LIMIT 1",
            (person_name,),
        )
        if live is not None:
            raise errors.ConflictError(
                f"{person_name} already has live transfer {live['code']}",
                code="person_transfer_live",
            )
        onboard = person_on_board(store, vessel["id"], person_name)
        if direction == "embark" and onboard:
            raise errors.ConflictError(
                f"{person_name} is already on board vessel {vessel_code}",
                code="person_already_on_board",
            )
        if direction == "disembark" and not onboard:
            raise errors.ConflictError(
                f"{person_name} is not on board vessel {vessel_code}",
                code="person_not_on_board",
            )
        return entity.create_row(
            store,
            actor,
            table="marine_transfers",
            label="marine transfer",
            values={
                "code": code,
                "vessel_id": vessel["id"],
                "site_id": vessel["site_id"],
                "asset_id": asset_id,
                "window_id": window_id,
                "person_name": person_name,
                "person_role": person_role,
                "direction": direction,
                "method": method,
                "scheduled_at": scheduled,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="marinetransfer.add",
            entity="marine_transfer",
            detail=f"{direction} {person_name} ({person_role}) via {method} on {vessel_code}",
            present_row=lambda s, c: get_transfer(s, c),
        )


def _check_pob_headroom(store: Store, row: Row) -> None:
    """Boarding/completing may not breach capacity or empty the vessel."""
    pob = marine.pob_count(store, row["vessel_id"])
    boarded = entity.require_written(
        store.fetch_one(
            "SELECT"
            " COALESCE(SUM(direction = 'embark'), 0) AS embarking,"
            " COALESCE(SUM(direction = 'disembark'), 0) AS disembarking"
            " FROM marine_transfers"
            " WHERE vessel_id = ? AND status = 'boarded' AND id != ?",
            (row["vessel_id"], row["id"]),
        )
    )
    if row["direction"] == "embark":
        projected = pob + int(boarded["embarking"]) + 1
        if projected > int(row["pob_capacity"]):
            raise errors.ConflictError(
                f"vessel {row['vessel_code']} POB capacity {row['pob_capacity']}"
                f" would be exceeded ({projected} persons)",
                code="pob_capacity_exceeded",
            )
    else:
        projected = pob - int(boarded["disembarking"]) - 1
        if projected < 0:
            raise errors.ConflictError(
                f"vessel {row['vessel_code']} has only {pob} persons on board;"
                " this disembarkation would empty it below zero",
                code="pob_below_zero",
            )


def set_transfer_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    at: str | None = None,
) -> Payload:
    """planned -> boarded -> completed, or cancelled/aborted.

    Boarding and completion both re-check POB headroom and the
    person's on-board state, so a manifest planned days ahead can
    never complete into an impossible muster.
    """
    target = validate.require_choice(status, TRANSFER_STATUSES, "status")
    completed_at = format_instant(parse_instant(at, "at")) if at else None
    with store.transaction():
        row = transfer_row(store, code)
        entity.check_transition(
            "marine transfer", code, str(row["status"]), target, TRANSFER_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target in ("boarded", "completed"):
            vessel = marine.require_active_vessel(store, str(row["vessel_code"]))
            onboard = person_on_board(store, vessel["id"], str(row["person_name"]))
            if row["direction"] == "embark" and onboard:
                raise errors.ConflictError(
                    f"{row['person_name']} is already on board vessel {row['vessel_code']}",
                    code="person_already_on_board",
                )
            if row["direction"] == "disembark" and not onboard:
                raise errors.ConflictError(
                    f"{row['person_name']} is not on board vessel {row['vessel_code']}",
                    code="person_not_on_board",
                )
            _check_pob_headroom(store, row)
        if target == "completed":
            stamp = completed_at or str(row["scheduled_at"])
            if stamp < str(row["scheduled_at"]):
                raise errors.ValidationError(
                    f"completed_at {stamp} precedes scheduled_at {row['scheduled_at']}",
                    code="completed_before_scheduled",
                )
            extra = {"completed_by": actor, "completed_at": stamp}
        entity.apply_status_change(
            store,
            actor,
            table="marine_transfers",
            label="marine transfer",
            row=row,
            target=target,
            transitions=TRANSFER_TRANSITIONS,
            audit_action="marinetransfer.status",
            entity="marine_transfer",
            extra=extra,
        )
        return get_transfer(store, code)
