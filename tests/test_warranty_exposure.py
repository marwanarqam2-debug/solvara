"""Unified warranty exposure report across asset/second-life/blade.

Every scenario is built through the CLI entry point, the way an
operator would create the registers, and read back through
``warranty exposure``. Asset claims carry no lodgement date in their
register, so their age runs from the creation date; tests that pin
asset claim age therefore anchor ``--as-of`` to the UTC creation day
instead of a fixed calendar date. Second-life and blade claims store
explicit claimed/reported dates and are pinned to fixed dates.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from tests.conftest import (
    Runner,
    assert_cli_surface,
    err,
    err_status,
    ok,
    sl_active_deployment,
    wr_active_blade,
)

AS_OF = "2026-07-01"


def _today() -> date:
    return datetime.now(timezone.utc).date()


def _report(run: Runner, *extra: str, as_of: str = AS_OF) -> tuple[int, dict]:  # type: ignore[type-arg]
    status, payload, _ = run("warranty", "exposure", "--as-of", as_of, *extra)
    assert status in (0, 1), payload
    return status, payload["warranty_exposure"]  # type: ignore[index,return-value]


def _ok_report(run: Runner, *extra: str, as_of: str = AS_OF) -> dict:  # type: ignore[type-arg]
    status, report = _report(run, *extra, as_of=as_of)
    assert status == 0, report
    return report


def _warranty(report: dict, code: str, family: str = "asset") -> dict:  # type: ignore[type-arg]
    rows = [w for w in report["warranties"] if w["code"] == code and w["family"] == family]
    assert len(rows) == 1, rows
    return rows[0]


def _claim(report: dict, code: str, family: str = "asset") -> dict:  # type: ignore[type-arg]
    rows = [c for c in report["claims"] if c["code"] == code and c["family"] == family]
    assert len(rows) == 1, rows
    return rows[0]


def _group(report: dict, key: str, label: str, value: str) -> dict:  # type: ignore[type-arg]
    rows = [r for r in report[key] if r[label] == value]
    assert len(rows) == 1, rows
    return rows[0]


def _asset_warranty(
    run: Runner,
    code: str = "WAR-01",
    *,
    asset: str = "PV-01",
    provider: str = "PanelCo",
    kind: str = "full",
    starts: str = "2026-01-01",
    ends: str = "2028-01-01",
    limit_usd: str | None = "1000",
) -> dict:  # type: ignore[type-arg]
    argv = [
        "warranty",
        "add",
        code,
        "--asset",
        asset,
        "--provider",
        provider,
        "--kind",
        kind,
        "--starts-on",
        starts,
        "--ends-on",
        ends,
    ]
    if limit_usd is not None:
        argv += ["--claim-limit-usd", limit_usd]
    status, payload, _ = run(*argv)
    assert status == 0, argv
    return payload["warranty"]  # type: ignore[index,return-value]


def _asset_claim(
    run: Runner,
    code: str = "CLM-01",
    *,
    warranty: str = "WAR-01",
    usd: str = "400",
    submit_on: str | None = "2026-06-01",
    approve_usd: str | None = None,
    settle: bool = False,
    reject: bool = False,
    withdraw: bool = False,
) -> dict:  # type: ignore[type-arg]
    ok(run, f"claim add {code} --warranty {warranty} --title Claim{code} --claimed-usd {usd}")
    if withdraw and submit_on is None:
        return ok(run, f"claim withdraw {code}")["claim"]
    if submit_on is not None:
        ok(run, f"claim submit {code} --on {submit_on}")
    if reject:
        return ok(run, f"claim reject {code}", actor="finance.lead")["claim"]
    if withdraw:
        return ok(run, f"claim withdraw {code}")["claim"]
    if approve_usd is not None or settle:
        argv = f"claim approve {code}"
        if approve_usd is not None:
            argv += f" --approved-usd {approve_usd}"
        ok(run, argv, actor="finance.lead")
    if settle:
        return ok(run, f"claim settle {code}", actor="finance.lead")["claim"]
    return ok(run, f"claim show {code}")["claim"]


def _sl_warranty(
    run: Runner,
    code: str = "SLW-01",
    *,
    provider: str = "CellCo",
    starts: str = "2026-02-01",
    ends: str = "2028-02-01",
    limit_usd: str = "5000",
    activate: bool = True,
) -> dict:  # type: ignore[type-arg]
    ok(
        run,
        f"slwarranty add {code} --deployment DEP-01 --provider {provider}"
        f" --starts-on {starts} --ends-on {ends} --coverage-percent 80"
        f" --capacity-floor-percent 65 --claim-limit-usd {limit_usd}",
    )
    if activate:
        return ok(run, f"slwarranty status {code} active")["sl_warranty"]
    return ok(run, f"slwarranty show {code}")["sl_warranty"]


def _sl_claim(
    run: Runner,
    code: str = "SLC-01",
    *,
    warranty: str = "SLW-01",
    usd: str = "2000",
    claimed_on: str = "2026-06-01",
    moves: tuple[str, ...] = (),
) -> dict:  # type: ignore[type-arg]
    ok(
        run,
        f"slclaim add {code} --warranty {warranty} --kind defect"
        f" --claimed-on {claimed_on} --measured-soh-percent 60 --claimed-usd {usd}",
    )
    for move in moves:
        actor = "qa.lead" if move in ("approved", "rejected") else "ops.lead"
        ok(run, f"slclaim status {code} {move} --on {claimed_on}", actor=actor)
    return ok(run, f"slclaim show {code}")["sl_warranty_claim"]


def _blade_warranty(
    run: Runner,
    code: str = "BW-01",
    *,
    provider: str = "BladeOEM",
    kind: str = "blade",
    starts: str = "2026-01-01",
    ends: str = "2028-01-01",
    limit_usd: str = "100000",
    deductible_usd: str = "1000",
    activate: bool = True,
) -> dict:  # type: ignore[type-arg]
    ok(
        run,
        f"bladewarranty add {code} --blade BL-01 --provider {provider} --kind {kind}"
        f" --starts-on {starts} --ends-on {ends} --limit-usd {limit_usd}"
        f" --deductible-usd {deductible_usd}",
    )
    if activate:
        return ok(run, f"bladewarranty status {code} active")["blade_warranty"]
    return ok(run, f"bladewarranty show {code}")["blade_warranty"]


def _blade_claim(
    run: Runner,
    code: str = "BC-01",
    *,
    warranty: str = "BW-01",
    usd: str = "11500",
    reported_on: str = "2026-03-20",
    submit: bool = False,
    approve_usd: str | None = None,
    settle_usd: str | None = None,
    reject: bool = False,
    withdraw: bool = False,
) -> dict:  # type: ignore[type-arg]
    ok(
        run,
        f"bladeclaim add {code} --warranty {warranty}"
        f" --claimed-usd {usd} --reported-on {reported_on}",
    )
    if withdraw and not submit:
        return ok(run, f"bladeclaim status {code} withdrawn")["blade_warranty_claim"]
    if submit or approve_usd is not None or settle_usd is not None or reject:
        ok(run, f"bladeclaim status {code} submitted")
    if reject:
        ok(run, f"bladeclaim status {code} rejected --on {reported_on}", actor="ops.two")
    if withdraw:
        ok(run, f"bladeclaim status {code} withdrawn")
    if approve_usd is not None or settle_usd is not None:
        ok(
            run,
            f"bladeclaim status {code} approved --on {reported_on}"
            f" --amount-usd {approve_usd or usd}",
            actor="ops.two",
        )
    if settle_usd is not None:
        ok(
            run,
            f"bladeclaim status {code} settled --on {reported_on} --amount-usd {settle_usd}",
            actor="ops.two",
        )
    return ok(run, f"bladeclaim show {code}")["blade_warranty_claim"]


def test_empty_report_is_clean_and_complete(seeded: Runner) -> None:
    report = _ok_report(seeded)
    assert report["as_of"] == AS_OF
    assert report["site"] is None and report["supplier"] is None
    assert report["family"] is None
    assert report["within_days"] == 90 and report["stale_days"] == 30
    assert report["warranty_count"] == 0 and report["claim_count"] == 0
    assert report["open_claim_count"] == 0 and report["stale_claim_count"] == 0
    assert report["has_stale_claims"] is False
    assert report["has_exposure_concern"] is False
    assert report["mean_open_age_days"] is None
    assert report["max_open_age_days"] is None
    assert report["future_dated_open_claims"] == 0
    totals = report["totals"]
    assert totals["warranties"] == 0 and totals["in_force"] == 0
    assert totals["in_force_limit_cents"] == 0
    assert totals["remaining_cents"] == 0
    assert totals["limit_used_bp"] is None
    assert totals["claimed_cents"] == 0 and totals["recovered_cents"] == 0
    assert totals["approval_share_bp"] is None
    assert totals["recovery_share_bp"] is None
    assert report["by_family"] == [] and report["by_supplier"] == []
    assert report["by_site"] == [] and report["by_status"] == []
    assert [r["stage"] for r in report["by_stage"]] == [
        "draft",
        "undecided",
        "approved",
        "recovered",
        "rejected",
        "withdrawn",
        "closed",
    ]
    assert all(r["claims"] == 0 for r in report["by_stage"])
    assert [r["bucket"] for r in report["by_age_bucket"]] == [
        "future",
        "0-30",
        "31-60",
        "61-90",
        "91+",
    ]
    assert report["expiring_soon"] == [] and report["stale_claims"] == []
    assert report["warranties"] == [] and report["claims"] == []


def test_cli_surface_classification() -> None:
    assert_cli_surface(set(), {"warranty exposure"})


@pytest.mark.parametrize(
    ("starts", "ends", "as_of", "classification", "days_remaining"),
    [
        ("2026-01-01", "2028-01-01", "2026-07-01", "in_force", 549),
        ("2026-07-01", "2028-01-01", "2026-07-01", "in_force", 549),
        ("2026-07-02", "2028-01-01", "2026-07-01", "not_started", 549),
        ("2025-01-01", "2026-07-01", "2026-07-01", "expired", 0),
        ("2025-01-01", "2026-06-30", "2026-07-01", "expired", -1),
        ("2025-01-01", "2026-01-01", "2026-07-01", "expired", -181),
        ("2027-01-01", "2028-01-01", "2026-07-01", "not_started", 549),
        ("2026-01-01", "2026-07-02", "2026-07-01", "in_force", 1),
    ],
)
def test_classification_window_boundaries(
    seeded: Runner,
    starts: str,
    ends: str,
    as_of: str,
    classification: str,
    days_remaining: int,
) -> None:
    _asset_warranty(seeded, starts=starts, ends=ends)
    report = _ok_report(seeded, as_of=as_of)
    row = _warranty(report, "WAR-01")
    assert row["classification"] == classification
    assert row["days_remaining"] == days_remaining
    assert report["totals"][classification] == 1
    if classification != "in_force":
        assert row["expiring_soon"] is False
        assert report["totals"]["in_force_limit_cents"] == 0


@pytest.mark.parametrize(
    ("ends", "within", "expiring"),
    [
        ("2026-07-02", "90", True),
        ("2026-09-29", "90", True),
        ("2026-09-30", "90", False),
        ("2026-09-29", "89", False),
        ("2026-09-29", "90", True),
        ("2026-07-02", "0", False),
        ("2026-07-02", "1", True),
        ("2028-01-01", "10000", True),
    ],
)
def test_expiring_soon_horizon_boundaries(
    seeded: Runner, ends: str, within: str, expiring: bool
) -> None:
    _asset_warranty(seeded, ends=ends)
    report = _ok_report(seeded, "--within-days", within)
    row = _warranty(report, "WAR-01")
    assert row["expiring_soon"] is expiring
    assert report["within_days"] == int(within)
    assert report["totals"]["expiring_soon"] == (1 if expiring else 0)
    assert [r["warranty"] for r in report["expiring_soon"]] == (["WAR-01"] if expiring else [])
    assert ("expiring_soon" in row["flags"]) is expiring
    if expiring:
        entry = report["expiring_soon"][0]
        assert entry["family"] == "asset" and entry["subject"] == "PV-01"
        assert entry["site"] == "SITE-01" and entry["supplier"] == "PanelCo"
        assert entry["ends_on"] == ends
        assert entry["remaining_cents"] == 100000
        assert entry["open_claims"] == 0


def test_void_warranty_is_closed_whatever_the_dates(seeded: Runner) -> None:
    _asset_warranty(seeded, ends="2026-08-01")
    ok(seeded, "warranty void WAR-01")
    report = _ok_report(seeded)
    row = _warranty(report, "WAR-01")
    assert row["status"] == "void" and row["classification"] == "closed"
    assert row["expiring_soon"] is False
    assert report["totals"]["closed"] == 1
    assert report["totals"]["in_force_limit_cents"] == 0
    # The limit is still stated on the row itself.
    assert row["limit_cents"] == 100000 and row["remaining_cents"] == 100000


def test_unlimited_in_force_cover_is_flagged_not_summed(seeded: Runner) -> None:
    _asset_warranty(seeded, limit_usd=None)
    _asset_warranty(seeded, "WAR-02", asset="BAT-01", provider="CellCo", limit_usd="500")
    report = _ok_report(seeded)
    row = _warranty(report, "WAR-01")
    assert row["limit_cents"] is None and row["remaining_cents"] is None
    assert row["limit_used_bp"] is None
    assert row["flags"] == ["unlimited"]
    totals = report["totals"]
    assert totals["in_force"] == 2 and totals["unlimited_in_force"] == 1
    assert totals["in_force_limit_cents"] == 50000
    assert totals["remaining_cents"] == 50000
    assert totals["limit_used_bp"] == 0


def test_asset_claim_money_by_stage(seeded: Runner) -> None:
    _asset_warranty(seeded, limit_usd="10000")
    _asset_claim(seeded, "CLM-DRAFT", usd="100", submit_on=None)
    _asset_claim(seeded, "CLM-OPEN", usd="200")
    _asset_claim(seeded, "CLM-APPR", usd="400", approve_usd="350")
    _asset_claim(seeded, "CLM-SETT", usd="500", approve_usd="450", settle=True)
    _asset_claim(seeded, "CLM-REJ", usd="300", reject=True)
    _asset_claim(seeded, "CLM-WD", usd="150", withdraw=True)
    report = _ok_report(seeded)
    assert report["claim_count"] == 6
    # Draft is not lodged; submitted and approved are open.
    assert report["open_claim_count"] == 2
    draft = _claim(report, "CLM-DRAFT")
    assert draft["stage"] == "draft" and draft["is_open"] is False
    assert draft["age_bucket"] is None and draft["stale"] is False
    assert _claim(report, "CLM-OPEN")["stage"] == "undecided"
    approved = _claim(report, "CLM-APPR")
    assert approved["stage"] == "approved" and approved["is_open"] is True
    assert approved["approved_cents"] == 35000
    assert approved["pending_cents"] == 35000
    assert approved["recovered_cents"] == 0
    assert approved["committed_cents"] == 35000
    settled = _claim(report, "CLM-SETT")
    assert settled["stage"] == "recovered" and settled["is_open"] is False
    assert settled["recovered_cents"] == 45000
    assert settled["pending_cents"] == 0
    assert _claim(report, "CLM-REJ")["stage"] == "rejected"
    assert _claim(report, "CLM-REJ")["approved_cents"] is None
    assert _claim(report, "CLM-WD")["stage"] == "withdrawn"
    totals = report["totals"]
    assert totals["claimed_cents"] == 165000
    assert totals["open_claimed_cents"] == 60000
    assert totals["approved_cents"] == 80000
    assert totals["committed_cents"] == 80000
    assert totals["recovered_cents"] == 45000
    assert totals["pending_recovery_cents"] == 35000
    assert totals["approval_share_bp"] == 4848
    assert totals["recovery_share_bp"] == 2727
    assert totals["in_force_limit_cents"] == 1000000
    assert totals["remaining_cents"] == 920000
    assert totals["limit_used_bp"] == 800
    row = _warranty(report, "WAR-01")
    assert row["claims"] == 6 and row["open_claims"] == 2
    assert row["claimed_cents"] == 165000
    assert row["open_claimed_cents"] == 60000
    assert row["committed_cents"] == 80000
    assert row["recovered_cents"] == 45000
    assert row["pending_recovery_cents"] == 35000
    assert row["remaining_cents"] == 920000
    assert row["limit_used_bp"] == 800
    stages = {r["stage"]: r for r in report["by_stage"]}
    assert stages["draft"]["claims"] == 1
    assert stages["undecided"]["claimed_cents"] == 20000
    assert stages["approved"]["open_claims"] == 1
    assert stages["recovered"]["recovered_cents"] == 45000
    assert stages["rejected"]["claims"] == 1
    assert stages["withdrawn"]["claims"] == 1
    assert stages["closed"]["claims"] == 0
    statuses = {(r["family"], r["status"]): r for r in report["by_status"]}
    assert statuses[("asset", "submitted")]["claims"] == 1
    assert statuses[("asset", "settled")]["recovered_cents"] == 45000
    assert statuses[("asset", "draft")]["open_claims"] == 0


def test_asset_claim_age_anchors_to_creation_day(seeded: Runner) -> None:
    today = _today()
    starts = (today - timedelta(days=400)).isoformat()
    ends = (today + timedelta(days=400)).isoformat()
    _asset_warranty(seeded, starts=starts, ends=ends, limit_usd="10000")
    _asset_claim(seeded, "CLM-OPEN", usd="200", submit_on=today.isoformat())
    _asset_claim(seeded, "CLM-DRAFT", usd="100", submit_on=None)
    # Exactly at the stale threshold: not stale, exit 0.
    status, report = _report(
        seeded, "--stale-days", "30", as_of=(today + timedelta(days=30)).isoformat()
    )
    assert status == 0 and report["has_stale_claims"] is False
    claim = _claim(report, "CLM-OPEN")
    assert claim["opened_on"] == today.isoformat()
    assert claim["age_days"] == 30 and claim["age_bucket"] == "0-30"
    assert report["mean_open_age_days"] == 30
    assert report["max_open_age_days"] == 30
    # One day past it: stale, exit 1, draft still never stale.
    status, report = _report(
        seeded, "--stale-days", "30", as_of=(today + timedelta(days=31)).isoformat()
    )
    assert status == 1 and report["has_stale_claims"] is True
    assert report["has_exposure_concern"] is True
    assert report["stale_claim_count"] == 1
    stale = report["stale_claims"][0]
    assert stale["claim"] == "CLM-OPEN" and stale["family"] == "asset"
    assert stale["warranty"] == "WAR-01" and stale["age_days"] == 31
    assert stale["status"] == "submitted" and stale["stage"] == "undecided"
    assert stale["claimed_cents"] == 20000 and stale["pending_cents"] == 0
    assert _claim(report, "CLM-DRAFT")["stale"] is False
    assert "stale_open_claims" in _warranty(report, "WAR-01")["flags"]
    buckets = {r["bucket"]: r for r in report["by_age_bucket"]}
    assert buckets["31-60"]["claims"] == 1
    assert buckets["31-60"]["stale_claims"] == 1
    # A wider threshold clears it again.
    status, report = _report(
        seeded, "--stale-days", "60", as_of=(today + timedelta(days=31)).isoformat()
    )
    assert status == 0 and report["stale_claim_count"] == 0


def test_expired_cover_with_open_claim_is_flagged(seeded: Runner) -> None:
    _asset_warranty(seeded, starts="2025-01-01", ends="2026-03-01", limit_usd="1000")
    _asset_claim(seeded, "CLM-01", usd="100", submit_on="2026-02-01")
    status, report = _report(seeded)
    row = _warranty(report, "WAR-01")
    assert row["classification"] == "expired"
    assert row["open_claims"] == 1
    assert "expired_with_open_claims" in row["flags"]
    assert report["totals"]["expired"] == 1
    assert report["totals"]["in_force_limit_cents"] == 0
    assert report["totals"]["open_claimed_cents"] == 10000
    # The asset claim was created today, after the as-of date, so it is
    # future-dated rather than stale: expiry alone never fails.
    assert status == 0
    assert report["future_dated_open_claims"] == 1
    assert _claim(report, "CLM-01")["age_bucket"] == "future"


def _two_site_fleet(run: Runner) -> None:
    ok(run, "site add SITE-02 --name SouthField --kind solar --grid-limit-kw 800")
    ok(
        run,
        "asset add PV-02 --site SITE-02 --kind solar_array --name Array2 --rated-kw 300",
    )
    _asset_warranty(run, "WAR-01", provider="PanelCo", limit_usd="1000")
    _asset_warranty(run, "WAR-02", asset="BAT-01", provider="CellCo", limit_usd="2000")
    _asset_warranty(
        run,
        "WAR-03",
        asset="PV-02",
        provider="PanelCo",
        ends="2026-08-15",
        limit_usd="3000",
    )
    _asset_claim(run, "CLM-01", warranty="WAR-01", usd="400", approve_usd="350", settle=True)
    _asset_claim(run, "CLM-02", warranty="WAR-02", usd="500", approve_usd="500")
    _asset_claim(run, "CLM-03", warranty="WAR-03", usd="600")


def test_supplier_site_family_filters_and_rollups(seeded: Runner) -> None:
    _two_site_fleet(seeded)
    report = _ok_report(seeded)
    assert report["warranty_count"] == 3 and report["claim_count"] == 3
    totals = report["totals"]
    assert totals["in_force_limit_cents"] == 600000
    assert totals["committed_cents"] == 85000
    assert totals["remaining_cents"] == 515000
    assert totals["recovered_cents"] == 35000
    assert totals["pending_recovery_cents"] == 50000
    assert totals["expiring_soon"] == 1
    panel = _group(report, "by_supplier", "supplier", "PanelCo")
    assert panel["warranties"] == 2 and panel["in_force"] == 2
    assert panel["in_force_limit_cents"] == 400000
    assert panel["committed_cents"] == 35000
    assert panel["remaining_cents"] == 365000
    assert panel["recovered_cents"] == 35000
    assert panel["open_claims"] == 1 and panel["expiring_soon"] == 1
    cell = _group(report, "by_supplier", "supplier", "CellCo")
    assert cell["pending_recovery_cents"] == 50000
    assert cell["remaining_cents"] == 150000
    site1 = _group(report, "by_site", "site", "SITE-01")
    assert site1["warranties"] == 2
    assert site1["in_force_limit_cents"] == 300000
    site2 = _group(report, "by_site", "site", "SITE-02")
    assert site2["warranties"] == 1 and site2["expiring_soon"] == 1
    assert site2["open_claimed_cents"] == 60000
    family = _group(report, "by_family", "family", "asset")
    assert family["warranties"] == 3
    # Every view reconciles with the totals.
    for key in ("by_supplier", "by_site", "by_family"):
        for field in (
            "warranties",
            "in_force_limit_cents",
            "committed_cents",
            "recovered_cents",
            "open_claims",
        ):
            assert sum(r[field] for r in report[key]) == totals[field], (key, field)
    # Filters narrow warranties and claims together.
    by_site = _ok_report(seeded, "--site", "SITE-02")
    assert by_site["site"] == "SITE-02"
    assert [w["code"] for w in by_site["warranties"]] == ["WAR-03"]
    assert [c["code"] for c in by_site["claims"]] == ["CLM-03"]
    assert by_site["totals"]["in_force_limit_cents"] == 300000
    by_supplier = _ok_report(seeded, "--supplier", "PanelCo")
    assert by_supplier["supplier"] == "PanelCo"
    assert by_supplier["warranty_count"] == 2
    assert by_supplier["claim_count"] == 2
    both = _ok_report(seeded, "--site", "SITE-01", "--supplier", "PanelCo")
    assert [w["code"] for w in both["warranties"]] == ["WAR-01"]
    none = _ok_report(seeded, "--supplier", "NoSuchCo")
    assert none["warranty_count"] == 0 and none["claim_count"] == 0
    assert none["totals"]["claimed_cents"] == 0
    fam = _ok_report(seeded, "--family", "blade")
    assert fam["family"] == "blade" and fam["warranty_count"] == 0


def test_report_errors(seeded: Runner) -> None:
    assert err(seeded, "warranty exposure --as-of 2026-13-01") != ""
    status, payload, _ = seeded("warranty", "exposure", "--as-of", "not-a-date")
    assert status == 2 and "error" in payload  # type: ignore[operator]
    assert err_status(seeded, "warranty exposure --as-of 2026-07-01 --site SITE-99")[0] in (1, 2)
    assert err(seeded, "warranty exposure --as-of 2026-07-01 --site bad!") == "bad_code"
    assert err(seeded, "warranty exposure --as-of 2026-07-01 --within-days -1") == "negative_value"
    assert (
        err(seeded, "warranty exposure --as-of 2026-07-01 --within-days 36501")
        == "days_out_of_range"
    )
    assert (
        err(seeded, "warranty exposure --as-of 2026-07-01 --stale-days -1") == "days_out_of_range"
    )
    assert (
        err(seeded, "warranty exposure --as-of 2026-07-01 --stale-days 36501")
        == "days_out_of_range"
    )
    with pytest.raises(SystemExit) as excinfo:
        seeded("warranty", "exposure", "--as-of", "2026-07-01", "--family", "pv")
    assert excinfo.value.code == 2
    with pytest.raises(SystemExit):
        seeded("warranty", "exposure", "--as-of", "2026-07-01", "--within-days", "1.5")
    with pytest.raises(SystemExit):
        seeded("warranty", "exposure")
    with pytest.raises(SystemExit):
        seeded("warranty", "exposure", "--as-of", "2026-07-01", "--stale-days", "soon")
    # Boundary values are accepted.
    _ok_report(seeded, "--within-days", "36500", "--stale-days", "36500")
    _ok_report(seeded, "--within-days", "0", "--stale-days", "0")
    _ok_report(seeded, as_of="9999-12-31")
    _ok_report(seeded, as_of="0001-01-01")


def test_text_output_and_read_only(seeded: Runner) -> None:
    _two_site_fleet(seeded)
    before = ok(seeded, "warranty list --as-of 2026-07-01")["warranties"]
    status, _, text = seeded("warranty", "exposure", "--as-of", "2026-07-01", as_json=False)
    assert status == 0
    assert "warranty exposure as of 2026-07-01: 3 warranties" in text
    assert "3 in force, 0 expired, 1 expiring within 90d" in text
    assert "supplier PanelCo: 2/2 in force" in text
    assert "supplier CellCo: 1/1 in force" in text
    assert "site SITE-01: 2/2 in force" in text
    assert "site SITE-02: 1/1 in force" in text
    assert "expiring asset WAR-03 (PanelCo, SITE-02) ends 2026-08-15" in text
    assert "STALE" not in text
    # Running it twice changes nothing in the registers.
    first = _ok_report(seeded)
    second = _ok_report(seeded)
    assert first == second
    after = ok(seeded, "warranty list --as-of 2026-07-01")["warranties"]
    assert before == after
    claims = ok(seeded, "claim list")["claims"]
    assert [c["code"] for c in claims] == ["CLM-01", "CLM-02", "CLM-03"]


def test_second_life_warranty_and_claim_stages(seeded: Runner) -> None:
    sl_active_deployment(seeded)
    _sl_warranty(seeded)
    _sl_claim(seeded, "SLC-OPEN", usd="500", claimed_on="2026-06-20")
    _sl_claim(seeded, "SLC-REVIEW", usd="400", claimed_on="2026-06-21", moves=("under_review",))
    _sl_claim(
        seeded, "SLC-APPR", usd="1000", claimed_on="2026-06-01", moves=("under_review", "approved")
    )
    _sl_claim(
        seeded,
        "SLC-PAID",
        usd="2000",
        claimed_on="2026-05-01",
        moves=("under_review", "approved", "paid"),
    )
    _sl_claim(
        seeded,
        "SLC-CLOSED",
        usd="300",
        claimed_on="2026-05-02",
        moves=("under_review", "approved", "paid", "closed"),
    )
    _sl_claim(seeded, "SLC-REJ", usd="200", claimed_on="2026-06-22", moves=("rejected",))
    _sl_claim(seeded, "SLC-SHUT", usd="100", claimed_on="2026-06-23", moves=("closed",))
    # Approved 1000 + paid 2000 + closed-after-paid 300 commits 3300 of
    # the 5000 limit even though the register only deducts paid money.
    status, report = _report(seeded, "--family", "second_life")
    assert status == 0
    row = _warranty(report, "SLW-01", "second_life")
    assert row["subject"] == "DEP-01" and row["site"] == "SITE-01"
    assert row["supplier"] == "CellCo" and row["kind"] == "second_life"
    assert row["classification"] == "in_force"
    assert row["limit_cents"] == 500000 and row["deductible_cents"] is None
    assert row["claims"] == 7 and row["open_claims"] == 3
    assert row["committed_cents"] == 330000
    assert row["recovered_cents"] == 230000
    assert row["pending_recovery_cents"] == 100000
    assert row["remaining_cents"] == 170000
    assert row["limit_used_bp"] == 6600
    assert _claim(report, "SLC-OPEN", "second_life")["stage"] == "undecided"
    assert _claim(report, "SLC-REVIEW", "second_life")["stage"] == "undecided"
    appr = _claim(report, "SLC-APPR", "second_life")
    assert appr["stage"] == "approved" and appr["approved_cents"] == 100000
    assert appr["pending_cents"] == 100000 and appr["age_days"] == 30
    paid = _claim(report, "SLC-PAID", "second_life")
    assert paid["stage"] == "recovered" and paid["recovered_cents"] == 200000
    closed_paid = _claim(report, "SLC-CLOSED", "second_life")
    assert closed_paid["status"] == "closed"
    assert closed_paid["stage"] == "recovered"
    assert closed_paid["recovered_cents"] == 30000
    assert _claim(report, "SLC-REJ", "second_life")["stage"] == "rejected"
    shut = _claim(report, "SLC-SHUT", "second_life")
    assert shut["stage"] == "closed" and shut["recovered_cents"] == 0
    assert shut["approved_cents"] is None
    totals = report["totals"]
    assert totals["claimed_cents"] == 450000
    assert totals["open_claimed_cents"] == 190000
    assert totals["approved_cents"] == 330000
    assert totals["recovery_share_bp"] == 5111
    # Age exactly 30 is not stale at the default threshold.
    assert report["stale_claim_count"] == 0


def test_second_life_status_classifications(seeded: Runner) -> None:
    sl_active_deployment(seeded)
    # Non-overlapping windows so several live registers can coexist.
    _sl_warranty(seeded, "SLW-DRAFT", starts="2030-01-01", ends="2031-01-01", activate=False)
    _sl_warranty(seeded, "SLW-SUSP", starts="2026-01-01", ends="2027-01-01")
    ok(seeded, "slwarranty status SLW-SUSP suspended")
    _sl_warranty(seeded, "SLW-EXP", starts="2024-01-01", ends="2025-01-01")
    ok(seeded, "slwarranty status SLW-EXP expired")
    _sl_warranty(seeded, "SLW-TERM", starts="2027-01-01", ends="2028-01-01")
    ok(seeded, "slwarranty status SLW-TERM terminated")
    _sl_warranty(seeded, "SLW-LAPSED", starts="2025-02-01", ends="2025-12-01")
    report = _ok_report(seeded, "--family", "second_life")
    classes = {w["code"]: w["classification"] for w in report["warranties"]}
    assert classes == {
        "SLW-DRAFT": "draft",
        "SLW-SUSP": "suspended",
        "SLW-EXP": "expired",
        "SLW-TERM": "closed",
        "SLW-LAPSED": "expired",
    }
    totals = report["totals"]
    assert totals["draft"] == 1 and totals["suspended"] == 1
    assert totals["expired"] == 2 and totals["closed"] == 1
    assert totals["in_force"] == 0 and totals["in_force_limit_cents"] == 0
    # A suspended warranty inside its window is not expiring cover.
    assert _warranty(report, "SLW-SUSP", "second_life")["expiring_soon"] is False
    # Reactivating the suspended register puts it in force.
    ok(seeded, "slwarranty status SLW-SUSP active")
    report = _ok_report(seeded, "--family", "second_life")
    assert _warranty(report, "SLW-SUSP", "second_life")["classification"] == "in_force"
    assert report["totals"]["in_force_limit_cents"] == 500000


def test_second_life_over_committed_limit_goes_negative(seeded: Runner) -> None:
    sl_active_deployment(seeded)
    _sl_warranty(seeded, limit_usd="1000")
    # Each claim fits the paid-only remaining limit; together the
    # approved money over-commits the warranty.
    _sl_claim(
        seeded, "SLC-01", usd="800", claimed_on="2026-06-25", moves=("under_review", "approved")
    )
    _sl_claim(
        seeded, "SLC-02", usd="800", claimed_on="2026-06-26", moves=("under_review", "approved")
    )
    report = _ok_report(seeded, "--family", "second_life")
    row = _warranty(report, "SLW-01", "second_life")
    assert row["committed_cents"] == 160000
    assert row["remaining_cents"] == -60000
    assert row["limit_used_bp"] == 16000
    assert "over_committed" in row["flags"]
    assert report["totals"]["remaining_cents"] == -60000
    # The register's own remaining limit still deducts paid only.
    shown = ok(seeded, "slwarranty show SLW-01")["sl_warranty"]
    assert shown["remaining_claim_cents"] == 100000


def test_blade_warranty_and_claim_money(run: Runner) -> None:
    wr_active_blade(run)
    _blade_warranty(run)
    _blade_claim(run, "BC-OPEN", usd="5000", reported_on="2026-06-25")
    _blade_claim(run, "BC-SUB", usd="4000", reported_on="2026-06-26", submit=True)
    _blade_claim(run, "BC-APPR", usd="11500", reported_on="2026-06-01", approve_usd="11000")
    _blade_claim(
        run,
        "BC-SETT",
        usd="11500",
        reported_on="2026-03-20",
        approve_usd="11000",
        settle_usd="10500",
    )
    _blade_claim(run, "BC-REJ", usd="2000", reported_on="2026-06-27", reject=True)
    _blade_claim(run, "BC-WD", usd="1000", reported_on="2026-06-28", withdraw=True)
    report = _ok_report(run, "--family", "blade")
    row = _warranty(report, "BW-01", "blade")
    assert row["subject"] == "BL-01" and row["site"] == "WIND-01"
    assert row["supplier"] == "BladeOEM" and row["kind"] == "blade"
    assert row["deductible_cents"] == 100000
    assert row["limit_cents"] == 10000000
    assert row["classification"] == "in_force"
    # Settled-short commits only the settled 10500, not approved 11000.
    assert row["committed_cents"] == 1100000 + 1050000
    assert row["recovered_cents"] == 1050000
    assert row["pending_recovery_cents"] == 1100000
    assert row["remaining_cents"] == 10000000 - 2150000
    assert row["open_claims"] == 3
    assert _claim(report, "BC-OPEN", "blade")["stage"] == "undecided"
    assert _claim(report, "BC-SUB", "blade")["stage"] == "undecided"
    appr = _claim(report, "BC-APPR", "blade")
    assert appr["stage"] == "approved" and appr["age_days"] == 30
    assert appr["stale"] is False
    sett = _claim(report, "BC-SETT", "blade")
    assert sett["stage"] == "recovered" and sett["approved_cents"] == 1100000
    assert sett["recovered_cents"] == 1050000 and sett["pending_cents"] == 0
    assert _claim(report, "BC-REJ", "blade")["stage"] == "rejected"
    assert _claim(report, "BC-WD", "blade")["stage"] == "withdrawn"
    totals = report["totals"]
    assert totals["claimed_cents"] == 3500000
    assert totals["approved_cents"] == 2200000
    assert totals["approval_share_bp"] == 6286
    assert totals["recovery_share_bp"] == 3000


def test_blade_status_classifications(run: Runner) -> None:
    wr_active_blade(run)
    _blade_warranty(
        run, "BW-DRAFT", kind="leading_edge", starts="2030-01-01", ends="2031-01-01", activate=False
    )
    _blade_warranty(run, "BW-SUSP", kind="repair", starts="2026-01-01", ends="2027-01-01")
    ok(run, "bladewarranty status BW-SUSP suspended")
    _blade_warranty(run, "BW-TERM", kind="full_service", starts="2027-01-01", ends="2028-01-01")
    ok(run, "bladewarranty status BW-TERM terminated")
    _blade_warranty(run, "BW-LIVE", kind="blade", starts="2026-01-01", ends="2026-08-01")
    report = _ok_report(run, "--family", "blade")
    classes = {w["code"]: w["classification"] for w in report["warranties"]}
    assert classes == {
        "BW-DRAFT": "draft",
        "BW-SUSP": "suspended",
        "BW-TERM": "closed",
        "BW-LIVE": "in_force",
    }
    live = _warranty(report, "BW-LIVE", "blade")
    assert live["expiring_soon"] is True and live["days_remaining"] == 31
    assert [r["warranty"] for r in report["expiring_soon"]] == ["BW-LIVE"]


@pytest.mark.parametrize(
    ("reported_on", "age", "bucket"),
    [
        ("2026-07-02", -1, "future"),
        ("2026-07-01", 0, "0-30"),
        ("2026-06-01", 30, "0-30"),
        ("2026-05-31", 31, "31-60"),
        ("2026-05-02", 60, "31-60"),
        ("2026-05-01", 61, "61-90"),
        ("2026-04-02", 90, "61-90"),
        ("2026-04-01", 91, "91+"),
        ("2026-01-01", 181, "91+"),
    ],
)
def test_open_claim_age_buckets(run: Runner, reported_on: str, age: int, bucket: str) -> None:
    wr_active_blade(run)
    _blade_warranty(
        run, starts="2025-01-01", ends="2028-01-01", limit_usd="1000000", deductible_usd="0"
    )
    _blade_claim(run, "BC-01", usd="100", reported_on=reported_on)
    status, report = _report(run, "--family", "blade", "--stale-days", "10000")
    assert status == 0
    claim = _claim(report, "BC-01", "blade")
    assert claim["age_days"] == age and claim["age_bucket"] == bucket
    assert claim["is_open"] is True and claim["stale"] is False
    buckets = {r["bucket"]: r["claims"] for r in report["by_age_bucket"]}
    assert buckets[bucket] == 1
    assert sum(buckets.values()) == 1
    if age < 0:
        assert report["future_dated_open_claims"] == 1
        assert report["mean_open_age_days"] is None
        assert report["max_open_age_days"] is None
    else:
        assert report["future_dated_open_claims"] == 0
        assert report["mean_open_age_days"] == age
        assert report["max_open_age_days"] == age


@pytest.mark.parametrize(
    ("reported_on", "stale_days", "stale"),
    [
        ("2026-06-01", "30", False),
        ("2026-05-31", "30", True),
        ("2026-07-01", "0", False),
        ("2026-06-30", "0", True),
        ("2026-07-02", "0", False),
        ("2026-01-01", "36500", False),
        ("2026-01-01", "180", True),
        ("2026-01-01", "181", False),
    ],
)
def test_stale_threshold_boundaries(
    run: Runner, reported_on: str, stale_days: str, stale: bool
) -> None:
    wr_active_blade(run)
    _blade_warranty(
        run, starts="2025-01-01", ends="2028-01-01", limit_usd="1000000", deductible_usd="0"
    )
    _blade_claim(run, "BC-01", usd="100", reported_on=reported_on)
    status, report = _report(run, "--stale-days", stale_days)
    assert status == (1 if stale else 0)
    assert report["has_stale_claims"] is stale
    assert report["stale_claim_count"] == (1 if stale else 0)
    assert _claim(report, "BC-01", "blade")["stale"] is stale
    if stale:
        entry = report["stale_claims"][0]
        assert entry["claim"] == "BC-01" and entry["supplier"] == "BladeOEM"
        assert entry["site"] == "WIND-01" and entry["opened_on"] == reported_on
        assert "stale_open_claims" in _warranty(report, "BW-01", "blade")["flags"]


def test_settled_and_rejected_claims_are_never_stale(run: Runner) -> None:
    wr_active_blade(run)
    _blade_warranty(
        run, starts="2025-01-01", ends="2028-01-01", limit_usd="1000000", deductible_usd="0"
    )
    _blade_claim(
        run, "BC-SETT", usd="1000", reported_on="2025-02-01", approve_usd="900", settle_usd="900"
    )
    _blade_claim(run, "BC-REJ", usd="1000", reported_on="2025-02-02", reject=True)
    _blade_claim(run, "BC-WD", usd="1000", reported_on="2025-02-03", withdraw=True)
    status, report = _report(run, "--stale-days", "0")
    assert status == 0 and report["stale_claim_count"] == 0
    assert report["open_claim_count"] == 0
    assert all(not c["stale"] for c in report["claims"])
    assert all(c["age_bucket"] is None for c in report["claims"])


def test_unified_report_across_all_three_registers(seeded: Runner) -> None:
    # One supplier name shared across registers rolls up together;
    # warranty codes may collide across registers without mixing.
    _asset_warranty(seeded, "WAR-01", provider="Acme", limit_usd="1000")
    _asset_claim(seeded, "CLM-01", warranty="WAR-01", usd="400", approve_usd="350", settle=True)
    sl_active_deployment(seeded)
    _sl_warranty(seeded, "WAR-01", provider="Acme", limit_usd="5000")
    _sl_claim(
        seeded,
        "CLM-01",
        warranty="WAR-01",
        usd="2000",
        claimed_on="2026-06-25",
        moves=("under_review", "approved"),
    )
    wr_active_blade(seeded)
    _blade_warranty(seeded, "WAR-01", provider="BladeOEM", limit_usd="10000", deductible_usd="100")
    _blade_claim(seeded, "CLM-01", warranty="WAR-01", usd="1000", reported_on="2026-06-26")
    report = _ok_report(seeded)
    assert report["warranty_count"] == 3 and report["claim_count"] == 3
    assert {w["family"] for w in report["warranties"]} == {
        "asset",
        "second_life",
        "blade",
    }
    # Each WAR-01 carries only its own register's claim money.
    assert _warranty(report, "WAR-01", "asset")["recovered_cents"] == 35000
    assert _warranty(report, "WAR-01", "asset")["claims"] == 1
    assert _warranty(report, "WAR-01", "second_life")["pending_recovery_cents"] == 200000
    assert _warranty(report, "WAR-01", "blade")["open_claimed_cents"] == 100000
    acme = _group(report, "by_supplier", "supplier", "Acme")
    assert acme["warranties"] == 2
    assert acme["in_force_limit_cents"] == 600000
    assert acme["committed_cents"] == 235000
    assert acme["remaining_cents"] == 365000
    assert acme["recovered_cents"] == 35000
    assert acme["pending_recovery_cents"] == 200000
    blade_oem = _group(report, "by_supplier", "supplier", "BladeOEM")
    assert blade_oem["warranties"] == 1 and blade_oem["open_claims"] == 1
    site1 = _group(report, "by_site", "site", "SITE-01")
    assert site1["warranties"] == 2
    wind = _group(report, "by_site", "site", "WIND-01")
    assert wind["warranties"] == 1
    totals = report["totals"]
    assert totals["in_force"] == 3
    assert totals["in_force_limit_cents"] == 1600000
    assert totals["claimed_cents"] == 340000
    assert totals["committed_cents"] == 235000
    assert totals["remaining_cents"] == 1365000
    for family in ("asset", "second_life", "blade"):
        group = _group(report, "by_family", "family", family)
        assert group["warranties"] == 1 and group["claims"] == 1
    # Site filter keeps asset + second-life, drops the blade site.
    filtered = _ok_report(seeded, "--site", "SITE-01")
    assert filtered["warranty_count"] == 2
    assert {w["family"] for w in filtered["warranties"]} == {"asset", "second_life"}
    # Supplier filter spans registers.
    filtered = _ok_report(seeded, "--supplier", "Acme")
    assert filtered["warranty_count"] == 2 and filtered["claim_count"] == 2


def test_stale_claim_in_any_register_fails_report(seeded: Runner) -> None:
    _asset_warranty(seeded, limit_usd="10000")
    _asset_claim(seeded, "CLM-01", usd="100", approve_usd="100", settle=True)
    sl_active_deployment(seeded)
    _sl_warranty(seeded)
    _sl_claim(seeded, "SLC-OLD", usd="500", claimed_on="2026-03-01")
    wr_active_blade(seeded)
    _blade_warranty(seeded)
    _blade_claim(seeded, "BC-NEW", usd="500", reported_on="2026-06-25")
    status, report = _report(seeded)
    assert status == 1
    assert [c["claim"] for c in report["stale_claims"]] == ["SLC-OLD"]
    assert report["stale_claims"][0]["age_days"] == 122
    # Filtering the stale register away clears the failure.
    status, _ = _report(seeded, "--family", "blade")
    assert status == 0
    status, _ = _report(seeded, "--site", "WIND-01")
    assert status == 0
    status, _, text = seeded("warranty", "exposure", "--as-of", AS_OF, as_json=False)
    assert status == 1
    assert "STALE CLAIMS" in text
    assert "stale second_life claim SLC-OLD on SLW-01" in text
    assert "age 122d" in text


def test_warranties_sorted_by_expiry_then_family(seeded: Runner) -> None:
    _asset_warranty(seeded, "WAR-LATE", ends="2030-01-01")
    _asset_warranty(seeded, "WAR-EARLY", asset="BAT-01", ends="2027-01-01")
    _asset_warranty(
        seeded, "WAR-MID", asset="BAT-01", provider="CellCo", starts="2026-06-01", ends="2028-06-01"
    )
    report = _ok_report(seeded)
    assert [w["code"] for w in report["warranties"]] == [
        "WAR-EARLY",
        "WAR-MID",
        "WAR-LATE",
    ]
    assert [r["supplier"] for r in report["by_supplier"]] == ["CellCo", "PanelCo"]


def test_generated_asset_fleet_reconciles(seeded: Runner) -> None:
    """Deterministic generated fleet; expectations summed independently."""
    ok(seeded, "site add SITE-02 --name SouthField --kind solar --grid-limit-kw 800")
    ok(seeded, "asset add PV-02 --site SITE-02 --kind solar_array --name Array2 --rated-kw 300")
    suppliers = ["PanelCo", "CellCo", "PanelCo", "VoltCo"]
    assets = ["PV-01", "BAT-01", "PV-02", "PV-01"]
    expected = {
        "warranties": 0,
        "in_force": 0,
        "expired": 0,
        "expiring_soon": 0,
        "in_force_limit_cents": 0,
        "claimed_cents": 0,
        "committed_cents": 0,
        "recovered_cents": 0,
        "pending_recovery_cents": 0,
        "open_claims": 0,
        "open_claimed_cents": 0,
    }
    per_supplier: dict[str, dict[str, int]] = {}
    for index in range(12):
        code = f"WAR-{index:02d}"
        supplier = suppliers[index % len(suppliers)]
        limit_usd = 1000 + 250 * index
        # Ends spread across expired / expiring / long-dated cover.
        ends = ["2026-03-01", "2026-08-01", "2029-01-01"][index % 3]
        starts = "2025-01-01" if ends == "2026-03-01" else "2026-01-01"
        _asset_warranty(
            seeded,
            code,
            asset=assets[index % len(assets)],
            provider=supplier,
            starts=starts,
            ends=ends,
            limit_usd=str(limit_usd),
        )
        bucket = per_supplier.setdefault(
            supplier, {"warranties": 0, "in_force_limit_cents": 0, "committed_cents": 0}
        )
        bucket["warranties"] += 1
        expected["warranties"] += 1
        if ends == "2026-03-01":
            expected["expired"] += 1
        else:
            expected["in_force"] += 1
            expected["in_force_limit_cents"] += limit_usd * 100
            bucket["in_force_limit_cents"] += limit_usd * 100
            if ends == "2026-08-01":
                expected["expiring_soon"] += 1
        # One claim per warranty, cycling through the lifecycle.
        claimed_usd = 100 + 10 * index
        submit_on = "2026-02-01" if ends == "2026-03-01" else "2026-06-01"
        mode = index % 4
        if mode == 0:
            _asset_claim(
                seeded,
                f"CLM-{index:02d}",
                warranty=code,
                usd=str(claimed_usd),
                submit_on=submit_on,
                approve_usd=str(claimed_usd - 10),
                settle=True,
            )
            expected["committed_cents"] += (claimed_usd - 10) * 100
            expected["recovered_cents"] += (claimed_usd - 10) * 100
            bucket["committed_cents"] += (claimed_usd - 10) * 100
        elif mode == 1:
            _asset_claim(
                seeded,
                f"CLM-{index:02d}",
                warranty=code,
                usd=str(claimed_usd),
                submit_on=submit_on,
                approve_usd=str(claimed_usd - 5),
            )
            expected["committed_cents"] += (claimed_usd - 5) * 100
            expected["pending_recovery_cents"] += (claimed_usd - 5) * 100
            bucket["committed_cents"] += (claimed_usd - 5) * 100
            expected["open_claims"] += 1
            expected["open_claimed_cents"] += claimed_usd * 100
        elif mode == 2:
            _asset_claim(
                seeded, f"CLM-{index:02d}", warranty=code, usd=str(claimed_usd), submit_on=submit_on
            )
            expected["open_claims"] += 1
            expected["open_claimed_cents"] += claimed_usd * 100
        else:
            _asset_claim(
                seeded, f"CLM-{index:02d}", warranty=code, usd=str(claimed_usd), submit_on=None
            )
        expected["claimed_cents"] += claimed_usd * 100
    report = _ok_report(seeded)
    totals = report["totals"]
    for field, value in expected.items():
        assert totals[field] == value, field
    assert totals["remaining_cents"] == (
        expected["in_force_limit_cents"]
        - sum(
            w["committed_cents"] for w in report["warranties"] if w["classification"] == "in_force"
        )
    )
    for supplier, bucket in per_supplier.items():
        group = _group(report, "by_supplier", "supplier", supplier)
        for field, value in bucket.items():
            assert group[field] == value, (supplier, field)
    stages = {r["stage"]: r["claims"] for r in report["by_stage"]}
    assert stages == {
        "draft": 3,
        "undecided": 3,
        "approved": 3,
        "recovered": 3,
        "rejected": 0,
        "withdrawn": 0,
        "closed": 0,
    }
    assert len(report["expiring_soon"]) == expected["expiring_soon"]
    # Site split: PV-02 warranties are indexes 2, 6, 10.
    site2 = _group(report, "by_site", "site", "SITE-02")
    assert site2["warranties"] == 3
    site1 = _group(report, "by_site", "site", "SITE-01")
    assert site1["warranties"] == 9


def test_generated_claim_ages_and_stale_set(run: Runner) -> None:
    """Blade claims at generated ages; stale set computed independently."""
    wr_active_blade(run)
    _blade_warranty(
        run, starts="2025-01-01", ends="2029-01-01", limit_usd="10000000", deductible_usd="0"
    )
    as_of = date(2026, 7, 1)
    ages = [0, 1, 15, 30, 31, 45, 60, 61, 90, 91, 180, 365]
    for index, age in enumerate(ages):
        reported = (as_of - timedelta(days=age)).isoformat()
        _blade_claim(run, f"BC-{index:02d}", usd=str(100 + index), reported_on=reported)
    status, report = _report(run, "--stale-days", "30")
    assert status == 1
    expected_stale = {f"BC-{index:02d}" for index, age in enumerate(ages) if age > 30}
    assert {c["claim"] for c in report["stale_claims"]} == expected_stale
    assert report["stale_claim_count"] == len(expected_stale)
    assert report["open_claim_count"] == len(ages)
    assert report["max_open_age_days"] == 365
    assert report["mean_open_age_days"] == sum(ages) // len(ages)
    buckets = {r["bucket"]: r["claims"] for r in report["by_age_bucket"]}
    assert buckets == {
        "future": 0,
        "0-30": 4,
        "31-60": 3,
        "61-90": 2,
        "91+": 3,
    }
    for index, age in enumerate(ages):
        claim = _claim(report, f"BC-{index:02d}", "blade")
        assert claim["age_days"] == age
        assert claim["stale"] is (age > 30)
    # Raising the threshold past every age clears the failure.
    status, report = _report(run, "--stale-days", "365")
    assert status == 0 and report["stale_claim_count"] == 0
    status, report = _report(run, "--stale-days", "364")
    assert status == 1 and report["stale_claim_count"] == 1


@pytest.mark.parametrize("family", ["asset", "second_life", "blade"])
def test_family_filter_isolates_each_register(seeded: Runner, family: str) -> None:
    _asset_warranty(seeded, limit_usd="1000")
    sl_active_deployment(seeded)
    _sl_warranty(seeded)
    wr_active_blade(seeded)
    _blade_warranty(seeded)
    report = _ok_report(seeded, "--family", family)
    assert report["warranty_count"] == 1
    assert report["warranties"][0]["family"] == family
    assert [r["family"] for r in report["by_family"]] == [family]
    unfiltered = _ok_report(seeded)
    assert unfiltered["warranty_count"] == 3
    assert [r["family"] for r in unfiltered["by_family"]] == [
        "asset",
        "blade",
        "second_life",
    ]


def test_supplier_name_with_spaces_matches_exactly(seeded: Runner) -> None:
    _asset_warranty(seeded, "WAR-01", provider="PanelCo")
    status, payload, _ = seeded(
        "warranty",
        "add",
        "WAR-02",
        "--asset",
        "BAT-01",
        "--provider",
        "Panel Co Ltd",
        "--kind",
        "parts",
        "--starts-on",
        "2026-01-01",
        "--ends-on",
        "2028-01-01",
    )
    assert status == 0, payload
    report = _ok_report(seeded, "--supplier", "Panel Co Ltd")
    assert [w["code"] for w in report["warranties"]] == ["WAR-02"]
    assert report["supplier"] == "Panel Co Ltd"
    # Extra whitespace in the filter is normalised like provider names.
    report = _ok_report(seeded, "--supplier", "  Panel   Co Ltd ")
    assert [w["code"] for w in report["warranties"]] == ["WAR-02"]
    # Blank supplier is a validation error, not an empty report.
    status, payload, _ = seeded(
        "warranty", "exposure", "--as-of", "2026-07-01", "--supplier", "   "
    )
    assert status == 2
    assert payload["error"] == "blank_value"  # type: ignore[index]


@pytest.mark.parametrize("kind", ["parts", "labour", "full", "performance"])
def test_asset_warranty_kind_preserved(seeded: Runner, kind: str) -> None:
    _asset_warranty(seeded, kind=kind)
    row = _warranty(_ok_report(seeded), "WAR-01")
    assert row["kind"] == kind
    assert row["subject"] == "PV-01" and row["site"] == "SITE-01"
    assert row["deductible_cents"] is None
    assert row["claims"] == 0 and row["open_claims"] == 0
    assert row["claimed_cents"] == 0 and row["committed_cents"] == 0
    assert row["flags"] == []


def test_unlimited_cover_with_recovered_claim(seeded: Runner) -> None:
    _asset_warranty(seeded, limit_usd=None)
    _asset_claim(seeded, "CLM-01", usd="400", approve_usd="400", settle=True)
    _asset_warranty(seeded, "WAR-02", asset="BAT-01", provider="CellCo", limit_usd="1000")
    report = _ok_report(seeded)
    row = _warranty(report, "WAR-01")
    assert row["committed_cents"] == 40000 and row["recovered_cents"] == 40000
    assert row["remaining_cents"] is None and row["limit_used_bp"] is None
    assert row["flags"] == ["unlimited"]
    totals = report["totals"]
    # Committed money counts everywhere; remaining only against limits.
    assert totals["committed_cents"] == 40000
    assert totals["in_force_committed_cents"] == 40000
    assert totals["in_force_limit_cents"] == 100000
    assert totals["remaining_cents"] == 100000
    assert totals["limit_used_bp"] == 0
    assert totals["unlimited_in_force"] == 1


def test_not_started_and_suspended_limits_are_not_exposure(seeded: Runner) -> None:
    _asset_warranty(seeded, "WAR-FUTURE", starts="2026-07-15", ends="2026-08-15", limit_usd="9000")
    report = _ok_report(seeded, "--within-days", "365")
    row = _warranty(report, "WAR-FUTURE")
    assert row["classification"] == "not_started"
    assert row["expiring_soon"] is False
    assert report["expiring_soon"] == []
    assert report["totals"]["in_force_limit_cents"] == 0
    assert report["totals"]["not_started"] == 1
    # Once started, the same warranty is in force and expiring.
    report = _ok_report(seeded, "--within-days", "365", as_of="2026-07-15")
    row = _warranty(report, "WAR-FUTURE")
    assert row["classification"] == "in_force" and row["expiring_soon"] is True
    assert report["totals"]["in_force_limit_cents"] == 900000


def test_far_past_and_far_future_as_of(seeded: Runner) -> None:
    _asset_warranty(seeded, starts="2026-01-01", ends="2028-01-01")
    past = _ok_report(seeded, as_of="2020-01-01")
    assert _warranty(past, "WAR-01")["classification"] == "not_started"
    assert past["totals"]["in_force"] == 0
    future = _ok_report(seeded, as_of="2035-01-01")
    row = _warranty(future, "WAR-01")
    assert row["classification"] == "expired"
    assert row["days_remaining"] < 0
    assert future["totals"]["expired"] == 1
    assert future["totals"]["in_force_limit_cents"] == 0
    assert row["remaining_cents"] == 100000


def test_basis_point_rounding_is_half_up(run: Runner) -> None:
    wr_active_blade(run)
    _blade_warranty(run, limit_usd="100000", deductible_usd="0")
    # Recovered 1 cent of 4000 claimed is exactly 2.5 bp -> 3 half-up.
    _blade_claim(
        run, "BC-01", usd="40", reported_on="2026-06-01", approve_usd="0.01", settle_usd="0.01"
    )
    report = _ok_report(run, "--family", "blade")
    totals = report["totals"]
    assert totals["claimed_cents"] == 4000
    assert totals["recovered_cents"] == 1
    assert totals["recovery_share_bp"] == 3
    assert totals["approval_share_bp"] == 3
    # Limit used: 1 cent committed of a 10000000 cent limit is 0 bp.
    assert totals["limit_used_bp"] == 0
    row = _warranty(report, "BW-01", "blade")
    assert row["limit_used_bp"] == 0
    assert row["remaining_cents"] == 10000000 - 1


def test_mean_open_age_floors_and_max_tracks(run: Runner) -> None:
    wr_active_blade(run)
    _blade_warranty(
        run, starts="2025-01-01", ends="2029-01-01", limit_usd="1000000", deductible_usd="0"
    )
    _blade_claim(run, "BC-01", usd="100", reported_on="2026-06-30")
    _blade_claim(run, "BC-02", usd="100", reported_on="2026-06-29")
    _blade_claim(run, "BC-03", usd="100", reported_on="2026-06-20")
    report = _ok_report(run, "--stale-days", "365")
    # Ages 1, 2, 11: mean 14/3 floors to 4.
    assert report["mean_open_age_days"] == 4
    assert report["max_open_age_days"] == 11
    assert [c["code"] for c in report["claims"]] == ["BC-03", "BC-02", "BC-01"]


def test_expiring_list_ordered_by_expiry(seeded: Runner) -> None:
    _asset_warranty(seeded, "WAR-LATE", ends="2026-09-01", limit_usd="1000")
    _asset_warranty(
        seeded, "WAR-EARLY", asset="BAT-01", provider="CellCo", ends="2026-07-10", limit_usd="2000"
    )
    _asset_claim(seeded, "CLM-01", warranty="WAR-EARLY", usd="100")
    report = _ok_report(seeded)
    assert [r["warranty"] for r in report["expiring_soon"]] == [
        "WAR-EARLY",
        "WAR-LATE",
    ]
    early = report["expiring_soon"][0]
    assert early["days_remaining"] == 9
    assert early["remaining_cents"] == 200000
    assert early["open_claims"] == 1
    late = report["expiring_soon"][1]
    assert late["days_remaining"] == 62 and late["open_claims"] == 0


def test_rollup_rows_sorted_by_supplier_and_site(seeded: Runner) -> None:
    ok(seeded, "site add AAA-01 --name AaaField --kind solar --grid-limit-kw 100")
    ok(seeded, "asset add PV-09 --site AAA-01 --kind solar_array --name Array9 --rated-kw 100")
    _asset_warranty(seeded, "WAR-01", provider="ZetaCo")
    _asset_warranty(seeded, "WAR-02", asset="PV-09", provider="AlphaCo")
    _asset_warranty(seeded, "WAR-03", asset="BAT-01", provider="MidCo")
    report = _ok_report(seeded)
    assert [r["supplier"] for r in report["by_supplier"]] == [
        "AlphaCo",
        "MidCo",
        "ZetaCo",
    ]
    assert [r["site"] for r in report["by_site"]] == ["AAA-01", "SITE-01"]


def test_blade_deductible_is_stated_not_deducted(run: Runner) -> None:
    wr_active_blade(run)
    _blade_warranty(run, limit_usd="10000", deductible_usd="2500")
    _blade_claim(
        run, "BC-01", usd="5000", reported_on="2026-06-01", approve_usd="5000", settle_usd="5000"
    )
    report = _ok_report(run, "--family", "blade")
    row = _warranty(report, "BW-01", "blade")
    assert row["deductible_cents"] == 250000
    assert row["recovered_cents"] == 500000
    assert row["remaining_cents"] == 500000
    assert report["totals"]["recovery_share_bp"] == 10000


def test_stale_approved_claim_shows_pending_money(run: Runner) -> None:
    wr_active_blade(run)
    _blade_warranty(
        run, starts="2025-01-01", ends="2029-01-01", limit_usd="100000", deductible_usd="0"
    )
    _blade_claim(run, "BC-01", usd="5000", reported_on="2026-03-01", approve_usd="4500")
    status, report = _report(run, "--stale-days", "30")
    assert status == 1
    entry = report["stale_claims"][0]
    assert entry["stage"] == "approved" and entry["status"] == "approved"
    assert entry["claimed_cents"] == 500000
    assert entry["pending_cents"] == 450000
    assert entry["age_days"] == 122
    status, _, text = run(
        "warranty",
        "exposure",
        "--as-of",
        AS_OF,
        "--stale-days",
        "30",
        as_json=False,
    )
    assert status == 1
    assert "1 stale over 30d" in text
    assert "stale blade claim BC-01 on BW-01" in text
    assert "claimed 500000 cents" in text


def test_generated_supplier_site_matrix(seeded: Runner) -> None:
    """Generated warranties across suppliers/sites; matrix reconciles."""
    ok(seeded, "site add SITE-02 --name SouthField --kind solar --grid-limit-kw 800")
    ok(seeded, "asset add PV-02 --site SITE-02 --kind solar_array --name Array2 --rated-kw 300")
    suppliers = ["PanelCo", "CellCo", "VoltCo"]
    assets = [("PV-01", "SITE-01"), ("BAT-01", "SITE-01"), ("PV-02", "SITE-02")]
    matrix: dict[tuple[str, str], int] = {}
    for index in range(9):
        supplier = suppliers[index % 3]
        asset, site = assets[(index // 3) % 3]
        limit_usd = 500 * (index + 1)
        _asset_warranty(
            seeded,
            f"WAR-{index:02d}",
            asset=asset,
            provider=supplier,
            limit_usd=str(limit_usd),
        )
        matrix[(supplier, site)] = matrix.get((supplier, site), 0) + limit_usd * 100
    report = _ok_report(seeded)
    assert report["warranty_count"] == 9
    assert report["totals"]["in_force_limit_cents"] == sum(matrix.values())
    for supplier in suppliers:
        group = _group(report, "by_supplier", "supplier", supplier)
        assert group["warranties"] == 3
        assert group["in_force_limit_cents"] == sum(
            value for (name, _), value in matrix.items() if name == supplier
        )
    for site in ("SITE-01", "SITE-02"):
        group = _group(report, "by_site", "site", site)
        assert group["in_force_limit_cents"] == sum(
            value for (_, name), value in matrix.items() if name == site
        )
    assert _group(report, "by_site", "site", "SITE-01")["warranties"] == 6
    assert _group(report, "by_site", "site", "SITE-02")["warranties"] == 3
    # Each cell of the matrix is reachable through combined filters.
    for (supplier, site), limit in sorted(matrix.items()):
        cell = _ok_report(seeded, "--supplier", supplier, "--site", site)
        assert cell["totals"]["in_force_limit_cents"] == limit, (supplier, site)


def test_by_status_spans_registers_without_merging(seeded: Runner) -> None:
    _asset_warranty(seeded, limit_usd="10000")
    _asset_claim(seeded, "CLM-01", usd="100")
    _asset_claim(seeded, "CLM-02", usd="200", approve_usd="200", settle=True)
    wr_active_blade(seeded)
    _blade_warranty(seeded, limit_usd="10000", deductible_usd="0")
    _blade_claim(seeded, "BC-01", usd="300", reported_on="2026-06-25")
    _blade_claim(
        seeded, "BC-02", usd="400", reported_on="2026-06-26", approve_usd="400", settle_usd="400"
    )
    report = _ok_report(seeded)
    statuses = {(r["family"], r["status"]): r for r in report["by_status"]}
    assert statuses[("asset", "submitted")]["claimed_cents"] == 10000
    assert statuses[("asset", "settled")]["recovered_cents"] == 20000
    assert statuses[("blade", "reported")]["claimed_cents"] == 30000
    assert statuses[("blade", "settled")]["recovered_cents"] == 40000
    assert statuses[("blade", "reported")]["open_claims"] == 1
    # Settled in two registers is one recovered stage.
    stages = {r["stage"]: r for r in report["by_stage"]}
    assert stages["recovered"]["claims"] == 2
    assert stages["recovered"]["recovered_cents"] == 60000
    assert stages["undecided"]["claims"] == 2


def test_claim_on_voided_warranty_still_counted(seeded: Runner) -> None:
    _asset_warranty(seeded, limit_usd="10000")
    _asset_claim(seeded, "CLM-01", usd="400", approve_usd="350", settle=True)
    ok(seeded, "warranty void WAR-01")
    report = _ok_report(seeded)
    row = _warranty(report, "WAR-01")
    assert row["classification"] == "closed"
    assert row["recovered_cents"] == 35000
    assert row["remaining_cents"] == 1000000 - 35000
    totals = report["totals"]
    assert totals["recovered_cents"] == 35000
    assert totals["in_force_limit_cents"] == 0
    assert totals["remaining_cents"] == 0


def test_empty_filter_combination_is_clean(seeded: Runner) -> None:
    _asset_warranty(seeded)
    report = _ok_report(seeded, "--site", "SITE-01", "--family", "blade")
    assert report["warranty_count"] == 0 and report["claim_count"] == 0
    assert report["site"] == "SITE-01" and report["family"] == "blade"
    assert report["has_stale_claims"] is False
    report = _ok_report(seeded, "--supplier", "PanelCo", "--family", "second_life")
    assert report["warranty_count"] == 0


def test_second_life_expiring_cover_with_open_claim(seeded: Runner) -> None:
    sl_active_deployment(seeded)
    _sl_warranty(seeded, starts="2026-02-01", ends="2026-08-20", limit_usd="5000")
    _sl_claim(seeded, "SLC-01", usd="1000", claimed_on="2026-06-25")
    report = _ok_report(seeded, "--family", "second_life")
    row = _warranty(report, "SLW-01", "second_life")
    assert row["classification"] == "in_force"
    assert row["expiring_soon"] is True and row["days_remaining"] == 50
    assert row["flags"] == ["expiring_soon"]
    entry = report["expiring_soon"][0]
    assert entry["family"] == "second_life" and entry["subject"] == "DEP-01"
    assert entry["remaining_cents"] == 500000
    assert entry["open_claims"] == 1
    # Expiring with an open claim is surfaced, but only staleness fails.
    assert report["has_stale_claims"] is False
    # After the end date the same cover is expired with the claim open.
    status, report = _report(seeded, "--family", "second_life", as_of="2026-09-01")
    row = _warranty(report, "SLW-01", "second_life")
    assert row["classification"] == "expired"
    assert "expired_with_open_claims" in row["flags"]
    assert status == 1  # the claim is now 68 days old and stale
    assert report["stale_claims"][0]["claim"] == "SLC-01"


def test_generated_expiry_spread_counts(seeded: Runner) -> None:
    """Warranties ending at generated offsets; counts computed directly."""
    as_of = date(2026, 7, 1)
    offsets = [-365, -90, -1, 0, 1, 30, 90, 91, 365, 1825]
    for index, offset in enumerate(offsets):
        ends = as_of + timedelta(days=offset)
        starts = as_of - timedelta(days=730)
        _asset_warranty(
            seeded,
            f"WAR-{index:02d}",
            asset="PV-01" if index % 2 == 0 else "BAT-01",
            provider=f"Supplier{index % 3}",
            starts=starts.isoformat(),
            ends=ends.isoformat(),
            limit_usd="1000",
        )
    report = _ok_report(seeded, "--within-days", "90")
    totals = report["totals"]
    assert totals["warranties"] == len(offsets)
    assert totals["expired"] == sum(1 for o in offsets if o <= 0)
    assert totals["in_force"] == sum(1 for o in offsets if o > 0)
    assert totals["expiring_soon"] == sum(1 for o in offsets if 0 < o <= 90)
    assert totals["in_force_limit_cents"] == totals["in_force"] * 100000
    for index, offset in enumerate(offsets):
        row = _warranty(report, f"WAR-{index:02d}")
        assert row["days_remaining"] == offset
        assert row["classification"] == ("expired" if offset <= 0 else "in_force")
        assert row["expiring_soon"] is (0 < offset <= 90)
    # A zero horizon expires nothing soon; a wide one catches all live.
    report = _ok_report(seeded, "--within-days", "0")
    assert report["totals"]["expiring_soon"] == 0
    report = _ok_report(seeded, "--within-days", "36500")
    assert report["totals"]["expiring_soon"] == totals["in_force"]


def test_report_echoes_all_filter_parameters(seeded: Runner) -> None:
    _asset_warranty(seeded)
    report = _ok_report(
        seeded,
        "--site",
        "SITE-01",
        "--supplier",
        "PanelCo",
        "--family",
        "asset",
        "--within-days",
        "45",
        "--stale-days",
        "14",
        as_of="2026-07-01",
    )
    assert report["as_of"] == "2026-07-01"
    assert report["site"] == "SITE-01"
    assert report["supplier"] == "PanelCo"
    assert report["family"] == "asset"
    assert report["within_days"] == 45
    assert report["stale_days"] == 14
    assert report["warranty_count"] == 1
