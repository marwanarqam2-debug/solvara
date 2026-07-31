"""Pack inventory lots: charged packs waiting on one rack.

A lot is one delivered quantity of traction packs -- LFP, NMC
or NCA -- allocated to one swap station, with measured state
of health and internal resistance. The grade is derived, never
typed: premium when health and resistance meet the tight band,
standard when they meet the looser band a station may swap
with while inventory ramps, off-spec otherwise. The pass/fail
result is derived against the station's own pack health floor,
compared exactly, so a standard lot allocated to a truck
station that promised a higher floor still fails here.
Remaining packs are derived from the swaps that drew on the
lot, so the same pack is never handed to two vehicles.
Approval is second-person, and an off-spec or failed lot may
not be approved: it is rejected, not swapped. One live lot
reference per station.
"""

from __future__ import annotations

from solvara import bswap_stations as stations
from solvara import entity, errors, validate
from solvara.bswap_stations import require_range
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

CHEMISTRIES = ("lfp", "nmc", "nca")
LOT_STATUSES = ("received", "approved", "depleted", "rejected")
LOT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "received": ("approved", "rejected"),
    "approved": ("depleted", "rejected"),
    "depleted": (),
    "rejected": (),
}
RESULTS = ("pass", "fail")
GRADES = ("premium", "standard", "off_spec")
# Grade bands: (min state of health bp, max resistance
# milli-milliohm). A high-resistance pack sags under load and
# heats on the rack charger.
PREMIUM_BAND = (9_500, 50_000)
STANDARD_BAND = (8_800, 100_000)

_SELECT = (
    "SELECT bswap_pack_lots.*, bswap_stations.code AS station_code,"
    " bswap_stations.min_pack_health_bp AS station_min_health,"
    " sites.code AS site_code"
    " FROM bswap_pack_lots"
    " JOIN bswap_stations ON bswap_stations.id = bswap_pack_lots.station_id"
    " JOIN sites ON sites.id = bswap_stations.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("station", "station_code"),
    ("site", "site_code"),
    "lot_ref",
    "chemistry",
    "status",
    "received_on",
    "pack_count",
    "nominal_kwh_milli",
    "soh_bp",
    "resistance_mohm_milli",
    "grade",
    "result",
    "created_by",
    "approved_by",
    "approved_on",
    *entity.SPEC_TAIL,
)
lot_row = entity.row_lookup(_SELECT, "bswap_pack_lots", "pack inventory lot", "bswap_lot_not_found")


def lot_grade(soh_bp: int, resistance_mohm_milli: int) -> str:
    """Premium/standard/off-spec from the measured lot evidence."""
    if soh_bp >= PREMIUM_BAND[0] and resistance_mohm_milli <= PREMIUM_BAND[1]:
        return "premium"
    if soh_bp >= STANDARD_BAND[0] and resistance_mohm_milli <= STANDARD_BAND[1]:
        return "standard"
    return "off_spec"


def derive_result(soh_bp: int, min_pack_health_bp: int) -> str:
    """Pass/fail against the station's health floor, exactly."""
    return "pass" if soh_bp >= min_pack_health_bp else "fail"


def drawn_packs(store: Store, lot_id: object) -> int:
    """Packs already handed over by live swap transactions."""
    row = entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS drawn" " FROM bswap_swaps WHERE lot_id = ? AND status <> 'void'",
            (lot_id,),
        )
    )
    return int(row["drawn"])


