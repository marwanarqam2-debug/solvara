"""Offshore marine: vessels, charters and weather windows."""

from __future__ import annotations

from tests.conftest import Runner, entity_factory, err, err_status, ok

add_vessel = entity_factory(
    ("vessel", "add"),
    {
        "--site": "SITE-01",
        "--name": "WaveRunner",
        "--kind": "ctv",
        "--operator": "MarineCo",
        "--pob-capacity": "24",
        "--deck-area-m2": "40",
        "--max-wave-m": "1.5",
        "--max-wind-ms": "15",
        "--min-visibility-km": "1",
        "--fuel-capacity-l": "5000",
    },
    "marine_vessel",
    "CTV-01",
)
add_charter = entity_factory(
    ("charter", "add"),
    {
        "--vessel": "CTV-01",
        "--charterer": "WindOps",
        "--kind": "time",
        "--starts-on": "2026-06-01",
        "--ends-on": "2026-07-01",
        "--day-rate": "3000",
        "--offhire-rate": "1000",
    },
    "marine_charter",
    "CH-01",
)
add_window = entity_factory(
    ("wxwindow", "add"),
    {
        "--site": "SITE-01",
        "--vessel": "CTV-01",
        "--starts-at": "2026-06-10T06:00:00Z",
        "--ends-at": "2026-06-10T18:00:00Z",
        "--forecast-wave-m": "1.0",
        "--forecast-wind-ms": "10",
        "--forecast-visibility-km": "5",
    },
    "marine_weather_window",
    "WX-01",
)


def active_vessel(seeded: Runner, code: str = "CTV-01", **over: str | None) -> dict:  # type: ignore[type-arg]
    vessel = add_vessel(seeded, code, **over)
    assert vessel["status"] == "draft" and vessel["pob"] == 0
    return ok(seeded, f"vessel status {code} active")["marine_vessel"]


def test_vessel_lifecycle_and_rollups(seeded: Runner) -> None:
    vessel = active_vessel(seeded)
    assert vessel["status"] == "active"
    assert vessel["max_wave_m"] == "1.500" and vessel["max_wind_ms"] == "15.0"
    assert vessel["pob_capacity"] == 24 and vessel["pob_utilisation_bp"] == 0
    assert ok(seeded, "vessel list --site SITE-01 --kind ctv")["count"] == 1
    assert ok(seeded, "vessel list --status draft")["count"] == 0
    assert ok(seeded, "vessel list --operator MarineCo")["count"] == 1
    shown = ok(seeded, "vessel show CTV-01")["marine_vessel"]
    assert shown["fuel_capacity_l"] == "5000.000"
    # Maintenance and back; retirement is terminal.
    assert ok(seeded, "vessel status CTV-01 maintenance")["marine_vessel"]["status"] == (
        "maintenance"
    )
    assert ok(seeded, "vessel status CTV-01 active")["marine_vessel"]["status"] == "active"
    assert ok(seeded, "vessel status CTV-01 suspended")["marine_vessel"]["status"] == "suspended"
    assert ok(seeded, "vessel status CTV-01 retired")["marine_vessel"]["status"] == "retired"
    status, code = err_status(seeded, "vessel status CTV-01 active")
    assert (status, code) == (1, "bad_transition")
    # A retired vessel takes no new charters.
    status, code = err_status(
        seeded,
        "charter add CH-99 --vessel CTV-01 --charterer WindOps --kind time"
        " --starts-on 2026-06-01 --ends-on 2026-07-01 --day-rate 3000",
    )
    assert (status, code) == (1, "vessel_retired")


