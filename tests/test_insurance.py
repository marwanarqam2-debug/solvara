"""Insurance policies, claims, deductible/limit rules and reporting."""

import json
from pathlib import Path

from tests.conftest import Runner, command
from tests.test_indexation import err, ok

POLICY_DEFAULTS = {
    "--site": "SITE-01",
    "--insurer": "ShieldMutual",
    "--kind": "property",
    "--starts-on": "2026-01-01",
    "--ends-on": "2027-01-01",
    "--premium-usd": "5000",
    "--deductible-usd": "1000",
    "--cover-limit-usd": "100000",
}


def add_policy(run: Runner, code: str = "POL-01", **over: str | None) -> dict:  # type: ignore[type-arg]
    status, payload, _ = command(run, ("policy", "add"), POLICY_DEFAULTS, code, **over)
    assert status == 0, payload
    return payload["policy"]  # type: ignore[index,return-value]


def add_claim(run: Runner, code: str = "ICL-01", **over: str) -> dict:  # type: ignore[type-arg]
    defaults = {
        "--policy": "POL-01",
        "--title": "StormDamage",
        "--claimed-usd": "20000",
    }
    status, payload, _ = command(run, ("insclaim", "add"), defaults, code, **over)
    assert status == 0, payload
    return payload["insclaim"]  # type: ignore[index,return-value]


def test_policy_scopes_and_presentation(seeded: Runner) -> None:
    site_policy = add_policy(seeded)
    assert site_policy["scope"] == "site"
    assert site_policy["site"] == "SITE-01"
    assert site_policy["asset"] is None
    assert site_policy["in_force"] is True
    assert site_policy["remaining_cents"] == 10_000_000
    assert site_policy["committed_cents"] == 0
    asset_policy = add_policy(
        seeded, "POL-02", **{"--site": "", "--asset": "PV-01", "--kind": "cyber"}
    )
    assert asset_policy["scope"] == "asset"
    assert asset_policy["site"] == "SITE-01"  # derived through the asset
    assert asset_policy["asset"] == "PV-01"
    both = add_policy(seeded, "POL-03", **{"--asset": "BAT-01", "--kind": "liability"})
    assert both["scope"] == "asset"
    shown = ok(seeded, "policy show POL-01 --as-of 2026-07-01")["policy"]
    assert shown["days_remaining"] == 184
    assert shown["premium_usd"] == "5000.00"
    listed = ok(seeded, "policy list --as-of 2026-07-01 --site SITE-01")["policies"]
    assert [p["code"] for p in listed] == ["POL-01", "POL-02", "POL-03"]
    by_asset = ok(seeded, "policy list --as-of 2026-07-01 --asset PV-01")["policies"]
    assert [p["code"] for p in by_asset] == ["POL-02"]
    by_kind = ok(seeded, "policy list --as-of 2026-07-01 --kind liability")["policies"]
    assert [p["code"] for p in by_kind] == ["POL-03"]
    before = ok(seeded, "policy show POL-01 --as-of 2025-12-01")["policy"]
    assert before["in_force"] is False


def test_policy_validation_errors(seeded: Runner) -> None:
    cases = [
        ({"--site": ""}, "cover_scope_required"),
        ({"--ends-on": "2026-01-01"}, "bad_period"),
        ({"--premium-usd": "-1"}, "negative_value"),
        ({"--deductible-usd": "100001"}, "deductible_exceeds_limit"),
        ({"--cover-limit-usd": "0"}, "non_positive_value"),
        ({"--insurer": " "}, "blank_value"),
        ({"--site": "SITE-99"}, "site_not_found"),
        ({"--asset": "PV-99"}, "asset_not_found"),
    ]
    for index, (over, code) in enumerate(cases):
        status, payload, _ = command(
            seeded, ("policy", "add"), POLICY_DEFAULTS, f"POL-B{index}", **over
        )
        assert payload["error"] == code, over  # type: ignore[index]
        assert status in (1, 2)
    ok(seeded, "site add SITE-02 --name SouthField --kind solar --grid-limit-kw 500")
    status, payload, _ = command(
        seeded,
        ("policy", "add"),
        POLICY_DEFAULTS,
        "POL-X",
        **{"--site": "SITE-02", "--asset": "PV-01"},
    )
    assert status == 2
    assert payload["error"] == "asset_site_mismatch"  # type: ignore[index]
    add_policy(seeded)
    status, payload, _ = command(seeded, ("policy", "add"), POLICY_DEFAULTS, "POL-01")
    assert payload["error"] == "duplicate_code"  # type: ignore[index]
    assert err(seeded, "policy show POL-99 --as-of 2026-01-01") == "insurance_policy_not_found"


