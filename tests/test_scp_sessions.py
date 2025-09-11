"""Parking sessions and canopy inspections: caps and second person."""

from __future__ import annotations

from tests.conftest import Runner, err, ok
from tests.test_scp_canopies import add_bay, operating_canopy

SESSION = (
    "scpsession add {code} --bay {bay} --vehicle-kind {vehicle}"
    " --occurred-on {occurred} --duration-hours {duration}"
    " --energy-kwh {energy} --solar-kwh {solar} --fee-usd {fee}"
)
INSPECTION = (
    "scpinsp add {code} --canopy {canopy} --kind {kind} --method {method}"
    " --result {result} --inspected-on {inspected} --next-due-on {due}"
    " --deflection-mm {deflection} --ponding-m {ponding}"
)


def _session_fields(**over: str) -> dict[str, str]:
    fields = {
        "code": "SES-01",
        "bay": "BAY-01",
        "vehicle": "car",
        "occurred": "2026-02-01",
        "duration": "4",
        "energy": "40",
        "solar": "25",
        "fee": "12.50",
    }
    fields.update(over)
    return fields


def add_session(run: Runner, code: str = "SES-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, SESSION.format(**_session_fields(code=code, **over)))["scp_session"]


def confirmed_session(run: Runner, code: str = "SES-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_session(run, code=code, **over)
    return ok(run, f"scpsession status {code} confirmed --on 2026-02-02", actor="ops.checker")[
        "scp_session"
    ]


def _inspection_fields(**over: str) -> dict[str, str]:
    fields = {
        "code": "INS-01",
        "canopy": "CAN-01",
        "kind": "structure",
        "method": "visual",
        "result": "pass",
        "inspected": "2026-02-01",
        "due": "2027-02-01",
        "deflection": "10",
        "ponding": "0.01",
    }
    fields.update(over)
    return fields


def add_inspection(run: Runner, code: str = "INS-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, INSPECTION.format(**_inspection_fields(code=code, **over)))["scp_inspection"]


def verified_inspection(run: Runner, code: str = "INS-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_inspection(run, code=code, **over)
    return ok(run, f"scpinsp status {code} verified --on 2026-02-02", actor="ops.checker")[
        "scp_inspection"
    ]


def test_session_derivations_and_confirmation(seeded: Runner) -> None:
    operating_canopy(seeded)
    session = add_session(seeded)
    assert session["status"] == "recorded"
    assert session["solar_share_bp"] == 6250
    assert session["grid_wh"] == 15_000
    assert session["avg_charge_w"] == 10_000
    assert session["fee_per_hour_cents"] == 313
    # The recorder cannot confirm their own session.
    assert err(seeded, "scpsession status SES-01 confirmed --on 2026-02-02") != ""
    assert (
        err(
            seeded,
            "scpsession status SES-01 confirmed --on 2026-01-31",
            actor="ops.checker",
        )
        == "scp_confirmed_before_session"
    )
    confirmed = ok(
        seeded, "scpsession status SES-01 confirmed --on 2026-02-02", actor="ops.checker"
    )["scp_session"]
    assert confirmed["status"] == "confirmed"
    # Confirmed sessions never void.
    assert err(seeded, "scpsession status SES-01 void", actor="ops.checker") != ""
    bay = ok(seeded, "scpbay show BAY-01")["scp_bay"]
    assert bay["sessions"] == 1 and bay["parked_milli_hours"] == 4000
    assert bay["energy_wh"] == 40_000 and bay["solar_share_bp"] == 6250
    assert bay["fee_cents"] == 1250
    canopy = ok(seeded, "scpcanopy show CAN-01")["scp_canopy"]
    assert canopy["sessions"] == 1 and canopy["solar_share_bp"] == 6250
    listed = ok(seeded, "scpsession list --canopy CAN-01 --status confirmed")
    assert [row["code"] for row in listed["scp_sessions"]] == ["SES-01"]


def test_session_energy_caps(seeded: Runner) -> None:
    operating_canopy(seeded)
    # 100 kWh in 4 h beats the 22 kW post.
    assert err(seeded, SESSION.format(**_session_fields(energy="100", solar="0"))) == (
        "scp_energy_above_charger"
    )
    assert err(seeded, SESSION.format(**_session_fields(solar="41"))) == ("scp_solar_above_energy")
    # A plain bay does not charge.
    assert (
        err(
            seeded,
            SESSION.format(**_session_fields(bay="BAY-02", energy="1", solar="0")),
        )
        == "scp_energy_on_plain_bay"
    )
    assert err(seeded, SESSION.format(**_session_fields(duration="200"))) == ("scp_stay_too_long")
    assert err(seeded, SESSION.format(**_session_fields(occurred="2025-12-31"))) == (
        "scp_session_before_commissioning"
    )


def test_session_vehicle_bay_match_and_availability(seeded: Runner) -> None:
    operating_canopy(seeded)
    # Trucks park only in loading bays.
    assert (
        err(
            seeded,
            SESSION.format(**_session_fields(vehicle="truck", energy="0", solar="0")),
        )
        == "scp_vehicle_bay_mismatch"
    )
    add_bay(
        seeded,
        code="BAY-03",
        number="3",
        kind="loading",
        width="3.5",
        length="8",
        charger="",
    )
    truck = add_session(seeded, bay="BAY-03", vehicle="truck", energy="0", solar="0", fee="30")
    assert truck["solar_share_bp"] is None and truck["avg_charge_w"] == 0
    ok(seeded, "scpbay status BAY-02 maintenance")
    assert (
        err(
            seeded,
            SESSION.format(**_session_fields(code="SES-02", bay="BAY-02", energy="0", solar="0")),
        )
        == "scp_bay_not_available"
    )
    # An unconfirmed session blocks bay retirement.
    assert err(seeded, "scpbay status BAY-03 retired") == "scp_bay_sessions_unconfirmed"


def test_inspection_derivations_and_verification(seeded: Runner) -> None:
    operating_canopy(seeded)
    inspection = add_inspection(seeded)
    # Span/250 proxy: twice 3.2 m clearance gives a 25.6 mm limit.
    assert inspection["deflection_limit_milli_mm"] == 25_600
    assert inspection["deflection_over_limit"] is False
    assert inspection["ponding_over_pass_limit"] is False
    assert inspection["interval_days"] == 365
    assert err(seeded, "scpinsp status INS-01 verified --on 2026-02-02") != ""
    verified = ok(seeded, "scpinsp status INS-01 verified --on 2026-02-02", actor="ops.checker")[
        "scp_inspection"
    ]
    assert verified["status"] == "verified"
    listed = ok(seeded, "scpinsp list --canopy CAN-01 --result pass")
    assert [row["code"] for row in listed["scp_inspections"]] == ["INS-01"]


def test_inspection_result_must_match_measurement(seeded: Runner) -> None:
    operating_canopy(seeded)
    assert err(seeded, INSPECTION.format(**_inspection_fields(deflection="30"))) == (
        "scp_pass_above_deflection_limit"
    )
    assert err(seeded, INSPECTION.format(**_inspection_fields(ponding="0.05"))) == (
        "scp_pass_above_ponding_limit"
    )
    # A fail cannot park the next look a year away.
    assert (
        err(
            seeded,
            INSPECTION.format(**_inspection_fields(result="fail", deflection="30", ponding="0.05")),
        )
        == "scp_next_due_too_far"
    )
    failed = add_inspection(
        seeded, result="fail", deflection="30", ponding="0.05", due="2026-04-01"
    )
    assert failed["deflection_over_limit"] is True
    # One live inspection per canopy, kind and day.
    assert err(seeded, INSPECTION.format(**_inspection_fields(code="INS-02"))) == (
        "scp_inspection_duplicate_day"
    )
    assert (
        err(
            seeded,
            INSPECTION.format(
                **_inspection_fields(code="INS-02", kind="drainage", due="2026-01-01")
            ),
        )
        == "scp_next_due_not_after"
    )
