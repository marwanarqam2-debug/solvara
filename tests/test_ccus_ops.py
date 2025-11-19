"""CCUS storage, wells, monitoring, injection, leakage, credits, MRV."""

from __future__ import annotations

from solvara.schema import SCHEMA_VERSION
from tests.conftest import (
    Runner,
    ccus_active_storage,
    ccus_active_unit,
    ccus_active_well,
    ccus_add_storage,
    ccus_add_well,
    ccus_inject,
    err,
    err_status,
    ok,
    report_payload,
)


def test_storage_and_well_rate_caps(seeded: Runner) -> None:
    storage = ccus_active_storage(seeded)
    assert storage["stored_grams"] == 0 and storage["fill_bp"] == 0
    well = ccus_active_well(seeded)
    assert well["injected_grams"] == 0
    # A second 300 t/day well fits alone, not beside the active one
    # under the 500 t/day storage cap.
    ccus_add_well(seeded, "IW-02", **{"--name": "InjectorTwo"})
    assert err_status(seeded, "ccuswell status IW-02 active")[1] == (
        "well_rate_exceeds_storage_cap"
    )
    assert (
        err(
            seeded,
            "ccuswell add IW-03 --storage STO-01 --name Hot"
            " --max-rate-tonnes-per-day 100 --max-pressure-bar 250 --depth-m 2000",
        )
        == "well_pressure_exceeds_storage_limit"
    )
    # Activation past permit expiry is refused.
    ccus_add_storage(
        seeded, "STO-02", **{"--name": "OldStore", "--permit-expires-on": "2026-01-01"}
    )
    assert (
        err_status(seeded, "ccusstorage status STO-02 active --on 2026-02-01")[1]
        == "storage_permit_expired"
    )
    # Storage with live wells cannot retire.
    assert err_status(seeded, "ccusstorage status STO-01 retired")[1] == "storage_wells_live"


def test_injection_guards_and_stored_ledger(seeded: Runner) -> None:
    ccus_active_storage(seeded)
    ccus_active_well(seeded)
    storage = ccus_inject(seeded)
    assert storage["stored_grams"] == 250_000_000
    assert storage["fill_bp"] == 3
    # Rate, pressure and duplicate-day guards are exact.
    assert (
        err(
            seeded,
            "ccusinjection add INJ-02 --well IW-01 --injected-on 2026-01-11"
            " --quantity-tonnes 350 --pressure-bar 150",
        )
        == "injection_exceeds_well_rate"
    )
    assert (
        err(
            seeded,
            "ccusinjection add INJ-02 --well IW-01 --injected-on 2026-01-11"
            " --quantity-tonnes 100 --pressure-bar 190",
        )
        == "injection_pressure_exceeds_well_limit"
    )
    assert (
        err_status(
            seeded,
            "ccusinjection add INJ-02 --well IW-01 --injected-on 2026-01-10"
            " --quantity-tonnes 100 --pressure-bar 150",
        )[1]
        == "injection_exists"
    )
    assert (
        err(
            seeded,
            "ccusinjection add INJ-02 --well IW-01 --injected-on 2041-01-10"
            " --quantity-tonnes 100 --pressure-bar 150",
        )
        == "injection_after_permit_expiry"
    )
    # Confirmation is second-person.
    ok(
        seeded,
        "ccusinjection add INJ-02 --well IW-01 --injected-on 2026-01-11"
        " --quantity-tonnes 100 --pressure-bar 150",
    )
    assert (
        err_status(seeded, "ccusinjection status INJ-02 confirmed --on 2026-01-12")[1]
        == "segregation_of_duties"
    )
    ok(seeded, "ccusinjection status INJ-02 confirmed --on 2026-01-12", actor="qa.lead")
    storage = ok(seeded, "ccusstorage show STO-01")["ccus_storage_site"]
    assert storage["stored_grams"] == 350_000_000