def test_vessel_validation(seeded: Runner) -> None:
    # Kind complements: CTV cap, SOV floor, crane on jackup/supply.
    assert err_status(
        seeded,
        "vessel add CTV-02 --site SITE-01 --name Big --kind ctv"
        " --operator MarineCo --pob-capacity 61 --max-wave-m 1.5"
        " --max-wind-ms 15 --fuel-capacity-l 5000",
    ) == (2, "ctv_pob_too_large")
    assert err_status(
        seeded,
        "vessel add SOV-01 --site SITE-01 --name Small --kind sov"
        " --operator MarineCo --pob-capacity 5 --max-wave-m 2.5"
        " --max-wind-ms 20 --fuel-capacity-l 50000",
    ) == (2, "sov_pob_too_small")
    assert err_status(
        seeded,
        "vessel add JU-01 --site SITE-01 --name Jack --kind jackup"
        " --operator MarineCo --pob-capacity 80 --max-wave-m 2"
        " --max-wind-ms 20 --fuel-capacity-l 50000",
    ) == (2, "crane_required")
    # Exact units: fractional milli-metres and tenths are refused.
    assert (
        err(
            seeded,
            "vessel add CTV-03 --site SITE-01 --name Frac --kind ctv"
            " --operator MarineCo --pob-capacity 24 --max-wave-m 1.2345"
            " --max-wind-ms 15 --fuel-capacity-l 5000",
        )
        == "fractional_unit"
    )
    assert (
        err(
            seeded,
            "vessel add CTV-03 --site SITE-01 --name Frac --kind ctv"
            " --operator MarineCo --pob-capacity 24 --max-wave-m 1.5"
            " --max-wind-ms 15.05 --fuel-capacity-l 5000",
        )
        == "fractional_unit"
    )
    # Unknown site is a conflict-class answer; duplicate code too.
    assert (
        err_status(
            seeded,
            "vessel add CTV-03 --site SITE-404 --name Ghost --kind ctv"
            " --operator MarineCo --pob-capacity 24 --max-wave-m 1.5"
            " --max-wind-ms 15 --fuel-capacity-l 5000",
        )[0]
        == 1
    )
    add_vessel(seeded)
    assert (
        err(
            seeded,
            "vessel add CTV-01 --site SITE-01 --name Again --kind ctv"
            " --operator MarineCo --pob-capacity 24 --max-wave-m 1.5"
            " --max-wind-ms 15 --fuel-capacity-l 5000",
        )
        == "duplicate_code"
    )
    assert err_status(seeded, "vessel show CTV-404") == (1, "vessel_not_found")


def test_charter_settlement_third_hand_and_math(seeded: Runner) -> None:
    active_vessel(seeded)
    charter = add_charter(seeded)
    assert charter["term_days"] == 30 and charter["amount_due_cents"] is None
    assert charter["gross_hire_cents"] == 30 * 300_000
    # Approval is second-person.
    assert err_status(seeded, "charter status CH-01 active") == (1, "segregation_of_duties")
    approved = ok(seeded, "charter status CH-01 active", actor="marine.lead")["marine_charter"]
    assert approved["approved_by"] == "marine.lead" and approved["approved_on"] == "2026-06-01"
    # Completion records off-hire; hire derives exactly.
    completed = ok(seeded, "charter status CH-01 completed --offhire-days 3")["marine_charter"]
    assert completed["amount_due_cents"] == 27 * 300_000 + 3 * 100_000
    assert completed["offhire_share_bp"] == 1000
    # Settlement needs a third hand: neither creator nor approver.
    assert err(seeded, "charter status CH-01 settled") == "segregation_of_duties"
    assert err(seeded, "charter status CH-01 settled", actor="marine.lead") == (
        "segregation_of_duties"
    )
    settled = ok(seeded, "charter status CH-01 settled --on 2026-07-05", actor="finance.lead")[
        "marine_charter"
    ]
    assert settled["settled_amount_cents"] == 8_400_000
    assert settled["settled_amount"] == "84000.00"
    vessel = ok(seeded, "vessel show CTV-01")["marine_vessel"]
    assert vessel["charter_settled_cents"] == 8_400_000
    assert err_status(seeded, "charter status CH-01 active", actor="marine.lead") == (
        1,
        "bad_transition",
    )


def test_charter_overlap_and_validation(seeded: Runner) -> None:
    active_vessel(seeded)
    add_charter(seeded)
    ok(seeded, "charter status CH-01 active", actor="marine.lead")
    # An overlapping charter may draft but never activate; the failed
    # activation rolls back whole, leaving it a draft.
    add_charter(seeded, "CH-02", **{"--starts-on": "2026-06-15", "--ends-on": "2026-07-15"})
    assert err_status(seeded, "charter status CH-02 active", actor="marine.lead") == (
        1,
        "charter_overlap",
    )
    assert ok(seeded, "charter show CH-02")["marine_charter"]["status"] == "draft"
    # Touching terms do not overlap.
    add_charter(seeded, "CH-03", **{"--starts-on": "2026-07-01", "--ends-on": "2026-08-01"})
    assert (
        ok(seeded, "charter status CH-03 active", actor="marine.lead")["marine_charter"]["status"]
        == "active"
    )
    # Off-hire above the day rate, inverted terms, off-hire past term.
    assert (
        err(
            seeded,
            "charter add CH-04 --vessel CTV-01 --charterer WindOps --kind time"
            " --starts-on 2026-09-01 --ends-on 2026-10-01 --day-rate 1000"
            " --offhire-rate 2000",
        )
        == "offhire_above_day_rate"
    )
    assert (
        err(
            seeded,
            "charter add CH-04 --vessel CTV-01 --charterer WindOps --kind time"
            " --starts-on 2026-10-01 --ends-on 2026-09-01 --day-rate 1000",
        )
        == "bad_period"
    )
    assert err(seeded, "charter status CH-01 completed --offhire-days 31") == (
        "offhire_exceeds_term"
    )
    assert ok(seeded, "charter show CH-01")["marine_charter"]["status"] == "active"
    # Suspended charters still block the vessel; termination frees it.
    ok(seeded, "charter status CH-01 suspended")
    assert err(seeded, "charter status CH-02 active", actor="marine.lead") == "charter_overlap"
    ok(seeded, "charter status CH-01 terminated")
    ok(seeded, "charter status CH-03 terminated")
    assert (
        ok(seeded, "charter status CH-02 active", actor="marine.lead")["marine_charter"]["status"]
        == "active"
    )