def test_claim_lifecycle_deductible_and_remaining_cover(seeded: Runner) -> None:
    add_policy(seeded)
    claim = add_claim(seeded, **{"--incident-ref": "INC-2026-014"})
    assert claim["status"] == "draft"
    assert claim["incident_ref"] == "INC-2026-014"
    assert claim["net_payable_cents"] is None
    submitted = ok(seeded, "insclaim submit ICL-01 --on 2026-03-01")["insclaim"]
    assert submitted["submitted_by"] == "ops.lead"
    assert submitted["submitted_on"] == "2026-03-01"
    assert err(seeded, "insclaim submit ICL-01 --on 2026-03-02") == "bad_transition"
    # The submitter cannot decide their own claim.
    assert err(seeded, "insclaim approve ICL-01 --on 2026-03-10") == "segregation_of_duties"
    approved = ok(
        seeded,
        "insclaim approve ICL-01 --on 2026-03-10 --approved-usd 15000 --note Partial",
        actor="finance.lead",
    )["insclaim"]
    assert approved["approved_cents"] == 1_500_000
    assert approved["deductible_cents"] == 100_000  # the 1000 USD deductible
    assert approved["net_payable_cents"] == 1_400_000
    assert approved["net_payable_usd"] == "14000.00"
    policy = ok(seeded, "policy show POL-01 --as-of 2026-03-11")["policy"]
    assert policy["committed_cents"] == 1_400_000
    assert policy["remaining_cents"] == 8_600_000
    settled = ok(seeded, "insclaim settle ICL-01 --on 2026-03-20", actor="finance.lead")
    assert settled["insclaim"]["status"] == "settled"
    assert settled["insclaim"]["settled_on"] == "2026-03-20"
    assert err(seeded, "insclaim settle ICL-01", actor="finance.lead") == "already_in_status"
    # Settled money stays committed against the limit.
    policy = ok(seeded, "policy show POL-01 --as-of 2026-04-01")["policy"]
    assert policy["remaining_cents"] == 8_600_000


def test_claim_approval_defaults_and_small_claim_deductible(seeded: Runner) -> None:
    add_policy(seeded)
    add_claim(seeded, "ICL-SMALL", **{"--claimed-usd": "800"})
    ok(seeded, "insclaim submit ICL-SMALL --on 2026-02-01")
    approved = ok(seeded, "insclaim approve ICL-SMALL --on 2026-02-05", actor="finance.lead")[
        "insclaim"
    ]
    # Approval defaults to the claimed amount; the deductible swallows
    # a claim smaller than itself and the insurer pays nothing.
    assert approved["approved_cents"] == 80_000
    assert approved["deductible_cents"] == 80_000
    assert approved["net_payable_cents"] == 0
    policy = ok(seeded, "policy show POL-01 --as-of 2026-02-06")["policy"]
    assert policy["remaining_cents"] == 10_000_000


