"""Battery-swap stations, pack inventory lots and swaps.

The envelope gates: swap-mode bay and pack-slot caps,
turnaround floors, vehicle ready-charge and health floors,
one live station reference per network, second-person
approval, lot grade and result derived against the station's
promise, off-spec lots refused approval, and swaps deriving
charge gain, energy handed over and turnaround grade under
exact lot-remaining, lot-health and already-ready gates.
Safety checks and the station report live in
``test_bswap_reports``.
"""

from __future__ import annotations

from tests.conftest import Runner, err_status, ok

STATION = (
    "bswapstation add {code} --site {site} --network-ref {network}"
    " --station-ref {ref} --vehicle-kind {vehicle}"
    " --swap-mode {mode} --commissioned-on {commissioned}"
    " --bay-count {bays} --pack-slots {slots}"
    " --max-turnaround-seconds {turnaround}"
    " --min-ready-soc-bp {ready} --min-pack-health-bp {health}"
)
LOT = (
    "bswaplot add {code} --station {station} --lot-ref {ref}"
    " --chemistry {chemistry} --received-on {received}"
    " --pack-count {packs} --nominal-kwh-milli {nominal}"
    " --soh-bp {soh} --resistance-mohm-milli {resistance}"
)
SWAP = (
    "bswapswap add {code} --station {station} --lot {lot}"
    " --swap-ref {ref} --swapped-on {swapped}"
    " --duration-seconds {duration}"
    " --incoming-soc-bp {incoming} --outgoing-soc-bp {outgoing}"
    " --pack-soh-bp {soh}"
)


def _station_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "site": "SITE-01",
        "network": "N1",
        "ref": f"S-{code}",
        "vehicle": "passenger_car",
        "mode": "robotic",
        "commissioned": "2026-01-01",
        "bays": "4",
        "slots": "32",
        "turnaround": "300",
        "ready": "8500",
        "health": "8500",
    }
    fields.update(over)
    return fields


