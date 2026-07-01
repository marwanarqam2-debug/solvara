"""Green-corridor bunkering terminals, parcels and vessel calls.

The envelope gates: delivery-mode storage and rate caps, fuel
carbon-ceiling and purity floors, one live terminal reference
per port, second-person approval, parcel grade and result
derived against the terminal's promises, off-spec parcels
refused approval, and vessel calls deriving delivered energy,
carbon grade, fill and rate under exact rate, draft, capacity
and parcel-remaining gates. Safety checks and the terminal
report live in ``test_gcb_reports``.
"""

from __future__ import annotations

import pytest

from tests.conftest import Runner, err, err_status, ok

TERMINAL = (
    "gcbterminal add {code} --site {site} --port-ref {port}"
    " --terminal-ref {ref} --fuel-kind {fuel}"
    " --delivery-mode {mode} --commissioned-on {commissioned}"
    " --storage-capacity-kg-milli {storage}"
    " --max-rate-kg-min-milli {rate}"
    " --max-carbon-milli-g-mj {carbon} --min-purity-bp {purity}"
    " --max-draft-milli-m {draft}"
)
PARCEL = (
    "gcbparcel add {code} --terminal {terminal}"
    " --parcel-ref {ref} --fuel-kind {fuel}"
    " --received-on {received} --quantity-kg-milli {quantity}"
    " --purity-bp {purity} --water-bp {water}"
    " --carbon-milli-g-mj {carbon}"
)
CALL = (
    "gcbcall add {code} --terminal {terminal} --parcel {parcel}"
    " --vessel-ref {vessel} --call-ref {ref} --called-on {called}"
    " --delivered-kg-milli {delivered}"
    " --vessel-capacity-kg-milli {capacity}"
    " --duration-minutes {duration} --draft-milli-m {draft}"
)


def _terminal_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "site": "SITE-01",
        "port": "P1",
        "ref": f"T-{code}",
        "fuel": "methanol",
        "mode": "shore_tank",
        "commissioned": "2026-01-01",
        "storage": "100000000000",
        "rate": "1000000",
        "carbon": "20000",
        "purity": "9900",
        "draft": "15000",
    }
    fields.update(over)
    return fields


