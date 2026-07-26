"""Swap transactions: one vehicle turnaround at one station.

A swap is one exchange at one active station drawing one pack
from one approved lot allocated to that station. The lot must
still hold a pack (derived from earlier live swaps, so the
same pack is never handed to two vehicles), the installed
pack may not claim better health than its lot measured, and a
vehicle already at the ready charge is not swapped at all --
each compared exactly, so a swap a hair over a limit fails
the gate even when a rounded figure would read as meeting it.
Charge gain is outgoing minus incoming state of charge; the
energy handed over is that gain against the lot's nominal
pack capacity, and the A/B/C/D turnaround grade is derived
from duration against the station's ceiling, never typed.
The pass/fail result is derived against the station's
promises -- turnaround ceiling, ready-charge floor and pack
health floor. One live swap reference per station.
Verification is second-person; a recorded swap may be voided,
a verified one is the record.
"""

from __future__ import annotations

from solvara import bswap_lots as lots
from solvara import bswap_stations as stations
from solvara import entity, errors, validate
from solvara.bswap_stations import require_range
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import half_up_div, ratio_bp

SWAP_STATUSES = ("recorded", "verified", "void")
SWAP_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
RESULTS = ("pass", "fail")
TURNAROUND_GRADES = ("A", "B", "C", "D")
# Turnaround grade ceilings as a share of the station promise,
# bp, inclusive: A is half the promised time or better, D is
# past the promise altogether.
GRADE_CEILINGS_BP = (("A", 5_000), ("B", 7_500), ("C", 10_000))

