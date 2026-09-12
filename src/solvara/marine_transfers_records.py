"""Personnel transfers and persons-on-board (POB) tracking.

Split from ``marine_transfers`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``marine_transfers``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, marine, validate
from solvara.render import Payload
from solvara.store import Row, Store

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
