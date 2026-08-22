"""LEP, life-extension assessments, warranties, claims and reports."""

from __future__ import annotations

from solvara.schema import SCHEMA_VERSION
from tests.conftest import (
    Runner,
    err,
    err_status,
    ok,
    wr_active_blade,
    wr_add_damage,
)


def _lep(run: Runner, code: str = "LEP-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "--blade": "BL-01",
        "--product": "shell",
        "--applied-on": "2026-03-18",
        "--coverage-m": "20",
        "--thickness-mm": "0.8",
        "--warranty-months": "60",
    }
    fields.update(over)
    argv = ["bladelep", "add", code]
    for flag, value in fields.items():
        argv += [flag, value]
    status, payload, _ = run(*argv)
    assert status == 0, argv
    return payload["blade_lep"]  # type: ignore[index,return-value]


def _assessment(run: Runner, code: str = "LA-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "--blade": "BL-01",
        "--assessed-on": "2026-04-01",
        "--method": "combined",
        "--remaining-years": "8.0",
        "--extension-years": "5.0",
        "--confidence-percent": "85",
        "--recommendation": "extend",
    }
    fields.update(over)
    argv = ["bladelife", "add", code]
    for flag, value in fields.items():
        argv += [flag, value]
    status, payload, _ = run(*argv)
    assert status == 0, argv
    return payload["blade_life_assessment"]  # type: ignore[index,return-value]


def _warranty(run: Runner, code: str = "BW-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "--blade": "BL-01",
        "--provider": "OEM",
        "--kind": "blade",
        "--starts-on": "2026-01-01",
        "--ends-on": "2028-01-01",
        "--limit-usd": "100000",
        "--deductible-usd": "1000",
    }
    fields.update(over)
    argv = ["bladewarranty", "add", code]
    for flag, value in fields.items():
        argv += [flag, value]
    status, payload, _ = run(*argv)
    assert status == 0, argv
    return payload["blade_warranty"]  # type: ignore[index,return-value]


def test_lep_coverage_warranty_and_single_live(run: Runner) -> None:
    wr_active_blade(run)
    # Coverage past the tip refused, not clamped.
    assert (
        err(
            run,
            "bladelep add LEP-01 --blade BL-01 --product shell"
            " --applied-on 2026-03-18 --coverage-m 60"
            " --thickness-mm 0.8 --warranty-months 60",
        )
        == "lep_past_tip"
    )
    lep = _lep(run)
    assert lep["coverage_bp"] == 3660
    assert lep["warranty_ends_on"] == "2031-03-18"
    # One live LEP per blade.
    assert (
        err(
            run,
            "bladelep add LEP-02 --blade BL-01 --product tape"
            " --applied-on 2026-04-01 --coverage-m 10"
            " --thickness-mm 0.5 --warranty-months 24",
        )
        == "lep_already_live"
    )
    assert err(run, "bladelep status LEP-01 verified --on 2026-03-20") == ("segregation_of_duties")
    ok(run, "bladelep status LEP-01 verified --on 2026-03-20", actor="ops.two")
    blade = ok(run, "blade show BL-01")["blade"]
    assert blade["lep_product"] == "shell"
    assert blade["lep_warranty_ends_on"] == "2031-03-18"
    # Removing frees the blade for a fresh application.
    ok(run, "bladelep status LEP-01 removed")
    _lep(run, "LEP-02", **{"--product": "tape", "--applied-on": "2026-05-01"})
    listed = ok(run, "bladelep list --blade BL-01 --status applied")["blade_leps"]
    assert [row["code"] for row in listed] == ["LEP-02"]