def test_claim_limit_enforced_at_submit_and_decision(seeded: Runner) -> None:
    add_policy(seeded, **{"--cover-limit-usd": "10000", "--deductible-usd": "1000"})
    # Net exposure 20000-1000 exceeds the 10000 limit at submission.
    add_claim(seeded, "ICL-BIG")
    assert err(seeded, "insclaim submit ICL-BIG --on 2026-03-01") == "exceeds_cover_limit"
    ok(seeded, "insclaim withdraw ICL-BIG")
    # Two claims that each fit alone cannot both be approved past the limit.
    add_claim(seeded, "ICL-A", **{"--claimed-usd": "9000"})
    add_claim(seeded, "ICL-B", **{"--claimed-usd": "9000"})
    ok(seeded, "insclaim submit ICL-A --on 2026-03-01")
    ok(seeded, "insclaim submit ICL-B --on 2026-03-01")
    first = ok(seeded, "insclaim approve ICL-A --on 2026-03-05", actor="finance.lead")
    assert first["insclaim"]["net_payable_cents"] == 800_000
    # Remaining is 2000; approving ICL-B in full would pay 8000 net.
    assert (
        err(seeded, "insclaim approve ICL-B --on 2026-03-06", actor="finance.lead")
        == "exceeds_cover_limit"
    )
    # A reduced approval that fits the remaining limit succeeds:
    # gross 3000 less 1000 deductible = 2000 net, exactly the remainder.
    reduced = ok(
        seeded,
        "insclaim approve ICL-B --on 2026-03-06 --approved-usd 3000",
        actor="finance.lead",
    )["insclaim"]
    assert reduced["net_payable_cents"] == 200_000
    policy = ok(seeded, "policy show POL-01 --as-of 2026-03-07")["policy"]
    assert policy["remaining_cents"] == 0


def test_claim_rejection_withdrawal_and_date_order(seeded: Runner) -> None:
    add_policy(seeded)
    add_claim(seeded, "ICL-R")
    assert (
        err(seeded, "insclaim approve ICL-R --on 2026-03-01", actor="finance.lead")
        == "bad_transition"
    )
    ok(seeded, "insclaim submit ICL-R --on 2026-03-10")
    assert (
        err(seeded, "insclaim reject ICL-R --on 2026-03-01", actor="finance.lead")
        == "bad_date_order"
    )
    assert (
        err(
            seeded,
            "insclaim approve ICL-R --on 2026-03-11 --approved-usd 20001",
            actor="finance.lead",
        )
        == "bad_amount"
    )
    rejected = ok(
        seeded,
        "insclaim reject ICL-R --on 2026-03-11 --note ExcludedPeril",
        actor="finance.lead",
    )["insclaim"]
    assert rejected["status"] == "rejected"
    assert rejected["approved_cents"] is None
    assert rejected["decision_note"] == "ExcludedPeril"
    assert err(seeded, "insclaim withdraw ICL-R") == "bad_transition"
    add_claim(seeded, "ICL-W")
    withdrawn = ok(seeded, "insclaim withdraw ICL-W")["insclaim"]
    assert withdrawn["status"] == "withdrawn"
    listed = ok(seeded, "insclaim list --policy POL-01")["insclaims"]
    assert [c["code"] for c in listed] == ["ICL-R", "ICL-W"]  # submitted first
    rejected_only = ok(seeded, "insclaim list --status rejected")["insclaims"]
    assert [c["code"] for c in rejected_only] == ["ICL-R"]
    shown = ok(seeded, "insclaim show ICL-R")["insclaim"]
    assert shown["decided_by"] == "finance.lead"
    assert err(seeded, "insclaim show ICL-99") == "insurance_claim_not_found"


def test_claim_submit_outside_cover_and_closed_policy(seeded: Runner) -> None:
    add_policy(seeded)
    add_claim(seeded, "ICL-EARLY")
    assert err(seeded, "insclaim submit ICL-EARLY --on 2025-12-31") == "outside_cover"
    assert err(seeded, "insclaim submit ICL-EARLY --on 2027-01-01") == "outside_cover"
    ok(seeded, "insclaim submit ICL-EARLY --on 2026-12-31")
    # Voiding is refused while a claim is submitted or approved.
    assert err(seeded, "policy status POL-01 void") == "open_claims"
    ok(seeded, "insclaim withdraw ICL-EARLY")
    voided = ok(seeded, "policy status POL-01 void")["policy"]
    assert voided["status"] == "void"
    assert voided["in_force"] is False
    status, payload, _ = command(
        seeded,
        ("insclaim", "add"),
        {"--policy": "POL-01", "--title": "Late", "--claimed-usd": "10"},
        "ICL-LATE",
    )
    assert status == 1
    assert payload["error"] == "policy_closed"  # type: ignore[index]
    assert err(seeded, "policy status POL-01 active") == "bad_transition"
    assert err(seeded, "policy status POL-01 void") == "already_in_status"


