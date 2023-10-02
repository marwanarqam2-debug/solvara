"""LDES capacity contracts, augmentation, readings and reports."""

from __future__ import annotations

from tests.conftest import Runner, err, err_status, ok, report_payload
from tests.test_ldes import operating_unit


def contract(run: Runner, code: str = "CON-01", power: str = "50", capacity: str = "4000") -> dict:  # type: ignore[type-arg]
    return ok(
        run,
        f"ldescontract add {code} --unit LDES-01 --counterparty GridBuyer"
        f" --power-kw {power} --capacity-kwh {capacity}"
        " --starts-on 2026-02-01 --ends-on 2027-02-01 --monthly-fee 1000",
    )["ldes_contract"]


def active_contract(run: Runner, code: str = "CON-01", **kw: str) -> dict:  # type: ignore[type-arg]
    contract(run, code, **kw)
    return ok(run, f"ldescontract status {code} active --on 2026-02-01", actor="commercial.lead")[
        "ldes_contract"
    ]


def test_contract_activation_is_second_person(seeded: Runner) -> None:
    operating_unit(seeded)
    drafted = contract(seeded)
    assert drafted["status"] == "draft"
    assert drafted["annual_fee_cents"] == 1_200_000
    assert err(seeded, "ldescontract status CON-01 active --on 2026-02-01") == (
        "segregation_of_duties"
    )
    assert (
        err(seeded, "ldescontract status CON-01 active --on 2026-01-15", actor="commercial.lead")
        == "approved_before_start"
    )
    active = ok(
        seeded, "ldescontract status CON-01 active --on 2026-02-01", actor="commercial.lead"
    )["ldes_contract"]
    assert active["approved_by"] == "commercial.lead"
    unit = ok(seeded, "ldes show LDES-01")["ldes_unit"]
    assert unit["contracted_power_w"] == 50_000
    assert unit["uncontracted_power_w"] == 30_000


def test_contract_cannot_overcommit_plant(seeded: Runner) -> None:
    operating_unit(seeded)
    assert (
        err(
            seeded,
            "ldescontract add CON-09 --unit LDES-01 --counterparty X"
            " --power-kw 81 --capacity-kwh 100 --starts-on 2026-02-01"
            " --ends-on 2027-02-01",
        )
        == "power_above_rated"
    )
    active_contract(seeded)
    contract(seeded, "CON-02", power="40", capacity="1000")
    # 50 + 40 kW against an 80 kW discharge rating sells the same MW twice.
    assert (
        err(seeded, "ldescontract status CON-02 active --on 2026-02-01", actor="commercial.lead")
        == "contract_overcommitted"
    )
    contract(seeded, "CON-03", power="30", capacity="6000")
    # Power fits (50+30) but 4000+6000 kWh exceeds 9000 kWh current capacity.
    assert (
        err(seeded, "ldescontract status CON-03 active --on 2026-02-01", actor="commercial.lead")
        == "contract_overcommitted"
    )
    ok(seeded, "ldescontract status CON-01 suspended")
    ok(seeded, "ldescontract status CON-02 active --on 2026-02-01", actor="commercial.lead")


def test_dispatch_against_contract_bounds(seeded: Runner) -> None:
    operating_unit(seeded)
    active_contract(seeded)
    base = (
        "ldesdispatch add DSP-01 --unit LDES-01 --direction discharge"
        " --starts-at 2026-03-01T00:00:00Z --ends-at 2026-03-01T05:00:00Z"
        " --contract CON-01"
    )
    assert err(seeded, base + " --power-kw 60") == "power_above_contracted"
    assert (
        err(
            seeded,
            base.replace("2026-03-01T05", "2026-03-05T05") + " --power-kw 50",
        )
        == "energy_above_contracted"
    )
    assert (
        err(
            seeded,
            base.replace("2026-03-01", "2027-03-01") + " --power-kw 50",
        )
        == "dispatch_outside_contract"
    )
    ok(seeded, base + " --power-kw 50")
    assert err(seeded, "ldescontract status CON-01 terminated") == "contract_dispatch_live"
    ok(seeded, "ldesdispatch status DSP-01 cancelled")
    ok(seeded, "ldescontract status CON-01 terminated")