def test_life_extension_bounds_and_confirmation(run: Runner) -> None:
    wr_active_blade(run)
    # Extension past remaining life refused, not clamped.
    assert (
        err(
            run,
            "bladelife add LA-01 --blade BL-01"
            " --assessed-on 2026-04-01 --method combined"
            " --remaining-years 3.0 --extension-years 5.0"
            " --confidence-percent 85"
            " --recommendation extend",
        )
        == "extension_past_remaining"
    )
    assert (
        err(
            run,
            "bladelife add LA-01 --blade BL-01"
            " --assessed-on 2026-04-01 --method combined"
            " --remaining-years 8.0 --extension-years 0"
            " --confidence-percent 85"
            " --recommendation extend",
        )
        == "extension_required"
    )
    assert (
        err(
            run,
            "bladelife add LA-01 --blade BL-01"
            " --assessed-on 2026-04-01 --method combined"
            " --remaining-years 8.0 --extension-years 2.0"
            " --confidence-percent 85"
            " --recommendation monitor",
        )
        == "extension_not_allowed"
    )
    assessment = _assessment(run)
    assert assessment["design_end_on"] == "2030-06-01"
    assert assessment["extended_end_on"] == "2035-06-01"
    assert assessment["assessed_end_on"] == "2034-04-01"
    # Draft does not move the blade's extended end; confirmed does.
    assert ok(run, "blade show BL-01")["blade"]["extended_end_on"] == "2030-06-01"
    assert err(run, "bladelife status LA-01 confirmed --on 2026-04-05") == ("segregation_of_duties")
    ok(run, "bladelife status LA-01 confirmed --on 2026-04-05", actor="ops.two")
    blade = ok(run, "blade show BL-01")["blade"]
    assert blade["extended_end_on"] == "2035-06-01"
    assert blade["latest_recommendation"] == "extend"
    ok(run, "bladelife status LA-01 locked")
    assert err(run, "bladelife status LA-01 void") == "bad_transition"


def test_extend_over_critical_damage_refused(run: Runner) -> None:
    wr_active_blade(run)
    wr_add_damage(run, **{"--severity": "critical", "--damage-class": "crack"})
    assert (
        err(
            run,
            "bladelife add LA-01 --blade BL-01"
            " --assessed-on 2026-04-01 --method combined"
            " --remaining-years 8.0 --extension-years 5.0"
            " --confidence-percent 85"
            " --recommendation extend",
        )
        == "extend_over_critical_damage"
    )
    # A repair recommendation is still recordable.
    _assessment(
        run,
        **{"--extension-years": "0", "--recommendation": "repair"},
    )


def test_life_report_horizon_concern(run: Runner) -> None:
    wr_active_blade(run)
    status, payload, _ = run("bladelife", "report", "--as-of", "2027-01-01")
    assert status == 1
    report = payload["blade_life_report"]  # type: ignore[index]
    assert report["ends_within_horizon_count"] == 1
    assert report["unassessed_count"] == 1
    assert report["has_life_concern"] is True
    _assessment(run)
    ok(run, "bladelife status LA-01 confirmed --on 2026-04-05", actor="ops.two")
    status, payload, _ = run("bladelife", "report", "--as-of", "2027-01-01")
    assert status == 0
    assert payload["blade_life_report"]["extended_count"] == 1  # type: ignore[index]