_SELECT = (
    "SELECT bswap_swaps.*, bswap_stations.code AS station_code,"
    " bswap_pack_lots.code AS lot_code,"
    " bswap_pack_lots.grade AS lot_grade,"
    " sites.code AS site_code"
    " FROM bswap_swaps"
    " JOIN bswap_stations ON bswap_stations.id = bswap_swaps.station_id"
    " JOIN bswap_pack_lots ON bswap_pack_lots.id = bswap_swaps.lot_id"
    " JOIN sites ON sites.id = bswap_stations.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("station", "station_code"),
    ("lot", "lot_code"),
    ("site", "site_code"),
    "swap_ref",
    "status",
    "swapped_on",
    "duration_seconds",
    "incoming_soc_bp",
    "outgoing_soc_bp",
    "pack_soh_bp",
    "soc_gain_bp",
    "energy_kwh_milli",
    "turnaround_grade",
    "lot_grade",
    "result",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
swap_row = entity.row_lookup(_SELECT, "bswap_swaps", "swap transaction", "bswap_swap_not_found")


def soc_gain_bp(incoming_soc_bp: int, outgoing_soc_bp: int) -> int:
    """Charge handed over: outgoing minus incoming, in bp."""
    return outgoing_soc_bp - incoming_soc_bp


def energy_kwh_milli(nominal_kwh_milli: int, gain_bp: int) -> int:
    """Energy handed over against nominal pack capacity."""
    return half_up_div(nominal_kwh_milli * gain_bp, 10_000)


def turnaround_grade(duration_seconds: int, max_turnaround_seconds: int) -> str:
    """A/B/C/D from duration against the promise, compared on
    the exact ratio so rounding cannot manufacture a grade."""
    for grade, ceiling_bp in GRADE_CEILINGS_BP:
        if duration_seconds * 10_000 <= max_turnaround_seconds * ceiling_bp:
            return grade
    return "D"


def derive_result(
    duration_seconds: int,
    outgoing_soc_bp: int,
    pack_soh_bp: int,
    max_turnaround_seconds: int,
    min_ready_soc_bp: int,
    min_pack_health_bp: int,
) -> str:
    """Pass only inside all three station promises, exactly."""
    return (
        "pass"
        if duration_seconds <= max_turnaround_seconds
        and outgoing_soc_bp >= min_ready_soc_bp
        and pack_soh_bp >= min_pack_health_bp
        else "fail"
    )


def present_swap(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["passed"] = row["result"] == "pass"
    return presented


get_swap = entity.derived_presenter(swap_row, present_swap)
list_swaps = entity.presenting_lister(
    "list_swaps",
    _SELECT,
    _SPEC,
    "bswap_swaps.swapped_on, bswap_swaps.code",
    (
        ("station_code", "bswap_stations.code", validate.optional_code),
        ("lot_code", "bswap_pack_lots.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "turnaround_grade",
            "bswap_swaps.turnaround_grade",
            validate.choice_filter(TURNAROUND_GRADES, "turnaround_grade"),
        ),
        ("result", "bswap_swaps.result", validate.choice_filter(RESULTS, "result")),
        ("status", "bswap_swaps.status", validate.choice_filter(SWAP_STATUSES, "status")),
    ),
    get_swap,
)


def add_swap(
    store: Store,
    actor: str,
    *,
    code: str,
    station_code: str,
    lot_code: str,
    swap_ref: str,
    swapped_on: str,
    duration_seconds: int,
    incoming_soc_bp: int,
    outgoing_soc_bp: int,
    pack_soh_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    swap_ref = validate.require_code(swap_ref, "swap_ref")
    swapped = parse_day(swapped_on, "swapped_on").isoformat()
    require_range("duration_seconds", duration_seconds, 1, 7_200)
    require_range("incoming_soc_bp", incoming_soc_bp, 0, 10_000)
    require_range("outgoing_soc_bp", outgoing_soc_bp, 0, 10_000)
    require_range("pack_soh_bp", pack_soh_bp, 1, 10_000)
    if outgoing_soc_bp <= incoming_soc_bp:
        raise errors.ValidationError(
            "outgoing_soc_bp does not exceed incoming_soc_bp;"
            " the vehicle would leave no better charged than it came",
            code="bswap_swap_no_gain",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        station = stations.require_active_station(store, station_code)
        lot = lots.require_approved_lot(store, lot_code)
        if int(lot["station_id"]) != int(station["id"]):
            raise errors.ValidationError(
                f"pack lot {lot_code} is not allocated to station {station_code}",
                code="bswap_swap_lot_station_mismatch",
            )
        if swapped < str(station["commissioned_on"]):
            raise errors.ValidationError(
                f"swapped_on {swapped} precedes station {station_code}'s"
                f" commissioned_on {station['commissioned_on']}",
                code="bswap_swap_before_station",
            )
        if swapped < str(lot["received_on"]):
            raise errors.ValidationError(
                f"swapped_on {swapped} precedes lot {lot_code}'s"
                f" received_on {lot['received_on']}",
                code="bswap_swap_before_lot",
            )
        if incoming_soc_bp >= int(station["min_ready_soc_bp"]):
            raise errors.ValidationError(
                f"incoming_soc_bp {incoming_soc_bp} already meets station"
                f" {station_code}'s ready floor {station['min_ready_soc_bp']};"
                " the vehicle needs no swap",
                code="bswap_swap_already_ready",
            )
        if pack_soh_bp > int(lot["soh_bp"]):
            raise errors.ValidationError(
                f"pack_soh_bp {pack_soh_bp} exceeds lot {lot_code}'s"
                f" measured soh_bp {lot['soh_bp']}",
                code="bswap_swap_soh_above_lot",
            )
        remaining = int(lot["pack_count"]) - lots.drawn_packs(store, lot["id"])
        if remaining <= 0:
            raise errors.ConflictError(
                f"pack lot {lot_code} holds no packs; the rack is empty",
                code="bswap_swap_lot_empty",
            )
        clash = store.fetch_one(
            "SELECT code FROM bswap_swaps WHERE station_id = ?"
            " AND swap_ref = ? AND status <> 'void'",
            (station["id"], swap_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"station {station_code} already has live swap {clash['code']}" f" for {swap_ref}",
                code="bswap_swap_duplicate_ref",
            )
        gain = soc_gain_bp(incoming_soc_bp, outgoing_soc_bp)
        grade = turnaround_grade(duration_seconds, int(station["max_turnaround_seconds"]))
        return entity.create_row(
            store,
            actor,
            table="bswap_swaps",
            label="swap transaction",
            values={
                "code": code,
                "station_id": station["id"],
                "lot_id": lot["id"],
                "swap_ref": swap_ref,
                "status": "recorded",
                "swapped_on": swapped,
                "duration_seconds": duration_seconds,
                "incoming_soc_bp": incoming_soc_bp,
                "outgoing_soc_bp": outgoing_soc_bp,
                "pack_soh_bp": pack_soh_bp,
                "soc_gain_bp": gain,
                "energy_kwh_milli": energy_kwh_milli(int(lot["nominal_kwh_milli"]), gain),
                "turnaround_grade": grade,
                "result": derive_result(
                    duration_seconds,
                    outgoing_soc_bp,
                    pack_soh_bp,
                    int(station["max_turnaround_seconds"]),
                    int(station["min_ready_soc_bp"]),
                    int(station["min_pack_health_bp"]),
                ),
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="bswapswap.add",
            entity="bswap_swap",
            detail=f"{station_code} {swap_ref} grade {grade}",
            present_row=lambda s, c: get_swap(s, c),
        )


def set_swap_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, SWAP_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = swap_row(store, code)
        entity.check_transition(
            "swap transaction", code, str(row["status"]), target, SWAP_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row, "created_by", actor, "swap transaction", code, "recorded", "verify it"
            )
            if day < str(row["swapped_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes swapped_on {row['swapped_on']}",
                    code="bswap_swap_verified_before_swap",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="bswap_swaps",
            label="swap transaction",
            row=row,
            target=target,
            transitions=SWAP_TRANSITIONS,
            audit_action="bswapswap.status",
            entity="bswap_swap",
            extra=extra,
        )
        return get_swap(store, code)


def pass_share_bp(swaps: list[Payload]) -> int | None:
    """Share of listed swaps that met every promise, in bp."""
    passed = sum(1 for row in swaps if row["result"] == "pass")
    return ratio_bp(passed, len(swaps))