def test_contract_report_cover_and_expiry_exit(seeded: Runner) -> None:
    operating_unit(seeded)
    active_contract(seeded)
    report = report_payload(
        seeded, "ldes_contract_report", "ldescontract report --as-of 2026-06-01"
    )
    assert report["active_contracts"] == 1
    assert report["monthly_fee_cents"] == 100_000
    assert report["cover"][0]["power_cover_bp"] == 6250
    assert report["attention"] is False
    report = report_payload(
        seeded,
        "ldes_contract_report",
        "ldescontract report --as-of 2027-01-15 --within-days 90",
        expect=1,
    )
    assert report["expiring_count"] == 1
    assert report["expiring"][0]["days_left"] == 17


def augment(run: Runner, code: str = "AUG-01", kind: str = "augmentation") -> dict:  # type: ignore[type-arg]
    return ok(
        run,
        f"ldesaugment add {code} --unit LDES-01 --kind {kind}"
        " --scheduled-on 2026-03-01 --cost 50000",
    )["ldes_augmentation"]


def test_augmentation_restores_capacity_with_segregation(seeded: Runner) -> None:
    operating_unit(seeded)
    augment(seeded)
    assert (
        err(
            seeded,
            "ldesaugment add AUG-02 --unit LDES-01 --kind capacity_test"
            " --scheduled-on 2026-03-02",
        )
        == "augmentation_open"
    )
    assert err(seeded, "ldesaugment status AUG-01 approved --on 2026-02-15") == (
        "segregation_of_duties"
    )
    ok(seeded, "ldesaugment status AUG-01 approved --on 2026-02-15", actor="finance.lead")
    # Plant must leave service before augmentation work starts.
    assert err(seeded, "ldesaugment status AUG-01 in_progress") == "unit_in_service"
    ok(seeded, "ldes status LDES-01 maintenance")
    ok(seeded, "ldesaugment status AUG-01 in_progress")
    assert (
        err(
            seeded,
            "ldesaugment status AUG-01 completed --on 2026-03-10 --capacity-after-kwh 9500",
            actor="finance.lead",
        )
        == "segregation_of_duties"
    )
    assert (
        err(
            seeded,
            "ldesaugment status AUG-01 completed --on 2026-03-10 --capacity-after-kwh 9000",
            actor="works.lead",
        )
        == "capacity_not_gained"
    )
    done = ok(
        seeded,
        "ldesaugment status AUG-01 completed --on 2026-03-10 --capacity-after-kwh 9500",
        actor="works.lead",
    )["ldes_augmentation"]
    assert done["capacity_before_wh"] == 9_000_000
    assert done["capacity_delta_wh"] == 500_000
    unit = ok(seeded, "ldes show LDES-01")["ldes_unit"]
    assert unit["current_capacity_wh"] == 9_500_000
    assert unit["degraded_bp"] == 500


def test_degradation_assessment_cannot_invent_or_strand(seeded: Runner) -> None:
    operating_unit(seeded)
    augment(seeded, kind="degradation_assessment")
    ok(seeded, "ldesaugment status AUG-01 approved --on 2026-02-15", actor="finance.lead")
    ok(seeded, "ldes status LDES-01 maintenance")
    ok(seeded, "ldesaugment status AUG-01 in_progress")
    assert (
        err(
            seeded,
            "ldesaugment status AUG-01 completed --on 2026-03-10 --capacity-after-kwh 9100",
            actor="works.lead",
        )
        == "capacity_invented"
    )
    # 4500 kWh stored in a 4600 kWh vessel breaches the 95% ceiling.
    assert (
        err(
            seeded,
            "ldesaugment status AUG-01 completed --on 2026-03-10 --capacity-after-kwh 4600",
            actor="works.lead",
        )
        == "soc_above_maximum"
    )
    assert ok(seeded, "ldes show LDES-01")["ldes_unit"]["current_capacity_wh"] == 9_000_000
    done = ok(
        seeded,
        "ldesaugment status AUG-01 completed --on 2026-03-10 --capacity-after-kwh 8500",
        actor="works.lead",
    )["ldes_augmentation"]
    assert done["capacity_delta_wh"] == -500_000


