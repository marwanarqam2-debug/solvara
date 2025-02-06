"""Dynamic rating derivation and capacity booking ceilings."""

from __future__ import annotations

from solvara.dlr_assessments import derive_rating
from tests.conftest import Runner, err, ok
from tests.test_dlr_lines import active_line

ASSESS = (
    "dlrassess add {code} --line LINE-01 --assessed-on {on}"
    " --ambient-temp-c {ambient} --wind-speed-m-s {wind}"
    " --solar-w-m2 {solar} --conductor-temp-c {conductor}"
)
BOOK = (
    "dlrbook add {code} --line LINE-01 --counterparty {party}"
    " --starts-on {starts} --ends-on {ends} --capacity-kw {capacity}"
    " --price-per-kw-usd 2.50"
)
COOL = dict(ambient="10.0", wind="8.0", solar="200", conductor="60.0")
HOT = dict(ambient="40.0", wind="0.5", solar="1000", conductor="90.0")


def assess(run: Runner, code: str = "ASM-01", on: str = "2027-01-10", **weather: str):
    fields = {**COOL, **weather}
    return ok(run, ASSESS.format(code=code, on=on, **fields))["dlr_assessment"]


def verified_assessment(run: Runner, code: str = "ASM-01", **weather: str):
    assess(run, code=code, **weather)
    return ok(run, f"dlrassess status {code} verified --on 2027-01-11", actor="grid.lead")[
        "dlr_assessment"
    ]


def book(
    run: Runner,
    code: str = "BKG-01",
    party: str = "TraderCo",
    starts: str = "2027-02-01",
    ends: str = "2027-03-01",
    capacity: str = "150000",
):
    return ok(
        run,
        BOOK.format(code=code, party=party, starts=starts, ends=ends, capacity=capacity),
    )["dlr_booking"]


def test_derive_rating_weather_cases() -> None:
    base = dict(
        static_rating_w=200_000_000,
        emergency_rating_w=260_000_000,
        max_conductor_temp_tenths=1000,
    )
    # Cool and windy: +24% wind, +6% cold air, -4% solar = 126%.
    rating, limiting = derive_rating(
        **base,
        ambient_temp_tenths=100,
        wind_speed_tenths=80,
        solar_w_m2=200,
        conductor_temp_tenths=600,
    )
    assert (rating, limiting) == (252_000_000, "wind_cooling")
    # Hot, still and sunny: solar gain is the binding penalty.
    rating, limiting = derive_rating(
        **base,
        ambient_temp_tenths=400,
        wind_speed_tenths=5,
        solar_w_m2=1000,
        conductor_temp_tenths=900,
    )
    assert (rating, limiting) == (139_000_000, "solar_heating")
    # Cold gale would exceed the emergency rating: capped there.
    rating, limiting = derive_rating(
        **base,
        ambient_temp_tenths=0,
        wind_speed_tenths=150,
        solar_w_m2=0,
        conductor_temp_tenths=500,
    )
    assert (rating, limiting) == (260_000_000, "emergency_cap")
    # Extreme heat with an overheated conductor floors at half static.
    rating, limiting = derive_rating(
        **base,
        ambient_temp_tenths=600,
        wind_speed_tenths=0,
        solar_w_m2=1500,
        conductor_temp_tenths=1300,
    )
    assert (rating, limiting) == (100_000_000, "static_floor")
    # Conductor past its limit derates even in mild weather.
    rating, limiting = derive_rating(
        **base,
        ambient_temp_tenths=250,
        wind_speed_tenths=50,
        solar_w_m2=0,
        conductor_temp_tenths=1100,
    )
    assert (rating, limiting) == (210_000_000, "conductor_limit")


def test_assessment_lifecycle(seeded: Runner) -> None:
    active_line(seeded)
    row = assess(seeded)
    assert row["dynamic_rating_w"] == 252_000_000 and row["uplift_bp"] == 2600
    assert row["limiting_factor"] == "wind_cooling"
    assert row["conductor_overtemp"] is False
    # Recorder cannot verify; verification cannot predate assessment.
    assert err(seeded, "dlrassess status ASM-01 verified --on 2027-01-11") == (
        "segregation_of_duties"
    )
    assert (
        err(seeded, "dlrassess status ASM-01 verified --on 2027-01-01", actor="grid.lead")
        == "dlr_verified_before_assessment"
    )
    verified = ok(seeded, "dlrassess status ASM-01 verified --on 2027-01-11", actor="grid.lead")[
        "dlr_assessment"
    ]
    assert verified["status"] == "verified" and verified["verified_by"] == "grid.lead"
    # Out-of-range weather and a suspended line are refused.
    assert (
        err(seeded, ASSESS.format(code="ASM-02", on="2027-01-12", **{**COOL, "solar": "2000"}))
        == "dlr_assessment_out_of_range"
    )
    ok(seeded, "dlrline status LINE-01 suspended")
    assert err(seeded, ASSESS.format(code="ASM-02", on="2027-01-12", **COOL)) == (
        "dlr_line_not_active"
    )
    listed = ok(seeded, "dlrassess list --line LINE-01 --status verified")
    assert [r["code"] for r in listed["dlr_assessments"]] == ["ASM-01"]


def test_booking_ceiling_follows_verified_rating(seeded: Runner) -> None:
    active_line(seeded)
    first = book(seeded)
    assert first["amount_cents"] == 37_500_000  # 150000 kW at $2.50/kW
    # Drafting above the emergency rating is refused outright.
    assert err(
        seeded,
        BOOK.format(
            code="BKG-09",
            party="TraderCo",
            starts="2027-02-01",
            ends="2027-03-01",
            capacity="300000",
        ),
    ) == ("dlr_booking_above_emergency")
    # Confirmer must be a second person, on/after the window start.
    assert err(seeded, "dlrbook status BKG-01 confirmed --on 2027-02-01") == (
        "segregation_of_duties"
    )
    assert (
        err(seeded, "dlrbook status BKG-01 confirmed --on 2027-01-15", actor="grid.lead")
        == "dlr_confirmed_before_start"
    )
    ok(seeded, "dlrbook status BKG-01 confirmed --on 2027-02-01", actor="grid.lead")
    # Overlapping 100 MW more would breach the 200 MW static ceiling.
    book(seeded, code="BKG-02", party="UtilityCo", capacity="100000")
    assert (
        err(seeded, "dlrbook status BKG-02 confirmed --on 2027-02-01", actor="grid.lead")
        == "dlr_capacity_exceeded"
    )
    # A verified cool-weather rating lifts the ceiling to 252 MW.
    verified_assessment(seeded)
    confirmed = ok(seeded, "dlrbook status BKG-02 confirmed --on 2027-02-01", actor="grid.lead")[
        "dlr_booking"
    ]
    assert confirmed["status"] == "confirmed"
    # A non-overlapping window never competed for the same capacity.
    book(seeded, code="BKG-03", starts="2027-04-01", ends="2027-05-01", capacity="200000")
    ok(seeded, "dlrbook status BKG-03 confirmed --on 2027-04-01", actor="grid.lead")
    # Retiring the line waits for confirmed bookings to clear.
    assert err(seeded, "dlrline status LINE-01 retired") == "dlr_line_bookings_open"
    ok(seeded, "dlrbook status BKG-01 completed")
    ok(seeded, "dlrbook status BKG-02 cancelled")
    ok(seeded, "dlrbook status BKG-03 cancelled")
    ok(seeded, "dlrline status LINE-01 retired")