def test_weather_window_go_no_go(seeded: Runner) -> None:
    active_vessel(seeded)
    window = add_window(seeded)
    # Limits snapshotted from the vessel; margins derived.
    assert window["limit_wave_milli_m"] == 1500 and window["wave_margin_milli_m"] == 500
    assert window["within_limits"] is True and window["duration_minutes"] == 720
    # The proposer cannot confirm their own window.
    assert err_status(seeded, "wxwindow status WX-01 go") == (1, "segregation_of_duties")
    decided = ok(seeded, "wxwindow status WX-01 go", actor="marine.lead")["marine_weather_window"]
    assert decided["decided_by"] == "marine.lead" and decided["decided_on"] == "2026-06-10"
    # An overlapping go window for the same vessel is refused.
    add_window(
        seeded,
        "WX-02",
        **{"--starts-at": "2026-06-10T12:00:00Z", "--ends-at": "2026-06-10T20:00:00Z"},
    )
    assert err(seeded, "wxwindow status WX-02 go", actor="marine.lead") == "window_overlap"
    # Cancelling the first go window frees the second.
    ok(seeded, "wxwindow status WX-01 cancelled")
    assert (
        ok(seeded, "wxwindow status WX-02 go", actor="marine.lead")["marine_weather_window"][
            "status"
        ]
        == "go"
    )


def test_weather_window_breach_and_no_go(seeded: Runner) -> None:
    active_vessel(seeded)
    # Forecast beyond the vessel wave limit: go refused, no-go needs reason.
    rough = add_window(seeded, "WX-01", **{"--forecast-wave-m": "2.0"})
    assert rough["within_limits"] is False and rough["breaches"] == ["wave_height"]
    assert err_status(seeded, "wxwindow status WX-01 go", actor="marine.lead") == (
        1,
        "window_outside_limits",
    )
    assert ok(seeded, "wxwindow show WX-01")["marine_weather_window"]["status"] == "proposed"
    assert err(seeded, "wxwindow status WX-01 no_go", actor="marine.lead") == (
        "no_go_reason_required"
    )
    decided = ok(seeded, "wxwindow status WX-01 no_go --reason WaveHeight", actor="marine.lead")[
        "marine_weather_window"
    ]
    assert decided["status"] == "no_go" and decided["decision_reason"] == "WaveHeight"
    # Explicit limits may tighten but never relax the vessel's.
    assert err(
        seeded,
        "wxwindow add WX-02 --site SITE-01 --vessel CTV-01"
        " --starts-at 2026-06-11T06:00:00Z --ends-at 2026-06-11T18:00:00Z"
        " --forecast-wave-m 1.8 --forecast-wind-ms 10"
        " --forecast-visibility-km 5 --limit-wave-m 2.0",
    ) == ("window_limit_relaxes_vessel")
    tight = add_window(
        seeded,
        "WX-02",
        **{
            "--starts-at": "2026-06-11T06:00:00Z",
            "--ends-at": "2026-06-11T18:00:00Z",
            "--limit-wave-m": "1.2",
        },
    )
    assert tight["limit_wave_milli_m"] == 1200
    # A vessel-less site window needs explicit limits.
    assert (
        err(
            seeded,
            "wxwindow add WX-03 --site SITE-01"
            " --starts-at 2026-06-12T06:00:00Z --ends-at 2026-06-12T18:00:00Z"
            " --forecast-wave-m 1.0 --forecast-wind-ms 10"
            " --forecast-visibility-km 5",
        )
        == "window_limits_required"
    )
    # Deciding after the window starts is refused.
    assert err(seeded, "wxwindow status WX-02 go --on 2026-06-12", actor="marine.lead") == (
        "decided_after_start"
    )
    # Windows longer than a week are refused.
    assert (
        err(
            seeded,
            "wxwindow add WX-04 --site SITE-01 --vessel CTV-01"
            " --starts-at 2026-06-12T06:00:00Z --ends-at 2026-06-20T06:00:00Z"
            " --forecast-wave-m 1.0 --forecast-wind-ms 10"
            " --forecast-visibility-km 5",
        )
        == "window_too_long"
    )