def test_reading_verification_reconciles_inventory(seeded: Runner) -> None:
    operating_unit(seeded)
    reading = ok(
        seeded,
        "ldesreading add RDG-01 --unit LDES-01 --read-at 2026-02-01T00:00:00Z"
        " --measured-kwh 4400",
    )["ldes_reading"]
    assert reading["variance_wh"] == -100_000
    assert err(seeded, "ldesreading status RDG-01 verified") == "segregation_of_duties"
    ok(seeded, "ldesreading status RDG-01 verified", actor="metering.lead")
    assert ok(seeded, "ldes show LDES-01")["ldes_unit"]["stored_wh"] == 4_400_000
    # A variance beyond 2% of capacity needs an explanation up front.
    status, code = err_status(
        seeded,
        "ldesreading add RDG-02 --unit LDES-01 --read-at 2026-02-02T00:00:00Z"
        " --measured-kwh 4000",
    )
    assert (status, code) == (2, "note_required")
    ok(
        seeded,
        "ldesreading add RDG-02 --unit LDES-01 --read-at 2026-02-02T00:00:00Z"
        " --measured-kwh 4000 --note HeatLossEvent",
    )
    assert (
        err(
            seeded,
            "ldesreading add RDG-03 --unit LDES-01 --read-at 2026-02-03T00:00:00Z"
            " --measured-kwh 9500 --note GaugeFault",
        )
        == "reading_above_capacity"
    )


def test_reading_cannot_reconcile_backwards_or_mid_cycle(seeded: Runner) -> None:
    operating_unit(seeded)
    ok(
        seeded,
        "ldesreading add RDG-01 --unit LDES-01 --read-at 2026-02-02T00:00:00Z"
        " --measured-kwh 4400",
    )
    ok(seeded, "ldesreading status RDG-01 verified", actor="metering.lead")
    ok(
        seeded,
        "ldesreading add RDG-02 --unit LDES-01 --read-at 2026-02-01T00:00:00Z"
        " --measured-kwh 4450",
    )
    assert err(seeded, "ldesreading status RDG-02 verified", actor="metering.lead") == (
        "reading_out_of_order"
    )
    ok(seeded, "ldesreading status RDG-02 void")
    ok(
        seeded,
        "ldescycle add CYC-01 --unit LDES-01 --direction charge"
        " --starts-at 2026-02-03T00:00:00Z --ends-at 2026-02-03T05:00:00Z"
        " --power-kw 100",
    )
    ok(seeded, "ldescycle status CYC-01 active")
    ok(
        seeded,
        "ldesreading add RDG-03 --unit LDES-01 --read-at 2026-02-03T01:00:00Z"
        " --measured-kwh 4450",
    )
    assert err(seeded, "ldesreading status RDG-03 verified", actor="metering.lead") == (
        "unit_cycle_active"
    )


def test_fleet_report_attention_and_text(seeded: Runner) -> None:
    operating_unit(seeded)
    report = report_payload(seeded, "ldes_fleet", "ldes report")
    assert report["unit_count"] == 1
    assert report["soc_bp"] == 5000
    assert report["fleet_degraded_bp"] == 1000
    assert report["attention"] is False
    assert report["by_kind"][0]["kind"] == "thermal"
    # Drain near the minimum via a verified reading: attention, exit 1.
    ok(
        seeded,
        "ldesreading add RDG-01 --unit LDES-01 --read-at 2026-02-01T00:00:00Z"
        " --measured-kwh 1000 --note LongDischarge",
    )
    ok(seeded, "ldesreading status RDG-01 verified", actor="metering.lead")
    report = report_payload(seeded, "ldes_fleet", "ldes report", expect=1)
    assert report["attention_units"] == ["LDES-01"]
    status, _payload, text = seeded("ldes", "report", as_json=False)
    assert status == 1
    assert "1 units" in text
    status, _payload, text = seeded("ldes", "list", as_json=False)
    assert status == 0
    assert "LDES-01" in text


def test_reports_refuse_unknown_filters(seeded: Runner) -> None:
    operating_unit(seeded)
    status, code = err_status(seeded, "ldes report --site SITE-99")
    assert (status, code) == (1, "site_not_found")
    status, code = err_status(seeded, "ldescycle report --unit LDES-99")
    assert (status, code) == (1, "ldes_unit_not_found")
    assert err(seeded, "ldescontract report --as-of 2026-06-01 --within-days -1") == (
        "negative_value"
    )