def add_station(run: Runner, code: str = "ST-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, STATION.format(**_station_fields(code, **over)))["bswap_station"]


def active_station(run: Runner, code: str = "ST-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_station(run, code, **over)
    return ok(run, f"bswapstation status {code} active --on 2026-01-02", actor="qa.lead")[
        "bswap_station"
    ]


def _lot_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "station": "ST-01",
        "ref": f"L-{code}",
        "chemistry": "lfp",
        "received": "2026-01-03",
        "packs": "10",
        "nominal": "75000",
        "soh": "9600",
        "resistance": "40000",
    }
    fields.update(over)
    return fields


def add_lot(run: Runner, code: str = "LOT-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, LOT.format(**_lot_fields(code, **over)))["bswap_pack_lot"]


def approved_lot(run: Runner, code: str = "LOT-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_lot(run, code, **over)
    return ok(run, f"bswaplot status {code} approved --on 2026-01-04", actor="qa.lead")[
        "bswap_pack_lot"
    ]


def _swap_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "station": "ST-01",
        "lot": "LOT-01",
        "ref": f"W-{code}",
        "swapped": "2026-01-10",
        "duration": "140",
        "incoming": "2000",
        "outgoing": "9200",
        "soh": "9500",
    }
    fields.update(over)
    return fields


def add_swap(run: Runner, code: str = "SW-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, SWAP.format(**_swap_fields(code, **over)))["bswap_swap"]


def test_station_envelope_caps_and_floors(seeded: Runner) -> None:
    station = add_station(seeded)
    assert station["status"] == "draft" and station["approved_by"] is None
    cases = [
        ({"bays": "9"}, "bswap_bays_above_mode"),
        ({"mode": "manual_assist", "bays": "3", "slots": "16"}, "bswap_bays_above_mode"),
        ({"slots": "65"}, "bswap_slots_above_mode"),
        ({"bays": "4", "slots": "3"}, "bswap_slots_below_bays"),
        ({"turnaround": "119"}, "bswap_turnaround_below_mode"),
        (
            {"mode": "manual_assist", "bays": "2", "slots": "16", "turnaround": "599"},
            "bswap_turnaround_below_mode",
        ),
        ({"ready": "7999"}, "bswap_ready_soc_floor_too_low"),
        ({"vehicle": "truck", "ready": "8999", "health": "8500"}, "bswap_ready_soc_floor_too_low"),
        ({"health": "7999"}, "bswap_health_floor_too_low"),
        ({"vehicle": "van", "ready": "8500", "health": "8199"}, "bswap_health_floor_too_low"),
        ({"bays": "0"}, "bswap_bay_count_out_of_range"),
        ({"ready": "10001"}, "bswap_min_ready_soc_bp_out_of_range"),
    ]
    for index, (over, code) in enumerate(cases):
        status, error = err_status(
            seeded, STATION.format(**_station_fields(f"ST-X{index}", **over))
        )
        assert status == 2 and error == code, over
    # One live station reference per network per site.
    status, error = err_status(seeded, STATION.format(**_station_fields("ST-02", ref="S-ST-01")))
    assert status == 1 and error == "bswap_station_duplicate_ref"


def test_station_approval_and_retirement_second_person(seeded: Runner) -> None:
    add_station(seeded)
    # The registrar may not approve their own station.
    status, _ = err_status(seeded, "bswapstation status ST-01 active --on 2026-01-02")
    assert status == 1
    active = ok(seeded, "bswapstation status ST-01 active --on 2026-01-02", actor="qa.lead")[
        "bswap_station"
    ]
    assert active["approved_by"] == "qa.lead" and active["status"] == "active"
    approved_lot(seeded)
    # An approved lot blocks retirement.
    status, error = err_status(
        seeded, "bswapstation status ST-01 retired --on 2026-02-01", actor="qa.lead"
    )
    assert status == 1 and error == "bswap_station_lots_approved"
    ok(seeded, "bswaplot status LOT-01 rejected --on 2026-02-01", actor="qa.lead")
    retired = ok(seeded, "bswapstation status ST-01 retired --on 2026-02-02", actor="qa.lead")[
        "bswap_station"
    ]
    assert retired["status"] == "retired" and retired["retired_by"] == "qa.lead"
    # Retired stations take no child records.
    status, error = err_status(seeded, LOT.format(**_lot_fields("LOT-02")))
    assert status == 1 and error == "bswap_station_retired"


def test_lot_grade_result_and_approval_gates(seeded: Runner) -> None:
    active_station(seeded)
    premium = add_lot(seeded)
    assert premium["grade"] == "premium" and premium["result"] == "pass"
    assert premium["remaining_packs"] == 10 and premium["drawn_bp"] == 0
    standard = add_lot(seeded, "LOT-02", soh="8800", resistance="100000")
    assert standard["grade"] == "standard" and standard["result"] == "pass"
    off_spec = add_lot(seeded, "LOT-03", soh="8799", resistance="40000")
    assert off_spec["grade"] == "off_spec"
    # Health below the station floor fails even at premium resistance.
    failed = add_lot(seeded, "LOT-04", soh="8499", resistance="10000")
    assert failed["result"] == "fail" and failed["passed"] is False
    for code in ("LOT-03", "LOT-04"):
        status, error = err_status(
            seeded, f"bswaplot status {code} approved --on 2026-01-04", actor="qa.lead"
        )
        assert status == 1 and error == "bswap_lot_not_approvable"
    # Approval is second-person.
    status, _ = err_status(seeded, "bswaplot status LOT-01 approved --on 2026-01-04")
    assert status == 1
    # A lot may not exceed the rack, predate the station, or repeat a ref.
    for over, want, code in [
        ({"packs": "33"}, 2, "bswap_lot_above_slots"),
        ({"received": "2025-12-31"}, 2, "bswap_lot_before_station"),
        ({"ref": "L-LOT-01"}, 1, "bswap_lot_duplicate_ref"),
        ({"soh": "0"}, 2, "bswap_soh_bp_out_of_range"),
    ]:
        status, error = err_status(seeded, LOT.format(**_lot_fields("LOT-X", **over)))
        assert status == want and error == code, over
    listed = ok(seeded, "bswaplot list --grade premium")["bswap_pack_lots"]
    assert [row["code"] for row in listed] == ["LOT-01"]


def test_swap_derived_figures_and_gates(seeded: Runner) -> None:
    active_station(seeded)
    approved_lot(seeded)
    swap = add_swap(seeded)
    assert swap["soc_gain_bp"] == 7200
    assert swap["energy_kwh_milli"] == 54000
    assert swap["turnaround_grade"] == "A" and swap["result"] == "pass"
    assert swap["lot_grade"] == "premium" and swap["passed"] is True
    lot = ok(seeded, "bswaplot show LOT-01")["bswap_pack_lot"]
    assert lot["drawn_packs"] == 1 and lot["remaining_packs"] == 9
    # Grade boundaries against the 300s promise: B at 225, C at 300, D past.
    assert add_swap(seeded, "SW-02", duration="225")["turnaround_grade"] == "B"
    assert add_swap(seeded, "SW-03", duration="300")["turnaround_grade"] == "C"
    slow = add_swap(seeded, "SW-04", duration="301")
    assert slow["turnaround_grade"] == "D" and slow["result"] == "fail"
    # Short charge and weak pack each fail the result, exactly at floors pass.
    assert add_swap(seeded, "SW-05", outgoing="8499")["result"] == "fail"
    assert add_swap(seeded, "SW-06", outgoing="8500", soh="8500")["result"] == "pass"
    cases = [
        ({"outgoing": "2000"}, 2, "bswap_swap_no_gain"),
        ({"incoming": "8500", "outgoing": "9200"}, 2, "bswap_swap_already_ready"),
        ({"soh": "9601"}, 2, "bswap_swap_soh_above_lot"),
        ({"swapped": "2026-01-02"}, 2, "bswap_swap_before_lot"),
        ({"ref": "W-SW-01"}, 1, "bswap_swap_duplicate_ref"),
        ({"duration": "0"}, 2, "bswap_duration_seconds_out_of_range"),
    ]
    for over, want, code in cases:
        status, error = err_status(seeded, SWAP.format(**_swap_fields("SW-X", **over)))
        assert status == want and error == code, over
    # Verification is second-person; a verified swap is the record.
    status, _ = err_status(seeded, "bswapswap status SW-01 verified --on 2026-01-11")
    assert status == 1
    verified = ok(seeded, "bswapswap status SW-01 verified --on 2026-01-11", actor="qa.lead")[
        "bswap_swap"
    ]
    assert verified["verified_by"] == "qa.lead"
    status, _ = err_status(seeded, "bswapswap status SW-01 void --on 2026-01-12", actor="qa.lead")
    assert status == 1


def test_swap_needs_active_station_approved_lot_and_packs(seeded: Runner) -> None:
    add_station(seeded)
    add_lot(seeded, packs="1")
    # Draft station, unapproved lot: the station gate fires first.
    status, error = err_status(seeded, SWAP.format(**_swap_fields("SW-01")))
    assert status == 1 and error == "bswap_station_not_active"
    ok(seeded, "bswapstation status ST-01 active --on 2026-01-02", actor="qa.lead")
    status, error = err_status(seeded, SWAP.format(**_swap_fields("SW-01")))
    assert status == 1 and error == "bswap_lot_not_approved"
    ok(seeded, "bswaplot status LOT-01 approved --on 2026-01-04", actor="qa.lead")
    add_swap(seeded)
    # The single pack is gone; the same pack is never handed over twice.
    status, error = err_status(seeded, SWAP.format(**_swap_fields("SW-02")))
    assert status == 1 and error == "bswap_swap_lot_empty"
    # Now the lot may be depleted, second-person.
    depleted = ok(seeded, "bswaplot status LOT-01 depleted --on 2026-01-12", actor="qa.lead")[
        "bswap_pack_lot"
    ]
    assert depleted["status"] == "depleted" and depleted["remaining_packs"] == 0


def test_station_typed_errors(seeded: Runner) -> None:
    status, _ = err_status(
        seeded, STATION.format(**_station_fields("ST-01", commissioned="2026-13-01"))
    )
    assert status == 2
    status, code = err_status(seeded, "bswapstation show ST-99")
    assert status == 1 and code == "bswap_station_not_found"
