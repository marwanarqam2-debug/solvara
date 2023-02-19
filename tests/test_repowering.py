"""Repowering: segregation, completion effects, exact payback."""

from __future__ import annotations

from tests.conftest import Runner, add_second_site, err_status, january_settlement, ok


def draft(run: Runner, code: str = "REP-01", capex: str = "60", uplift: str = "25") -> dict:  # type: ignore[type-arg]
    return ok(
        run,
        f"repower add {code} --site SITE-01 --title Repower --capex-usd {capex}"
        f" --expected-uplift-percent {uplift}",
    )["repowering_project"]


def test_project_lines_and_capacity_delta(seeded: Runner) -> None:
    project = draft(seeded)
    assert project["status"] == "draft" and project["asset_count"] == 0
    assert project["capacity_delta_bp"] is None
    project = ok(
        seeded, "repower asset-add REP-01 --asset PV-01 --action replace --new-rated-kw 650"
    )["repowering_project"]
    assert project["capacity_delta_w"] == 150_000
    assert project["capacity_delta_bp"] == 3000  # +30%
    project = ok(seeded, "repower asset-add REP-01 --asset BAT-01 --action retire")[
        "repowering_project"
    ]
    assert project["old_rated_w"] == 750_000
    assert project["new_rated_w"] == 650_000
    assert project["capacity_delta_w"] == -100_000
    # Refurbish without a rating keeps the rating (after removing retire).
    ok(seeded, "repower asset-remove REP-01 --asset BAT-01")
    project = ok(seeded, "repower asset-add REP-01 --asset BAT-01 --action refurbish")[
        "repowering_project"
    ]
    line = next(a for a in project["assets"] if a["asset"] == "BAT-01")
    assert line["new_rated_w"] == line["old_rated_w"] == 250_000
    assert ok(seeded, "repower list --site SITE-01 --status draft")["count"] == 1
    assert ok(seeded, "repower show REP-01")["repowering_project"]["code"] == "REP-01"


def test_line_validation_and_double_booking(seeded: Runner) -> None:
    add_second_site(seeded)
    ok(
        seeded,
        "asset add PV-09 --site SITE-02 --kind solar_array --name Far --rated-kw 100",
    )
    draft(seeded)
    # Asset at another site: validation exit 2.
    assert err_status(seeded, "repower asset-add REP-01 --asset PV-09 --action retire") == (
        2,
        "asset_site_mismatch",
    )
    # Replace needs a rating; retire refuses one.
    assert err_status(seeded, "repower asset-add REP-01 --asset PV-01 --action replace") == (
        2,
        "rating_required",
    )
    assert err_status(
        seeded, "repower asset-add REP-01 --asset PV-01 --action retire --new-rated-kw 10"
    ) == (2, "rating_not_applicable")
    ok(seeded, "repower asset-add REP-01 --asset PV-01 --action replace --new-rated-kw 650")
    # Same asset twice, and in a second live project: conflicts.
    assert err_status(seeded, "repower asset-add REP-01 --asset PV-01 --action refurbish") == (
        1,
        "asset_in_project",
    )
    draft(seeded, "REP-02")
    assert err_status(seeded, "repower asset-add REP-02 --asset PV-01 --action refurbish") == (
        1,
        "asset_in_project",
    )
    assert err_status(seeded, "repower asset-remove REP-02 --asset BAT-01") == (
        1,
        "asset_not_in_project",
    )
    # Cancelling the first project frees the asset.
    ok(seeded, "repower cancel REP-01")
    ok(seeded, "repower asset-add REP-02 --asset PV-01 --action refurbish")
    # Lines are frozen once not draft.
    assert err_status(seeded, "repower asset-add REP-01 --asset BAT-01 --action retire") == (
        1,
        "already_in_status",
    )


def test_approval_segregation_and_empty_project(seeded: Runner) -> None:
    draft(seeded)
    # Empty project cannot be approved (checked after segregation).
    assert err_status(seeded, "repower approve REP-01", actor="finance.lead") == (
        1,
        "project_empty",
    )
    ok(seeded, "repower asset-add REP-01 --asset PV-01 --action replace --new-rated-kw 650")
    assert err_status(seeded, "repower approve REP-01") == (1, "segregation_of_duties")
    approved = ok(seeded, "repower approve REP-01", actor="finance.lead")["repowering_project"]
    assert approved["status"] == "approved" and approved["approved_by"] == "finance.lead"
    # No skipping states.
    assert err_status(seeded, "repower approve REP-01", actor="other.lead") == (
        1,
        "bad_transition",
    )
    assert err_status(seeded, "repower complete REP-01") == (1, "bad_transition")
    ok(seeded, "repower start REP-01")
    assert err_status(seeded, "repower start REP-01") == (1, "bad_transition")