def test_monitoring_readings_and_pressure_flag(seeded: Runner) -> None:
    ccus_active_storage(seeded)
    ok(
        seeded,
        "ccusmonwell add MW-01 --storage STO-01 --name MonitorOne"
        " --kind pressure --depth-m 2400 --sampling-interval-days 30",
    )
    ok(seeded, "ccusmonwell status MW-01 active")
    reading = ok(
        seeded,
        "ccusmonreading add RD-01 --well MW-01 --read-on 2026-01-15"
        " --pressure-bar 210 --co2-percent 12 --temperature-c 45",
    )["ccus_monitoring_reading"]
    # Above the 200 bar site limit: flagged as evidence, not refused.
    assert reading["exceeds_pressure_limit"] is True
    assert reading["pressure_headroom_milli_bar"] == -10_000
    assert (
        err_status(
            seeded,
            "ccusmonreading add RD-02 --well MW-01 --read-on 2026-01-15"
            " --pressure-bar 100 --co2-percent 1 --temperature-c 40",
        )[1]
        == "monitoring_reading_exists"
    )
    assert (
        err_status(seeded, "ccusmonreading status RD-01 verified --on 2026-01-16")[1]
        == "segregation_of_duties"
    )
    ok(seeded, "ccusmonreading status RD-01 verified --on 2026-01-16", actor="qa.lead")
    monitor = ok(seeded, "ccusmonwell show MW-01")["ccus_monitoring_well"]
    assert monitor["last_reading_on"] == "2026-01-15"
    assert monitor["pressure_exceedance"] is True
    assert monitor["next_due_on"] == "2026-02-14"
    status, payload, _ = seeded("ccusstorage", "report")
    assert status == 1
    assert payload["ccus_storage_report"]["has_storage_concern"] is True


def test_leakage_lifecycle_and_stored_deduction(seeded: Runner) -> None:
    ccus_active_storage(seeded)
    ccus_active_well(seeded)
    ccus_inject(seeded)
    # Leakage cannot estimate more than is stored.
    assert (
        err(
            seeded,
            "ccusleak add LK-01 --storage STO-01 --source caprock"
            " --detected-on 2026-01-20 --estimated-tonnes 300 --severity major",
        )
        == "leakage_exceeds_stored"
    )
    leak = ok(
        seeded,
        "ccusleak add LK-01 --storage STO-01 --source injection_well"
        " --detected-on 2026-01-20 --estimated-tonnes 10 --severity major",
    )["ccus_leakage_event"]
    assert leak["open"] is True and leak["stored_grams"] == 240_000_000
    storage = ok(seeded, "ccusstorage show STO-01")["ccus_storage_site"]
    assert storage["stored_grams"] == 240_000_000
    assert storage["open_serious_leaks"] == 1
    ok(seeded, "ccusleak status LK-01 investigating --on 2026-01-21")
    contained = ok(seeded, "ccusleak status LK-01 contained --on 2026-01-25")["ccus_leakage_event"]
    assert contained["contained_on"] == "2026-01-25"
    ok(seeded, "ccusleak status LK-01 remediated --on 2026-02-01")
    assert (
        err_status(seeded, "ccusleak status LK-01 closed --on 2026-02-02")[1]
        == "segregation_of_duties"
    )
    ok(seeded, "ccusleak status LK-01 closed --on 2026-02-02", actor="qa.lead")


