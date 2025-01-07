"""Grid connection queue report: stage/age, headroom, staleness.

Everything is seeded through the CLI entry point (site, asset and
interconnection-request lifecycles), so stages always arrive via
the real state machines. ``grid queue`` deepens ``ixrequest
report``: that derives per-cluster positions and overdue items;
this judges the whole application pipeline -- age by stage and
band, queued export against each site's static grid headroom, and
live applications gone stale by age or by a passed target
commercial-operation date.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest

from solvara import grid_queue
from solvara.cli_mutating import MUTATING
from solvara.errors import NotFoundError, ValidationError
from solvara.store import Store
from tests.conftest import (
    Runner,
    assert_cli_surface,
    ix_add_deposit,
    ix_add_request,
    ix_add_study,
    ix_completed_study,
    ok,
)

AS_OF = "2026-03-01"


def queue(run: Runner, *extra: str) -> tuple[int, dict, str]:  # type: ignore[type-arg]
    status, payload, text = run("grid", "queue", "--as-of", AS_OF, *extra)
    report = payload["grid_queue"] if isinstance(payload, dict) else {}
    return status, report, text


def queue_on(run: Runner, as_of: str, *extra: str) -> tuple[int, dict, str]:  # type: ignore[type-arg]
    status, payload, text = run("grid", "queue", "--as-of", as_of, *extra)
    report = payload["grid_queue"] if isinstance(payload, dict) else {}
    return status, report, text


def add_site(run: Runner, code: str = "SOL-01", limit_kw: str = "10000") -> None:
    ok(run, f"site add {code} --name Field{code} --kind solar --grid-limit-kw {limit_kw}")


def add_request(
    run: Runner,
    code: str = "IX-01",
    *,
    site: str = "SOL-01",
    submitted: str = "2026-01-05",
    export_kw: str = "4500",
    capacity_kw: str | None = None,
    cod: str = "2027-06-01",
    technology: str = "solar",
    cluster: str = "C1",
) -> None:
    ix_add_request(
        run,
        code,
        **{
            "--site": site,
            "--submitted-on": submitted,
            "--export-kw": export_kw,
            "--capacity-kw": capacity_kw or export_kw,
            "--target-cod-on": cod,
            "--technology": technology,
            "--cluster": cluster,
            "--poi": f"Gate{code}",
        },
    )


def submit(run: Runner, code: str = "IX-01") -> None:
    ix_add_deposit(run, f"DEP-{code}", **{"--request": code})
    ok(run, f"ixdeposit status DEP-{code} paid --on 2026-01-15")
    ok(run, f"ixrequest status {code} submitted")


def queued_request(run: Runner, code: str = "IX-01", **over: str) -> None:
    add_request(run, code, **over)  # type: ignore[arg-type]
    submit(run, code)


def in_study(run: Runner, code: str = "IX-01") -> None:
    ix_add_study(run, f"ST-{code}", **{"--request": code})
    ok(run, f"ixrequest status {code} in_study")


def agreement_stage(run: Runner, code: str = "IX-01", export_kw: str = "4500") -> None:
    ix_completed_study(run, f"STF-{code}", "feasibility", request=code)
    ok(run, f"ixrequest status {code} in_study")
    ix_completed_study(run, f"STS-{code}", "system_impact", request=code)
    ix_completed_study(run, f"STC-{code}", "facilities", request=code)
    ok(
        run,
        f"ixagreement add AG-{code} --request {code} --kind interconnection"
        f" --signed-on 2026-05-01 --effective-on 2026-06-01"
        f" --expires-on 2046-06-01 --export-limit-kw {export_kw}",
    )
    ok(run, f"ixagreement status AG-{code} executed")


def operating_asset(run: Runner, code: str, site: str, kw: str) -> None:
    ok(
        run,
        f"asset add {code} --site {site} --kind solar_array" f" --name {code} --rated-kw {kw}",
    )
    ok(run, f"asset status {code} installed")
    ok(run, f"asset status {code} operating")


def stage_row(report: dict, stage: str) -> dict:  # type: ignore[type-arg]
    return next(row for row in report["by_stage"] if row["stage"] == stage)


def band_row(report: dict, band: str) -> dict:  # type: ignore[type-arg]
    return next(row for row in report["by_age_band"] if row["age_band"] == band)


def site_row(report: dict, code: str) -> dict:  # type: ignore[type-arg]
    return next(row for row in report["sites"] if row["site"] == code)


def test_cli_surface_classification_and_docs() -> None:
    assert_cli_surface(set(), {"grid queue"})
    assert "grid queue" not in MUTATING


def test_empty_fleet_is_clean_zero(run: Runner) -> None:
    ok(run, "init")
    status, report, _ = queue(run)
    assert status == 0
    assert report["as_of"] == AS_OF
    assert report["site"] is None
    assert report["stale_days"] == 365
    assert report["top"] == 10
    assert report["attention_required"] is False
    rollup = report["rollup"]
    assert rollup["sites"] == 0
    assert rollup["applications"] == 0
    assert rollup["live_applications"] == 0
    assert rollup["queued_applications"] == 0
    assert rollup["queued_export_w"] == 0
    assert rollup["headroom_w"] is None
    assert rollup["shortfall_w"] == 0
    assert rollup["stale"] == 0
    assert rollup["mean_age_days"] is None
    assert rollup["median_age_days"] is None
    assert rollup["max_age_days"] is None
    assert rollup["oldest_application"] is None
    assert report["sites"] == []
    assert report["stale"] == []
    assert report["oldest"] == []
    assert report["future_dated"] == []
    assert [row["stage"] for row in report["by_stage"]] == [
        "draft",
        "submitted",
        "in_study",
        "agreement",
        "connected",
        "withdrawn",
        "rejected",
    ]
    assert all(row["applications"] == 0 for row in report["by_stage"])
    assert all(row["export_share_bp"] is None for row in report["by_stage"])
    assert [row["age_band"] for row in report["by_age_band"]] == [
        "future",
        "0_90",
        "91_180",
        "181_365",
        "366_730",
        "731_plus",
    ]


def test_site_without_applications_still_appears(run: Runner) -> None:
    add_site(run)
    operating_asset(run, "PV-01", "SOL-01", "6000")
    status, report, _ = queue(run)
    assert status == 0
    row = site_row(report, "SOL-01")
    assert row["grid_limit_w"] == 10_000_000
    assert row["grid_limit_kw"] == "10000.000"
    assert row["operating_rated_w"] == 6_000_000
    assert row["headroom_w"] == 4_000_000
    assert row["headroom_kw"] == "4000.000"
    assert row["headroom_bp"] == 4000
    assert row["applications"] == 0
    assert row["queued_export_w"] == 0
    assert row["shortfall_w"] == 0
    assert row["queued_fits_headroom"] is True
    assert row["headroom_after_queue_w"] == 4_000_000
    assert row["queued_share_of_headroom_bp"] == 0
    assert row["mean_age_days"] is None
    assert row["oldest_application"] is None
    assert row["flags"] == []
    assert report["rollup"]["headroom_w"] == 4_000_000
    assert report["rollup"]["limited_sites"] == 1


def test_docs_example_shortfall_and_stale(run: Runner) -> None:
    add_site(run)
    operating_asset(run, "PV-01", "SOL-01", "6000")
    queued_request(run, submitted="2025-01-05", export_kw="4500")
    status, report, text = queue(run)
    assert status == 1
    row = site_row(report, "SOL-01")
    assert row["headroom_w"] == 4_000_000
    assert row["queued_export_w"] == 4_500_000
    assert row["queued_export_kw"] == "4500.000"
    assert row["shortfall_w"] == 500_000
    assert row["shortfall_kw"] == "500.000"
    assert row["headroom_after_queue_w"] == -500_000
    assert row["queued_fits_headroom"] is False
    assert row["queued_share_of_headroom_bp"] == 11250
    assert "queued_exceeds_headroom" in row["flags"]
    assert "stale_applications" in row["flags"]
    stale = report["stale"]
    assert [item["request"] for item in stale] == ["IX-01"]
    assert stale[0]["age_days"] == 420
    assert stale[0]["age_band"] == "366_730"
    assert stale[0]["stale_reasons"] == ["age_beyond_stale_days"]
    assert stale[0]["days_beyond_stale"] == 55
    assert report["rollup"]["sites_over_headroom"] == ["SOL-01"]
    assert report["rollup"]["shortfall_w"] == 500_000
    # Exactly at the stale boundary passes, and the shortfall alone
    # never fails: exit 0 with the same queue.
    status, report, _ = queue(run, "--stale-days", "420")
    assert status == 0
    assert report["stale"] == []
    assert report["rollup"]["shortfall_w"] == 500_000
    assert '"attention_required": true' in text


def test_draft_does_not_count_against_headroom(run: Runner) -> None:
    add_site(run, limit_kw="1000")
    add_request(run, export_kw="9000")  # draft, far above the limit
    status, report, _ = queue(run)
    assert status == 0
    row = site_row(report, "SOL-01")
    assert row["draft_applications"] == 1
    assert row["queued_applications"] == 0
    assert row["queued_export_w"] == 0
    assert row["draft_export_w"] == 9_000_000
    assert row["live_export_w"] == 9_000_000
    assert row["shortfall_w"] == 0
    assert row["queued_fits_headroom"] is True
    assert report["rollup"]["draft_export_w"] == 9_000_000
    assert report["rollup"]["queued_export_w"] == 0
    assert stage_row(report, "draft")["applications"] == 1
    assert stage_row(report, "draft")["export_w"] == 9_000_000


def test_terminal_stages_leave_the_queue(run: Runner) -> None:
    add_site(run, limit_kw="1000")
    add_request(run, "IX-01", export_kw="900")
    ok(run, "ixrequest status IX-01 rejected")
    queued_request(run, "IX-02", export_kw="800")
    ok(
        run,
        "ixwithdrawal add WD-01 --request IX-02 --requested-on 2026-02-01"
        " --reason LandLost --refund-usd 8000",
    )
    ok(run, "ixwithdrawal status WD-01 approved --on 2026-02-05", actor="ops.two")
    status, report, _ = queue(run)
    assert status == 0
    rollup = report["rollup"]
    assert rollup["applications"] == 2
    assert rollup["live_applications"] == 0
    assert rollup["queued_applications"] == 0
    assert rollup["terminal_applications"] == 2
    assert rollup["queued_export_w"] == 0
    assert rollup["export_w"] == 1_700_000
    assert stage_row(report, "rejected")["applications"] == 1
    assert stage_row(report, "withdrawn")["applications"] == 1
    # Terminal age statistics are null, never aged from submission.
    assert stage_row(report, "rejected")["mean_age_days"] is None
    assert stage_row(report, "withdrawn")["max_age_days"] is None
    assert all(row["applications"] == 0 for row in report["by_age_band"])
    assert report["oldest"] == []


def test_all_stages_counted_with_age_stats(run: Runner) -> None:
    add_site(run)
    add_request(run, "IX-01", submitted="2026-02-01", export_kw="100")  # draft, 28d
    queued_request(run, "IX-02", submitted="2026-01-05", export_kw="200")  # 55d
    queued_request(run, "IX-03", submitted="2025-09-01", export_kw="300")
    in_study(run, "IX-03")  # 181d
    queued_request(run, "IX-04", submitted="2025-03-02", export_kw="400")
    agreement_stage(run, "IX-04", export_kw="400")  # 364d
    queued_request(run, "IX-05", submitted="2024-03-01", export_kw="500")
    agreement_stage(run, "IX-05", export_kw="500")
    ok(run, "ixrequest status IX-05 connected")
    add_request(run, "IX-06", submitted="2026-02-10", export_kw="600")
    ok(run, "ixrequest status IX-06 rejected")
    status, report, _ = queue(run)
    assert status == 0
    rollup = report["rollup"]
    assert rollup["applications"] == 6
    assert rollup["live_applications"] == 4
    assert rollup["queued_applications"] == 3
    assert rollup["draft_applications"] == 1
    assert rollup["terminal_applications"] == 2
    assert rollup["connected_applications"] == 1
    assert rollup["queued_export_w"] == 900_000
    assert rollup["live_export_w"] == 1_000_000
    assert rollup["export_w"] == 2_100_000
    for stage, count in (
        ("draft", 1),
        ("submitted", 1),
        ("in_study", 1),
        ("agreement", 1),
        ("connected", 1),
        ("withdrawn", 0),
        ("rejected", 1),
    ):
        assert stage_row(report, stage)["applications"] == count, stage
    assert stage_row(report, "draft")["mean_age_days"] == 28
    assert stage_row(report, "submitted")["mean_age_days"] == 55
    assert stage_row(report, "in_study")["mean_age_days"] == 181
    assert stage_row(report, "agreement")["mean_age_days"] == 364
    assert stage_row(report, "connected")["mean_age_days"] is None
    # Export share is of all applications' export (2100 kW).
    assert stage_row(report, "submitted")["export_share_bp"] == 952
    assert stage_row(report, "rejected")["export_share_bp"] == 2857
    row = site_row(report, "SOL-01")
    assert row["by_stage"] == {
        "draft": 1,
        "submitted": 1,
        "in_study": 1,
        "agreement": 1,
        "connected": 1,
        "withdrawn": 0,
        "rejected": 1,
    }
    assert row["mean_age_days"] == 157  # (28+55+181+364)/4 = 157
    assert row["max_age_days"] == 364
    assert row["oldest_application"] == "IX-04"
    assert rollup["mean_age_days"] == 157
    assert rollup["median_age_days"] == 118  # (55+181)/2
    assert rollup["max_age_days"] == 364
    assert [item["request"] for item in report["oldest"]] == [
        "IX-04",
        "IX-03",
        "IX-02",
        "IX-01",
    ]


def test_age_bands_and_shares(run: Runner) -> None:
    add_site(run)
    # Ages at 2026-03-01: 10, 100, 200, 400, 800 days.
    for index, (submitted, export) in enumerate(
        (
            ("2026-02-19", "100"),
            ("2025-11-21", "200"),
            ("2025-08-13", "300"),
            ("2025-01-25", "400"),
            ("2023-12-22", "500"),
        ),
        start=1,
    ):
        queued_request(run, f"IX-0{index}", submitted=submitted, export_kw=export, cod="2028-01-01")
    status, report, _ = queue(run, "--stale-days", "10000")
    assert status == 0
    expected = {
        "future": (0, 0),
        "0_90": (1, 100_000),
        "91_180": (1, 200_000),
        "181_365": (1, 300_000),
        "366_730": (1, 400_000),
        "731_plus": (1, 500_000),
    }
    for band, (count, export_w) in expected.items():
        row = band_row(report, band)
        assert row["applications"] == count, band
        assert row["export_w"] == export_w, band
    # Band share is of live export (1500 kW), not all export.
    assert band_row(report, "0_90")["export_share_bp"] == 667
    assert band_row(report, "731_plus")["export_share_bp"] == 3333
    assert band_row(report, "366_730")["mean_age_days"] == 400
    assert band_row(report, "future")["mean_age_days"] is None
    assert report["rollup"]["mean_age_days"] == 302  # 1510/5
    assert report["rollup"]["median_age_days"] == 200


@pytest.mark.parametrize(
    ("age_days", "band"),
    [
        (0, "0_90"),
        (1, "0_90"),
        (89, "0_90"),
        (90, "0_90"),
        (91, "91_180"),
        (179, "91_180"),
        (180, "91_180"),
        (181, "181_365"),
        (364, "181_365"),
        (365, "181_365"),
        (366, "366_730"),
        (729, "366_730"),
        (730, "366_730"),
        (731, "731_plus"),
        (2000, "731_plus"),
    ],
)
def test_age_band_boundaries(run: Runner, age_days: int, band: str) -> None:
    add_site(run)
    submitted = (date(2026, 3, 1) - timedelta(days=age_days)).isoformat()
    queued_request(run, submitted=submitted, cod="2030-01-01")
    status, report, _ = queue(run, "--stale-days", "100000")
    assert status == 0
    assert band_row(report, band)["applications"] == 1
    assert sum(row["applications"] for row in report["by_age_band"]) == 1
    assert report["oldest"][0]["age_days"] == age_days
    assert report["oldest"][0]["age_band"] == band


@pytest.mark.parametrize(
    ("age_days", "stale_days", "expected_status"),
    [
        (364, 365, 0),
        (365, 365, 0),  # exactly stale_days passes
        (366, 365, 1),
        (0, 0, 0),
        (1, 0, 1),
        (90, 90, 0),
        (91, 90, 1),
        (730, 365, 1),
        (730, 730, 0),
        (731, 730, 1),
    ],
)
def test_stale_age_boundary(
    run: Runner, age_days: int, stale_days: int, expected_status: int
) -> None:
    add_site(run)
    submitted = (date(2026, 3, 1) - timedelta(days=age_days)).isoformat()
    queued_request(run, submitted=submitted, cod="2030-01-01")
    status, report, _ = queue(run, "--stale-days", str(stale_days))
    assert status == expected_status
    assert report["attention_required"] is bool(expected_status)
    assert report["rollup"]["stale"] == expected_status
    if expected_status:
        assert report["stale"][0]["days_beyond_stale"] == age_days - stale_days
        assert report["stale"][0]["stale_reasons"] == ["age_beyond_stale_days"]


@pytest.mark.parametrize(
    ("cod", "expected_status"),
    [
        ("2026-02-27", 1),
        ("2026-02-28", 1),
        ("2026-03-01", 0),  # target on the as-of day has not passed
        ("2026-03-02", 0),
        ("2027-06-01", 0),
    ],
)
def test_stale_target_cod_boundary(run: Runner, cod: str, expected_status: int) -> None:
    add_site(run)
    queued_request(run, submitted="2026-01-05", cod=cod)
    status, report, _ = queue(run)
    assert status == expected_status
    if expected_status:
        item = report["stale"][0]
        assert item["stale_reasons"] == ["target_cod_passed"]
        assert item["days_beyond_stale"] == 0
        assert item["days_to_target_cod"] < 0
    else:
        assert report["oldest"][0]["days_to_target_cod"] >= 0


def test_stale_both_reasons_named(run: Runner) -> None:
    add_site(run)
    queued_request(run, submitted="2024-01-05", cod="2025-06-01")
    status, report, text = queue(
        run,
    )
    assert status == 1
    item = report["stale"][0]
    assert item["stale_reasons"] == ["age_beyond_stale_days", "target_cod_passed"]
    assert item["age_days"] == 786
    assert item["days_beyond_stale"] == 421
    assert report["rollup"]["stale_export_w"] == 4_500_000
    assert stage_row(report, "submitted")["stale"] == 1
    assert band_row(report, "731_plus")["stale"] == 1
    assert site_row(report, "SOL-01")["stale"] == 1
    assert site_row(report, "SOL-01")["stale_export_w"] == 4_500_000


def test_draft_can_go_stale(run: Runner) -> None:
    add_site(run)
    add_request(run, submitted="2024-06-01", cod="2025-01-01")
    status, report, _ = queue(run)
    assert status == 1
    assert report["stale"][0]["stage"] == "draft"
    assert report["stale"][0]["queued"] is False
    assert report["rollup"]["queued_export_w"] == 0
    assert report["rollup"]["stale"] == 1


def test_terminal_never_stale(run: Runner) -> None:
    add_site(run)
    add_request(run, "IX-01", submitted="2020-01-05", cod="2021-01-01")
    ok(run, "ixrequest status IX-01 rejected")
    queued_request(run, "IX-02", submitted="2020-01-05", cod="2021-01-01")
    ok(
        run,
        "ixwithdrawal add WD-01 --request IX-02 --requested-on 2026-02-01"
        " --reason Old --refund-usd 100",
    )
    ok(run, "ixwithdrawal status WD-01 approved --on 2026-02-05", actor="ops.two")
    status, report, _ = queue(run)
    assert status == 0
    assert report["stale"] == []
    assert report["rollup"]["stale"] == 0


@pytest.mark.parametrize(
    ("limit", "operating", "queued", "headroom", "shortfall", "fits", "share_bp"),
    [
        ("10000", "0", "4500", 10_000_000, 0, True, 4500),
        ("10000", "6000", "4500", 4_000_000, 500_000, False, 11250),
        ("10000", "6000", "4000", 4_000_000, 0, True, 10000),
        ("10000", "6000", "3999", 4_000_000, 0, True, 9998),
        ("10000", "10000", "1", 0, 1000, False, None),
        ("10000", "12000", "500", -2_000_000, 2_500_000, False, None),
        ("500", "0", "500", 500_000, 0, True, 10000),
        ("500", "250", "375", 250_000, 125_000, False, 15000),
        ("3000", "1000", "1000", 2_000_000, 0, True, 5000),
        ("3000", "1000", "666", 2_000_000, 0, True, 3330),
    ],
)
def test_queued_against_headroom_arithmetic(
    run: Runner,
    limit: str,
    operating: str,
    queued: str,
    headroom: int,
    shortfall: int,
    fits: bool,
    share_bp: int | None,
) -> None:
    add_site(run, limit_kw=limit)
    if operating != "0":
        operating_asset(run, "PV-01", "SOL-01", operating)
    queued_request(run, export_kw=queued)
    status, report, _ = queue(run)
    assert status == 0  # shortfall alone never fails
    row = site_row(report, "SOL-01")
    assert row["headroom_w"] == headroom
    assert row["shortfall_w"] == shortfall
    assert row["queued_fits_headroom"] is fits
    assert row["queued_share_of_headroom_bp"] == share_bp
    assert row["headroom_after_queue_w"] == headroom - int(queued) * 1000
    assert report["rollup"]["shortfall_w"] == shortfall
    assert report["rollup"]["sites_over_headroom"] == ([] if fits else ["SOL-01"])


def test_no_grid_limit_is_undefined_never_zero(run: Runner) -> None:
    add_site(run, limit_kw="0")
    operating_asset(run, "PV-01", "SOL-01", "6000")
    queued_request(run, export_kw="4500")
    status, report, _ = queue(run)
    assert status == 0
    row = site_row(report, "SOL-01")
    assert row["grid_limit_w"] == 0
    assert row["headroom_w"] is None
    assert row["headroom_kw"] is None
    assert row["headroom_bp"] is None
    assert row["shortfall_w"] is None
    assert row["shortfall_kw"] is None
    assert row["queued_fits_headroom"] is None
    assert row["queued_share_of_headroom_bp"] is None
    assert row["headroom_after_queue_w"] is None
    assert "no_grid_limit" in row["flags"]
    rollup = report["rollup"]
    assert rollup["limited_sites"] == 0
    assert rollup["no_grid_limit_sites"] == 1
    assert rollup["headroom_w"] is None
    assert rollup["grid_limit_w"] == 0
    assert rollup["queued_at_limited_sites_w"] == 0
    assert rollup["queued_at_unlimited_sites_w"] == 4_500_000
    assert rollup["no_limit_sites_with_queue"] == ["SOL-01"]
    assert rollup["shortfall_w"] == 0
    assert rollup["operating_rated_w"] == 6_000_000


def test_operating_over_limit_flagged(run: Runner) -> None:
    add_site(run, limit_kw="5000")
    operating_asset(run, "PV-01", "SOL-01", "6000")
    status, report, _ = queue(run)
    assert status == 0
    row = site_row(report, "SOL-01")
    assert row["headroom_w"] == -1_000_000
    assert row["headroom_bp"] == -2000
    assert "over_limit" in row["flags"]
    assert row["shortfall_w"] == 1_000_000  # queued 0 still short of -1000 headroom
    assert row["queued_fits_headroom"] is False


def test_non_operating_assets_do_not_consume_headroom(run: Runner) -> None:
    add_site(run, limit_kw="10000")
    ok(run, "asset add PV-01 --site SOL-01 --kind solar_array --name A --rated-kw 9000")
    ok(run, "asset add PV-02 --site SOL-01 --kind solar_array --name B --rated-kw 8000")
    ok(run, "asset status PV-02 installed")
    ok(run, "asset add PV-03 --site SOL-01 --kind solar_array --name C --rated-kw 7000")
    ok(run, "asset status PV-03 installed")
    ok(run, "asset status PV-03 operating")
    ok(run, "asset status PV-03 maintenance")
    operating_asset(run, "PV-04", "SOL-01", "1000")
    status, report, _ = queue(run)
    assert status == 0
    row = site_row(report, "SOL-01")
    assert row["operating_rated_w"] == 1_000_000
    assert row["headroom_w"] == 9_000_000


def test_capacity_and_export_kept_apart(run: Runner) -> None:
    add_site(run)
    queued_request(run, "IX-01", capacity_kw="5000", export_kw="4500")
    queued_request(run, "IX-02", capacity_kw="2000", export_kw="2000")
    add_request(run, "IX-03", capacity_kw="3000", export_kw="1000")
    status, report, _ = queue(run)
    assert status == 0
    rollup = report["rollup"]
    assert rollup["capacity_w"] == 10_000_000
    assert rollup["export_w"] == 7_500_000
    assert rollup["queued_capacity_w"] == 7_000_000
    assert rollup["queued_export_w"] == 6_500_000
    row = site_row(report, "SOL-01")
    assert row["queued_capacity_w"] == 7_000_000
    assert stage_row(report, "submitted")["capacity_w"] == 7_000_000
    assert stage_row(report, "submitted")["capacity_kw"] == "7000.000"
    item = next(i for i in report["oldest"] if i["request"] == "IX-01")
    assert item["capacity_kw"] == "5000.000"
    assert item["export_kw"] == "4500.000"


def test_multi_site_rollup_and_tightest_first(run: Runner) -> None:
    add_site(run, "SOL-01", limit_kw="10000")
    operating_asset(run, "PV-01", "SOL-01", "6000")
    queued_request(run, "IX-01", site="SOL-01", export_kw="4500")  # short 500
    add_site(run, "SOL-02", limit_kw="2000")
    queued_request(run, "IX-02", site="SOL-02", export_kw="3000")  # short 1000
    add_site(run, "SOL-03", limit_kw="0")
    queued_request(run, "IX-03", site="SOL-03", export_kw="9000")  # undefined
    add_site(run, "SOL-04", limit_kw="5000")
    queued_request(run, "IX-04", site="SOL-04", export_kw="1000")  # fits
    status, report, _ = queue(run)
    assert status == 0
    # Undefined shortfall (no limit) ranks below every judged site.
    assert [row["site"] for row in report["sites"]] == [
        "SOL-02",
        "SOL-01",
        "SOL-04",
        "SOL-03",
    ]
    rollup = report["rollup"]
    assert rollup["sites"] == 4
    assert rollup["limited_sites"] == 3
    assert rollup["no_grid_limit_sites"] == 1
    assert rollup["grid_limit_w"] == 17_000_000
    assert rollup["operating_rated_w"] == 6_000_000
    assert rollup["headroom_w"] == 11_000_000
    assert rollup["queued_export_w"] == 17_500_000
    assert rollup["queued_at_limited_sites_w"] == 8_500_000
    assert rollup["queued_at_unlimited_sites_w"] == 9_000_000
    assert rollup["shortfall_w"] == 1_500_000
    assert rollup["sites_over_headroom"] == ["SOL-02", "SOL-01"]
    assert rollup["no_limit_sites_with_queue"] == ["SOL-03"]


def test_site_filter_scopes_everything(run: Runner) -> None:
    add_site(run, "SOL-01")
    queued_request(run, "IX-01", site="SOL-01", submitted="2024-01-05", cod="2025-01-01")
    add_site(run, "SOL-02")
    queued_request(run, "IX-02", site="SOL-02", export_kw="1000")
    status, report, _ = queue(run, "--site", "SOL-02")
    assert status == 0  # the stale application is at the other site
    assert report["site"] == "SOL-02"
    assert [row["site"] for row in report["sites"]] == ["SOL-02"]
    assert report["rollup"]["applications"] == 1
    assert report["rollup"]["queued_export_w"] == 1_000_000
    assert report["stale"] == []
    status, report, _ = queue(run, "--site", "SOL-01")
    assert status == 1
    assert [item["request"] for item in report["stale"]] == ["IX-01"]
    status, report, _ = queue(run)
    assert status == 1
    assert report["rollup"]["applications"] == 2


def test_unknown_site_is_error_not_empty(run: Runner) -> None:
    add_site(run)
    status, payload, _ = run("grid", "queue", "--as-of", AS_OF, "--site", "SOL-99")
    assert status == 1
    assert payload["error"] == "site_not_found"  # type: ignore[index]


def test_future_dated_named_excluded_never_stale(run: Runner) -> None:
    add_site(run)
    queued_request(run, "IX-01", submitted="2026-04-01", cod="2027-01-01")
    queued_request(run, "IX-02", submitted="2026-01-05", export_kw="1000")
    status, report, text = queue(run, "--stale-days", "0")
    # IX-02 is 55d old and stale at 0; IX-01 is future, never stale.
    assert status == 1
    assert [item["request"] for item in report["stale"]] == ["IX-02"]
    assert [item["request"] for item in report["future_dated"]] == ["IX-01"]
    future = report["future_dated"][0]
    assert future["age_days"] == -31
    assert future["age_band"] == "future"
    assert future["future_dated"] is True
    assert future["stale"] is False
    assert band_row(report, "future")["applications"] == 1
    assert band_row(report, "future")["future_dated"] == 1
    assert band_row(report, "future")["mean_age_days"] is None
    assert stage_row(report, "submitted")["future_dated"] == 1
    assert stage_row(report, "submitted")["mean_age_days"] == 55
    assert report["rollup"]["future_dated"] == 1
    assert report["rollup"]["mean_age_days"] == 55
    assert report["rollup"]["max_age_days"] == 55
    assert [item["request"] for item in report["oldest"]] == ["IX-02"]
    assert "future_dated" in site_row(report, "SOL-01")["flags"]
    # Future queued export still counts against headroom: it is a
    # live queue claim, only its age is not yet real.
    assert report["rollup"]["queued_export_w"] == 5_500_000


def test_future_only_fleet_is_clean(run: Runner) -> None:
    add_site(run)
    add_request(run, submitted="2027-01-05", cod="2028-01-01")
    status, report, _ = queue(run, "--stale-days", "0")
    assert status == 0
    assert report["rollup"]["mean_age_days"] is None
    assert report["rollup"]["oldest_application"] is None
    assert report["oldest"] == []
    assert len(report["future_dated"]) == 1


def test_oldest_ordering_and_top_cap(run: Runner) -> None:
    add_site(run)
    for index, submitted in enumerate(
        ("2026-02-01", "2025-06-01", "2025-06-01", "2024-06-01", "2026-01-01"),
        start=1,
    ):
        queued_request(run, f"IX-0{index}", submitted=submitted, cod="2030-01-01")
    status, report, _ = queue(run, "--stale-days", "100000")
    assert status == 0
    assert [item["request"] for item in report["oldest"]] == [
        "IX-04",
        "IX-02",
        "IX-03",
        "IX-05",
        "IX-01",
    ]
    status, report, _ = queue(run, "--stale-days", "100000", "--top", "2")
    assert [item["request"] for item in report["oldest"]] == ["IX-04", "IX-02"]
    assert report["top"] == 2
    assert report["rollup"]["oldest_application"] == "IX-04"
    status, report, _ = queue(run, "--stale-days", "100000", "--top", "0")
    assert report["oldest"] == []
    assert report["rollup"]["oldest_application"] is None
    assert report["rollup"]["max_age_days"] is not None


def test_stale_list_oldest_first(run: Runner) -> None:
    add_site(run)
    queued_request(run, "IX-01", submitted="2025-01-05", cod="2030-01-01")
    queued_request(run, "IX-02", submitted="2023-01-05", cod="2030-01-01")
    queued_request(run, "IX-03", submitted="2024-01-05", cod="2030-01-01")
    status, report, _ = queue(run)
    assert status == 1
    assert [item["request"] for item in report["stale"]] == ["IX-02", "IX-03", "IX-01"]
    assert report["rollup"]["stale"] == 3


@pytest.mark.parametrize(
    ("extra", "code"),
    [
        (("--stale-days", "-1"), "negative_value"),
        (("--top", "-1"), "negative_value"),
    ],
)
def test_negative_knobs_refused(run: Runner, extra: tuple[str, ...], code: str) -> None:
    add_site(run)
    status, payload, _ = run("grid", "queue", "--as-of", AS_OF, *extra)
    assert status == 2
    assert payload["error"] == code  # type: ignore[index]


@pytest.mark.parametrize("as_of", ["2026-02-30", "not-a-date", "2026/03/01", ""])
def test_bad_as_of_refused(run: Runner, as_of: str) -> None:
    add_site(run)
    status, payload, _ = run("grid", "queue", "--as-of", as_of)
    assert status == 2
    assert payload["error"]  # type: ignore[index]


def test_as_of_is_required(run: Runner) -> None:
    add_site(run)
    with pytest.raises(SystemExit):
        run("grid", "queue")


def test_read_needs_no_actor(run: Runner) -> None:
    add_site(run)
    queued_request(run)
    status, payload, _ = run("grid", "queue", "--as-of", AS_OF, actor="")
    assert status == 0
    assert payload["grid_queue"]["rollup"]["queued_applications"] == 1  # type: ignore[index]


def test_text_rendering_names_chase_lists(run: Runner) -> None:
    add_site(run)
    operating_asset(run, "PV-01", "SOL-01", "6000")
    queued_request(run, "IX-01", submitted="2024-01-05", cod="2025-06-01")
    queued_request(run, "IX-02", submitted="2026-04-01", cod="2027-01-01", export_kw="100")
    status, _, text = run("grid", "queue", "--as-of", AS_OF, as_json=False)
    assert status == 1
    assert "fleet grid queue as of 2026-03-01" in text
    assert "ATTENTION REQUIRED" in text
    assert "stale IX-01 at SOL-01" in text
    assert "age_beyond_stale_days" in text
    assert "target_cod_passed" in text
    assert "oldest IX-01 at SOL-01" in text
    assert "future-dated IX-02 at SOL-01" in text
    assert "submitted" in text
    assert "731_plus" in text
    assert "SOL-01" in text


def test_text_site_scope_and_clean(run: Runner) -> None:
    add_site(run)
    queued_request(run)
    status, _, text = run("grid", "queue", "--as-of", AS_OF, "--site", "SOL-01", as_json=False)
    assert status == 0
    assert "SOL-01 grid queue as of 2026-03-01" in text
    assert "ATTENTION REQUIRED" not in text
    assert "1 queued" in text


def test_direct_function_and_errors(run: Runner, db_path: Path) -> None:
    add_site(run)
    queued_request(run)
    with Store(db_path) as store:
        report = grid_queue.queue_report(store, as_of=AS_OF)
        assert report["rollup"]["queued_export_w"] == 4_500_000
        scoped = grid_queue.queue_report(store, as_of=AS_OF, site_code="SOL-01")
        assert scoped["site"] == "SOL-01"
        with pytest.raises(NotFoundError):
            grid_queue.queue_report(store, as_of=AS_OF, site_code="SOL-99")
        with pytest.raises(ValidationError):
            grid_queue.queue_report(store, as_of="2026-02-30")
        with pytest.raises(ValidationError):
            grid_queue.queue_report(store, as_of=AS_OF, stale_days=-1)
        with pytest.raises(ValidationError):
            grid_queue.queue_report(store, as_of=AS_OF, top=-1)


def test_report_is_read_only(run: Runner, db_path: Path) -> None:
    add_site(run)
    queued_request(run, submitted="2024-01-05", cod="2025-01-01")
    before = ok(run, "status")
    status, _, _ = queue(run)
    assert status == 1
    after = ok(run, "status")
    assert before == after
    request = ok(run, "ixrequest show IX-01")["ix_request"]
    assert request["status"] == "submitted"


@pytest.mark.parametrize(
    ("ages", "mean", "median"),
    [
        ((10,), 10, 10),
        ((10, 20), 15, 15),
        ((10, 21), 16, 16),  # half-up, never banker's rounding
        ((0, 90, 180), 90, 90),
        ((28, 55, 181, 364), 157, 118),
        ((1, 2, 3, 4, 100), 22, 3),
        ((365, 366), 366, 366),
    ],
)
def test_age_mean_median_half_up(
    run: Runner, ages: tuple[int, ...], mean: int, median: int
) -> None:
    add_site(run)
    for index, age in enumerate(ages, start=1):
        submitted = (date(2026, 3, 1) - timedelta(days=age)).isoformat()
        queued_request(run, f"IX-{index:02d}", submitted=submitted, cod="2030-01-01")
    status, report, _ = queue(run, "--stale-days", "100000")
    assert status == 0
    assert report["rollup"]["mean_age_days"] == mean
    assert report["rollup"]["median_age_days"] == median
    assert report["rollup"]["max_age_days"] == max(ages)
    assert stage_row(report, "submitted")["mean_age_days"] == mean
    assert stage_row(report, "submitted")["median_age_days"] == median


@pytest.mark.parametrize(
    ("exports", "shares"),
    [
        (("100", "100"), (5000, 5000)),
        (("1", "2"), (3333, 6667)),
        (("1", "1", "1"), (3333, 3333, 3333)),
        (("4500", "500"), (9000, 1000)),
        (("333", "667"), (3330, 6670)),
    ],
)
def test_stage_export_share_bp(
    run: Runner, exports: tuple[str, ...], shares: tuple[int, ...]
) -> None:
    add_site(run)
    # First export draft, the rest submitted: two stages to share.
    add_request(run, "IX-01", export_kw=exports[0])
    for index, export in enumerate(exports[1:], start=2):
        queued_request(run, f"IX-{index:02d}", export_kw=export)
    status, report, _ = queue(run)
    assert status == 0
    assert stage_row(report, "draft")["export_share_bp"] == shares[0]
    assert stage_row(report, "submitted")["export_share_bp"] == 10000 - shares[0]


def test_in_study_and_agreement_are_queued(run: Runner) -> None:
    add_site(run, limit_kw="1000")
    queued_request(run, "IX-01", export_kw="400")
    in_study(run, "IX-01")
    queued_request(run, "IX-02", export_kw="400")
    agreement_stage(run, "IX-02", export_kw="400")
    status, report, _ = queue(run)
    assert status == 0
    assert report["rollup"]["queued_applications"] == 2
    assert report["rollup"]["queued_export_w"] == 800_000
    assert site_row(report, "SOL-01")["shortfall_w"] == 0
    assert stage_row(report, "in_study")["applications"] == 1
    assert stage_row(report, "agreement")["applications"] == 1


def test_connected_export_no_longer_queued(run: Runner) -> None:
    add_site(run, limit_kw="1000")
    queued_request(run, "IX-01", export_kw="900")
    agreement_stage(run, "IX-01", export_kw="900")
    ok(run, "ixrequest status IX-01 connected")
    status, report, _ = queue(run)
    assert status == 0
    assert report["rollup"]["queued_export_w"] == 0
    assert report["rollup"]["connected_applications"] == 1
    assert site_row(report, "SOL-01")["queued_fits_headroom"] is True
    assert stage_row(report, "connected")["export_w"] == 900_000


def test_application_fields_preserved(run: Runner) -> None:
    add_site(run)
    queued_request(
        run,
        "IX-01",
        submitted="2025-12-01",
        export_kw="1234",
        capacity_kw="1500",
        cod="2027-09-15",
        technology="wind",
        cluster="NorthCluster",
    )
    status, report, _ = queue(run)
    assert status == 0
    item = report["oldest"][0]
    assert item["request"] == "IX-01"
    assert item["site"] == "SOL-01"
    assert item["applicant"] == "Acme"
    assert item["technology"] == "wind"
    assert item["stage"] == "submitted"
    assert item["cluster"] == "NorthCluster"
    assert item["poi_name"] == "GateIX-01"
    assert item["submitted_on"] == "2025-12-01"
    assert item["target_cod_on"] == "2027-09-15"
    assert item["age_days"] == 90
    assert item["age_band"] == "0_90"
    assert item["days_to_target_cod"] == 563
    assert item["live"] is True
    assert item["queued"] is True
    assert item["future_dated"] is False
    assert item["stale"] is False
    assert item["stale_reasons"] == []


def test_as_of_moves_age_and_staleness(run: Runner) -> None:
    add_site(run)
    queued_request(run, submitted="2026-01-05", cod="2026-06-01")
    status, report, _ = queue_on(run, "2026-01-05")
    assert status == 0
    assert report["oldest"][0]["age_days"] == 0
    status, report, _ = queue_on(run, "2026-01-04")
    assert status == 0
    assert report["future_dated"][0]["age_days"] == -1
    status, report, _ = queue_on(run, "2026-06-01")
    assert status == 0  # COD day itself has not passed
    status, report, _ = queue_on(run, "2026-06-02")
    assert status == 1
    assert report["stale"][0]["stale_reasons"] == ["target_cod_passed"]
    status, report, _ = queue_on(run, "2027-01-05")
    assert status == 1
    assert report["stale"][0]["age_days"] == 365
    assert report["stale"][0]["stale_reasons"] == ["target_cod_passed"]
    status, report, _ = queue_on(run, "2027-01-06")
    assert report["stale"][0]["stale_reasons"] == [
        "age_beyond_stale_days",
        "target_cod_passed",
    ]


def test_generated_fleet_invariants(run: Runner) -> None:
    """Deterministic generated fleet: every rollup reconciles."""
    sites = (("SOL-01", "8000", "3000"), ("SOL-02", "0", "0"), ("SOL-03", "2000", "2500"))
    for code, limit, operating in sites:
        add_site(run, code, limit_kw=limit)
        if operating != "0":
            operating_asset(run, f"PV-{code[-2:]}", code, operating)
    stages = ("draft", "submitted", "submitted", "draft", "rejected")
    for index in range(15):
        code = f"IX-{index:02d}"
        site = sites[index % 3][0]
        submitted = (date(2026, 3, 1) - timedelta(days=index * 47)).isoformat()
        add_request(
            run,
            code,
            site=site,
            submitted=submitted,
            export_kw=str(100 + index * 37),
            capacity_kw=str(200 + index * 37),
            cod="2028-01-01",
        )
        stage = stages[index % len(stages)]
        if stage == "submitted":
            submit(run, code)
        elif stage == "rejected":
            ok(run, f"ixrequest status {code} rejected")
    status, report, _ = queue(run)
    rollup = report["rollup"]
    assert rollup["applications"] == 15
    assert sum(row["applications"] for row in report["by_stage"]) == 15
    assert sum(row["export_w"] for row in report["by_stage"]) == rollup["export_w"]
    assert sum(row["capacity_w"] for row in report["by_stage"]) == rollup["capacity_w"]
    assert sum(row["applications"] for row in report["by_age_band"]) == rollup["live_applications"]
    assert sum(row["export_w"] for row in report["by_age_band"]) == rollup["live_export_w"]
    assert sum(row["applications"] for row in report["sites"]) == 15
    assert sum(row["queued_export_w"] for row in report["sites"]) == rollup["queued_export_w"]
    assert sum(row["stale"] for row in report["sites"]) == rollup["stale"]
    assert sum(row["stale"] for row in report["by_stage"]) == rollup["stale"]
    assert len(report["stale"]) == rollup["stale"]
    assert status == (1 if rollup["stale"] else 0)
    assert report["attention_required"] is bool(rollup["stale"])
    # Ages 0,47,...: beyond 365 from index 8; rejected 9 and 14
    # never stale, so live stale indices are 8, 10, 11, 12, 13.
    assert [item["request"] for item in report["stale"]] == [
        "IX-13",
        "IX-12",
        "IX-11",
        "IX-10",
        "IX-08",
    ]


def test_generated_site_sort_by_shortfall(run: Runner) -> None:
    for index, queued in enumerate((100, 900, 300, 700, 500), start=1):
        code = f"SOL-{index:02d}"
        add_site(run, code, limit_kw="400")
        queued_request(run, f"IX-{index:02d}", site=code, export_kw=str(queued))
    status, report, _ = queue(run)
    assert status == 0
    assert [row["site"] for row in report["sites"]] == [
        "SOL-02",
        "SOL-04",
        "SOL-05",
        "SOL-03",
        "SOL-01",
    ]
    assert [row["shortfall_w"] for row in report["sites"]] == [
        500_000,
        300_000,
        100_000,
        0,
        0,
    ]
    assert report["rollup"]["sites_over_headroom"] == ["SOL-02", "SOL-04", "SOL-05"]


@pytest.mark.parametrize("stale_days", [0, 30, 90, 180, 365, 730, 100000])
def test_stale_days_echoed(run: Runner, stale_days: int) -> None:
    add_site(run)
    queued_request(run, submitted="2026-02-01", cod="2030-01-01")
    status, report, _ = queue(run, "--stale-days", str(stale_days))
    assert report["stale_days"] == stale_days
    assert status == (1 if stale_days < 28 else 0)


@pytest.mark.parametrize("top", [0, 1, 3, 10, 100])
def test_top_echoed_and_capped(run: Runner, top: int) -> None:
    add_site(run)
    for index in range(1, 5):
        queued_request(
            run,
            f"IX-0{index}",
            submitted=f"2025-{8 + index:02d}-05",
            cod="2030-01-01",
        )
    status, report, _ = queue(run, "--top", str(top))
    assert status == 0
    assert report["top"] == top
    assert len(report["oldest"]) == min(top, 4)


def test_leap_day_age(run: Runner) -> None:
    add_site(run)
    queued_request(run, submitted="2024-02-29", cod="2030-01-01")
    status, report, _ = queue_on(run, "2025-02-28", "--stale-days", "100000")
    assert status == 0
    assert report["oldest"][0]["age_days"] == 365
    status, report, _ = queue_on(run, "2025-03-01", "--stale-days", "100000")
    assert report["oldest"][0]["age_days"] == 366


def test_same_day_submission_and_cod_edges(run: Runner) -> None:
    add_site(run)
    queued_request(run, submitted="2026-03-01", cod="2026-03-02")
    status, report, _ = queue(run, "--stale-days", "0")
    assert status == 0
    item = report["oldest"][0]
    assert item["age_days"] == 0
    assert item["days_to_target_cod"] == 1


def test_decimal_kw_export_exact(run: Runner) -> None:
    add_site(run, limit_kw="1000.5")
    operating_asset(run, "PV-01", "SOL-01", "0.001")
    queued_request(run, capacity_kw="999.999", export_kw="999.999")
    status, report, _ = queue(run)
    assert status == 0
    row = site_row(report, "SOL-01")
    assert row["grid_limit_w"] == 1_000_500
    assert row["operating_rated_w"] == 1
    assert row["headroom_w"] == 1_000_499
    assert row["queued_export_w"] == 999_999
    assert row["shortfall_w"] == 0
    assert report["oldest"][0]["export_kw"] == "999.999"


def test_by_technology_live_only(run: Runner) -> None:
    add_site(run)
    queued_request(run, "IX-01", technology="solar", export_kw="1000", submitted="2026-02-01")
    queued_request(run, "IX-02", technology="wind", export_kw="2000", submitted="2025-03-02")
    add_request(run, "IX-03", technology="storage", export_kw="500", submitted="2026-01-05")
    add_request(run, "IX-04", technology="solar", export_kw="9000", submitted="2026-01-05")
    ok(run, "ixrequest status IX-04 rejected")  # terminal: not in technology rollup
    status, report, text = queue(run)
    assert status == 0
    rows = {row["technology"]: row for row in report["by_technology"]}
    assert [row["technology"] for row in report["by_technology"]] == [
        "solar",
        "wind",
        "storage",
        "hybrid",
        "hydro",
        "geothermal",
        "other",
    ]
    assert rows["solar"]["applications"] == 1
    assert rows["solar"]["export_w"] == 1_000_000
    assert rows["solar"]["mean_age_days"] == 28
    assert rows["wind"]["applications"] == 1
    assert rows["wind"]["mean_age_days"] == 364
    assert rows["storage"]["applications"] == 1
    assert rows["hybrid"]["applications"] == 0
    assert rows["hybrid"]["mean_age_days"] is None
    # Share is of live export (3500 kW).
    assert rows["wind"]["export_share_bp"] == 5714
    assert rows["solar"]["export_share_bp"] == 2857
    assert sum(row["applications"] for row in rows.values()) == 3
    assert sum(row["export_w"] for row in rows.values()) == report["rollup"]["live_export_w"]


@pytest.mark.parametrize(
    "technology", ["solar", "wind", "storage", "hybrid", "hydro", "geothermal", "other"]
)
def test_each_technology_reported(run: Runner, technology: str) -> None:
    add_site(run)
    queued_request(run, technology=technology, export_kw="750")
    status, report, _ = queue(run)
    assert status == 0
    row = next(r for r in report["by_technology"] if r["technology"] == technology)
    assert row["applications"] == 1
    assert row["export_w"] == 750_000
    assert row["export_share_bp"] == 10000
    assert report["oldest"][0]["technology"] == technology


@pytest.mark.parametrize(
    ("limit", "operating", "headroom_bp"),
    [
        ("10000", "0", 10000),
        ("10000", "5000", 5000),
        ("10000", "9000", 1000),
        ("10000", "10000", 0),
        ("10000", "11000", -1000),
        ("3000", "1000", 6667),
        ("3000", "2000", 3333),
        ("7000", "1000", 8571),
    ],
)
def test_headroom_bp_values(run: Runner, limit: str, operating: str, headroom_bp: int) -> None:
    add_site(run, limit_kw=limit)
    if operating != "0":
        operating_asset(run, "PV-01", "SOL-01", operating)
    status, report, _ = queue(run)
    assert status == 0
    assert site_row(report, "SOL-01")["headroom_bp"] == headroom_bp


@pytest.mark.parametrize(
    ("stage", "queued", "live"),
    [
        ("draft", False, True),
        ("submitted", True, True),
        ("in_study", True, True),
        ("agreement", True, True),
        ("connected", False, False),
        ("withdrawn", False, False),
        ("rejected", False, False),
    ],
)
def test_stage_queue_membership(run: Runner, stage: str, queued: bool, live: bool) -> None:
    add_site(run)
    if stage == "draft":
        add_request(run)
    elif stage == "rejected":
        add_request(run)
        ok(run, "ixrequest status IX-01 rejected")
    elif stage == "withdrawn":
        queued_request(run)
        ok(
            run,
            "ixwithdrawal add WD-01 --request IX-01 --requested-on 2026-02-01"
            " --reason X --refund-usd 100",
        )
        ok(run, "ixwithdrawal status WD-01 approved --on 2026-02-05", actor="ops.two")
    elif stage == "submitted":
        queued_request(run)
    elif stage == "in_study":
        queued_request(run)
        in_study(run)
    elif stage == "agreement":
        queued_request(run)
        agreement_stage(run)
    else:
        queued_request(run)
        agreement_stage(run)
        ok(run, "ixrequest status IX-01 connected")
    status, report, _ = queue(run)
    assert status == 0
    assert report["rollup"]["queued_applications"] == int(queued)
    assert report["rollup"]["live_applications"] == int(live)
    assert stage_row(report, stage)["applications"] == 1
    if live:
        assert report["oldest"][0]["queued"] is queued
        assert report["oldest"][0]["live"] is True
    else:
        assert report["oldest"] == []


@pytest.mark.parametrize(
    ("age_days", "cod_offset", "reasons"),
    [
        (10, 100, []),
        (400, 100, ["age_beyond_stale_days"]),
        (10, -1, ["target_cod_passed"]),
        (400, -1, ["age_beyond_stale_days", "target_cod_passed"]),
        (365, 0, []),
        (366, 0, ["age_beyond_stale_days"]),
        (365, -1, ["target_cod_passed"]),
    ],
)
def test_stale_reason_matrix(
    run: Runner, age_days: int, cod_offset: int, reasons: list[str]
) -> None:
    add_site(run)
    submitted = (date(2026, 3, 1) - timedelta(days=age_days)).isoformat()
    cod = (date(2026, 3, 1) + timedelta(days=cod_offset)).isoformat()
    if cod <= submitted:
        cod = (date.fromisoformat(submitted) + timedelta(days=1)).isoformat()
        # Recompute expectation only for the young/old split used here:
        # cod after submitted but still before as-of when age is large.
    queued_request(run, submitted=submitted, cod=cod)
    status, report, _ = queue(run)
    assert status == (1 if reasons else 0)
    if reasons:
        assert report["stale"][0]["stale_reasons"] == reasons


def test_site_flags_matrix(run: Runner) -> None:
    add_site(run, "SOL-01", limit_kw="0")
    queued_request(run, "IX-01", site="SOL-01", submitted="2026-04-01", cod="2027-01-01")
    add_site(run, "SOL-02", limit_kw="1000")
    operating_asset(run, "PV-02", "SOL-02", "2000")
    queued_request(run, "IX-02", site="SOL-02", submitted="2024-01-05", cod="2030-01-01")
    add_site(run, "SOL-03", limit_kw="10000")
    queued_request(run, "IX-03", site="SOL-03", export_kw="100")
    status, report, _ = queue(run)
    assert status == 1
    assert site_row(report, "SOL-01")["flags"] == ["no_grid_limit", "future_dated"]
    flags = site_row(report, "SOL-02")["flags"]
    assert "queued_exceeds_headroom" in flags
    assert "over_limit" in flags
    assert "stale_applications" in flags
    assert site_row(report, "SOL-03")["flags"] == []


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_generated_fleets_reconcile(run: Runner, seed: int) -> None:
    add_site(run, "SOL-01", limit_kw=str(1000 * seed))
    add_site(run, "SOL-02", limit_kw="0")
    total_export = 0
    live_export = 0
    queued_export = 0
    for index in range(9):
        code = f"IX-{index:02d}"
        site = "SOL-01" if (index + seed) % 2 else "SOL-02"
        export = 50 * ((index * seed) % 7 + 1)
        submitted = (date(2026, 3, 1) - timedelta(days=index * 61 + seed)).isoformat()
        add_request(
            run,
            code,
            site=site,
            submitted=submitted,
            export_kw=str(export),
            cod="2029-01-01",
            technology=("solar", "wind", "storage")[index % 3],
        )
        total_export += export * 1000
        if index % 4 == 3:
            ok(run, f"ixrequest status {code} rejected")
            continue
        live_export += export * 1000
        if index % 3:
            submit(run, code)
            queued_export += export * 1000
    status, report, _ = queue(run)
    rollup = report["rollup"]
    assert rollup["applications"] == 9
    assert rollup["export_w"] == total_export
    assert rollup["live_export_w"] == live_export
    assert rollup["queued_export_w"] == queued_export
    assert sum(r["export_w"] for r in report["by_technology"]) == live_export
    assert sum(r["export_w"] for r in report["by_age_band"]) == live_export
    assert sum(r["queued_export_w"] for r in report["sites"]) == queued_export
    assert status == (1 if rollup["stale"] else 0)


def test_many_sites_empty_included(run: Runner) -> None:
    for index in range(1, 8):
        add_site(run, f"SOL-{index:02d}", limit_kw=str(index * 1000))
    queued_request(run, site="SOL-04", export_kw="4500")
    status, report, _ = queue(run)
    assert status == 0
    assert report["rollup"]["sites"] == 7
    assert len(report["sites"]) == 7
    assert site_row(report, "SOL-04")["shortfall_w"] == 500_000
    assert report["sites"][0]["site"] == "SOL-04"
    assert all(row["applications"] == 0 for row in report["sites"] if row["site"] != "SOL-04")


def test_cluster_does_not_change_queue_totals(run: Runner) -> None:
    add_site(run)
    queued_request(run, "IX-01", cluster="C1", export_kw="1000")
    queued_request(run, "IX-02", cluster="C2", export_kw="2000")
    queued_request(run, "IX-03", cluster="C1", export_kw="3000")
    status, report, _ = queue(run)
    assert status == 0
    assert report["rollup"]["queued_export_w"] == 6_000_000
    assert {item["cluster"] for item in report["oldest"]} == {"C1", "C2"}


def test_json_payload_shape(run: Runner) -> None:
    add_site(run)
    queued_request(run)
    status, payload, _ = run("grid", "queue", "--as-of", AS_OF)
    assert status == 0
    assert set(payload) == {"grid_queue"}  # type: ignore[arg-type]
    report = payload["grid_queue"]  # type: ignore[index]
    assert set(report) == {
        "as_of",
        "site",
        "stale_days",
        "top",
        "rollup",
        "by_stage",
        "by_age_band",
        "by_technology",
        "sites",
        "stale",
        "oldest",
        "future_dated",
        "attention_required",
        "fails_on",
    }
    assert report["fails_on"] == ("live application older than stale_days or past target COD")


@pytest.mark.parametrize(
    ("submitted", "band", "stale"),
    [
        ("2026-03-01", "0_90", False),
        ("2025-12-01", "0_90", False),
        ("2025-11-30", "91_180", False),
        ("2025-09-01", "181_365", False),
        ("2025-03-01", "181_365", False),
        ("2025-02-28", "366_730", True),
        ("2024-03-01", "366_730", True),
        ("2024-02-29", "731_plus", True),
        ("2026-03-02", "future", False),
    ],
)
def test_band_and_stale_from_dates(run: Runner, submitted: str, band: str, stale: bool) -> None:
    add_site(run)
    queued_request(run, submitted=submitted, cod="2030-01-01")
    status, report, _ = queue(run)
    assert status == int(stale)
    assert band_row(report, band)["applications"] == 1
    assert band_row(report, band)["stale"] == int(stale)


def test_stale_export_sums_across_sites(run: Runner) -> None:
    add_site(run, "SOL-01")
    queued_request(
        run, "IX-01", site="SOL-01", submitted="2024-01-05", cod="2030-01-01", export_kw="1000"
    )
    queued_request(run, "IX-02", site="SOL-01", submitted="2026-01-05", export_kw="2000")
    add_site(run, "SOL-02")
    add_request(
        run, "IX-03", site="SOL-02", submitted="2024-06-01", cod="2025-01-01", export_kw="3000"
    )
    status, report, _ = queue(run)
    assert status == 1
    assert report["rollup"]["stale"] == 2
    assert report["rollup"]["stale_export_w"] == 4_000_000
    assert site_row(report, "SOL-01")["stale_export_w"] == 1_000_000
    assert site_row(report, "SOL-02")["stale_export_w"] == 3_000_000
    assert stage_row(report, "submitted")["stale"] == 1
    assert stage_row(report, "draft")["stale"] == 1


def test_site_sort_ties_break_by_queued_then_code(run: Runner) -> None:
    # Same shortfall (0) everywhere: larger queue first, then code.
    for code, queued in (("SOL-01", "100"), ("SOL-02", "300"), ("SOL-03", "300")):
        add_site(run, code, limit_kw="10000")
        queued_request(run, f"IX-{code[-2:]}", site=code, export_kw=queued)
    status, report, _ = queue(run)
    assert status == 0
    assert [row["site"] for row in report["sites"]] == ["SOL-02", "SOL-03", "SOL-01"]


def test_unlimited_site_sorts_below_fitting(run: Runner) -> None:
    add_site(run, "SOL-01", limit_kw="0")
    queued_request(run, "IX-01", site="SOL-01", export_kw="9000")
    add_site(run, "SOL-02", limit_kw="10000")
    queued_request(run, "IX-02", site="SOL-02", export_kw="100")
    status, report, _ = queue(run)
    assert status == 0
    # Undefined shortfall ranks below every judged site, however
    # large its queue: unknown is not tightest.
    assert [row["site"] for row in report["sites"]] == ["SOL-02", "SOL-01"]


@pytest.mark.parametrize(
    ("queued_kw", "fits"),
    [("999", True), ("1000", True), ("1001", False)],
)
def test_queue_exactly_at_headroom_fits(run: Runner, queued_kw: str, fits: bool) -> None:
    add_site(run, limit_kw="2000")
    operating_asset(run, "PV-01", "SOL-01", "1000")
    queued_request(run, export_kw=queued_kw)
    status, report, _ = queue(run)
    assert status == 0
    row = site_row(report, "SOL-01")
    assert row["queued_fits_headroom"] is fits
    assert row["shortfall_w"] == (0 if fits else 1000)
    assert row["headroom_after_queue_w"] == (1000 - int(queued_kw)) * 1000


def test_text_tables_include_technology_and_bands(run: Runner) -> None:
    add_site(run)
    queued_request(run, technology="geothermal", export_kw="250")
    status, _, text = run("grid", "queue", "--as-of", AS_OF, as_json=False)
    assert status == 0
    for needle in (
        "geothermal",
        "technology",
        "age_band",
        "0_90",
        "stage",
        "submitted",
        "headroom kW",
        "shortfall kW",
        "oldest IX-01",
    ):
        assert needle in text, needle


def test_rollup_helpers_directly() -> None:
    from solvara.grid_queue_rollups import age_list, group, kw, total

    assert kw(None) is None
    assert kw(1500) == "1.500"
    items = [
        {
            "stage": "draft",
            "age_days": 10,
            "capacity_w": 5,
            "export_w": 4,
            "stale": False,
            "future_dated": False,
        },
        {
            "stage": "draft",
            "age_days": -3,
            "capacity_w": 7,
            "export_w": 6,
            "stale": False,
            "future_dated": True,
        },
        {
            "stage": "rejected",
            "age_days": 900,
            "capacity_w": 9,
            "export_w": 8,
            "stale": False,
            "future_dated": False,
        },
    ]
    assert age_list(items) == [10, 900]
    assert total(items, "export_w") == 18
    rows = group(items, "stage", ("draft", "rejected"))
    assert rows[0]["applications"] == 2
    assert rows[0]["mean_age_days"] == 10  # future excluded
    assert rows[0]["future_dated"] == 1
    assert rows[1]["mean_age_days"] is None  # terminal stage
    assert rows[0]["export_share_bp"] == 5556


def test_defaults_match_module_constants(run: Runner) -> None:
    add_site(run)
    status, report, _ = queue(run)
    assert status == 0
    assert report["stale_days"] == grid_queue.DEFAULT_STALE_DAYS == 365
    assert report["top"] == grid_queue.DEFAULT_TOP == 10


@pytest.mark.parametrize("count", [1, 2, 5, 12])
def test_oldest_caps_at_live_count(run: Runner, count: int) -> None:
    add_site(run)
    for index in range(count):
        queued_request(
            run,
            f"IX-{index:02d}",
            submitted=(date(2026, 3, 1) - timedelta(days=index * 10)).isoformat(),
            cod="2030-01-01",
        )
    status, report, _ = queue(run)
    assert status == 0
    assert len(report["oldest"]) == min(count, 10)
    ages = [item["age_days"] for item in report["oldest"]]
    assert ages == sorted(ages, reverse=True)


def test_agreement_stage_age_and_stale(run: Runner) -> None:
    add_site(run)
    queued_request(run, submitted="2024-01-05", cod="2030-01-01")
    agreement_stage(run)
    status, report, _ = queue(run)
    assert status == 1
    assert report["stale"][0]["stage"] == "agreement"
    assert stage_row(report, "agreement")["stale"] == 1
    assert report["rollup"]["queued_applications"] == 1


def test_in_study_past_cod_stale(run: Runner) -> None:
    add_site(run)
    queued_request(run, submitted="2026-01-05", cod="2026-02-01")
    in_study(run)
    status, report, _ = queue(run)
    assert status == 1
    assert report["stale"][0]["stage"] == "in_study"
    assert report["stale"][0]["stale_reasons"] == ["target_cod_passed"]


def test_site_status_and_kind_preserved(run: Runner) -> None:
    ok(run, "site add WIND-01 --name Ridge --kind wind --grid-limit-kw 5000")
    queued_request(run, site="WIND-01", technology="wind", export_kw="1000")
    status, report, _ = queue(run, "--site", "WIND-01")
    assert status == 0
    row = site_row(report, "WIND-01")
    assert row["kind"] == "wind"
    assert row["status"] == "planned"
    assert row["name"] == "Ridge"


@pytest.mark.parametrize(
    ("limit", "operating", "queued", "after"),
    [
        ("10000", "0", "0", 10_000_000),
        ("10000", "10000", "0", 0),
        ("10000", "10000", "1000", -1_000_000),
        ("2500", "500", "2000", 0),
        ("2500", "500", "2001", -1000),
        ("2500", "500", "1999", 1000),
    ],
)
def test_headroom_after_queue_values(
    run: Runner, limit: str, operating: str, queued: str, after: int
) -> None:
    add_site(run, limit_kw=limit)
    if operating != "0":
        operating_asset(run, "PV-01", "SOL-01", operating)
    if queued != "0":
        queued_request(run, export_kw=queued)
    status, report, _ = queue(run)
    assert status == 0
    assert site_row(report, "SOL-01")["headroom_after_queue_w"] == after


def test_draft_age_counts_but_export_not_queued(run: Runner) -> None:
    add_site(run, limit_kw="100")
    add_request(run, submitted="2025-03-02", export_kw="5000", cod="2030-01-01")
    status, report, _ = queue(run)
    assert status == 0
    assert report["rollup"]["mean_age_days"] == 364
    assert report["rollup"]["queued_export_w"] == 0
    assert site_row(report, "SOL-01")["shortfall_w"] == 0
    assert band_row(report, "181_365")["applications"] == 1


def test_mixed_live_terminal_age_stats(run: Runner) -> None:
    add_site(run)
    queued_request(run, "IX-01", submitted="2026-02-19", cod="2030-01-01")  # 10d
    add_request(run, "IX-02", submitted="2020-01-01", cod="2021-01-01")
    ok(run, "ixrequest status IX-02 rejected")
    add_request(run, "IX-03", submitted="2020-01-01", cod="2021-01-01")
    ok(run, "ixrequest status IX-03 rejected")
    status, report, _ = queue(run)
    assert status == 0
    assert report["rollup"]["mean_age_days"] == 10
    assert report["rollup"]["max_age_days"] == 10
    assert report["rollup"]["applications"] == 3
    assert report["rollup"]["terminal_applications"] == 2


@pytest.mark.parametrize("export_kw", ["0.001", "1", "123.456", "9999.999"])
def test_export_watts_exact(run: Runner, export_kw: str) -> None:
    add_site(run, limit_kw="20000")
    queued_request(run, capacity_kw=export_kw, export_kw=export_kw)
    status, report, _ = queue(run)
    assert status == 0
    expected_w = (
        int(export_kw.replace(".", "").ljust(7, "0")) // 1000
        if "." in export_kw
        else int(export_kw) * 1000
    )
    # Exact decimal kW -> W, computed independently of the CLI parser.
    whole, _, frac = export_kw.partition(".")
    expected_w = int(whole) * 1000 + int((frac + "000")[:3])
    assert report["rollup"]["queued_export_w"] == expected_w
    assert report["oldest"][0]["export_w"] == expected_w


def test_two_sites_same_cluster_independent(run: Runner) -> None:
    add_site(run, "SOL-01", limit_kw="1000")
    add_site(run, "SOL-02", limit_kw="1000")
    queued_request(run, "IX-01", site="SOL-01", cluster="C1", export_kw="1500")
    queued_request(run, "IX-02", site="SOL-02", cluster="C1", export_kw="500")
    status, report, _ = queue(run)
    assert status == 0
    assert site_row(report, "SOL-01")["shortfall_w"] == 500_000
    assert site_row(report, "SOL-02")["shortfall_w"] == 0
    assert report["rollup"]["shortfall_w"] == 500_000


def test_stale_at_unlimited_site_still_fails(run: Runner) -> None:
    add_site(run, limit_kw="0")
    queued_request(run, submitted="2024-01-05", cod="2030-01-01")
    status, report, _ = queue(run)
    assert status == 1
    assert site_row(report, "SOL-01")["headroom_w"] is None
    assert report["rollup"]["stale"] == 1


def test_future_at_unlimited_site_clean(run: Runner) -> None:
    add_site(run, limit_kw="0")
    queued_request(run, submitted="2027-01-05", cod="2028-01-01")
    status, report, _ = queue(run)
    assert status == 0
    assert report["rollup"]["no_limit_sites_with_queue"] == ["SOL-01"]
    assert report["rollup"]["future_dated"] == 1


@pytest.mark.parametrize(
    ("as_of", "age"),
    [
        ("2026-01-05", 0),
        ("2026-02-05", 31),
        ("2026-03-05", 59),
        ("2027-01-05", 365),
        ("2028-01-05", 730),
        ("2028-01-06", 731),
    ],
)
def test_age_as_as_of_advances(run: Runner, as_of: str, age: int) -> None:
    add_site(run)
    queued_request(run, submitted="2026-01-05", cod="2030-01-01")
    status, report, _ = queue_on(run, as_of, "--stale-days", "100000")
    assert status == 0
    assert report["oldest"][0]["age_days"] == age
    assert report["rollup"]["max_age_days"] == age


def test_report_repeatable_identical(run: Runner) -> None:
    add_site(run)
    queued_request(run, submitted="2024-01-05", cod="2025-01-01")
    first = queue(run)
    second = queue(run)
    assert first[0] == second[0] == 1
    assert first[1] == second[1]


def test_site_filter_text_scope(run: Runner) -> None:
    add_site(run, "SOL-01")
    add_site(run, "SOL-02")
    queued_request(run, site="SOL-02", export_kw="100")
    status, _, text = run("grid", "queue", "--as-of", AS_OF, "--site", "SOL-02", as_json=False)
    assert status == 0
    assert "SOL-02 grid queue" in text
    assert "SOL-01" not in text
