"""Hydrogen capacity bookings, nominations, leaks and reports."""

from __future__ import annotations

from solvara.schema import SCHEMA_VERSION
from tests.conftest import (
    Runner,
    assert_cli_surface,
    err,
    err_status,
    h2n_active_cavern,
    h2n_active_pipeline,
    h2n_active_segment,
    h2n_add_booking,
    h2n_fill_cavern,
    ok,
)


def _active_booking(seeded: Runner, code: str = "BK-01", **over: str) -> dict:  # type: ignore[type-arg]
    h2n_add_booking(seeded, code, **over)
    return ok(seeded, f"h2booking status {code} active")["h2n_booking"]


def test_booking_value_and_firm_cap(seeded: Runner) -> None:
    h2n_active_pipeline(seeded)
    booking = _active_booking(seeded)
    assert booking["days"] == 365
    assert booking["contract_grams"] == 21_900_000_000
    assert booking["value_cents"] == 43_800_000
    assert booking["capacity_share_bp"] == 6000
    # Overlapping firm capacity may not oversell the pipeline cap.
    h2n_add_booking(
        seeded, "BK-02", **{"--shipper": "ShipperTwo", "--capacity-kg-per-day": "50000"}
    )
    assert err_status(seeded, "h2booking status BK-02 active")[1] == "firm_capacity_oversold"
    # Interruptible capacity may oversell, but never exceed the cap singly.
    _active_booking(
        seeded,
        "BK-03",
        **{
            "--shipper": "ShipperThree",
            "--kind": "interruptible",
            "--capacity-kg-per-day": "90000",
        },
    )
    assert (
        err(
            seeded,
            "h2booking add BK-04 --pipeline PIPE-01 --shipper Huge --kind firm"
            " --capacity-kg-per-day 200000 --starts-on 2026-02-01"
            " --ends-on 2027-02-01 --tariff-usd-per-tonne 20",
        )
        == "booking_exceeds_pipeline_flow"
    )
    assert (
        err(
            seeded,
            "h2booking add BK-04 --pipeline PIPE-01 --shipper Backwards"
            " --kind firm --capacity-kg-per-day 1000 --starts-on 2027-02-01"
            " --ends-on 2026-02-01 --tariff-usd-per-tonne 20",
        )
        == "booking_period_inverted"
    )
    pipeline = ok(seeded, "h2pipeline show PIPE-01")["h2n_pipeline"]
    assert pipeline["firm_booked_grams_per_day"] == 60_000_000
    assert pipeline["firm_booked_bp"] == 6000
    listed = ok(seeded, "h2booking list --kind firm --status active")["h2n_bookings"]
    assert [b["code"] for b in listed] == ["BK-01"]


def test_nomination_lifecycle_and_day_caps(seeded: Runner) -> None:
    h2n_active_pipeline(seeded)
    h2n_add_booking(seeded)
    # Nominations draft against a draft booking but submit only when active.
    ok(
        seeded,
        "h2nomination add NOM-01 --booking BK-01 --gas-day 2026-02-10"
        " --quantity-kg 50000 --entry-point Alpha --exit-point Beta",
    )
    assert err_status(seeded, "h2nomination status NOM-01 submitted")[1] == "booking_not_active"
    ok(seeded, "h2booking status BK-01 active")
    ok(seeded, "h2nomination status NOM-01 submitted")
    # Decision is second-person and not after the gas day.
    assert (
        err_status(seeded, "h2nomination status NOM-01 confirmed --on 2026-02-09")[1]
        == "segregation_of_duties"
    )
    assert (
        err_status(seeded, "h2nomination status NOM-01 confirmed --on 2026-02-11", actor="qa.lead")[
            1
        ]
        == "nomination_decided_late"
    )
    confirmed = ok(seeded, "h2nomination status NOM-01 confirmed --on 2026-02-09", actor="qa.lead")[
        "h2n_nomination"
    ]
    assert confirmed["booking_capacity_bp"] == 8333
    # A second nomination would breach the booking's day capacity.
    ok(
        seeded,
        "h2nomination add NOM-02 --booking BK-01 --gas-day 2026-02-10"
        " --quantity-kg 20000 --entry-point Alpha --exit-point Beta",
    )
    ok(seeded, "h2nomination status NOM-02 submitted")
    assert (
        err_status(seeded, "h2nomination status NOM-02 confirmed --on 2026-02-09", actor="qa.lead")[
            1
        ]
        == "nomination_exceeds_booking_day"
    )
    rejected = ok(seeded, "h2nomination status NOM-02 rejected --on 2026-02-09", actor="qa.lead")[
        "h2n_nomination"
    ]
    assert rejected["decided_by"] == "qa.lead"
    # Outside the booking period, above capacity, same points: refused.
    assert (
        err(
            seeded,
            "h2nomination add NOM-03 --booking BK-01 --gas-day 2027-02-01"
            " --quantity-kg 1000 --entry-point Alpha --exit-point Beta",
        )
        == "nomination_outside_booking"
    )
    assert (
        err(
            seeded,
            "h2nomination add NOM-03 --booking BK-01 --gas-day 2026-02-10"
            " --quantity-kg 70000 --entry-point Alpha --exit-point Beta",
        )
        == "nomination_exceeds_booking"
    )
    assert (
        err(
            seeded,
            "h2nomination add NOM-03 --booking BK-01 --gas-day 2026-02-10"
            " --quantity-kg 1000 --entry-point Alpha --exit-point Alpha",
        )
        == "nomination_points_same"
    )
    booking = ok(seeded, "h2booking show BK-01")["h2n_booking"]
    assert booking["confirmed_grams"] == 50_000_000
    assert booking["confirmed_nominations"] == 1
    # Cancelling a confirmed nomination frees the day again.
    ok(seeded, "h2nomination status NOM-01 cancelled")
    booking = ok(seeded, "h2booking show BK-01")["h2n_booking"]
    assert booking["confirmed_grams"] == 0