def test_credit_accounting_and_moves(seeded: Runner) -> None:
    credit = ok(
        seeded,
        "ccuscredit add CR-01 --kind credit --vintage-year 2025"
        " --quantity-tonnes 1000 --price-usd-per-tonne 80"
        " --issued-on 2026-01-01 --expires-on 2030-01-01",
    )["ccus_credit"]
    assert credit["available_grams"] == 1_000_000_000
    ok(seeded, "ccuscredit status CR-01 active")
    # A sale needs a counterparty; moves stay inside the window.
    assert (
        err(
            seeded,
            "ccuscreditmove add CM-01 --credit CR-01 --kind sale"
            " --quantity-tonnes 100 --occurred-on 2026-02-01",
        )
        == "counterparty_required"
    )
    assert (
        err(
            seeded,
            "ccuscreditmove add CM-01 --credit CR-01 --kind surrender"
            " --quantity-tonnes 100 --occurred-on 2031-02-01",
        )
        == "credit_move_after_expiry"
    )
    ok(
        seeded,
        "ccuscreditmove add CM-01 --credit CR-01 --kind surrender"
        " --quantity-tonnes 400 --occurred-on 2026-02-01",
    )
    ok(
        seeded,
        "ccuscreditmove add CM-02 --credit CR-01 --kind sale"
        " --quantity-tonnes 700 --occurred-on 2026-02-02 --counterparty BuyerCo",
    )
    ok(seeded, "ccuscreditmove status CM-01 confirmed --on 2026-02-03", actor="qa.lead")
    # The 700 t sale no longer fits the 600 t available balance.
    assert (
        err_status(
            seeded, "ccuscreditmove status CM-02 confirmed --on 2026-02-03", actor="qa.lead"
        )[1]
        == "credit_move_exceeds_available"
    )
    ok(seeded, "ccuscreditmove status CM-02 void")
    credit = ok(seeded, "ccuscredit show CR-01")["ccus_credit"]
    assert credit["available_grams"] == 600_000_000
    assert credit["surrendered_grams"] == 400_000_000
    assert credit["value_cents"] == 600 * 8000
    assert err_status(seeded, "ccuscredit status CR-01 cancelled")[1] == ("credit_moves_confirmed")


def test_mrv_verification_against_ledger(seeded: Runner) -> None:
    ccus_active_storage(seeded)
    ccus_active_well(seeded)
    ccus_inject(seeded)  # 250 t on 2026-01-10
    ok(
        seeded,
        "ccusleak add LK-01 --storage STO-01 --source unknown"
        " --detected-on 2026-01-20 --estimated-tonnes 10 --severity minor",
    )
    mrv = ok(
        seeded,
        "ccusmrv add MRV-01 --storage STO-01 --period 2026-01"
        " --reported-injected-tonnes 250 --reported-leaked-tonnes 10"
        " --tolerance-percent 1 --verifier VerifyCo",
    )["ccus_mrv_report"]
    assert mrv["ledger_injected_grams"] == 250_000_000
    assert mrv["variance_bp"] == 0 and mrv["within_tolerance"] is True
    assert (
        err_status(
            seeded,
            "ccusmrv add MRV-02 --storage STO-01 --period 2026-01"
            " --reported-injected-tonnes 1 --reported-leaked-tonnes 0"
            " --tolerance-percent 1",
        )[1]
        == "mrv_report_exists"
    )
    ok(seeded, "ccusmrv status MRV-01 submitted")
    ok(seeded, "ccusmrv status MRV-01 verified --on 2026-02-05", actor="qa.lead")
    # A report far from the ledger cannot verify.
    bad = ok(
        seeded,
        "ccusmrv add MRV-03 --storage STO-01 --period 2026-02"
        " --reported-injected-tonnes 500 --reported-leaked-tonnes 0"
        " --tolerance-percent 1",
    )["ccus_mrv_report"]
    assert bad["within_tolerance"] is False
    ok(seeded, "ccusmrv status MRV-03 submitted")
    assert (
        err_status(seeded, "ccusmrv status MRV-03 verified --on 2026-03-05", actor="qa.lead")[1]
        == "mrv_variance_exceeds_tolerance"
    )
    ok(seeded, "ccusmrv status MRV-03 rejected")


def test_reports_and_schema_version(seeded: Runner) -> None:
    assert SCHEMA_VERSION == 80
    assert SCHEMA_VERSION == 80
    assert SCHEMA_VERSION == 80
    assert SCHEMA_VERSION == 80
    ccus_active_unit(seeded)
    ccus_active_storage(seeded)
    ccus_active_well(seeded)
    ccus_inject(seeded)
    capture = report_payload(seeded, "ccus_capture_report", "ccusunit report")
    assert capture["unit_count"] == 1
    storage = report_payload(seeded, "ccus_storage_report", "ccusstorage report")
    assert storage["stored_grams"] == 250_000_000
    credits = report_payload(seeded, "ccus_credit_report", "ccuscredit report")
    assert credits["credit_count"] == 0 and credits["has_credit_concern"] is False
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == 80
    assert status == 0 and payload["schema_version"] == 80
    assert status == 0 and payload["schema_version"] == 80
    assert status == 0 and payload["schema_version"] == 80