def test_warranty_overlap_and_claim_bounds(run: Runner) -> None:
    wr_active_blade(run)
    _warranty(run)
    # Overlapping live window of the same kind refused.
    assert (
        err(
            run,
            "bladewarranty add BW-02 --blade BL-01 --provider OEM"
            " --kind blade --starts-on 2027-01-01 --ends-on 2029-01-01"
            " --limit-usd 50000 --deductible-usd 500",
        )
        == "warranty_overlap"
    )
    # A different kind may overlap; deductible past limit refused.
    _warranty(run, "BW-02", **{"--kind": "leading_edge"})
    assert (
        err(
            run,
            "bladewarranty add BW-03 --blade BL-01 --provider OEM"
            " --kind repair --starts-on 2026-01-01 --ends-on 2028-01-01"
            " --limit-usd 1000 --deductible-usd 1000",
        )
        == "deductible_past_limit"
    )
    # Claims need an active warranty inside its window.
    assert err(
        run, "bladeclaim add CL-01 --warranty BW-01" " --claimed-usd 11500 --reported-on 2026-03-20"
    ) == ("warranty_not_active")
    ok(run, "bladewarranty status BW-01 active")
    assert err(
        run, "bladeclaim add CL-01 --warranty BW-01" " --claimed-usd 11500 --reported-on 2029-03-20"
    ) == ("claim_outside_warranty")
    assert err(
        run,
        "bladeclaim add CL-01 --warranty BW-01" " --claimed-usd 100001 --reported-on 2026-03-20",
    ) == ("claim_past_limit")
    claim = ok(
        run,
        "bladeclaim add CL-01 --warranty BW-01 --claimed-usd 11500" " --reported-on 2026-03-20",
    )["blade_warranty_claim"]
    assert claim["payable_after_deductible_cents"] == 1050000
    ok(run, "bladeclaim status CL-01 submitted")
    # Approval second-person, bounded by the claim.
    assert err(run, "bladeclaim status CL-01 approved --amount-usd 11000") == (
        "segregation_of_duties"
    )
    assert (
        err(
            run,
            "bladeclaim status CL-01 approved --on 2026-03-28 --amount-usd 12000",
            actor="ops.two",
        )
        == "approved_past_claimed"
    )
    ok(
        run,
        "bladeclaim status CL-01 approved --on 2026-03-28 --amount-usd 11000",
        actor="ops.two",
    )
    assert (
        err(
            run,
            "bladeclaim status CL-01 settled --on 2026-04-02 --amount-usd 11001",
            actor="ops.two",
        )
        == "settled_past_approved"
    )
    ok(
        run,
        "bladeclaim status CL-01 settled --on 2026-04-02 --amount-usd 11000",
        actor="ops.two",
    )
    warranty = ok(run, "bladewarranty show BW-01")["blade_warranty"]
    assert warranty["settled_cents"] == 1100000
    assert warranty["remaining_limit_cents"] == 8900000
    assert warranty["open_claims"] == 0


def test_warranty_report_and_retire_guard(run: Runner) -> None:
    wr_active_blade(run)
    _warranty(run, **{"--ends-on": "2026-12-31"})
    ok(run, "bladewarranty status BW-01 active")
    ok(
        run,
        "bladeclaim add CL-01 --warranty BW-01 --claimed-usd 500" " --reported-on 2026-03-20",
    )
    status, payload, _ = run("bladewarranty", "report", "--as-of", "2026-06-01")
    assert status == 1
    report = payload["blade_warranty_report"]  # type: ignore[index]
    assert report["expiring_within_year_count"] == 1
    assert report["open_claims"] == 1
    # Blade cannot retire under an active warranty; warranty cannot
    # terminate under an open claim.
    assert err(run, "blade status BL-01 retired") == "blade_warranty_active"
    assert err(run, "bladewarranty status BW-01 terminated") == ("warranty_claims_open")
    ok(run, "bladeclaim status CL-01 withdrawn")
    ok(run, "bladewarranty status BW-01 terminated")
    ok(run, "blade status BL-01 retired")
    # Retired blade takes no new inspections.
    assert (
        err(
            run,
            "bladeinspect add IN-01 --blade BL-01 --method drone"
            " --inspected-on 2026-01-10 --inspector tech.a"
            " --coverage-percent 95 --findings-count 0 --wind-ms 5"
            " --crew-count 2",
        )
        == "blade_retired"
    )


def test_schema_and_cli_surface(run: Runner) -> None:
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    status, payload, _ = run("status")
    assert status == 0
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0
    assert payload["schema_version"] == 104  # type: ignore[index]
    wr_active_blade(run)
    # Text mode renders the blade table.
    status, _, text = run("blade", "list", as_json=False)
    assert status == 0
    assert "BL-01" in text
    status, _, text = run("blade", "report", "--as-of", "2026-01-01", as_json=False)
    assert status == 1  # active, never inspected
    assert "never inspected" in text
    assert err_status(run, "bladelep show LEP-99") == (
        1,
        "leading_edge_protection_not_found",
    )