def test_policy_expiry_guard_and_expiring_report(seeded: Runner) -> None:
    add_policy(seeded, "POL-SOON", **{"--ends-on": "2026-08-01", "--premium-usd": "2000"})
    add_policy(
        seeded,
        "POL-LAPSED",
        **{
            "--kind": "cyber",
            "--starts-on": "2025-01-01",
            "--ends-on": "2026-05-01",
            "--premium-usd": "3000",
        },
    )
    add_policy(seeded, "POL-FAR", **{"--kind": "liability", "--ends-on": "2030-01-01"})
    assert err(seeded, "policy status POL-SOON expired --on 2026-07-01") == "not_ended"
    assert err(seeded, "policy status POL-SOON expired") == "not_ended"
    status, payload, _ = seeded(
        "policy", "expiring", "--as-of", "2026-06-01", "--within-days", "90"
    )
    assert status == 1  # POL-LAPSED is active on paper past its end
    report = payload["expiring"]  # type: ignore[index]
    assert report["lapsed_count"] == 1
    assert [p["code"] for p in report["policies"]] == ["POL-LAPSED", "POL-SOON"]
    assert report["premium_at_risk_cents"] == 500_000
    expired = ok(seeded, "policy status POL-LAPSED expired --on 2026-06-01")["policy"]
    assert expired["status"] == "expired"
    status, payload, _ = seeded(
        "policy", "expiring", "--as-of", "2026-06-01", "--within-days", "90"
    )
    assert status == 0
    assert [p["code"] for p in payload["expiring"]["policies"]] == ["POL-SOON"]  # type: ignore[index]
    assert err(seeded, "policy expiring --as-of 2026-06-01 --within-days=-5") == ("negative_value")


def test_coverage_report_uninsured_assets_and_liability(seeded: Runner) -> None:
    # PV-01 and BAT-01 operate at SITE-01 with no cover at all.
    status, payload, _ = seeded("policy", "coverage", "--as-of", "2026-06-01")
    assert status == 1
    report = payload["coverage"]  # type: ignore[index]
    assert report["operating_assets"] == 2
    assert report["insured_assets"] == 0
    assert [a["asset"] for a in report["uninsured_assets"]] == ["BAT-01", "PV-01"]
    assert report["sites_without_liability"] == ["SITE-01"]
    # An asset-named property policy covers only that asset.
    add_policy(seeded, "POL-PV", **{"--site": "", "--asset": "PV-01"})
    status, payload, _ = seeded("policy", "coverage", "--as-of", "2026-06-01")
    report = payload["coverage"]  # type: ignore[index]
    assert [a["asset"] for a in report["uninsured_assets"]] == ["BAT-01"]
    # A liability policy does not cover assets, but closes the site gap.
    add_policy(seeded, "POL-LIAB", **{"--kind": "liability"})
    status, payload, _ = seeded("policy", "coverage", "--as-of", "2026-06-01")
    report = payload["coverage"]  # type: ignore[index]
    assert report["sites_without_liability"] == []
    assert report["uninsured_count"] == 1
    # Site-wide property cover insures every operating asset at the site.
    add_policy(seeded, "POL-SITE")
    status, payload, _ = seeded("policy", "coverage", "--as-of", "2026-06-01")
    assert status == 0
    assert payload["coverage"]["insured_assets"] == 2  # type: ignore[index]
    # After the policies end, the gaps reopen.
    status, payload, _ = seeded("policy", "coverage", "--as-of", "2027-06-01")
    assert status == 1
    assert payload["coverage"]["uninsured_count"] == 2  # type: ignore[index]


