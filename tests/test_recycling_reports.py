"""Circularity reports: rates, balance, aging, hazard, summary."""

from __future__ import annotations

from tests.conftest import Runner, err, ok, report_payload
from tests.test_recycling import (
    active_contract,
    add_batch,
    assigned_batch,
    processing_batch,
)
from tests.test_recycling_ops import add_custody, add_hazard, full_recovery, verified_recovery


def test_recovery_rate_report_breakdowns(seeded: Runner) -> None:
    active_contract(seeded)
    processing_batch(seeded)
    full_recovery(seeded)
    report = report_payload(seeded, "recovery_rate", "recovery rate")
    assert report["recovery_rate_bp"] == 9500
    assert report["judged_recovery_rate_bp"] == 9500
    assert report["below_target"] is False and report["meets_target"] is True
    assert report["diversion_bp"] == 9550  # all but 90 kg landfill of 2000
    materials = {row["material"]: row for row in report["by_material"]}
    assert materials["glass"]["mass_grams"] == 1_400_000
    assert materials["glass"]["recovered_bp"] == 10000
    assert materials["residue"]["recovered_bp"] == 0
    dispositions = {row["disposition"]: row for row in report["by_disposition"]}
    assert dispositions["recycled"]["mass_grams"] == 1_900_000
    assert report["by_site"][0]["site"] == "SITE-01"
    assert report["by_source_kind"][0]["source_kind"] == "panel"
    # A stricter target flips the verdict and the exit code.
    strict = report_payload(seeded, "recovery_rate", "recovery rate --target-percent 96", expect=1)
    assert strict["below_target"] is True
    assert err(seeded, "recovery rate --site SITE-99") == "site_not_found"
    assert err(seeded, "recovery rate --contract RC-99") == "recycling_contract_not_found"
    assert err(seeded, "recovery rate --target-percent 0") == "bad_threshold"


def test_recovery_rate_judges_only_processing_onward(seeded: Runner) -> None:
    active_contract(seeded)
    add_batch(seeded)  # collected, 0% recovered: pipeline, not failure
    report = report_payload(seeded, "recovery_rate", "recovery rate")
    assert report["judged_batch_count"] == 0
    assert report["below_target"] is False
    processing_batch(seeded, "EOL-02")
    verified_recovery(seeded, **{"--batch": "EOL-02", "--mass-kg": "1000"})
    report = report_payload(seeded, "recovery_rate", "recovery rate", expect=1)
    assert report["judged_recovery_rate_bp"] == 5000
    assert report["below_target"] is True


def test_mass_balance_report(seeded: Runner) -> None:
    active_contract(seeded)
    processing_batch(seeded)
    verified_recovery(seeded, **{"--mass-kg": "1400"})
    report = report_payload(seeded, "mass_balance", "eolbatch mass-balance")
    assert report["incomplete_count"] == 0  # still processing, not judged
    assert report["batches"][0]["accounted_bp"] == 7000
    ok(seeded, "eolbatch status EOL-01 processed")
    report = report_payload(seeded, "mass_balance", "eolbatch mass-balance", expect=1)
    assert report["incomplete_found"] is True
    assert report["batches"][0]["complete"] is False
    assert report["batches"][0]["unaccounted_grams"] == 600_000


def test_custody_aging_report(seeded: Runner) -> None:
    active_contract(seeded)
    assigned_batch(seeded)
    add_custody(seeded)
    ok(seeded, "custody status CUS-01 dispatched --on 2026-02-03")
    report = report_payload(
        seeded, "custody_aging", "custody aging --as-of 2026-02-20 --max-days 30"
    )
    assert report["open_count"] == 1 and report["overdue_count"] == 0
    assert report["transfers"][0]["age_days"] == 17
    report = report_payload(
        seeded,
        "custody_aging",
        "custody aging --as-of 2026-04-01 --max-days 30",
        expect=1,
    )
    assert report["overdue_found"] is True
    assert report["transfers"][0]["overdue"] is True
    ok(
        seeded,
        "custody status CUS-01 received --on 2026-04-02 --received-mass-kg 2000",
        actor="receiver",
    )
    report = report_payload(seeded, "custody_aging", "custody aging --as-of 2026-04-03")
    assert report["open_count"] == 0 and report["received_count"] == 1
    assert err(seeded, "custody aging --as-of 2026-04-03 --max-days -1") == ("negative_value")


