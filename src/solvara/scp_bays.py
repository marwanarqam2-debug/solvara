"""Parking bays under a solar canopy.

A bay is one numbered space: kind, dimensions and, for EV bays
only, the charger rating fixed to its post. Dimensions must fit
the kind -- an accessible bay is wider, a loading bay longer, a
family bay wider than standard -- and the charger must be a real
AC or DC rating, not a typed wattage. Live bays may never
outnumber the canopy's bay capacity, and one live bay holds each
number under a canopy. A bay under maintenance or closed takes
no sessions; retiring a bay is refused while a session on it is
still unconfirmed, so history is settled before the space goes.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import scp_canopies as canopies
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import half_up_div, ratio_bp, require_non_negative, require_positive

BAY_KINDS = ("standard", "accessible", "ev", "family", "loading")
BAY_STATUSES = ("available", "maintenance", "closed", "retired")
BAY_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "available": ("maintenance", "closed", "retired"),
    "maintenance": ("available", "closed", "retired"),
    "closed": ("available", "maintenance", "retired"),
    "retired": (),
}
# Minimum width/length per kind, milli-metres.
MIN_WIDTH_MILLI_M = {
    "standard": 2_300,
    "accessible": 3_400,
    "ev": 2_300,
    "family": 2_700,
    "loading": 3_000,
}
MIN_LENGTH_MILLI_M = {
    "standard": 4_500,
    "accessible": 4_500,
    "ev": 4_500,
    "family": 4_500,
    "loading": 7_000,
}
MAX_WIDTH_MILLI_M = 6_000
MAX_LENGTH_MILLI_M = 15_000
# Charger ratings a parking post is built in, W.
CHARGER_RATINGS_W = (3_700, 7_400, 11_000, 22_000, 50_000, 150_000)

_SELECT = (
    "SELECT scp_bays.*, scp_canopies.code AS canopy_code,"
    " scp_canopies.status AS canopy_status,"
    " scp_canopies.capacity_w AS canopy_capacity_w,"
    " scp_canopies.bay_capacity AS canopy_bay_capacity"
    " FROM scp_bays"
    " JOIN scp_canopies ON scp_canopies.id = scp_bays.canopy_id"
)
_SPEC: entity.Spec = (
    "code",
    ("canopy", "canopy_code"),
    "bay_number",
    "kind",
    "width_milli_m",
    entity.milli_field("width_m", "width_milli_m"),
    "length_milli_m",
    entity.milli_field("length_m", "length_milli_m"),
    "charger_power_w",
    entity.kw_field("charger_power_kw", "charger_power_w"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
bay_row = entity.row_lookup(_SELECT, "scp_bays", "parking bay", "scp_bay_not_found")


def present_bay(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS sessions,"
            " COALESCE(SUM(duration_milli_hours), 0) AS parked_milli_hours,"
            " COALESCE(SUM(energy_wh), 0) AS energy_wh,"
            " COALESCE(SUM(solar_wh), 0) AS solar_wh,"
            " COALESCE(SUM(fee_cents), 0) AS fee_cents"
            " FROM scp_sessions WHERE bay_id = ? AND status = 'confirmed'",
            (row["id"],),
        )
    )
    presented.update(
        entity.int_totals(
            totals, "sessions", "parked_milli_hours", "energy_wh", "solar_wh", "fee_cents"
        )
    )
    presented["area_milli_m2"] = half_up_div(
        int(row["width_milli_m"]) * int(row["length_milli_m"]), 1000
    )
    presented["solar_share_bp"] = ratio_bp(int(totals["solar_wh"]), int(totals["energy_wh"]))
    presented["canopy_capacity_share_w"] = half_up_div(
        int(row["canopy_capacity_w"]), int(row["canopy_bay_capacity"])
    )
    return presented


get_bay = entity.derived_presenter(bay_row, present_bay)
list_bays = entity.presenting_lister(
    "list_bays",
    _SELECT,
    _SPEC,
    "scp_canopies.code, scp_bays.bay_number",
    (
        ("canopy_code", "scp_canopies.code", validate.optional_code),
        ("status", "scp_bays.status", validate.choice_filter(BAY_STATUSES, "status")),
        ("kind", "scp_bays.kind", validate.choice_filter(BAY_KINDS, "kind")),
    ),
    get_bay,
)


def require_available_bay(store: Store, code: str) -> Row:
    row = bay_row(store, code)
    if row["status"] != "available":
        raise errors.ConflictError(
            f"parking bay {code} is {row['status']}, not available",
            code="scp_bay_not_available",
        )
    return row


def add_bay(
    store: Store,
    actor: str,
    *,
    code: str,
    canopy_code: str,
    bay_number: int,
    kind: str,
    width_milli_m: int,
    length_milli_m: int,
    charger_power_w: int = 0,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, BAY_KINDS, "kind")
    require_positive(bay_number, "bay_number")
    require_positive(width_milli_m, "width")
    require_positive(length_milli_m, "length")
    require_non_negative(charger_power_w, "charger_power")
    if width_milli_m < MIN_WIDTH_MILLI_M[kind]:
        raise errors.ValidationError(
            f"a {kind} bay is at least {MIN_WIDTH_MILLI_M[kind]}mm wide",
            code="scp_bay_too_narrow",
        )
    if length_milli_m < MIN_LENGTH_MILLI_M[kind]:
        raise errors.ValidationError(
            f"a {kind} bay is at least {MIN_LENGTH_MILLI_M[kind]}mm long",
            code="scp_bay_too_short",
        )
    if width_milli_m > MAX_WIDTH_MILLI_M or length_milli_m > MAX_LENGTH_MILLI_M:
        raise errors.ValidationError(
            "bay dimensions exceed a parking space", code="scp_bay_too_large"
        )
    if kind == "ev" and charger_power_w not in CHARGER_RATINGS_W:
        raise errors.ValidationError(
            "an EV bay charger must be a standard post rating",
            code="scp_charger_rating_unknown",
        )
    if kind != "ev" and charger_power_w:
        raise errors.ValidationError(
            "only an EV bay carries a charger", code="scp_charger_on_plain_bay"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        canopy = canopies.require_live_canopy(store, canopy_code)
        if bay_number > int(canopy["bay_capacity"]):
            raise errors.ValidationError(
                "bay_number exceeds the canopy bay capacity",
                code="scp_bay_number_above_capacity",
            )
        clash = store.fetch_one(
            "SELECT code FROM scp_bays WHERE canopy_id = ?"
            " AND bay_number = ? AND status <> 'retired'",
            (canopy["id"], bay_number),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"bay {bay_number} under {canopy_code} is already {clash['code']}",
                code="scp_bay_number_taken",
            )
        live = entity.require_written(
            store.fetch_one(
                "SELECT COUNT(*) AS bays FROM scp_bays"
                " WHERE canopy_id = ? AND status <> 'retired'",
                (canopy["id"],),
            )
        )
        if int(live["bays"]) >= int(canopy["bay_capacity"]):
            raise errors.ConflictError(
                f"solar canopy {canopy_code} already shelters its full bay capacity",
                code="scp_canopy_bays_full",
            )
        return entity.create_row(
            store,
            actor,
            table="scp_bays",
            label="parking bay",
            values={
                "code": code,
                "canopy_id": canopy["id"],
                "bay_number": bay_number,
                "kind": kind,
                "width_milli_m": width_milli_m,
                "length_milli_m": length_milli_m,
                "charger_power_w": charger_power_w,
                "status": "available",
                "created_by": actor,
                "note": note,
            },
            audit_action="scpbay.add",
            entity="scp_bay",
            detail=f"{canopy_code} bay {bay_number} {kind}",
            present_row=lambda s, c: get_bay(s, c),
        )


def set_bay_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, BAY_STATUSES, "status")

    def guard(row: Row) -> None:
        if target == "retired":
            found = store.fetch_one(
                "SELECT code FROM scp_sessions WHERE bay_id = ?"
                " AND status = 'recorded' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if found is not None:
                raise errors.ConflictError(
                    f"parking bay {code} still has unconfirmed session {found['code']}",
                    code="scp_bay_sessions_unconfirmed",
                )

    entity.lifecycle_status(
        store,
        actor,
        table="scp_bays",
        label="parking bay",
        lookup=bay_row,
        code=code,
        target=target,
        transitions=BAY_TRANSITIONS,
        audit_action="scpbay.status",
        entity="scp_bay",
        spec=_SPEC,
        guard=guard,
    )
    return get_bay(store, code)