def test_claim_ageing_buckets_and_stale_flag(seeded: Runner) -> None:
    add_policy(seeded)
    add_claim(seeded, "ICL-OLD", **{"--claimed-usd": "5000"})
    ok(seeded, "insclaim submit ICL-OLD --on 2026-01-10")
    add_claim(seeded, "ICL-MID", **{"--claimed-usd": "6000"})
    ok(seeded, "insclaim submit ICL-MID --on 2026-03-20")
    add_claim(seeded, "ICL-NEW", **{"--claimed-usd": "7000"})
    ok(seeded, "insclaim submit ICL-NEW --on 2026-05-25")
    add_claim(seeded, "ICL-APPR", **{"--claimed-usd": "9000"})
    ok(seeded, "insclaim submit ICL-APPR --on 2026-04-01")
    ok(seeded, "insclaim approve ICL-APPR --on 2026-04-20", actor="finance.lead")
    add_claim(seeded, "ICL-DRAFT", **{"--claimed-usd": "1000"})
    status, payload, _ = seeded("insclaim", "ageing", "--as-of", "2026-06-01")
    assert status == 1  # ICL-OLD has waited 142 days
    report = payload["ageing"]  # type: ignore[index]
    assert report["open_claims"] == 4
    assert report["draft_claims"] == 1
    assert report["stale_count"] == 1
    buckets = {b["bucket"]: b for b in report["buckets"]}
    assert buckets["0-30"]["claims"] == 1  # ICL-NEW, 7 days
    assert buckets["31-60"]["claims"] == 1  # ICL-APPR, 42 days since decision
    assert buckets["61-90"]["claims"] == 1  # ICL-MID, 73 days
    assert buckets["91+"]["claims"] == 1  # ICL-OLD
    assert buckets["91+"]["claimed_cents"] == 500_000
    assert buckets["31-60"]["net_payable_cents"] == 800_000
    assert [c["code"] for c in report["claims"]] == [
        "ICL-OLD",
        "ICL-MID",
        "ICL-APPR",
        "ICL-NEW",
    ]
    assert report["claims"][0]["age_days"] == 142
    assert report["claims"][0]["stale"] is True
    # Before any submission the report is clean but a future-dated
    # as-of relative to activity is refused once claims exist.
    assert err(seeded, "insclaim ageing --as-of 2026-01-01") == "bad_date_order"
    ok(seeded, "insclaim withdraw ICL-OLD")
    status, payload, _ = seeded("insclaim", "ageing", "--as-of", "2026-06-01")
    assert status == 0
    assert payload["ageing"]["stale_count"] == 0  # type: ignore[index]


def test_insurance_text_output_and_claim_validation(seeded: Runner) -> None:
    add_policy(seeded)
    status, _, text = seeded("policy", "list", "--as-of", "2026-06-01", as_json=False)
    assert status == 0
    assert "POL-01" in text and "ShieldMutual" in text
    status, _, text = seeded("policy", "coverage", "--as-of", "2026-06-01", as_json=False)
    assert status == 1
    assert "uninsured_count: 0" in text  # site-wide property cover
    status, payload, _ = command(
        seeded,
        ("insclaim", "add"),
        {"--policy": "POL-99", "--title": "X", "--claimed-usd": "10"},
        "ICL-X",
    )
    assert payload["error"] == "insurance_policy_not_found"  # type: ignore[index]
    status, payload, _ = command(
        seeded,
        ("insclaim", "add"),
        {"--policy": "POL-01", "--title": "X", "--claimed-usd": "0"},
        "ICL-X",
    )
    assert payload["error"] == "non_positive_value"  # type: ignore[index]
    add_claim(seeded, "ICL-01")
    status, payload, _ = command(
        seeded,
        ("insclaim", "add"),
        {"--policy": "POL-01", "--title": "Again", "--claimed-usd": "10"},
        "ICL-01",
    )
    assert payload["error"] == "duplicate_code"  # type: ignore[index]


def test_new_registers_export_and_audit(seeded: Runner, tmp_path: Path) -> None:
    from tests.test_leases import active_lease, add_permit

    active_lease(seeded, "LSE-01", **{"--ends-on": "2026-03-01"})
    ok(seeded, "lease schedule LSE-01")
    add_permit(seeded, "SP-01", **{"--issued-on": "2026-01-01"})
    add_policy(seeded)
    add_claim(seeded)
    export_path = tmp_path / "export.json"
    assert seeded("export", str(export_path))[0] == 0
    document = json.loads(export_path.read_text())
    assert document["schema_version"] == 19
    tables = document["tables"]
    assert [row["code"] for row in tables["land_leases"]] == ["LSE-01"]
    assert len(tables["lease_payments"]) == 2
    assert [row["code"] for row in tables["site_permits"]] == ["SP-01"]
    assert [row["code"] for row in tables["insurance_policies"]] == ["POL-01"]
    assert [row["code"] for row in tables["insurance_claims"]] == ["ICL-01"]
    assert seeded("verify", str(export_path))[0] == 0
    audit = ok(seeded, "audit --entity land_lease --code LSE-01")["audit"]
    assert [entry["action"] for entry in audit] == [
        "lease.add",
        "lease.status",
        "lease.schedule",
    ]
    assert all(entry["actor"] == "ops.lead" for entry in audit)
    claim_audit = ok(seeded, "audit --entity insurance_claim")["audit"]
    assert [entry["action"] for entry in claim_audit] == ["insclaim.add"]