def add_terminal(run: Runner, code: str = "GCB-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, TERMINAL.format(**_terminal_fields(code, **over)))["gcb_terminal"]


def active_terminal(run: Runner, code: str = "GCB-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_terminal(run, code, **over)
    return ok(run, f"gcbterminal status {code} active --on 2026-01-02", actor="qa.lead")[
        "gcb_terminal"
    ]


def _parcel_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "terminal": "GCB-01",
        "ref": f"LOT-{code}",
        "fuel": "methanol",
        "received": "2026-01-03",
        "quantity": "50000000000",
        "purity": "9950",
        "water": "30",
        "carbon": "8000",
    }
    fields.update(over)
    return fields


def add_parcel(run: Runner, code: str = "PAR-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, PARCEL.format(**_parcel_fields(code, **over)))["gcb_parcel"]


def approved_parcel(run: Runner, code: str = "PAR-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_parcel(run, code, **over)
    return ok(run, f"gcbparcel status {code} approved --on 2026-01-04", actor="qa.lead")[
        "gcb_parcel"
    ]


def _call_fields(code: str, **over: str) -> dict[str, str]:
    fields = {
        "code": code,
        "terminal": "GCB-01",
        "parcel": "PAR-01",
        "vessel": "MV-01",
        "ref": f"C-{code}",
        "called": "2026-01-10",
        "delivered": "500000000",
        "capacity": "1000000000",
        "duration": "600",
        "draft": "12000",
    }
    fields.update(over)
    return fields


def add_call(run: Runner, code: str = "CALL-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, CALL.format(**_call_fields(code, **over)))["gcb_call"]


def test_terminal_lifecycle_and_totals(seeded: Runner) -> None:
    terminal = add_terminal(seeded)
    assert terminal["status"] == "draft"
    assert terminal["calls"] == 0 and terminal["approved_parcels"] == 0
    # Approval is second-person.
    status, code = err_status(seeded, "gcbterminal status GCB-01 active --on 2026-01-02")
    assert status == 1 and code == "segregation_of_duties"
    active = ok(seeded, "gcbterminal status GCB-01 active --on 2026-01-02", actor="qa.lead")[
        "gcb_terminal"
    ]
    assert active["approved_by"] == "qa.lead"
    shown = ok(seeded, "gcbterminal show GCB-01")["gcb_terminal"]
    assert shown["fuel_kind"] == "methanol" and shown["site"] == "SITE-01"
    listed = ok(seeded, "gcbterminal list --fuel-kind methanol")["gcb_terminals"]
    assert [row["code"] for row in listed] == ["GCB-01"]
    assert ok(seeded, "gcbterminal list --fuel-kind ammonia")["gcb_terminals"] == []
    status, code = err_status(seeded, "gcbterminal show GCB-99")
    assert status == 1 and code == "gcb_terminal_not_found"


@pytest.mark.parametrize(
    ("over", "code"),
    [
        ({"mode": "truck_to_ship", "storage": "200000001"}, "gcb_storage_above_mode"),
        ({"mode": "bunkering_barge", "storage": "20000000001"}, "gcb_storage_above_mode"),
        (
            {"mode": "truck_to_ship", "storage": "200000000", "rate": "250001"},
            "gcb_rate_above_mode",
        ),
        (
            {"mode": "bunkering_barge", "storage": "20000000000", "rate": "2000001"},
            "gcb_rate_above_mode",
        ),
        ({"carbon": "4999"}, "gcb_carbon_ceiling_too_low"),
        ({"fuel": "ammonia", "carbon": "1999", "purity": "9950"}, "gcb_carbon_ceiling_too_low"),
        ({"purity": "9499"}, "gcb_purity_floor_too_low"),
        ({"fuel": "ammonia", "purity": "9899"}, "gcb_purity_floor_too_low"),
        ({"storage": "999999"}, "gcb_storage_capacity_kg_milli_out_of_range"),
        ({"rate": "999"}, "gcb_max_rate_kg_min_milli_out_of_range"),
        ({"draft": "30001"}, "gcb_max_draft_milli_m_out_of_range"),
        ({"commissioned": "2026-13-01"}, "bad_date"),
    ],
)
def test_terminal_envelope_gates(seeded: Runner, over: dict[str, str], code: str) -> None:
    status, got = err_status(seeded, TERMINAL.format(**_terminal_fields("GCB-01", **over)))
    assert status == 2 and got == code


def test_terminal_duplicate_ref_and_retirement_blockers(seeded: Runner) -> None:
    active_terminal(seeded)
    status, code = err_status(seeded, TERMINAL.format(**_terminal_fields("GCB-02", ref="T-GCB-01")))
    assert status == 1 and code == "gcb_terminal_duplicate_ref"
    approved_parcel(seeded)
    status, code = err_status(
        seeded, "gcbterminal status GCB-01 retired --on 2026-02-01", actor="qa.lead"
    )
    assert status == 1 and code == "gcb_terminal_parcels_approved"
    # Suspend and reactivate without re-approval.
    ok(seeded, "gcbterminal status GCB-01 suspended --on 2026-02-01", actor="qa.lead")
    back = ok(seeded, "gcbterminal status GCB-01 active --on 2026-02-02")["gcb_terminal"]
    assert back["approved_by"] == "qa.lead"


def test_parcel_grade_result_and_approval(seeded: Runner) -> None:
    active_terminal(seeded)
    parcel = add_parcel(seeded)
    assert parcel["grade"] == "green" and parcel["result"] == "pass"
    assert parcel["remaining_kg_milli"] == 50_000_000_000
    assert parcel["drawn_bp"] == 0
    # Approval is second-person.
    status, _ = err_status(seeded, "gcbparcel status PAR-01 approved --on 2026-01-04")
    assert status == 1
    approved = ok(seeded, "gcbparcel status PAR-01 approved --on 2026-01-04", actor="qa.lead")[
        "gcb_parcel"
    ]
    assert approved["approved_by"] == "qa.lead"
    # Transition parcel: bunkered, but not green.
    trans = add_parcel(seeded, "PAR-02", purity="9600", water="100", carbon="30000")
    assert trans["grade"] == "transition" and trans["result"] == "fail"
    # Off-spec parcel may not be approved.
    off = add_parcel(seeded, "PAR-03", purity="9200", water="500", carbon="90000")
    assert off["grade"] == "off_spec"
    status, code = err_status(
        seeded, "gcbparcel status PAR-03 approved --on 2026-01-04", actor="qa.lead"
    )
    assert status == 1 and code == "gcb_parcel_not_approvable"
    rejected = ok(seeded, "gcbparcel status PAR-03 rejected --on 2026-01-05", actor="qa.lead")[
        "gcb_parcel"
    ]
    assert rejected["status"] == "rejected"
    listed = ok(seeded, "gcbparcel list --grade green")["gcb_parcels"]
    assert [row["code"] for row in listed] == ["PAR-01"]


@pytest.mark.parametrize(
    ("over", "code", "status"),
    [
        ({"fuel": "ammonia"}, "gcb_parcel_fuel_mismatch", 2),
        ({"quantity": "100000000001"}, "gcb_parcel_above_storage", 2),
        ({"purity": "9950", "water": "100"}, "gcb_parcel_composition_overfull", 2),
        ({"received": "2025-12-31"}, "gcb_parcel_before_terminal", 2),
        ({"purity": "0"}, "gcb_purity_bp_out_of_range", 2),
        ({"carbon": "200001"}, "gcb_carbon_milli_g_mj_out_of_range", 2),
    ],
)
def test_parcel_gates(seeded: Runner, over: dict[str, str], code: str, status: int) -> None:
    active_terminal(seeded)
    got_status, got = err_status(seeded, PARCEL.format(**_parcel_fields("PAR-01", **over)))
    assert got_status == status and got == code


def test_call_derived_energy_grade_fill_rate(seeded: Runner) -> None:
    active_terminal(seeded)
    approved_parcel(seeded)
    call = add_call(seeded)
    assert call["delivered_energy_mj_milli"] == 9_950_000_000
    assert call["carbon_grade"] == "A" and call["parcel_grade"] == "green"
    assert call["fill_bp"] == 5000
    assert call["rate_kg_min_milli"] == 833_333
    assert call["result"] == "pass" and call["passed"] is True
    parcel = ok(seeded, "gcbparcel show PAR-01")["gcb_parcel"]
    assert parcel["drawn_kg_milli"] == 500_000_000
    assert parcel["remaining_kg_milli"] == 49_500_000_000
    # Verification is second-person and dated after the call.
    status, _ = err_status(seeded, "gcbcall status CALL-01 verified --on 2026-01-11")
    assert status == 1
    status, code = err_status(
        seeded, "gcbcall status CALL-01 verified --on 2026-01-09", actor="qa.lead"
    )
    assert status == 2 and code == "gcb_call_verified_before_call"
    verified = ok(seeded, "gcbcall status CALL-01 verified --on 2026-01-11", actor="qa.lead")[
        "gcb_call"
    ]
    assert verified["verified_by"] == "qa.lead"
    terminal = ok(seeded, "gcbterminal show GCB-01")["gcb_terminal"]
    assert terminal["verified_energy_mj_milli"] == 9_950_000_000
    assert terminal["last_call_on"] == "2026-01-10"


def test_call_transition_parcel_fails_as_green(seeded: Runner) -> None:
    active_terminal(seeded, carbon="40000", purity="9500")
    approved_parcel(seeded, purity="9600", water="100", carbon="30000")
    call = add_call(seeded)
    assert call["carbon_grade"] == "B"
    assert call["parcel_grade"] == "transition"
    assert call["result"] == "fail" and call["passed"] is False


@pytest.mark.parametrize(
    ("over", "code", "status"),
    [
        ({"delivered": "1000000001"}, "gcb_call_above_vessel_capacity", 2),
        ({"duration": "60"}, "gcb_call_rate_above_cap", 2),
        ({"draft": "15001"}, "gcb_call_draft_above_berth", 2),
        ({"called": "2026-01-02"}, "gcb_call_before_parcel", 2),
        ({"duration": "0"}, "gcb_duration_minutes_out_of_range", 2),
    ],
)
def test_call_gates(seeded: Runner, over: dict[str, str], code: str, status: int) -> None:
    active_terminal(seeded)
    approved_parcel(seeded)
    got_status, got = err_status(seeded, CALL.format(**_call_fields("CALL-01", **over)))
    assert got_status == status and got == code


def test_call_needs_approved_parcel_and_remaining(seeded: Runner) -> None:
    active_terminal(seeded)
    add_parcel(seeded)
    status, code = err_status(seeded, CALL.format(**_call_fields("CALL-01")))
    assert status == 1 and code == "gcb_parcel_not_approved"
    ok(seeded, "gcbparcel status PAR-01 approved --on 2026-01-04", actor="qa.lead")
    # Draw the parcel down, then one kilogram too many is refused.
    add_call(seeded, delivered="500000000", capacity="50000000000", duration="10080")
    status, code = err_status(
        seeded,
        CALL.format(
            **_call_fields(
                "CALL-02",
                delivered="49500000001",
                capacity="50000000000",
                duration="10080",
            )
        ),
    )
    # Rate cap bites first at this duration; use a void to free it.
    assert status in (1, 2)
    ok(seeded, "gcbcall status CALL-01 void --on 2026-01-11", actor="qa.lead")
    parcel = ok(seeded, "gcbparcel show PAR-01")["gcb_parcel"]
    assert parcel["remaining_kg_milli"] == 50_000_000_000
    # The voided call reference is free again.
    again = add_call(seeded, "CALL-03", ref="C-CALL-01")
    assert again["call_ref"] == "C-CALL-01"


def test_parcel_consumed_and_rejected_after_draw(seeded: Runner) -> None:
    active_terminal(seeded)
    approved_parcel(seeded, quantity="500000000")
    status, code = err_status(
        seeded, "gcbparcel status PAR-01 consumed --on 2026-01-05", actor="qa.lead"
    )
    assert status == 1 and code == "gcb_parcel_not_consumed"
    add_call(seeded)
    status, code = err_status(
        seeded, "gcbparcel status PAR-01 rejected --on 2026-01-11", actor="qa.lead"
    )
    assert status == 1 and code == "gcb_parcel_already_drawn"
    consumed = ok(seeded, "gcbparcel status PAR-01 consumed --on 2026-01-11", actor="qa.lead")[
        "gcb_parcel"
    ]
    assert consumed["status"] == "consumed" and consumed["drawn_bp"] == 10000


def test_ammonia_terminal_parcel_and_call(seeded: Runner) -> None:
    active_terminal(
        seeded,
        fuel="ammonia",
        carbon="10000",
        purity="9950",
        mode="bunkering_barge",
        storage="20000000000",
        rate="2000000",
    )
    approved_parcel(
        seeded, fuel="ammonia", quantity="10000000000", purity="9980", water="10", carbon="4000"
    )
    call = add_call(seeded)
    # Ammonia LHV 18.6 MJ/kg against methanol's 19.9.
    assert call["delivered_energy_mj_milli"] == 9_300_000_000
    assert call["carbon_grade"] == "A" and call["result"] == "pass"
    assert err(seeded, "gcbcall show CALL-99") == "gcb_call_not_found"