def test_hazardous_summary_report(seeded: Runner) -> None:
    active_contract(seeded)
    assigned_batch(seeded)
    add_hazard(seeded)
    add_hazard(
        seeded,
        "HAZ-02",
        **{"--hazard-class": "oil", "--mass-kg": "30", "--containment": "ibc"},
    )
    report = report_payload(seeded, "hazardous_summary", "hazlot summary --as-of 2026-03-01")
    assert report["open_count"] == 2 and report["overdue_count"] == 0
    assert report["open_mass_grams"] == 40_000
    classes = {row["hazard_class"]: row for row in report["by_class"]}
    assert classes["oil"]["mass_kg"] == "30.000"
    report = report_payload(
        seeded,
        "hazardous_summary",
        "hazlot summary --as-of 2026-12-31 --max-storage-days 180",
        expect=1,
    )
    assert report["overdue_count"] == 2 and report["overdue_found"] is True
    ok(seeded, "hazlot status HAZ-01 contained")
    ok(seeded, "hazlot status HAZ-01 treated --on 2026-06-01", actor="ehs")
    report = report_payload(
        seeded, "hazardous_summary", "hazlot summary --as-of 2026-12-31", expect=1
    )
    assert report["open_count"] == 1 and report["closed_count"] == 1


def test_contract_performance_report(seeded: Runner) -> None:
    active_contract(seeded)
    processing_batch(seeded)
    full_recovery(seeded)
    report = report_payload(seeded, "contract_performance", "recycler performance")
    row = report["contracts"][0]
    assert row["judged_recovery_rate_bp"] == 9500
    assert row["meets_target"] is True
    assert row["gate_fees_cents"] == 24_000  # 2 t at $120/t
    # Verified value: glass 1400kg@$40 + alu 300@$800 + silicon 200@$500
    # + hazardous stated $25 = 5600 + 24000 + 10000 + 2500 cents.
    assert row["verified_value_cents"] == 42_100
    assert row["net_cents"] == 42_100 - 24_000
    ok(seeded, "eolbatch status EOL-01 processed")
    ok(
        seeded,
        "recyclecert add CERT-01 --batch EOL-01 --issuer ReGlass" " --issued-on 2026-02-15",
    )
    report = report_payload(seeded, "contract_performance", "recycler performance --contract RC-01")
    assert report["contracts"][0]["certificate_count"] == 1
    assert err(seeded, "recycler performance --contract RC-99") == ("recycling_contract_not_found")


def test_circularity_summary_and_window(seeded: Runner) -> None:
    active_contract(seeded)
    processing_batch(seeded)
    full_recovery(seeded)
    add_hazard(seeded)
    ok(seeded, "eolbatch status EOL-01 processed")
    ok(
        seeded,
        "recyclecert add CERT-01 --batch EOL-01 --issuer ReGlass" " --issued-on 2026-02-15",
    )
    ok(seeded, "recyclecert status CERT-01 verified --on 2026-02-16", actor="auditor")
    report = report_payload(seeded, "circularity_summary", "recyclecert summary")
    assert report["batch_count"] == 1 and report["unit_count"] == 100
    assert report["recovery_rate_bp"] == 9500
    assert report["open_hazardous_lots"] == 1
    assert report["verified_certificates"] == 1
    assert report["certified_recovered_grams"] == 1_900_000
    assert report["by_status"] == [{"status": "processed", "batch_count": 1}]
    windowed = report_payload(
        seeded,
        "circularity_summary",
        "recyclecert summary --from 2026-03-01 --to 2026-03-31",
    )
    assert windowed["batch_count"] == 0 and windowed["recovery_rate_bp"] is None
    assert err(seeded, "recyclecert summary --from 2026-03-31 --to 2026-03-01") == "bad_period"


def test_recycling_reports_empty_and_text(seeded: Runner) -> None:
    report = report_payload(seeded, "recovery_rate", "recovery rate")
    assert report["batch_count"] == 0 and report["recovery_rate_bp"] is None
    report = report_payload(seeded, "circularity_summary", "recyclecert summary")
    assert report["batch_count"] == 0
    active_contract(seeded)
    processing_batch(seeded)
    full_recovery(seeded)
    for text in (
        "recycler list",
        "eolbatch list",
        "recovery list",
        "custody list",
        "recovery rate",
        "eolbatch mass-balance",
        "recycler performance",
        "custody aging --as-of 2026-03-01",
        "hazlot summary --as-of 2026-03-01",
        "recyclecert summary",
        "eolbatch show EOL-01",
    ):
        status, _payload, output = seeded(*text.split(), as_json=False)
        assert status == 0, (text, output)
        assert output.strip(), text


def test_recycling_audit_trail(seeded: Runner) -> None:
    active_contract(seeded)
    processing_batch(seeded)
    verified_recovery(seeded)
    status, payload, _ = seeded("audit", "--entity", "eol_batch", "--code", "EOL-01")
    assert status == 0
    actions = [entry["action"] for entry in payload["audit"]]  # type: ignore[index]
    assert "eolbatch.add" in actions
    assert "eolbatch.assign" in actions
    assert actions.count("eolbatch.status") >= 3  # stored, transit, recycler, processing
    status, payload, _ = seeded("audit", "--entity", "material_recovery", "--code", "REC-01")
    assert status == 0
    actions = [entry["action"] for entry in payload["audit"]]  # type: ignore[index]
    assert actions == ["recovery.add", "recovery.status"]