def test_viewer_cannot_mutate_new_registers(seeded: Runner) -> None:
    ok(seeded, "user add ADMIN-01 --name Admin --role admin")
    ok(seeded, "user add VIEW-01 --name Viewer --role viewer", actor="ADMIN-01")
    # Reads stay open to the viewer; every new mutation is refused.
    status, _, _ = seeded("lease", "list", "--as-of", "2026-01-01", actor="VIEW-01")
    assert status == 0
    for argv in (
        (
            "lease",
            "add",
            "LSE-V",
            "--site",
            "SITE-01",
            "--landlord",
            "Acme",
            "--parcel",
            "P-V",
            "--area-m2",
            "100",
            "--starts-on",
            "2026-01-01",
            "--ends-on",
            "2027-01-01",
            "--annual-rent-usd",
            "100",
        ),
        (
            "sitepermit",
            "add",
            "SP-V",
            "--site",
            "SITE-01",
            "--kind",
            "other",
            "--authority",
            "Council",
            "--reference",
            "R-V",
        ),
        (
            "policy",
            "add",
            "POL-V",
            "--site",
            "SITE-01",
            "--insurer",
            "Shield",
            "--kind",
            "cyber",
            "--starts-on",
            "2026-01-01",
            "--ends-on",
            "2027-01-01",
            "--premium-usd",
            "10",
            "--cover-limit-usd",
            "100",
        ),
        ("insclaim", "add", "ICL-V", "--policy", "POL-01", "--title", "X", "--claimed-usd", "10"),
    ):
        status, payload, _ = seeded(*argv, actor="VIEW-01")
        assert status == 1, argv
        assert payload["error"] == "viewer_read_only", argv  # type: ignore[index]


def test_policy_closed_site_asset_and_claim_paths(seeded: Runner) -> None:
    ok(seeded, "site add SITE-OLD --name OldField --kind solar --grid-limit-kw 10")
    ok(seeded, "site status SITE-OLD decommissioned")
    status, payload, _ = command(
        seeded, ("policy", "add"), POLICY_DEFAULTS, "POL-OLD", **{"--site": "SITE-OLD"}
    )
    assert payload["error"] == "site_closed"  # type: ignore[index]
    ok(
        seeded,
        "asset add PV-OLD --site SITE-01 --kind solar_array --name OldArray" " --rated-kw 10",
    )
    ok(seeded, "asset status PV-OLD decommissioned")
    status, payload, _ = command(
        seeded,
        ("policy", "add"),
        POLICY_DEFAULTS,
        "POL-OLD2",
        **{"--site": "", "--asset": "PV-OLD"},
    )
    assert payload["error"] == "asset_closed"  # type: ignore[index]
    add_policy(seeded)
    add_claim(seeded, "ICL-DRAFT")
    assert err(seeded, "insclaim settle ICL-DRAFT") == "bad_transition"
    # A draft claim does not block voiding, but then cannot be submitted.
    ok(seeded, "policy status POL-01 void")
    assert err(seeded, "insclaim submit ICL-DRAFT --on 2026-03-01") == "policy_closed"


def test_settle_date_order_and_undated_settlement(seeded: Runner) -> None:
    add_policy(seeded)
    add_claim(seeded)
    ok(seeded, "insclaim submit ICL-01 --on 2026-03-01")
    ok(seeded, "insclaim approve ICL-01 --on 2026-03-10", actor="finance.lead")
    assert (
        err(seeded, "insclaim settle ICL-01 --on 2026-03-05", actor="finance.lead")
        == "bad_date_order"
    )
    settled = ok(seeded, "insclaim settle ICL-01", actor="finance.lead")["insclaim"]
    assert settled["status"] == "settled"
    assert settled["settled_on"] is None