def test_nomination_pipeline_day_cap(seeded: Runner) -> None:
    h2n_active_pipeline(seeded)
    _active_booking(seeded)
    _active_booking(
        seeded,
        "BK-02",
        **{
            "--shipper": "ShipperTwo",
            "--kind": "interruptible",
            "--capacity-kg-per-day": "90000",
        },
    )
    for code, booking, kg in (("NOM-01", "BK-01", "60000"), ("NOM-02", "BK-02", "50000")):
        ok(
            seeded,
            f"h2nomination add {code} --booking {booking} --gas-day 2026-02-10"
            f" --quantity-kg {kg} --entry-point Alpha --exit-point Beta",
        )
        ok(seeded, f"h2nomination status {code} submitted")
    ok(seeded, "h2nomination status NOM-01 confirmed --on 2026-02-09", actor="qa.lead")
    # 60 t + 50 t confirmed would exceed the 100 t/day pipeline cap.
    assert (
        err_status(seeded, "h2nomination status NOM-02 confirmed --on 2026-02-09", actor="qa.lead")[
            1
        ]
        == "nomination_exceeds_pipeline_day"
    )


def test_leaks_segment_and_cavern(seeded: Runner) -> None:
    h2n_active_pipeline(seeded)
    h2n_active_segment(seeded)
    h2n_active_cavern(seeded)
    h2n_fill_cavern(seeded)
    # Exactly one target.
    assert (
        err(
            seeded,
            "h2leak add LEAK-00 --segment SEG-01 --cavern CAV-01 --source joint"
            " --detected-on 2026-02-01 --estimated-kg 100 --severity minor",
        )
        == "leak_target_ambiguous"
    )
    assert (
        err(
            seeded,
            "h2leak add LEAK-00 --source joint --detected-on 2026-02-01"
            " --estimated-kg 100 --severity minor",
        )
        == "leak_target_ambiguous"
    )
    # Segment leak estimate is bounded by linepack capacity.
    assert (
        err(
            seeded,
            "h2leak add LEAK-00 --segment SEG-01 --source joint"
            " --detected-on 2026-02-01 --estimated-kg 600000 --severity major",
        )
        == "leakage_exceeds_linepack"
    )
    leak = ok(
        seeded,
        "h2leak add LEAK-01 --segment SEG-01 --source corrosion"
        " --detected-on 2026-02-01 --estimated-kg 5000 --severity major",
    )["h2n_leak"]
    assert leak["open"] is True and leak["cavern"] is None
    assert err_status(seeded, "h2segment status SEG-01 retired")[1] == "segment_leaks_open"
    # Cavern leak estimate is bounded by inventory and subtracts from it.
    assert (
        err(
            seeded,
            "h2leak add LEAK-02 --cavern CAV-01 --source wellhead"
            " --detected-on 2026-02-01 --estimated-kg 300000 --severity critical",
        )
        == "leakage_exceeds_inventory"
    )
    ok(
        seeded,
        "h2leak add LEAK-02 --cavern CAV-01 --source wellhead"
        " --detected-on 2026-02-01 --estimated-kg 10000 --severity minor",
    )
    cavern = ok(seeded, "h2cavern show CAV-01")["h2n_cavern"]
    assert cavern["inventory_grams"] == 240_000_000
    assert cavern["open_leaks"] == 1
    # Lifecycle: contained, remediated, closed second-person.
    assert (
        err_status(seeded, "h2leak status LEAK-01 closed --on 2026-02-02", actor="qa.lead")[1]
        == "bad_transition"
    )
    assert (
        err_status(seeded, "h2leak status LEAK-01 contained --on 2026-01-31")[1]
        == "leak_status_before_detected"
    )
    ok(seeded, "h2leak status LEAK-01 investigating --on 2026-02-01")
    ok(seeded, "h2leak status LEAK-01 contained --on 2026-02-02")
    ok(seeded, "h2leak status LEAK-01 remediated --on 2026-02-05")
    assert err_status(seeded, "h2leak status LEAK-01 closed --on 2026-02-06")[1] == (
        "segregation_of_duties"
    )
    closed = ok(seeded, "h2leak status LEAK-01 closed --on 2026-02-06", actor="qa.lead")["h2n_leak"]
    assert closed["open"] is False and closed["contained_on"] == "2026-02-02"
    listed = ok(seeded, "h2leak list --severity major")["h2n_leaks"]
    assert [leak["code"] for leak in listed] == ["LEAK-01"]