def present_lot(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    drawn = drawn_packs(store, row["id"])
    count = int(row["pack_count"])
    presented["drawn_packs"] = drawn
    presented["remaining_packs"] = count - drawn
    presented["drawn_bp"] = ratio_bp(drawn, count)
    presented["passed"] = row["result"] == "pass"
    return presented


get_lot = entity.derived_presenter(lot_row, present_lot)
list_lots = entity.presenting_lister(
    "list_lots",
    _SELECT,
    _SPEC,
    "bswap_pack_lots.received_on, bswap_pack_lots.code",
    (
        ("station_code", "bswap_stations.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "chemistry",
            "bswap_pack_lots.chemistry",
            validate.choice_filter(CHEMISTRIES, "chemistry"),
        ),
        ("grade", "bswap_pack_lots.grade", validate.choice_filter(GRADES, "grade")),
        ("result", "bswap_pack_lots.result", validate.choice_filter(RESULTS, "result")),
        ("status", "bswap_pack_lots.status", validate.choice_filter(LOT_STATUSES, "status")),
    ),
    get_lot,
)


def require_approved_lot(store: Store, code: str) -> Row:
    """Lot row for a swap; only approved lots hand over packs."""
    row = lot_row(store, code)
    if row["status"] != "approved":
        raise errors.ConflictError(
            f"pack inventory lot {code} is {row['status']}; a swap needs an approved lot",
            code="bswap_lot_not_approved",
        )
    return row


def add_lot(
    store: Store,
    actor: str,
    *,
    code: str,
    station_code: str,
    lot_ref: str,
    chemistry: str,
    received_on: str,
    pack_count: int,
    nominal_kwh_milli: int,
    soh_bp: int,
    resistance_mohm_milli: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    lot_ref = validate.require_code(lot_ref, "lot_ref")
    chemistry = validate.require_choice(chemistry, CHEMISTRIES, "chemistry")
    received = parse_day(received_on, "received_on").isoformat()
    require_range("pack_count", pack_count, 1, 512)
    require_range("nominal_kwh_milli", nominal_kwh_milli, 1_000, 1_000_000)
    require_range("soh_bp", soh_bp, 1, 10_000)
    require_range("resistance_mohm_milli", resistance_mohm_milli, 0, 1_000_000)
    note = validate.optional_text(note, "note")
    with store.transaction():
        station = stations.require_open_station(store, station_code)
        if received < str(station["commissioned_on"]):
            raise errors.ValidationError(
                f"received_on {received} precedes station"
                f" {station_code}'s commissioned_on {station['commissioned_on']}",
                code="bswap_lot_before_station",
            )
        if pack_count > int(station["pack_slots"]):
            raise errors.ValidationError(
                f"pack_count {pack_count} exceeds station {station_code}'s"
                f" pack_slots {station['pack_slots']}",
                code="bswap_lot_above_slots",
            )
        clash = store.fetch_one(
            "SELECT code FROM bswap_pack_lots WHERE station_id = ?"
            " AND lot_ref = ? AND status <> 'rejected'",
            (station["id"], lot_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"station {station_code} already has live lot {clash['code']} for {lot_ref}",
                code="bswap_lot_duplicate_ref",
            )
        grade = lot_grade(soh_bp, resistance_mohm_milli)
        return entity.create_row(
            store,
            actor,
            table="bswap_pack_lots",
            label="pack inventory lot",
            values={
                "code": code,
                "station_id": station["id"],
                "lot_ref": lot_ref,
                "chemistry": chemistry,
                "status": "received",
                "received_on": received,
                "pack_count": pack_count,
                "nominal_kwh_milli": nominal_kwh_milli,
                "soh_bp": soh_bp,
                "resistance_mohm_milli": resistance_mohm_milli,
                "grade": grade,
                "result": derive_result(soh_bp, int(station["min_pack_health_bp"])),
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "note": note,
            },
            audit_action="bswaplot.add",
            entity="bswap_pack_lot",
            detail=f"{station_code} {lot_ref} {grade}",
            present_row=lambda s, c: get_lot(s, c),
        )


def set_lot_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, LOT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = lot_row(store, code)
        entity.check_transition(
            "pack inventory lot", code, str(row["status"]), target, LOT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if day < str(row["received_on"]):
            raise errors.ValidationError(
                f"status change on {day} precedes received_on {row['received_on']}",
                code="bswap_lot_status_before_received",
            )
        entity.second_person(
            row, "created_by", actor, "pack inventory lot", code, "registered", "change it"
        )
        if target == "approved":
            if row["grade"] == "off_spec" or row["result"] != "pass":
                raise errors.ConflictError(
                    f"pack inventory lot {code} is {row['grade']} / {row['result']};"
                    " it may not be approved for swapping",
                    code="bswap_lot_not_approvable",
                )
            extra = {"approved_by": actor, "approved_on": day}
        if target == "depleted":
            remaining = int(row["pack_count"]) - drawn_packs(store, row["id"])
            if remaining > 0:
                raise errors.ConflictError(
                    f"pack inventory lot {code} still holds {remaining} packs;"
                    " it is not depleted",
                    code="bswap_lot_not_depleted",
                )
        if target == "rejected" and drawn_packs(store, row["id"]) > 0:
            raise errors.ConflictError(
                f"pack inventory lot {code} has already handed over a pack;"
                " it may not be rejected",
                code="bswap_lot_already_drawn",
            )
        entity.apply_status_change(
            store,
            actor,
            table="bswap_pack_lots",
            label="pack inventory lot",
            row=row,
            target=target,
            transitions=LOT_TRANSITIONS,
            audit_action="bswaplot.status",
            entity="bswap_pack_lot",
            extra=extra,
        )
        return get_lot(store, code)


def pass_share_bp(lots: list[Payload]) -> int | None:
    """Share of listed lots that passed, in bp."""
    passed = sum(1 for row in lots if row["result"] == "pass")
    return ratio_bp(passed, len(lots))
