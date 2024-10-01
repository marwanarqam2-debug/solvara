"""Curtailment loss report: clipped sweep, value, loss share, exit codes.

Everything goes through the CLI entry point. The exceptions are seeding
overlapping or invalid tariff validity, which ``tariff add`` refuses, so
those rows are inserted directly -- the import/restore/direct-edit route
the report exists to price honestly rather than guess at.

The seeded site runs 750 kW operating rated (500 kW array + 250 kW
battery), so a 250 kW ceiling spills 500 kW, 500 kWh per hour.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from solvara.cli_mutating import MUTATING
from tests.conftest import Runner, ok

FROM, TO = "2026-06-01", "2026-06-02"  # one whole day, half-open


def loss(
    run: Runner, *extra: str, start: str = FROM, end: str = TO, **kw: object
) -> tuple[int, dict, str]:  # type: ignore[type-arg]
    status, payload, text = run(
        "curtailment",
        "loss",
        "--from",
        start,
        "--to",
        end,
        *extra,
        **kw,  # type: ignore[arg-type]
    )
    report = payload["curtailment_loss"] if isinstance(payload, dict) else {}
    if not isinstance(report, dict):
        report = {}
    return status, report, text


def curtail(
    run: Runner,
    code: str = "CUR-01",
    *,
    site: str = "SITE-01",
    starts: str = "2026-06-01T10:00:00Z",
    ends: str = "2026-06-01T12:00:00Z",
    limit_kw: str = "250",
    reason: str | None = "Grid congestion",
) -> None:
    argv = ["curtailment", "add", code, "--site", site, "--starts-at", starts]
    argv += ["--ends-at", ends, "--limit-kw", limit_kw]
    if reason is not None:
        argv += ["--reason", reason]
    status, payload, _ = run(*argv)
    assert status == 0, payload


def tariff(
    run: Runner,
    code: str = "T-EXP-01",
    *,
    site: str = "SITE-01",
    kind: str = "export",
    price: str = "0.10",
    valid_from: str = "2026-01-01T00:00:00Z",
    valid_to: str | None = None,
) -> None:
    argv = ["tariff", "add", code, "--site", site, "--kind", kind]
    argv += ["--price-usd-per-kwh", price, "--valid-from", valid_from]
    if valid_to is not None:
        argv += ["--valid-to", valid_to]
    status, payload, _ = run(*argv)
    assert status == 0, payload


def second_site(run: Runner, *, rated_kw: str = "400", operating: bool = True) -> None:
    """SITE-02 with one wind asset, operating unless told otherwise."""
    assert (
        run(
            "site",
            "add",
            "SITE-02",
            "--name",
            "SouthField",
            "--kind",
            "wind",
            "--grid-limit-kw",
            "500",
        )[0]
        == 0
    )
    assert (
        run(
            "asset",
            "add",
            "WT-01",
            "--site",
            "SITE-02",
            "--kind",
            "wind_turbine",
            "--name",
            "Turbine1",
            "--rated-kw",
            rated_kw,
        )[0]
        == 0
    )
    assert run("asset", "status", "WT-01", "installed")[0] == 0
    if operating:
        assert run("asset", "status", "WT-01", "operating")[0] == 0
    assert run("site", "status", "SITE-02", "commissioning")[0] == 0
    if operating:
        assert run("site", "status", "SITE-02", "operating")[0] == 0


def by_site(report: dict, code: str = "SITE-01") -> dict:  # type: ignore[type-arg]
    return next(item for item in report["by_site"] if item["site"] == code)


def by_cause(report: dict, cause: str) -> dict:  # type: ignore[type-arg]
    return next(item for item in report["by_cause"] if item["cause"] == cause)


def event(report: dict, code: str = "CUR-01") -> dict:  # type: ignore[type-arg]
    return next(item for item in report["longest_events"] if item["curtailment"] == code)


def insert_tariff(db_path: Path, code: str, valid_from: str, valid_to: str | None) -> None:
    """Place a tariff row ``tariff add`` would refuse (overlap/invalid)."""
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA ignore_check_constraints = ON")
        conn.execute(
            "INSERT INTO tariffs(code, site_id, kind, price_micro_cents_per_kwh,"
            " valid_from, valid_to, created_at)"
            " SELECT ?, id, 'export', 10000000, ?, ?, '2026-01-01T00:00:00Z'"
            " FROM sites WHERE code = 'SITE-01'",
            (code, valid_from, valid_to),
        )


def test_basic_loss_value_and_share(seeded: Runner) -> None:
    tariff(seeded)
    curtail(seeded)
    status, report, _ = loss(seeded)
    assert status == 0
    assert report["from"] == "2026-06-01T00:00:00Z"
    assert report["to"] == "2026-06-02T00:00:00Z"
    assert report["site"] is None
    assert report["estimate"] is True
    assert report["max_loss_bp"] is None
    assert report["attention_required"] is False
    assert report["sites_over_max_loss"] == []
    assert report["invalid_tariffs"] == []
    assert report["overlapping_tariffs"] == []
    rollup = report["rollup"]
    # Two hours spilling 500 kW at 10 cents/kWh.
    assert rollup["event_count"] == 1
    assert rollup["cancelled_count"] == 0
    assert rollup["site_count"] == 1
    assert rollup["curtailed_wh"] == 1_000_000
    assert rollup["curtailed_kwh"] == "1000.000"
    assert rollup["estimated_value_cents"] == 10_000
    assert rollup["unpriced_wh"] == 0
    assert rollup["loss_seconds"] == 7200
    # Potential is 750 kW over the whole day; 1000/18000 kWh = 5.56%.
    assert rollup["potential_wh"] == 18_000_000
    assert rollup["loss_bp"] == 556
    assert rollup["loss_percent"] == "5.56%"
    # Against potential during the window itself the share is 2/3.
    assert rollup["window_potential_wh"] == 1_500_000
    assert rollup["window_loss_bp"] == 6667
    site = by_site(report)
    assert site["status"] == "operating"
    assert site["operating_rated_w"] == 750_000
    assert site["curtailed_wh"] == rollup["curtailed_wh"]
    assert site["loss_bp"] == 556
    assert site["window_loss_bp"] == 6667
    assert site["over_max_loss"] is False
    cause = by_cause(report, "grid congestion")
    assert cause["event_count"] == 1
    assert cause["curtailed_wh"] == 1_000_000
    assert cause["estimated_value_cents"] == 10_000
    assert report["by_site_cause"] == [{**cause, "site": "SITE-01"}]
    longest = event(report)
    assert longest["site"] == "SITE-01"
    assert longest["cause"] == "grid congestion"
    assert longest["clipped_from"] == "2026-06-01T10:00:00Z"
    assert longest["clipped_to"] == "2026-06-01T12:00:00Z"
    assert longest["duration_seconds"] == 7200
    assert longest["limit_w"] == 250_000
    assert longest["operating_rated_w"] == 750_000
    assert longest["excess_w"] == 500_000
    assert longest["attributed_curtailed_wh"] == 1_000_000
    assert longest["attributed_value_cents"] == 10_000
    assert longest["unpriced_wh"] == 0
    assert longest["binding_seconds"] == 7200


def test_text_output_names_totals_and_rows(seeded: Runner) -> None:
    tariff(seeded)
    curtail(seeded)
    status, _, text = loss(seeded, "--max-loss-bp", "100", as_json=False)
    assert status == 1
    assert "curtailment loss 2026-06-01T00:00:00Z..2026-06-02T00:00:00Z" in text
    assert "1000.000 kWh curtailed (estimate)" in text
    assert "556 bp of potential" in text
    assert "value 10000 cents" in text
    assert "ATTENTION REQUIRED" in text
    assert "SITE-01" in text
    assert "grid congestion" in text
    assert "CUR-01" in text
    status, _, text = loss(seeded, as_json=False)
    assert status == 0
    assert "ATTENTION REQUIRED" not in text


def test_max_loss_bp_is_strictly_above(seeded: Runner) -> None:
    tariff(seeded)
    curtail(seeded)
    # Loss share is 556 bp: equal passes, one below fails, zero fails.
    for flag, expected in (("10000", 0), ("556", 0), ("555", 1), ("0", 1)):
        status, report, _ = loss(seeded, "--max-loss-bp", flag)
        assert status == expected, flag
        assert report["attention_required"] is bool(expected)
        assert report["max_loss_bp"] == int(flag)
        assert report["sites_over_max_loss"] == (["SITE-01"] if expected else [])
        assert by_site(report)["over_max_loss"] is bool(expected)
    # Without the flag even a total loss exits 0.
    curtail(
        seeded,
        "CUR-02",
        starts="2026-06-01T12:00:00Z",
        ends="2026-06-02T00:00:00Z",
        limit_kw="0",
    )
    status, report, _ = loss(seeded)
    assert status == 0
    assert report["attention_required"] is False
    assert report["rollup"]["loss_bp"] > 556


@pytest.mark.parametrize(
    "extra,code",
    [
        (("--max-loss-bp", "-1"), "percent_out_of_range"),
        (("--max-loss-bp", "10001"), "percent_out_of_range"),
        (("--top", "0"), "curtailment_loss_top_out_of_range"),
        (("--top", "101"), "curtailment_loss_top_out_of_range"),
        (("--top", "-3"), "curtailment_loss_top_out_of_range"),
    ],
)
def test_threshold_and_top_validation(seeded: Runner, extra: tuple, code: str) -> None:  # type: ignore[type-arg]
    status, payload, _ = seeded("curtailment", "loss", "--from", FROM, "--to", TO, *extra)
    assert status == 2
    assert payload["error"] == code  # type: ignore[index]


def test_empty_window(seeded: Runner) -> None:
    status, report, _ = loss(seeded)
    assert status == 0
    rollup = report["rollup"]
    assert rollup["event_count"] == 0
    assert rollup["curtailed_wh"] == 0
    assert rollup["estimated_value_cents"] == 0
    assert rollup["potential_wh"] == 18_000_000
    assert rollup["loss_bp"] == 0
    assert rollup["loss_percent"] == "0.00%"
    assert rollup["window_potential_wh"] == 0
    assert rollup["window_loss_bp"] is None
    assert report["by_cause"] == []
    assert report["by_site_cause"] == []
    assert report["longest_events"] == []
    # A zero bar still passes with no loss at all.
    assert loss(seeded, "--max-loss-bp", "0")[0] == 0


def test_empty_database(run: Runner) -> None:
    # No sites at all: potential is zero and the share is undefined.
    status, report, _ = loss(run, "--max-loss-bp", "0")
    assert status == 0
    assert report["rollup"]["site_count"] == 0
    assert report["rollup"]["potential_wh"] == 0
    assert report["rollup"]["loss_bp"] is None
    assert report["rollup"]["loss_percent"] == "n/a"
    assert report["by_site"] == []


def test_events_are_clipped_to_the_window(seeded: Runner) -> None:
    tariff(seeded)
    # Starts the day before, ends the day after: only the report day counts.
    curtail(seeded, starts="2026-05-31T22:00:00Z", ends="2026-06-02T02:00:00Z")
    status, report, _ = loss(seeded)
    assert status == 0
    assert report["rollup"]["curtailed_wh"] == 12_000_000  # 500 kW x 24 h
    assert report["rollup"]["loss_bp"] == 6667
    longest = event(report)
    assert longest["clipped_from"] == "2026-06-01T00:00:00Z"
    assert longest["clipped_to"] == "2026-06-02T00:00:00Z"
    assert longest["duration_seconds"] == 86_400
    # A narrower instant window clips the same event again.
    status, report, _ = loss(seeded, start="2026-06-01T06:00:00Z", end="2026-06-01T08:00:00Z")
    assert status == 0
    assert report["rollup"]["curtailed_wh"] == 1_000_000
    assert report["rollup"]["potential_wh"] == 1_500_000
    assert report["rollup"]["loss_bp"] == 6667
    assert event(report)["duration_seconds"] == 7200


def test_half_open_bounds_exclude_touching_events(seeded: Runner) -> None:
    tariff(seeded)
    curtail(seeded, "CUR-BEFORE", starts="2026-05-31T22:00:00Z", ends="2026-06-01T00:00:00Z")
    curtail(seeded, "CUR-AFTER", starts="2026-06-02T00:00:00Z", ends="2026-06-02T02:00:00Z")
    status, report, _ = loss(seeded)
    assert status == 0
    assert report["rollup"]["event_count"] == 0
    assert report["rollup"]["curtailed_wh"] == 0
    assert report["longest_events"] == []
    # The following day sees only the second event.
    status, report, _ = loss(seeded, start="2026-06-02", end="2026-06-03")
    assert status == 0
    assert [item["curtailment"] for item in report["longest_events"]] == ["CUR-AFTER"]
    assert report["rollup"]["curtailed_wh"] == 1_000_000


def test_overlapping_events_bind_at_the_lowest_limit(seeded: Runner) -> None:
    tariff(seeded)
    # CUR-01 spills 500 kW 10:00-12:00; CUR-02 spills 650 kW 11:00-13:00.
    # The overlap hour loses 650 kWh once, not 500 + 650.
    curtail(seeded, "CUR-01", reason="congestion")
    curtail(
        seeded,
        "CUR-02",
        starts="2026-06-01T11:00:00Z",
        ends="2026-06-01T13:00:00Z",
        limit_kw="100",
        reason="storm",
    )
    status, report, _ = loss(seeded)
    assert status == 0
    assert report["rollup"]["curtailed_wh"] == 500_000 + 650_000 + 650_000
    assert report["rollup"]["estimated_value_cents"] == 18_000
    assert report["rollup"]["loss_seconds"] == 3 * 3600
    assert by_cause(report, "congestion")["curtailed_wh"] == 500_000
    assert by_cause(report, "storm")["curtailed_wh"] == 1_300_000
    first, second = event(report, "CUR-01"), event(report, "CUR-02")
    assert first["attributed_curtailed_wh"] == 500_000
    assert first["binding_seconds"] == 3600
    assert first["duration_seconds"] == 7200
    assert second["attributed_curtailed_wh"] == 1_300_000
    assert second["binding_seconds"] == 7200
    # Cause and site/cause groupings sum back to the rollup.
    assert sum(item["curtailed_wh"] for item in report["by_cause"]) == 1_800_000
    assert sum(item["curtailed_wh"] for item in report["by_site_cause"]) == 1_800_000
    assert sum(item["estimated_value_cents"] for item in report["by_cause"]) == 18_000


def test_equal_limits_attribute_to_earliest_then_code(seeded: Runner) -> None:
    tariff(seeded)
    # Same ceiling: the earlier start binds even with the later code.
    curtail(
        seeded, "CUR-Z", starts="2026-06-01T10:00:00Z", ends="2026-06-01T12:00:00Z", reason="early"
    )
    curtail(
        seeded, "CUR-A", starts="2026-06-01T11:00:00Z", ends="2026-06-01T13:00:00Z", reason="late"
    )
    status, report, _ = loss(seeded)
    assert status == 0
    assert report["rollup"]["curtailed_wh"] == 1_500_000  # 500 kW x 3 h, once
    assert event(report, "CUR-Z")["attributed_curtailed_wh"] == 1_000_000
    assert event(report, "CUR-Z")["binding_seconds"] == 7200
    assert event(report, "CUR-A")["attributed_curtailed_wh"] == 500_000
    assert by_cause(report, "early")["curtailed_wh"] == 1_000_000
    assert by_cause(report, "late")["curtailed_wh"] == 500_000


def test_same_start_tie_breaks_on_code(seeded: Runner) -> None:
    tariff(seeded)
    curtail(seeded, "CUR-B", reason="bee")
    curtail(seeded, "CUR-A", reason="aye")
    status, report, _ = loss(seeded)
    assert status == 0
    assert report["rollup"]["curtailed_wh"] == 1_000_000
    assert event(report, "CUR-A")["attributed_curtailed_wh"] == 1_000_000
    assert event(report, "CUR-B")["attributed_curtailed_wh"] == 0
    assert event(report, "CUR-B")["binding_seconds"] == 0
    # Both events still count in their cause groups.
    assert by_cause(report, "bee")["event_count"] == 1
    assert by_cause(report, "bee")["curtailed_wh"] == 0


def test_cancelled_events_lose_nothing(seeded: Runner) -> None:
    tariff(seeded)
    curtail(seeded, "CUR-01")
    curtail(seeded, "CUR-02", starts="2026-06-01T14:00:00Z", ends="2026-06-01T16:00:00Z")
    assert seeded("curtailment", "cancel", "CUR-02")[0] == 0
    status, report, _ = loss(seeded)
    assert status == 0
    assert report["rollup"]["event_count"] == 1
    assert report["rollup"]["cancelled_count"] == 1
    assert report["rollup"]["curtailed_wh"] == 1_000_000
    assert [item["curtailment"] for item in report["longest_events"]] == ["CUR-01"]
    # Cancelling the only event leaves an empty but valid report.
    assert seeded("curtailment", "cancel", "CUR-01")[0] == 0
    status, report, _ = loss(seeded, "--max-loss-bp", "0")
    assert status == 0
    assert report["rollup"]["cancelled_count"] == 2
    assert report["rollup"]["curtailed_wh"] == 0


def test_limit_at_or_above_operating_loses_nothing(seeded: Runner) -> None:
    tariff(seeded)
    curtail(seeded, "CUR-EQ", limit_kw="750", reason="at rating")
    curtail(
        seeded,
        "CUR-HI",
        starts="2026-06-01T14:00:00Z",
        ends="2026-06-01T15:00:00Z",
        limit_kw="900",
        reason="above rating",
    )
    status, report, _ = loss(seeded, "--max-loss-bp", "0")
    assert status == 0
    assert report["rollup"]["event_count"] == 2
    assert report["rollup"]["curtailed_wh"] == 0
    assert report["rollup"]["loss_seconds"] == 0
    assert event(report, "CUR-EQ")["excess_w"] == 0
    assert event(report, "CUR-HI")["excess_w"] == 0
    assert by_cause(report, "at rating")["curtailed_wh"] == 0
    # A zero limit spills the whole operating rating.
    curtail(
        seeded,
        "CUR-ZERO",
        starts="2026-06-01T16:00:00Z",
        ends="2026-06-01T17:00:00Z",
        limit_kw="0",
        reason="full stop",
    )
    status, report, _ = loss(seeded)
    assert status == 0
    assert report["rollup"]["curtailed_wh"] == 750_000
    assert report["rollup"]["window_loss_bp"] == 10_000
    assert event(report, "CUR-ZERO")["excess_w"] == 750_000


def test_no_tariff_leaves_value_unpriced(seeded: Runner) -> None:
    curtail(seeded)
    status, report, _ = loss(seeded)
    assert status == 0
    assert report["rollup"]["curtailed_wh"] == 1_000_000
    assert report["rollup"]["estimated_value_cents"] == 0
    assert report["rollup"]["unpriced_wh"] == 1_000_000
    assert by_site(report)["unpriced_wh"] == 1_000_000
    assert by_cause(report, "grid congestion")["unpriced_wh"] == 1_000_000
    assert event(report)["unpriced_wh"] == 1_000_000
    assert event(report)["attributed_value_cents"] == 0
    # Unpriced energy does not by itself force exit 1.
    assert loss(seeded, "--max-loss-bp", "10000")[0] == 0


def test_tariff_change_mid_event_prices_each_segment(seeded: Runner) -> None:
    tariff(seeded, "T-OLD", price="0.10", valid_to="2026-06-01T11:00:00Z")
    tariff(seeded, "T-NEW", price="0.20", valid_from="2026-06-01T11:00:00Z")
    curtail(seeded)
    status, report, _ = loss(seeded)
    assert status == 0
    # 500 kWh at 10c plus 500 kWh at 20c.
    assert report["rollup"]["estimated_value_cents"] == 5_000 + 10_000
    assert report["rollup"]["unpriced_wh"] == 0
    assert event(report)["attributed_value_cents"] == 15_000


def test_tariff_gap_prices_only_the_covered_part(seeded: Runner) -> None:
    tariff(seeded, "T-EARLY", valid_to="2026-06-01T11:00:00Z")
    curtail(seeded)
    status, report, _ = loss(seeded)
    assert status == 0
    assert report["rollup"]["estimated_value_cents"] == 5_000
    assert report["rollup"]["unpriced_wh"] == 500_000
    # A tariff starting after the event prices nothing.
    tariff(seeded, "T-LATE", valid_from="2026-06-01T13:00:00Z")
    status, report, _ = loss(seeded)
    assert status == 0
    assert report["rollup"]["estimated_value_cents"] == 5_000
    assert report["rollup"]["unpriced_wh"] == 500_000


def test_import_tariff_never_prices_curtailment(seeded: Runner) -> None:
    tariff(seeded, "T-IMP", kind="import", price="0.50")
    curtail(seeded)
    status, report, _ = loss(seeded)
    assert status == 0
    assert report["rollup"]["estimated_value_cents"] == 0
    assert report["rollup"]["unpriced_wh"] == 1_000_000
    # An expired export tariff does not price either.
    tariff(seeded, "T-OLD", valid_from="2025-01-01T00:00:00Z", valid_to="2026-01-01T00:00:00Z")
    status, report, _ = loss(seeded)
    assert status == 0
    assert report["rollup"]["unpriced_wh"] == 1_000_000
    assert report["invalid_tariffs"] == []


def test_overlapping_tariffs_are_unpriced_and_named(seeded: Runner, db_path: Path) -> None:
    tariff(seeded, "T-EXP-01")
    insert_tariff(db_path, "T-OVERLAP", "2026-06-01T11:00:00Z", None)
    curtail(seeded)
    status, report, _ = loss(seeded)
    assert status == 0
    # 10:00-11:00 prices at the one tariff; 11:00-12:00 has two, so
    # that half is unpriced rather than priced at an arbitrary pick.
    assert report["rollup"]["estimated_value_cents"] == 5_000
    assert report["rollup"]["unpriced_wh"] == 500_000
    assert report["overlapping_tariffs"] == ["T-EXP-01", "T-OVERLAP"]
    assert report["invalid_tariffs"] == []


def test_invalid_tariff_validity_is_named_not_coverage(seeded: Runner, db_path: Path) -> None:
    insert_tariff(db_path, "T-BAD", "2026-06-01T10:00:00Z", "2026-06-01T09:00:00Z")
    curtail(seeded)
    status, report, _ = loss(seeded)
    assert status == 0
    assert report["invalid_tariffs"] == ["T-BAD"]
    assert report["rollup"]["estimated_value_cents"] == 0
    assert report["rollup"]["unpriced_wh"] == 1_000_000


def test_cause_normalisation_and_unspecified(seeded: Runner) -> None:
    tariff(seeded)
    curtail(seeded, "CUR-01", reason="Grid  Congestion")
    curtail(
        seeded,
        "CUR-02",
        starts="2026-06-01T14:00:00Z",
        ends="2026-06-01T15:00:00Z",
        reason=" grid congestion ",
    )
    curtail(
        seeded,
        "CUR-03",
        starts="2026-06-01T16:00:00Z",
        ends="2026-06-01T17:00:00Z",
        reason=None,
    )
    curtail(
        seeded,
        "CUR-04",
        starts="2026-06-01T18:00:00Z",
        ends="2026-06-01T19:00:00Z",
        reason="   ",
    )
    status, report, _ = loss(seeded)
    assert status == 0
    assert [item["cause"] for item in report["by_cause"]] == [
        "grid congestion",
        "unspecified",
    ]
    congestion = by_cause(report, "grid congestion")
    assert congestion["event_count"] == 2
    assert congestion["curtailed_wh"] == 1_500_000
    unspecified = by_cause(report, "unspecified")
    assert unspecified["event_count"] == 2
    assert unspecified["curtailed_wh"] == 1_000_000
    assert report["rollup"]["curtailed_wh"] == 2_500_000


def test_multi_site_rollup_filter_and_ordering(seeded: Runner) -> None:
    tariff(seeded)
    second_site(seeded)
    tariff(seeded, "T-EXP-02", site="SITE-02", price="0.20")
    curtail(seeded, "CUR-01")
    # SITE-02 runs 400 kW; a 100 kW ceiling for 1 h spills 300 kWh.
    curtail(
        seeded,
        "CUR-02",
        site="SITE-02",
        starts="2026-06-01T10:00:00Z",
        ends="2026-06-01T11:00:00Z",
        limit_kw="100",
        reason="storm",
    )
    status, report, _ = loss(seeded)
    assert status == 0
    assert [item["site"] for item in report["by_site"]] == ["SITE-01", "SITE-02"]
    assert report["rollup"]["site_count"] == 2
    assert report["rollup"]["curtailed_wh"] == 1_300_000
    assert report["rollup"]["estimated_value_cents"] == 10_000 + 6_000
    assert report["rollup"]["potential_wh"] == 18_000_000 + 9_600_000
    assert report["rollup"]["loss_bp"] == 471  # 1300/27600 kWh
    south = by_site(report, "SITE-02")
    assert south["operating_rated_w"] == 400_000
    assert south["curtailed_wh"] == 300_000
    assert south["loss_bp"] == 313  # 300/9600 kWh = 3.125%, half-up
    # Same cause text at two sites stays separate in site/cause.
    curtail(
        seeded,
        "CUR-03",
        site="SITE-02",
        starts="2026-06-01T14:00:00Z",
        ends="2026-06-01T15:00:00Z",
        limit_kw="100",
        reason="Grid congestion",
    )
    status, report, _ = loss(seeded)
    assert status == 0
    pairs = {(i["site"], i["cause"]): i["curtailed_wh"] for i in report["by_site_cause"]}
    assert pairs[("SITE-01", "grid congestion")] == 1_000_000
    assert pairs[("SITE-02", "grid congestion")] == 300_000
    assert by_cause(report, "grid congestion")["curtailed_wh"] == 1_300_000
    # The site filter narrows every grouping and the potential base.
    status, report, _ = loss(seeded, "--site", "SITE-02")
    assert status == 0
    assert report["site"] == "SITE-02"
    assert [item["site"] for item in report["by_site"]] == ["SITE-02"]
    assert report["rollup"]["potential_wh"] == 9_600_000
    assert report["rollup"]["curtailed_wh"] == 600_000
    assert report["rollup"]["loss_bp"] == 625
    assert {item["site"] for item in report["longest_events"]} == {"SITE-02"}
    assert {item["site"] for item in report["by_site_cause"]} == {"SITE-02"}


def test_site_without_loss_still_appears(seeded: Runner) -> None:
    tariff(seeded)
    second_site(seeded)
    curtail(seeded)
    status, report, _ = loss(seeded)
    assert status == 0
    south = by_site(report, "SITE-02")
    assert south["event_count"] == 0
    assert south["curtailed_wh"] == 0
    assert south["potential_wh"] == 9_600_000
    assert south["loss_bp"] == 0
    assert south["window_loss_bp"] is None
    # Its potential dilutes the fleet share.
    assert report["rollup"]["loss_bp"] == 362  # 1000/27600 kWh
    # Filtering to the quiet site reports a clean zero.
    status, report, _ = loss(seeded, "--site", "SITE-02", "--max-loss-bp", "0")
    assert status == 0
    assert report["rollup"]["curtailed_wh"] == 0


def test_site_with_no_operating_assets(seeded: Runner) -> None:
    second_site(seeded, operating=False)
    curtail(
        seeded,
        "CUR-02",
        site="SITE-02",
        limit_kw="0",
        reason="storm",
    )
    status, report, _ = loss(seeded, "--site", "SITE-02", "--max-loss-bp", "0")
    assert status == 0
    south = by_site(report, "SITE-02")
    assert south["operating_rated_w"] == 0
    assert south["potential_wh"] == 0
    assert south["curtailed_wh"] == 0
    assert south["loss_bp"] is None
    assert south["loss_percent"] == "n/a"
    assert south["over_max_loss"] is False
    assert report["attention_required"] is False
    assert event(report, "CUR-02")["excess_w"] == 0
    assert event(report, "CUR-02")["duration_seconds"] == 7200


def test_only_operating_assets_count_toward_potential(seeded: Runner) -> None:
    tariff(seeded)
    # A planned 500 kW array and a faulted battery change nothing.
    assert (
        seeded(
            "asset",
            "add",
            "PV-02",
            "--site",
            "SITE-01",
            "--kind",
            "solar_array",
            "--name",
            "Array2",
            "--rated-kw",
            "500",
        )[0]
        == 0
    )
    curtail(seeded)
    status, report, _ = loss(seeded)
    assert status == 0
    assert by_site(report)["operating_rated_w"] == 750_000
    assert report["rollup"]["potential_wh"] == 18_000_000
    assert seeded("asset", "status", "BAT-01", "faulted")[0] == 0
    status, report, _ = loss(seeded)
    assert status == 0
    # Only the 500 kW array remains operating: spill drops to 250 kW.
    assert by_site(report)["operating_rated_w"] == 500_000
    assert report["rollup"]["curtailed_wh"] == 500_000
    assert report["rollup"]["potential_wh"] == 12_000_000
    assert report["rollup"]["loss_bp"] == 417


def test_unknown_site_and_bad_windows_are_errors(seeded: Runner) -> None:
    status, payload, _ = seeded(
        "curtailment", "loss", "--from", FROM, "--to", TO, "--site", "NOPE-01"
    )
    assert status == 1
    assert payload["error"] == "site_not_found"  # type: ignore[index]
    for start, end in ((TO, FROM), (FROM, FROM), ("2026-13-01", TO), (FROM, "soon")):
        status, payload, _ = seeded("curtailment", "loss", "--from", start, "--to", end)
        assert status == 2, (start, end)
        assert payload["error"] in {"bad_period", "bad_date", "bad_timestamp"}  # type: ignore[index]
    # Missing required bounds are an argparse refusal.
    with pytest.raises(SystemExit):
        seeded("curtailment", "loss", "--from", FROM)
    with pytest.raises(SystemExit):
        seeded("curtailment", "loss")
    with pytest.raises(SystemExit):
        seeded("curtailment", "loss", "--from", FROM, "--to", TO, "--max-loss-bp", "x")


def test_longest_events_order_and_top(seeded: Runner) -> None:
    tariff(seeded)
    curtail(
        seeded,
        "CUR-SHORT",
        starts="2026-06-01T08:00:00Z",
        ends="2026-06-01T09:00:00Z",
        reason="short",
    )
    curtail(
        seeded,
        "CUR-LONG",
        starts="2026-06-01T10:00:00Z",
        ends="2026-06-01T14:00:00Z",
        limit_kw="700",
        reason="long shallow",
    )
    curtail(
        seeded, "CUR-MID", starts="2026-06-01T16:00:00Z", ends="2026-06-01T18:00:00Z", reason="mid"
    )
    curtail(
        seeded,
        "CUR-ALSO-MID",
        starts="2026-06-01T20:00:00Z",
        ends="2026-06-01T22:00:00Z",
        limit_kw="500",
        reason="mid shallow",
    )
    status, report, _ = loss(seeded)
    assert status == 0
    # Duration first, then attributed loss: the 4 h shallow event leads,
    # and the deeper 2 h event beats the shallower 2 h one.
    assert [item["curtailment"] for item in report["longest_events"]] == [
        "CUR-LONG",
        "CUR-MID",
        "CUR-ALSO-MID",
        "CUR-SHORT",
    ]
    assert event(report, "CUR-LONG")["attributed_curtailed_wh"] == 200_000
    status, report, _ = loss(seeded, "--top", "2")
    assert status == 0
    assert [item["curtailment"] for item in report["longest_events"]] == [
        "CUR-LONG",
        "CUR-MID",
    ]
    status, report, _ = loss(seeded, "--top", "1")
    assert [item["curtailment"] for item in report["longest_events"]] == ["CUR-LONG"]
    # Top bounds only the list, never the totals.
    assert report["rollup"]["event_count"] == 4


def test_fractional_energy_rounds_half_up(seeded: Runner) -> None:
    tariff(seeded, price="0.10")
    # One minute spilling 500 kW is 8333.33 Wh, reported 8333.
    curtail(seeded, ends="2026-06-01T10:01:00Z")
    status, report, _ = loss(seeded)
    assert status == 0
    assert report["rollup"]["curtailed_wh"] == 8333
    assert report["rollup"]["loss_seconds"] == 60
    # 8.333 kWh at 10c is 83.33 cents, reported 83.
    assert report["rollup"]["estimated_value_cents"] == 83
    # Three minutes is exactly 25000 Wh and 250 cents.
    curtail(seeded, "CUR-02", starts="2026-06-01T11:00:00Z", ends="2026-06-01T11:03:00Z")
    status, report, _ = loss(seeded)
    assert status == 0
    assert report["rollup"]["curtailed_wh"] == 8333 + 25_000
    assert report["rollup"]["estimated_value_cents"] == 83 + 250


def test_multi_day_window_dilutes_share_not_energy(seeded: Runner) -> None:
    tariff(seeded)
    curtail(seeded)
    status, report, _ = loss(seeded, start="2026-06-01", end="2026-07-01")
    assert status == 0
    assert report["rollup"]["curtailed_wh"] == 1_000_000
    assert report["rollup"]["potential_wh"] == 18_000_000 * 30
    assert report["rollup"]["loss_bp"] == 19  # 1000/540000 kWh
    assert report["rollup"]["window_loss_bp"] == 6667
    # The same event inside its own two hours is a 6667 bp share.
    status, report, _ = loss(
        seeded,
        start="2026-06-01T10:00:00Z",
        end="2026-06-01T12:00:00Z",
    )
    assert status == 0
    assert report["rollup"]["loss_bp"] == 6667
    assert (
        loss(
            seeded,
            "--max-loss-bp",
            "6666",
            start="2026-06-01T10:00:00Z",
            end="2026-06-01T12:00:00Z",
        )[0]
        == 1
    )


def test_instruction_curtailment_is_counted(seeded: Runner) -> None:
    tariff(seeded)
    ok(
        seeded,
        "instruction issue INS-01 --site SITE-01 --kind curtailment"
        " --issued-at 2026-06-01T09:00:00Z --starts-at 2026-06-01T10:00:00Z"
        " --ends-at 2026-06-01T12:00:00Z --limit-kw 250 --reason storm",
    )
    # Before compliance there is no enforcing window to lose energy to.
    status, report, _ = loss(seeded)
    assert status == 0
    assert report["rollup"]["event_count"] == 0
    ok(seeded, "instruction ack INS-01 --at 2026-06-01T09:05:00Z")
    ok(seeded, "instruction comply INS-01 --at 2026-06-01T09:10:00Z")
    status, report, _ = loss(seeded)
    assert status == 0
    assert report["rollup"]["curtailed_wh"] == 1_000_000
    assert event(report, "INS-01-C")["cause"] == "instruction ins-01"
    assert by_cause(report, "instruction ins-01")["estimated_value_cents"] == 10_000


def test_single_event_matches_curtailment_estimate(seeded: Runner) -> None:
    tariff(seeded)
    curtail(seeded)
    estimate = ok(seeded, "curtailment estimate CUR-01")["estimate"]
    status, report, _ = loss(seeded)
    assert status == 0
    assert estimate["estimated_curtailed_wh"] == 1_000_000
    assert event(report)["attributed_curtailed_wh"] == estimate["estimated_curtailed_wh"]
    assert estimate["duration_seconds"] == event(report)["duration_seconds"]
    assert estimate["operating_rated_w"] == event(report)["operating_rated_w"]


def test_report_is_read_only_and_viewer_may_read(seeded: Runner, db_path: Path) -> None:
    tariff(seeded)
    curtail(seeded)
    assert "curtailment loss" not in MUTATING

    def audit_count() -> int:
        with sqlite3.connect(db_path) as conn:
            return int(conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0])

    before = audit_count()
    status, report, _ = loss(seeded, "--max-loss-bp", "1")
    assert status == 1
    assert audit_count() == before
    listing = ok(seeded, "curtailment list --site SITE-01")
    assert listing["count"] == 1
    assert audit_count() == before
    # A viewer gets the report, threshold exit included.
    ok(seeded, "user add ADMIN-01 --name Ada --role admin", actor="ADMIN-01")
    ok(seeded, "user add VIEW-01 --name Vera --role viewer", actor="ADMIN-01")
    status, report, _ = loss(seeded, actor="VIEW-01")
    assert status == 0
    assert report["rollup"]["curtailed_wh"] == 1_000_000
    status, _, _ = loss(seeded, "--max-loss-bp", "1", actor="VIEW-01")
    assert status == 1


def test_sites_over_bar_named_even_when_fleet_passes(seeded: Runner) -> None:
    tariff(seeded)
    second_site(seeded, rated_kw="100")
    # SITE-01 loses 556 bp of its potential; SITE-02 loses nothing but
    # its small potential barely dilutes the fleet share.
    curtail(seeded)
    status, report, _ = loss(seeded, "--max-loss-bp", "540")
    assert status == 0  # fleet: 1000/20400 kWh = 490 bp
    assert report["rollup"]["loss_bp"] == 490
    assert report["attention_required"] is False
    assert report["sites_over_max_loss"] == ["SITE-01"]
    assert by_site(report)["over_max_loss"] is True
    assert by_site(report, "SITE-02")["over_max_loss"] is False
    # Tighten the bar below the fleet share and the exit flips.
    status, report, _ = loss(seeded, "--max-loss-bp", "489")
    assert status == 1
    assert report["attention_required"] is True


def test_adjacent_events_do_not_overlap(seeded: Runner) -> None:
    tariff(seeded)
    curtail(seeded, "CUR-01", reason="first")
    curtail(
        seeded,
        "CUR-02",
        starts="2026-06-01T12:00:00Z",
        ends="2026-06-01T14:00:00Z",
        limit_kw="100",
        reason="second",
    )
    status, report, _ = loss(seeded)
    assert status == 0
    assert report["rollup"]["curtailed_wh"] == 1_000_000 + 1_300_000
    assert report["rollup"]["loss_seconds"] == 4 * 3600
    assert event(report, "CUR-01")["binding_seconds"] == 7200
    assert event(report, "CUR-02")["binding_seconds"] == 7200


def test_deep_event_inside_shallow_event(seeded: Runner) -> None:
    tariff(seeded)
    # Shallow 700 kW ceiling all morning, deep 0 kW for one hour inside.
    curtail(
        seeded,
        "CUR-SHALLOW",
        starts="2026-06-01T08:00:00Z",
        ends="2026-06-01T12:00:00Z",
        limit_kw="700",
        reason="shallow",
    )
    curtail(
        seeded,
        "CUR-DEEP",
        starts="2026-06-01T10:00:00Z",
        ends="2026-06-01T11:00:00Z",
        limit_kw="0",
        reason="deep",
    )
    status, report, _ = loss(seeded)
    assert status == 0
    # 3 h spilling 50 kW plus 1 h spilling 750 kW.
    assert report["rollup"]["curtailed_wh"] == 150_000 + 750_000
    assert by_cause(report, "shallow")["curtailed_wh"] == 150_000
    assert by_cause(report, "deep")["curtailed_wh"] == 750_000
    assert event(report, "CUR-SHALLOW")["binding_seconds"] == 3 * 3600
    assert event(report, "CUR-SHALLOW")["duration_seconds"] == 4 * 3600
    assert report["rollup"]["window_potential_wh"] == 3_000_000
    assert report["rollup"]["window_loss_bp"] == 3000


@pytest.mark.parametrize(
    "limit_kw,expected_wh",
    [
        ("0", 1_500_000),
        ("250", 1_000_000),
        ("500", 500_000),
        ("749", 2_000),
        ("750", 0),
        ("1000", 0),
    ],
)
def test_spill_scales_with_limit(seeded: Runner, limit_kw: str, expected_wh: int) -> None:
    tariff(seeded)
    curtail(seeded, limit_kw=limit_kw)
    status, report, _ = loss(seeded)
    assert status == 0
    assert report["rollup"]["curtailed_wh"] == expected_wh
    assert event(report)["attributed_curtailed_wh"] == expected_wh
    assert event(report)["excess_w"] == max(0, 750_000 - int(limit_kw) * 1000)


@pytest.mark.parametrize(
    "price,expected_cents",
    [("0", 0), ("0.01", 1_000), ("0.10", 10_000), ("0.255", 25_500), ("1.00", 100_000)],
)
def test_value_scales_with_tariff_price(seeded: Runner, price: str, expected_cents: int) -> None:
    tariff(seeded, price=price)
    curtail(seeded)
    status, report, _ = loss(seeded)
    assert status == 0
    assert report["rollup"]["estimated_value_cents"] == expected_cents
    # A zero price is priced, not unpriced.
    assert report["rollup"]["unpriced_wh"] == 0


def test_default_top_is_ten(seeded: Runner) -> None:
    tariff(seeded)
    for index in range(12):
        hour = index * 2
        curtail(
            seeded,
            f"CUR-{index:02d}",
            starts=f"2026-06-01T{hour:02d}:00:00Z",
            ends=f"2026-06-01T{hour + 1:02d}:00:00Z",
            reason=f"cause {index}",
        )
    status, report, _ = loss(seeded)
    assert status == 0
    assert report["rollup"]["event_count"] == 12
    assert len(report["longest_events"]) == 10
    # Equal durations and losses order by clipped start.
    assert [item["curtailment"] for item in report["longest_events"]] == [
        f"CUR-{index:02d}" for index in range(10)
    ]
    status, report, _ = loss(seeded, "--top", "100")
    assert status == 0
    assert len(report["longest_events"]) == 12
    assert report["rollup"]["curtailed_wh"] == 12 * 500_000


def test_cause_ordering_by_loss_then_name(seeded: Runner) -> None:
    tariff(seeded)
    curtail(seeded, "CUR-01", reason="zulu")
    curtail(
        seeded, "CUR-02", starts="2026-06-01T14:00:00Z", ends="2026-06-01T15:00:00Z", reason="alpha"
    )
    curtail(
        seeded, "CUR-03", starts="2026-06-01T16:00:00Z", ends="2026-06-01T17:00:00Z", reason="mike"
    )
    status, report, _ = loss(seeded)
    assert status == 0
    # Zulu lost most; alpha and mike tie and order by name.
    assert [item["cause"] for item in report["by_cause"]] == [
        "zulu",
        "alpha",
        "mike",
    ]
    assert [item["curtailed_wh"] for item in report["by_cause"]] == [
        1_000_000,
        500_000,
        500_000,
    ]


def test_complex_scenario_groupings_reconcile(seeded: Runner) -> None:
    tariff(seeded)
    second_site(seeded)
    tariff(seeded, "T-EXP-02", site="SITE-02", price="0.05")
    curtail(seeded, "CUR-01", reason="congestion")
    curtail(
        seeded,
        "CUR-02",
        starts="2026-06-01T11:00:00Z",
        ends="2026-06-01T13:00:00Z",
        limit_kw="100",
        reason="storm",
    )
    curtail(seeded, "CUR-03", site="SITE-02", limit_kw="100", reason="storm")
    curtail(
        seeded,
        "CUR-04",
        site="SITE-02",
        starts="2026-06-01T14:00:00Z",
        ends="2026-06-01T16:00:00Z",
        limit_kw="700",
        reason="congestion",
    )
    curtail(
        seeded,
        "CUR-05",
        starts="2026-06-01T18:00:00Z",
        ends="2026-06-01T19:00:00Z",
        reason="cancelled cause",
    )
    assert seeded("curtailment", "cancel", "CUR-05")[0] == 0
    status, report, _ = loss(seeded)
    assert status == 0
    rollup = report["rollup"]
    assert rollup["event_count"] == 4
    assert rollup["cancelled_count"] == 1
    for grouping in ("by_site", "by_cause", "by_site_cause"):
        assert sum(i["curtailed_wh"] for i in report[grouping]) == rollup["curtailed_wh"]
        assert (
            sum(i["estimated_value_cents"] for i in report[grouping])
            == rollup["estimated_value_cents"]
        )
        assert sum(i["event_count"] for i in report[grouping]) == 4
    assert (
        sum(i["attributed_curtailed_wh"] for i in report["longest_events"])
        == rollup["curtailed_wh"]
    )
    assert (
        sum(i["attributed_value_cents"] for i in report["longest_events"])
        == rollup["estimated_value_cents"]
    )
    # SITE-02's 700 kW ceiling is above its 400 kW rating: counted, no loss.
    assert by_cause(report, "congestion")["event_count"] == 2


def test_report_keys_are_stable(seeded: Runner) -> None:
    tariff(seeded)
    curtail(seeded)
    status, report, _ = loss(seeded)
    assert status == 0
    assert set(report) == {
        "from",
        "to",
        "site",
        "estimate",
        "max_loss_bp",
        "attention_required",
        "sites_over_max_loss",
        "invalid_tariffs",
        "overlapping_tariffs",
        "rollup",
        "by_site",
        "by_cause",
        "by_site_cause",
        "longest_events",
    }
    assert set(report["rollup"]) == {
        "event_count",
        "curtailed_wh",
        "curtailed_kwh",
        "estimated_value_cents",
        "unpriced_wh",
        "loss_seconds",
        "potential_wh",
        "loss_bp",
        "loss_percent",
        "site_count",
        "cancelled_count",
        "window_potential_wh",
        "window_loss_bp",
    }
    assert set(by_site(report)) == set(report["rollup"]) - {
        "site_count",
        "cancelled_count",
    } | {"site", "status", "operating_rated_w", "over_max_loss"}
    assert set(by_cause(report, "grid congestion")) == {
        "cause",
        "event_count",
        "curtailed_wh",
        "curtailed_kwh",
        "estimated_value_cents",
        "unpriced_wh",
        "loss_seconds",
    }
    assert set(event(report)) == {
        "curtailment",
        "site",
        "cause",
        "clipped_from",
        "clipped_to",
        "duration_seconds",
        "limit_w",
        "operating_rated_w",
        "excess_w",
        "attributed_curtailed_wh",
        "attributed_value_cents",
        "unpriced_wh",
        "binding_seconds",
    }


def test_help_lists_loss_leaf(seeded: Runner) -> None:
    with pytest.raises(SystemExit) as excinfo:
        seeded("curtailment", "--help", as_json=False)
    assert excinfo.value.code == 0
    with pytest.raises(SystemExit) as excinfo:
        seeded("curtailment", "loss", "--help", as_json=False)
    assert excinfo.value.code == 0


def test_suspended_site_still_reports(seeded: Runner) -> None:
    tariff(seeded)
    curtail(seeded)
    assert seeded("site", "status", "SITE-01", "suspended")[0] == 0
    status, report, _ = loss(seeded)
    assert status == 0
    assert by_site(report)["status"] == "suspended"
    assert report["rollup"]["curtailed_wh"] == 1_000_000


def test_overlap_across_tariff_boundary(seeded: Runner) -> None:
    tariff(seeded, "T-OLD", price="0.10", valid_to="2026-06-01T11:30:00Z")
    tariff(seeded, "T-NEW", price="0.30", valid_from="2026-06-01T11:30:00Z")
    curtail(seeded, "CUR-01", reason="shallow")
    curtail(
        seeded,
        "CUR-02",
        starts="2026-06-01T11:00:00Z",
        ends="2026-06-01T13:00:00Z",
        limit_kw="250",
        reason="same depth",
    )
    status, report, _ = loss(seeded)
    assert status == 0
    # Equal depth: CUR-01 binds 10:00-12:00, CUR-02 binds 12:00-13:00.
    # Energy: 3 h x 500 kWh. Value: 1.5 h at 10c, 1.5 h at 30c per kWh
    # on 500 kW, i.e. 750 kWh each way.
    assert report["rollup"]["curtailed_wh"] == 1_500_000
    assert report["rollup"]["estimated_value_cents"] == 7_500 + 22_500
    assert event(report, "CUR-01")["attributed_value_cents"] == 7_500 + 7_500
    assert event(report, "CUR-02")["attributed_value_cents"] == 15_000