def test_reports_exit_one_on_concern(seeded: Runner) -> None:
    h2n_active_pipeline(seeded)
    h2n_active_segment(seeded)
    h2n_active_cavern(seeded)
    # Clean pipeline report exits 0; cavern below cushion exits 1.
    status, payload, _ = seeded("h2pipeline", "report", "--as-of", "2026-02-01")
    assert status == 0 and payload["h2n_pipeline_report"]["has_pipeline_concern"] is False
    status, payload, _ = seeded("h2cavern", "report", "--as-of", "2026-02-01")
    assert status == 1 and payload["h2n_cavern_report"]["below_cushion_count"] == 1
    # Off-spec purity, out-of-band linepack and a serious leak flag it.
    ok(
        seeded,
        "h2purity add PUR-01 --pipeline PIPE-01 --sampled-on 2026-02-01"
        " --purity-percent 98 --oxygen-ppm 50 --water-ppm 10",
    )
    ok(seeded, "h2purity status PUR-01 verified --on 2026-02-01", actor="qa.lead")
    ok(
        seeded,
        "h2linepack add LP-01 --pipeline PIPE-01 --recorded-on 2026-02-01"
        " --quantity-kg 50000 --avg-pressure-bar 45 --temperature-c 10",
    )
    ok(seeded, "h2linepack status LP-01 verified --on 2026-02-01", actor="qa.lead")
    ok(
        seeded,
        "h2leak add LEAK-01 --segment SEG-01 --source joint"
        " --detected-on 2026-02-01 --estimated-kg 1000 --severity critical",
    )
    status, payload, _ = seeded("h2pipeline", "report", "--as-of", "2026-02-02")
    report = payload["h2n_pipeline_report"]
    assert status == 1 and report["has_pipeline_concern"] is True
    assert report["off_spec_count"] == 1
    assert report["linepack_out_of_band_count"] == 1
    assert report["serious_leaks"] == 1
    # Capacity report: expiring booking with an open nomination flags.
    _active_booking(seeded, **{"--ends-on": "2026-03-01"})
    ok(
        seeded,
        "h2nomination add NOM-01 --booking BK-01 --gas-day 2026-02-20"
        " --quantity-kg 1000 --entry-point Alpha --exit-point Beta",
    )
    status, payload, _ = seeded("h2booking", "report", "--as-of", "2026-02-15")
    report = payload["h2n_capacity_report"]
    assert status == 1 and report["has_capacity_concern"] is True
    assert report["expiring_within_30d_count"] == 1
    assert report["open_nominations"] == 1
    status, payload, _ = seeded("h2booking", "report", "--as-of", "2026-01-15")
    assert status == 0


def test_schema_version_and_cli_surface(seeded: Runner) -> None:
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    status, payload, _ = seeded("status")
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    assert SCHEMA_VERSION == 104
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 104
    groups = (
        "h2pipeline",
        "h2segment",
        "h2compressor",
        "h2cavern",
        "h2cavernmove",
        "h2linepack",
        "h2purity",
        "h2booking",
        "h2nomination",
        "h2leak",
    )
    mutating = {f"{group} {leaf}" for group in groups for leaf in ("add", "status")}
    reads = {f"{group} {leaf}" for group in groups for leaf in ("list", "show")}
    reads |= {"h2pipeline report", "h2cavern report", "h2booking report"}
    assert_cli_surface(mutating, reads)