def test_completion_applies_lines_and_retires_meters(seeded: Runner) -> None:
    ok(seeded, "meter add M-PV-01 --site SITE-01 --kind generation --asset PV-01")
    ok(seeded, "meter add M-BAT-01 --site SITE-01 --kind generation --asset BAT-01")
    draft(seeded)
    ok(seeded, "repower asset-add REP-01 --asset PV-01 --action replace --new-rated-kw 650")
    ok(seeded, "repower asset-add REP-01 --asset BAT-01 --action retire")
    ok(seeded, "repower approve REP-01", actor="finance.lead")
    ok(seeded, "repower start REP-01")
    # Approver cannot complete their own approval.
    assert err_status(seeded, "repower complete REP-01", actor="finance.lead") == (
        1,
        "segregation_of_duties",
    )
    done = ok(seeded, "repower complete REP-01 --on 2026-02-01")["repowering_project"]
    assert done["status"] == "completed" and done["completed_on"] == "2026-02-01"
    assert done["retired_meters"] == ["M-BAT-01"]
    pv = ok(seeded, "asset show PV-01")["asset"]
    assert pv["rated_power_w"] == 650_000
    assert pv["status"] == "maintenance"  # awaiting recommissioning
    assert pv["installed_on"] == "2026-02-01"  # age restarted
    bat = ok(seeded, "asset show BAT-01")["asset"]
    assert bat["status"] == "decommissioned"
    # Terminal: no further transitions.
    assert err_status(seeded, "repower cancel REP-01") == (1, "bad_transition")


def test_payback_exact_from_trailing_export_revenue(seeded: Runner) -> None:
    january_settlement(seeded)  # finalized export revenue 24000 cents
    draft(seeded)  # capex 6000 cents, uplift 25%
    ok(seeded, "repower asset-add REP-01 --asset PV-01 --action replace --new-rated-kw 650")
    status, payload, _ = seeded("repower", "payback", "REP-01", "--as-of", "2026-12-31")
    payback = payload["payback"]  # type: ignore[index]
    assert status == 0
    assert payback["recent_export_revenue_cents"] == 24_000
    assert payback["finalized_settlements"] == 1
    # Monthly uplift = 24000 * 25% / 12 = 500 cents; 6000 / 500 = 12.
    assert payback["monthly_uplift_cents"] == 500
    assert payback["payback_months"] == 12
    assert payback["partial"] is False
    # Ceiling: one dollar more capex needs a thirteenth month.
    draft(seeded, "REP-02", capex="61")
    payback = ok(seeded, "repower payback REP-02 --as-of 2026-12-31")["payback"]
    assert payback["payback_months"] == 13
    # Window boundary: settlement period ends 2026-02-01, so at
    # as-of 2027-02-01 it falls out of (as_of - 12 months, as_of].
    status, payload, _ = seeded("repower", "payback", "REP-01", "--as-of", "2027-02-01")
    payback = payload["payback"]  # type: ignore[index]
    assert status == 1 and payback["partial"] is True
    assert payback["recent_export_revenue_cents"] == 0
    assert payback["payback_months"] is None


def test_payback_partial_without_revenue_or_uplift(seeded: Runner) -> None:
    draft(seeded, uplift="0")
    status, payload, _ = seeded("repower", "payback", "REP-01", "--as-of", "2026-12-31")
    assert status == 1
    assert payload["payback"]["payback_months"] is None  # type: ignore[index]
    assert err_status(seeded, "repower payback REP-99 --as-of 2026-12-31")[0] == 1
    # Uplift above 500% and non-positive capex are validation errors.
    assert err_status(
        seeded,
        "repower add REP-03 --site SITE-01 --title Big --capex-usd 10"
        " --expected-uplift-percent 501",
    ) == (2, "percent_out_of_range")
    assert err_status(
        seeded,
        "repower add REP-03 --site SITE-01 --title Big --capex-usd 0"
        " --expected-uplift-percent 10",
    ) == (2, "non_positive_value")
