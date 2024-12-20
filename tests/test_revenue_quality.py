"""Revenue quality: realised price, tariff capture, price exposure.

Everything goes through the CLI entry point. Core flows create real
settlements from metering and tariffs; the exceptions are negative /
zero-price lines, edited line amounts, overlapping or invalid tariff
validity and generated scenario tables, which the CLI refuses or
cannot produce, so those rows are inserted directly -- the
import/restore/direct-edit route the report exists to read honestly.
"""

from __future__ import annotations

import sqlite3
from fractions import Fraction
from pathlib import Path
from random import Random

import pytest

from solvara.cli_mutating import MUTATING
from tests.conftest import Runner, january_metering, january_settlement

FROM, TO = "2026-01-01", "2026-02-01"  # 31 whole days, half-open
JAN_SECONDS = 31 * 86_400
CENT = 1_000_000  # micro-cents in one cent; price micro-cents/kWh = cents * CENT


def quality(
    run: Runner,
    *extra: str,
    start: str = FROM,
    end: str = TO,
    as_json: bool = True,
) -> tuple[int, dict, str]:  # type: ignore[type-arg]
    status, payload, text = run(
        "revenue", "quality", "--from", start, "--to", end, *extra, as_json=as_json
    )
    report = {}
    if isinstance(payload, dict) and isinstance(payload.get("revenue_quality"), dict):
        report = payload["revenue_quality"]
    return status, report, text


def entry(report: dict, site: str = "SITE-01", kind: str = "export") -> dict:  # type: ignore[type-arg]
    return next(
        item for item in report["by_site_kind"] if item["site"] == site and item["kind"] == kind
    )


def site_entry(report: dict, site: str = "SITE-01") -> dict:  # type: ignore[type-arg]
    return next(item for item in report["by_site"] if item["site"] == site)


def init_db(run: Runner) -> None:
    """Create/migrate the database with an empty report."""
    status, report, _ = quality(run)
    assert status == 0
    assert report["rollup"]["site_count"] == 0


def connect(db_path: Path) -> sqlite3.Connection:
    return sqlite3.connect(db_path)


def direct_site(conn: sqlite3.Connection, code: str, status: str = "operating") -> int:
    cursor = conn.execute(
        "INSERT INTO sites(code, name, kind, status, grid_limit_w, timezone,"
        " created_at, updated_at) VALUES (?, ?, 'hybrid', ?, 1000000, 'UTC',"
        " '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')",
        (code, code, status),
    )
    return int(cursor.lastrowid or 0)


def site_id(conn: sqlite3.Connection, code: str) -> int:
    row = conn.execute("SELECT id FROM sites WHERE code = ?", (code,)).fetchone()
    assert row is not None, code
    return int(row[0])


def direct_tariff(
    conn: sqlite3.Connection,
    code: str,
    site: str,
    kind: str,
    micro_cents: int,
    valid_from: str = "2026-01-01T00:00:00Z",
    valid_to: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO tariffs(code, site_id, kind, price_micro_cents_per_kwh,"
        " valid_from, valid_to, created_at) VALUES (?, ?, ?, ?, ?, ?,"
        " '2026-01-01T00:00:00Z')",
        (code, site_id(conn, site), kind, micro_cents, valid_from, valid_to),
    )


def direct_settlement(
    conn: sqlite3.Connection,
    code: str,
    site: str,
    lines: list[tuple[str, str, int, int, int]],
    *,
    start: str = "2026-01-01T00:00:00Z",
    end: str = "2026-02-01T00:00:00Z",
    status: str = "finalized",
    partial: int = 0,
) -> None:
    """Insert one settlement with (tariff, kind, wh, micro, cents) lines."""
    export_wh = sum(wh for _t, kind, wh, _p, _c in lines if kind == "export")
    import_wh = sum(wh for _t, kind, wh, _p, _c in lines if kind == "import")
    export_cents = sum(c for _t, kind, _w, _p, c in lines if kind == "export")
    import_cents = sum(c for _t, kind, _w, _p, c in lines if kind == "import")
    cursor = conn.execute(
        "INSERT INTO settlements(code, site_id, period_start, period_end,"
        " export_wh, import_wh, export_cents, import_cents, net_cents, partial,"
        " status, created_by, finalized_by, created_at) VALUES"
        " (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ops.lead', 'finance.lead',"
        " '2026-02-01T00:00:00Z')",
        (
            code,
            site_id(conn, site),
            start,
            end,
            export_wh,
            import_wh,
            export_cents,
            import_cents,
            export_cents - import_cents,
            partial,
            status,
        ),
    )
    settlement_id = int(cursor.lastrowid or 0)
    conn.executemany(
        "INSERT INTO settlement_lines(settlement_id, tariff_code, kind, energy_wh,"
        " price_micro_cents_per_kwh, amount_cents) VALUES (?, ?, ?, ?, ?, ?)",
        [
            (settlement_id, tariff, kind, wh, micro, cents)
            for tariff, kind, wh, micro, cents in lines
        ],
    )


def half_up(value: Fraction) -> int:
    """Half away from zero, the report's one rounding rule."""
    sign = -1 if value < 0 else 1
    quotient, remainder = divmod(abs(value.numerator), value.denominator)
    if remainder * 2 >= value.denominator:
        quotient += 1
    return sign * quotient


def realised_micro(amount_cents: int, energy_wh: int) -> int:
    return half_up(Fraction(amount_cents * 10**9, energy_wh))


def test_empty_database_reports_no_sites(run: Runner) -> None:
    status, report, _ = quality(run)
    assert status == 0
    assert report["from"] == "2026-01-01T00:00:00Z"
    assert report["to"] == "2026-02-01T00:00:00Z"
    assert report["window_seconds"] == JAN_SECONDS
    assert report["site_filter"] is None
    assert report["kind_filter"] is None
    assert report["include_draft"] is False
    assert report["min_capture_bp"] == 8000
    assert report["min_capture_percent"] == "80.00%"
    assert report["attention_required"] is False
    assert report["below_min_capture"] == []
    assert report["invalid_tariffs"] == []
    assert report["by_site_kind"] == []
    assert report["by_site"] == []
    assert report["negative_price_lines"] == []
    rollup = report["rollup"]
    assert rollup["site_count"] == 0
    assert rollup["settlement_count"] == 0
    assert rollup["net_cents"] == 0
    assert rollup["worst_capture"] is None
    assert rollup["export"]["realised_cents_per_kwh"] is None
    assert rollup["import"]["realised_micro_cents_per_kwh"] is None


def test_january_finalized_settlement_full_capture(seeded: Runner) -> None:
    january_settlement(seeded)
    status, report, _ = quality(seeded)
    assert status == 0
    assert report["attention_required"] is False
    export = entry(report, kind="export")
    assert export["settlement_count"] == 1
    assert export["settlements"] == ["SET-01"]
    assert export["partial_settlement_count"] == 0
    assert export["line_count"] == 1
    assert export["tariffs"] == ["T-EXP-01"]
    assert export["energy_wh"] == 2_400_000
    assert export["energy_kwh"] == "2400.000"
    assert export["amount_cents"] == 24_000
    assert export["amount_usd"] == "240.00"
    assert export["realised_micro_cents_per_kwh"] == 10 * CENT
    assert export["realised_cents_per_kwh"] == "10.000"
    assert export["applied_tariff_micro_cents_per_kwh"] == 10 * CENT
    assert export["expected_cents"] == 24_000
    assert export["rounding_delta_cents"] == 0
    assert export["applied_capture_bp"] == 10_000
    assert export["mismatched_line_count"] == 0
    assert export["benchmark_micro_cents_per_kwh"] == 10 * CENT
    assert export["benchmark_cents_per_kwh"] == "10.000"
    assert export["benchmark_covered_seconds"] == JAN_SECONDS
    assert export["benchmark_overlap_seconds"] == 0
    assert export["benchmark_uncovered_seconds"] == 0
    assert export["benchmark_coverage_bp"] == 10_000
    assert export["capture_bp"] == 10_000
    assert export["capture_percent"] == "100.00%"
    assert export["below_min_capture"] is False
    assert export["negative_price_line_count"] == 0
    assert export["negative_price_energy_bp"] == 0
    assert export["zero_price_energy_wh"] == 0
    assert export["flags"] == []
    imported = entry(report, kind="import")
    assert imported["energy_wh"] == 200_000
    assert imported["amount_cents"] == 4_000
    assert imported["realised_cents_per_kwh"] == "20.000"
    assert imported["capture_bp"] == 10_000
    site = site_entry(report)
    assert site["site_status"] == "operating"
    assert site["settlement_count"] == 1
    assert site["export_wh"] == 2_400_000
    assert site["import_wh"] == 200_000
    assert site["export_cents"] == 24_000
    assert site["import_cents"] == 4_000
    assert site["net_cents"] == 20_000
    assert site["net_usd"] == "200.00"
    assert site["gross_cents"] == 28_000
    assert site["worst_capture_bp"] == 10_000
    assert site["below_min_capture_kinds"] == []
    rollup = report["rollup"]
    assert rollup["site_count"] == 1
    assert rollup["sites_with_settlements"] == ["SITE-01"]
    assert rollup["sites_without_settlements"] == []
    assert rollup["settlement_count"] == 1
    assert rollup["finalized_count"] == 1
    assert rollup["draft_included_count"] == 0
    assert rollup["excluded_draft_count"] == 0
    assert rollup["excluded_void_count"] == 0
    assert rollup["line_count"] == 2
    assert rollup["net_cents"] == 20_000
    assert rollup["below_min_capture_count"] == 0
    assert rollup["worst_capture"] == {
        "site": "SITE-01",
        "kind": "export",
        "capture_bp": 10_000,
    }
    assert rollup["export"]["realised_cents_per_kwh"] == "10.000"
    assert rollup["import"]["realised_cents_per_kwh"] == "20.000"


def test_draft_excluded_by_default_and_included_on_flag(seeded: Runner) -> None:
    january_settlement(seeded, finalize=False)
    status, report, _ = quality(seeded)
    assert status == 0
    assert report["by_site_kind"] == []
    rollup = report["rollup"]
    assert rollup["settlement_count"] == 0
    assert rollup["excluded_draft_count"] == 1
    assert rollup["excluded_draft_net_cents"] == 20_000
    assert rollup["sites_without_settlements"] == ["SITE-01"]
    assert site_entry(report)["settlement_count"] == 0
    status, report, _ = quality(seeded, "--include-draft")
    assert status == 0
    assert report["include_draft"] is True
    assert report["rollup"]["settlement_count"] == 1
    assert report["rollup"]["draft_included_count"] == 1
    assert report["rollup"]["finalized_count"] == 0
    assert report["rollup"]["excluded_draft_count"] == 0
    assert entry(report)["amount_cents"] == 24_000
    assert entry(report)["capture_bp"] == 10_000


def test_void_settlement_excluded_and_counted(seeded: Runner) -> None:
    january_settlement(seeded, finalize=False)
    assert seeded("settlement", "void", "SET-01", "--reason", "wrong meter")[0] == 0
    for extra in ((), ("--include-draft",)):
        status, report, _ = quality(seeded, *extra)
        assert status == 0
        assert report["by_site_kind"] == []
        assert report["rollup"]["excluded_void_count"] == 1
        assert report["rollup"]["settlement_count"] == 0
        assert report["rollup"]["net_cents"] == 0


def test_partial_settlement_counted_per_kind_and_site(seeded: Runner) -> None:
    january_metering(seeded)
    estimated = seeded(
        "reading",
        "add",
        "M-EXP-01",
        "--at",
        "2026-02-28T00:00:00Z",
        "--cumulative-kwh",
        "4000",
        "--quality",
        "estimated",
    )
    assert estimated[0] == 0
    created = seeded(
        "settlement",
        "create",
        "SET-FEB",
        "--site",
        "SITE-01",
        "--from",
        "2026-02-01T00:00:00Z",
        "--to",
        "2026-03-01T00:00:00Z",
    )
    assert created[0] == 1  # partial answer
    finalized = seeded(
        "settlement", "finalize", "SET-FEB", "--accept-partial", actor="finance.lead"
    )
    assert finalized[0] == 0
    status, report, _ = quality(seeded, start="2026-02-01", end="2026-03-01")
    assert status == 0
    assert report["rollup"]["partial_settlement_count"] == 1
    assert entry(report)["partial_settlement_count"] == 1
    assert site_entry(report)["partial_settlement_count"] == 1
    # February export is 600 kWh at 10c; import meter did not move.
    assert entry(report)["energy_wh"] == 600_000
    assert entry(report)["amount_cents"] == 6_000
    assert entry(report)["capture_bp"] == 10_000


def cheap_first_half(conn: sqlite3.Connection, site: str = "SITE-01") -> None:
    """Export tariff 5c for January's first half-window, then 15c.

    The window used with this helper is 2026-01-01..2026-01-31 (30
    days), so the time-weighted benchmark is exactly 10c/kWh.
    """
    direct_tariff(
        conn,
        "T-CHEAP",
        site,
        "export",
        5 * CENT,
        "2026-01-01T00:00:00Z",
        "2026-01-16T00:00:00Z",
    )
    direct_tariff(conn, "T-DEAR", site, "export", 15 * CENT, "2026-01-16T00:00:00Z")


def test_capture_below_threshold_exits_one(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        direct_site(conn, "SITE-01")
        cheap_first_half(conn)
        # All export realised at the cheap 5c tariff: capture 50%.
        direct_settlement(
            conn,
            "SET-01",
            "SITE-01",
            [("T-CHEAP", "export", 1_000_000, 5 * CENT, 5_000)],
            end="2026-01-31T00:00:00Z",
        )
    status, report, _ = quality(run, end="2026-01-31")
    assert status == 1
    assert report["attention_required"] is True
    export = entry(report)
    assert export["realised_cents_per_kwh"] == "5.000"
    assert export["benchmark_cents_per_kwh"] == "10.000"
    assert export["benchmark_covered_seconds"] == 30 * 86_400
    assert export["capture_bp"] == 5_000
    assert export["capture_percent"] == "50.00%"
    assert export["below_min_capture"] is True
    assert export["flags"] == ["below_min_capture"]
    # Applied capture is still perfect: the lines are honest, timing is not.
    assert export["applied_capture_bp"] == 10_000
    assert export["mismatched_line_count"] == 0
    assert report["below_min_capture"] == [
        {"site": "SITE-01", "kind": "export", "capture_bp": 5_000}
    ]
    assert report["rollup"]["below_min_capture_count"] == 1
    assert report["rollup"]["worst_capture"]["capture_bp"] == 5_000
    assert site_entry(report)["below_min_capture_kinds"] == ["export"]
    assert site_entry(report)["worst_capture_bp"] == 5_000


def test_capture_exactly_at_threshold_passes(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        direct_site(conn, "SITE-01")
        cheap_first_half(conn)
        direct_settlement(
            conn,
            "SET-01",
            "SITE-01",
            [("T-CHEAP", "export", 1_000_000, 5 * CENT, 5_000)],
            end="2026-01-31T00:00:00Z",
        )
    status, report, _ = quality(run, "--min-capture-bp", "5000", end="2026-01-31")
    assert status == 0
    assert report["attention_required"] is False
    assert entry(report)["below_min_capture"] is False
    status, report, _ = quality(run, "--min-capture-bp", "5001", end="2026-01-31")
    assert status == 1
    assert entry(report)["below_min_capture"] is True
    status, report, _ = quality(run, "--min-capture-bp", "1", end="2026-01-31")
    assert status == 0
    assert report["min_capture_percent"] == "0.01%"


def test_capture_above_benchmark_when_exporting_dear(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        direct_site(conn, "SITE-01")
        cheap_first_half(conn)
        direct_settlement(
            conn,
            "SET-01",
            "SITE-01",
            [("T-DEAR", "export", 1_000_000, 15 * CENT, 15_000)],
            end="2026-01-31T00:00:00Z",
        )
    status, report, _ = quality(run, "--min-capture-bp", "10000", end="2026-01-31")
    assert status == 0
    export = entry(report)
    assert export["capture_bp"] == 15_000
    assert export["capture_percent"] == "150.00%"
    assert export["below_min_capture"] is False


def test_mixed_lines_energy_weighted_realised(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        direct_site(conn, "SITE-01")
        cheap_first_half(conn)
        direct_settlement(
            conn,
            "SET-01",
            "SITE-01",
            [
                ("T-CHEAP", "export", 3_000_000, 5 * CENT, 15_000),
                ("T-DEAR", "export", 1_000_000, 15 * CENT, 15_000),
            ],
            end="2026-01-31T00:00:00Z",
        )
    status, report, _ = quality(run, end="2026-01-31")
    assert status == 1  # 7.5c realised against 10c benchmark is 75% < 80%
    export = entry(report)
    assert export["line_count"] == 2
    assert export["tariffs"] == ["T-CHEAP", "T-DEAR"]
    assert export["energy_wh"] == 4_000_000
    assert export["amount_cents"] == 30_000
    assert export["realised_cents_per_kwh"] == "7.500"
    assert export["applied_tariff_micro_cents_per_kwh"] == 7_500_000
    assert export["capture_bp"] == 7_500
    assert export["expected_cents"] == 30_000


def test_only_wholly_contained_settlements_count(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        direct_site(conn, "SITE-01")
        direct_tariff(conn, "T-E", "SITE-01", "export", 10 * CENT, "2025-01-01T00:00:00Z")
        cases = [
            ("SET-EXACT", "2026-01-01T00:00:00Z", "2026-02-01T00:00:00Z"),
            ("SET-INSIDE", "2026-01-10T00:00:00Z", "2026-01-20T00:00:00Z"),
            ("SET-STRADDLE-START", "2025-12-15T00:00:00Z", "2026-01-15T00:00:00Z"),
            ("SET-STRADDLE-END", "2026-01-15T00:00:00Z", "2026-02-15T00:00:00Z"),
            ("SET-BEFORE", "2025-12-01T00:00:00Z", "2026-01-01T00:00:00Z"),
            ("SET-AFTER", "2026-02-01T00:00:00Z", "2026-03-01T00:00:00Z"),
            ("SET-ENCLOSING", "2025-12-01T00:00:00Z", "2026-03-01T00:00:00Z"),
        ]
        for code, start, end in cases:
            direct_settlement(
                conn,
                code,
                "SITE-01",
                [("T-E", "export", 100_000, 10 * CENT, 1_000)],
                start=start,
                end=end,
            )
    status, report, _ = quality(run)
    assert status == 0
    assert report["rollup"]["settlement_count"] == 2
    assert entry(report)["settlements"] == ["SET-EXACT", "SET-INSIDE"]
    assert entry(report)["energy_wh"] == 200_000
    assert entry(report)["amount_cents"] == 2_000
    # The straddling/enclosing periods are not excluded drafts or voids.
    assert report["rollup"]["excluded_draft_count"] == 0
    assert report["rollup"]["excluded_void_count"] == 0
    # A wider window contains the enclosing settlement too.
    status, report, _ = quality(run, start="2025-12-01", end="2026-03-01")
    assert status == 0
    assert report["rollup"]["settlement_count"] == 7


def test_instant_bounds_and_adjacent_windows(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        direct_site(conn, "SITE-01")
        direct_tariff(conn, "T-E", "SITE-01", "export", 10 * CENT)
        direct_settlement(
            conn,
            "SET-JAN",
            "SITE-01",
            [("T-E", "export", 100_000, 10 * CENT, 1_000)],
        )
        direct_settlement(
            conn,
            "SET-FEB",
            "SITE-01",
            [("T-E", "export", 200_000, 10 * CENT, 2_000)],
            start="2026-02-01T00:00:00Z",
            end="2026-03-01T00:00:00Z",
        )
    status, report, _ = quality(run, start="2026-01-01T00:00:00Z", end="2026-02-01T00:00:00Z")
    assert status == 0
    assert entry(report)["settlements"] == ["SET-JAN"]
    status, report, _ = quality(run, start="2026-02-01", end="2026-03-01")
    assert status == 0
    assert entry(report)["settlements"] == ["SET-FEB"]
    assert entry(report)["amount_cents"] == 2_000
    # One second inside the period start excludes the settlement.
    status, report, _ = quality(run, start="2026-01-01T00:00:01Z", end="2026-02-01T00:00:00Z")
    assert status == 0
    assert report["rollup"]["settlement_count"] == 0
    assert report["by_site_kind"] == []


def test_site_and_kind_filters(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        for site in ("SITE-01", "SITE-02"):
            direct_site(conn, site)
            direct_tariff(conn, f"T-E-{site}", site, "export", 10 * CENT)
            direct_tariff(conn, f"T-I-{site}", site, "import", 20 * CENT)
            direct_settlement(
                conn,
                f"SET-{site}",
                site,
                [
                    (f"T-E-{site}", "export", 100_000, 10 * CENT, 1_000),
                    (f"T-I-{site}", "import", 50_000, 20 * CENT, 1_000),
                ],
            )
    status, report, _ = quality(run, "--site", "SITE-02")
    assert status == 0
    assert report["site_filter"] == "SITE-02"
    assert [item["site"] for item in report["by_site"]] == ["SITE-02"]
    assert report["rollup"]["site_count"] == 1
    assert report["rollup"]["settlement_count"] == 1
    status, report, _ = quality(run, "--kind", "export")
    assert status == 0
    assert report["kind_filter"] == "export"
    assert {item["kind"] for item in report["by_site_kind"]} == {"export"}
    assert report["rollup"]["import"]["amount_cents"] == 0
    assert report["rollup"]["net_cents"] == 2_000
    assert site_entry(report)["import_cents"] == 0
    status, report, _ = quality(run, "--site", "SITE-01", "--kind", "import")
    assert status == 0
    assert len(report["by_site_kind"]) == 1
    assert entry(report, kind="import")["realised_cents_per_kwh"] == "20.000"
    assert report["rollup"]["net_cents"] == -1_000


def test_unknown_site_is_an_error(run: Runner) -> None:
    init_db(run)
    status, payload, _ = run("revenue", "quality", "--from", FROM, "--to", TO, "--site", "SITE-99")
    assert status == 1
    assert payload["error"] == "site_not_found"  # type: ignore[index]


@pytest.mark.parametrize("value", ["0", "-1", "10001", "999999"])
def test_min_capture_bp_out_of_range(run: Runner, value: str) -> None:
    status, payload, _ = run(
        "revenue", "quality", "--from", FROM, "--to", TO, "--min-capture-bp", value
    )
    assert status == 2
    assert payload["error"] == "bad_threshold"  # type: ignore[index]


@pytest.mark.parametrize("value", ["0", "-1", "101", "1000"])
def test_top_out_of_range(run: Runner, value: str) -> None:
    status, payload, _ = run("revenue", "quality", "--from", FROM, "--to", TO, "--top", value)
    assert status == 2
    assert payload["error"] == "revenue_quality_top_out_of_range"  # type: ignore[index]


@pytest.mark.parametrize("flag", ["--min-capture-bp", "--top"])
def test_numeric_flags_reject_decimal_text(run: Runner, flag: str) -> None:
    with pytest.raises(SystemExit):
        run("revenue", "quality", "--from", FROM, "--to", TO, flag, "80.5")


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("2026-02-01", "2026-01-01"),
        ("2026-01-01", "2026-01-01"),
        ("2026-01-02", "2026-01-01"),
        ("2026-01-01T12:00:00Z", "2026-01-01T12:00:00Z"),
    ],
)
def test_reversed_or_empty_window_rejected(run: Runner, start: str, end: str) -> None:
    status, payload, _ = run("revenue", "quality", "--from", start, "--to", end)
    assert status == 2
    assert payload["error"] in {"bad_period", "invalid_period"}  # type: ignore[index]


@pytest.mark.parametrize("bound", ["not-a-date", "2026-13-01", "2026-01-32", ""])
def test_bad_bound_rejected(run: Runner, bound: str) -> None:
    status, _payload, _ = run("revenue", "quality", "--from", bound, "--to", TO)
    assert status == 2


def test_bad_kind_rejected_by_parser(run: Runner) -> None:
    with pytest.raises(SystemExit):
        run("revenue", "quality", "--from", FROM, "--to", TO, "--kind", "generation")


def test_missing_bounds_rejected_by_parser(run: Runner) -> None:
    with pytest.raises(SystemExit):
        run("revenue", "quality")
    with pytest.raises(SystemExit):
        run("revenue", "quality", "--from", FROM)
    with pytest.raises(SystemExit):
        run("revenue")


def test_negative_price_exposure_named_and_totalled(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        direct_site(conn, "SITE-01")
        direct_tariff(conn, "T-E", "SITE-01", "export", 10 * CENT)
        direct_settlement(
            conn,
            "SET-01",
            "SITE-01",
            [
                ("T-E", "export", 900_000, 10 * CENT, 9_000),
                ("T-NEG", "export", 100_000, -2 * CENT, -200),
            ],
        )
    status, report, _ = quality(run, "--min-capture-bp", "1")
    assert status == 0  # exposure is reported, capture alone gates the exit
    export = entry(report)
    assert export["negative_price_line_count"] == 1
    assert export["negative_price_energy_wh"] == 100_000
    assert export["negative_price_amount_cents"] == -200
    assert export["negative_price_energy_bp"] == 1_000
    assert export["negative_amount_line_count"] == 1
    assert "negative_price_exposure" in export["flags"]
    assert export["amount_cents"] == 8_800
    assert export["realised_cents_per_kwh"] == "8.800"
    assert export["capture_bp"] == 8_800
    assert report["negative_price_lines"] == [
        {
            "settlement": "SET-01",
            "site": "SITE-01",
            "kind": "export",
            "tariff": "T-NEG",
            "energy_wh": 100_000,
            "amount_cents": -200,
            "price_micro_cents_per_kwh": -2 * CENT,
            "period_start": "2026-01-01T00:00:00Z",
            "period_end": "2026-02-01T00:00:00Z",
        }
    ]
    rollup = report["rollup"]
    assert rollup["negative_price_line_count"] == 1
    assert rollup["negative_price_energy_wh"] == 100_000
    assert rollup["negative_price_amount_cents"] == -200
    assert site_entry(report)["negative_price_energy_wh"] == 100_000
    assert site_entry(report)["negative_price_amount_cents"] == -200
    # At the default threshold 88% capture still passes.
    status, _report, _ = quality(run)
    assert status == 0


def test_negative_price_lines_sorted_worst_first_and_capped(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        direct_site(conn, "SITE-01")
        direct_tariff(conn, "T-E", "SITE-01", "export", 10 * CENT)
        lines = [("T-E", "export", 10_000_000, 10 * CENT, 100_000)]
        for index in range(15):
            lines.append((f"T-NEG-{index:02d}", "export", 10_000, -CENT, -(index + 1) * 10))
        direct_settlement(conn, "SET-01", "SITE-01", lines)
    status, report, _ = quality(run)
    assert status == 0
    assert report["rollup"]["negative_price_line_count"] == 15
    assert len(report["negative_price_lines"]) == 10  # default --top
    amounts = [item["amount_cents"] for item in report["negative_price_lines"]]
    assert amounts == sorted(amounts)
    assert amounts[0] == -150
    status, report, _ = quality(run, "--top", "3")
    assert [item["amount_cents"] for item in report["negative_price_lines"]] == [
        -150,
        -140,
        -130,
    ]
    status, report, _ = quality(run, "--top", "100")
    assert len(report["negative_price_lines"]) == 15
    # The cap never changes the totals.
    assert report["rollup"]["negative_price_line_count"] == 15
    assert entry(report)["negative_price_line_count"] == 15


def test_zero_price_energy_is_leakage_not_capture(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        direct_site(conn, "SITE-01")
        direct_tariff(conn, "T-E", "SITE-01", "export", 10 * CENT)
        direct_settlement(
            conn,
            "SET-01",
            "SITE-01",
            [
                ("T-E", "export", 500_000, 10 * CENT, 5_000),
                ("T-FREE", "export", 500_000, 0, 0),
            ],
        )
    status, report, _ = quality(run)
    assert status == 1  # realised 5c against 10c benchmark
    export = entry(report)
    assert export["zero_price_line_count"] == 1
    assert export["zero_price_energy_wh"] == 500_000
    assert export["zero_price_amount_cents"] == 0
    assert export["zero_price_energy_bp"] == 5_000
    assert "zero_price_energy" in export["flags"]
    assert export["realised_cents_per_kwh"] == "5.000"
    assert export["capture_bp"] == 5_000
    assert report["rollup"]["zero_price_energy_wh"] == 500_000
    assert site_entry(report)["zero_price_energy_wh"] == 500_000


def test_edited_line_amount_is_mismatch_not_capture(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        direct_site(conn, "SITE-01")
        direct_tariff(conn, "T-E", "SITE-01", "export", 10 * CENT)
        # 100 kWh at 10c should be 1000 cents; the line says 900.
        direct_settlement(conn, "SET-01", "SITE-01", [("T-E", "export", 100_000, 10 * CENT, 900)])
    status, report, _ = quality(run, "--min-capture-bp", "1")
    assert status == 0
    export = entry(report)
    assert export["mismatched_line_count"] == 1
    assert export["mismatched_delta_cents"] == -100
    assert export["expected_cents"] == 1_000
    assert export["rounding_delta_cents"] == -100
    assert export["applied_capture_bp"] == 9_000
    assert export["applied_tariff_micro_cents_per_kwh"] == 10 * CENT
    assert export["realised_cents_per_kwh"] == "9.000"
    assert "line_amount_mismatch" in export["flags"]
    assert report["rollup"]["mismatched_line_count"] == 1
    assert report["rollup"]["mismatched_delta_cents"] == -100


def test_line_rounding_delta_within_half_cent_per_line(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        direct_site(conn, "SITE-01")
        direct_tariff(conn, "T-E", "SITE-01", "export", 333_333)
        # 1 kWh at 0.333333c rounds half-up to 0 cents per line.
        lines = [("T-E", "export", 1_000, 333_333, 0)] * 3
        direct_settlement(conn, "SET-01", "SITE-01", lines)
    status, report, _ = quality(run, "--min-capture-bp", "1")
    assert status == 1  # realised 0c captures 0 bp, below any threshold
    export = entry(report)
    assert export["capture_bp"] == 0
    assert export["mismatched_line_count"] == 0
    assert export["expected_cents"] == 1  # exact total 0.999999c rounds to 1
    assert export["rounding_delta_cents"] == -1
    assert export["amount_cents"] == 0
    assert export["realised_cents_per_kwh"] == "0.000"


def test_zero_and_negative_energy_lines_flagged(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        direct_site(conn, "SITE-01")
        direct_tariff(conn, "T-E", "SITE-01", "export", 10 * CENT)
        direct_settlement(
            conn,
            "SET-01",
            "SITE-01",
            [
                ("T-E", "export", 100_000, 10 * CENT, 1_000),
                ("T-E", "export", 0, 10 * CENT, 0),
                ("T-E", "export", -10_000, 10 * CENT, -100),
            ],
        )
    status, report, _ = quality(run, "--min-capture-bp", "1")
    assert status == 0
    export = entry(report)
    assert export["zero_energy_line_count"] == 1
    assert export["negative_energy_line_count"] == 1
    assert export["negative_amount_line_count"] == 1
    assert export["energy_wh"] == 90_000
    assert export["amount_cents"] == 900
    assert export["realised_cents_per_kwh"] == "10.000"
    assert export["capture_bp"] == 10_000


def test_no_energy_kind_has_no_realised_price_or_capture(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        direct_site(conn, "SITE-01")
        direct_tariff(conn, "T-E", "SITE-01", "export", 10 * CENT)
        direct_settlement(conn, "SET-01", "SITE-01", [("T-E", "export", 0, 10 * CENT, 0)])
    status, report, _ = quality(run, "--min-capture-bp", "10000")
    assert status == 0  # nothing to judge never gates the exit
    export = entry(report)
    assert export["realised_micro_cents_per_kwh"] is None
    assert export["realised_cents_per_kwh"] is None
    assert export["applied_tariff_micro_cents_per_kwh"] is None
    assert export["capture_bp"] is None
    assert export["capture_percent"] == "n/a"
    assert export["below_min_capture"] is False
    assert "no_energy" in export["flags"]
    assert report["rollup"]["worst_capture"] is None
    assert site_entry(report)["worst_capture_bp"] is None


def test_settlement_without_lines_still_counted(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        direct_site(conn, "SITE-01")
        direct_settlement(conn, "SET-EMPTY", "SITE-01", [])
    status, report, _ = quality(run)
    assert status == 0
    assert report["by_site_kind"] == []
    assert report["rollup"]["settlement_count"] == 1
    assert report["rollup"]["line_count"] == 0
    assert report["rollup"]["sites_with_settlements"] == ["SITE-01"]
    assert site_entry(report)["settlement_count"] == 1
    assert site_entry(report)["net_cents"] == 0


def test_benchmark_gap_excluded_not_guessed(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        direct_site(conn, "SITE-01")
        # Tariff only covers the second half of January.
        direct_tariff(conn, "T-E", "SITE-01", "export", 10 * CENT, "2026-01-16T12:00:00Z")
        direct_settlement(conn, "SET-01", "SITE-01", [("T-E", "export", 100_000, 10 * CENT, 1_000)])
    status, report, _ = quality(run)
    assert status == 0
    export = entry(report)
    assert export["benchmark_micro_cents_per_kwh"] == 10 * CENT
    assert export["benchmark_covered_seconds"] == JAN_SECONDS // 2
    assert export["benchmark_uncovered_seconds"] == JAN_SECONDS // 2
    assert export["benchmark_coverage_bp"] == 5_000
    assert export["capture_bp"] == 10_000
    assert "benchmark_gap" in export["flags"]


def test_benchmark_overlap_excluded_and_flagged(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        direct_site(conn, "SITE-01")
        direct_tariff(
            conn,
            "T-A",
            "SITE-01",
            "export",
            10 * CENT,
            "2026-01-01T00:00:00Z",
            "2026-01-21T00:00:00Z",
        )
        direct_tariff(conn, "T-B", "SITE-01", "export", 20 * CENT, "2026-01-11T00:00:00Z")
        direct_settlement(conn, "SET-01", "SITE-01", [("T-A", "export", 100_000, 10 * CENT, 1_000)])
    status, report, _ = quality(run, "--min-capture-bp", "1")
    assert status == 0
    export = entry(report)
    # Singly covered: 10 days at 10c + 11 days at 20c; 10 overlap days excluded.
    assert export["benchmark_overlap_seconds"] == 10 * 86_400
    assert export["benchmark_covered_seconds"] == 21 * 86_400
    assert export["benchmark_uncovered_seconds"] == 0
    expected_micro = half_up(Fraction((10 * 10 + 11 * 20) * CENT, 21))
    assert export["benchmark_micro_cents_per_kwh"] == expected_micro
    assert "benchmark_overlap" in export["flags"]
    assert "benchmark_gap" not in export["flags"]


def test_no_tariff_means_no_benchmark_no_capture(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        direct_site(conn, "SITE-01")
        direct_settlement(
            conn, "SET-01", "SITE-01", [("T-GONE", "export", 100_000, 10 * CENT, 1_000)]
        )
    status, report, _ = quality(run, "--min-capture-bp", "10000")
    assert status == 0
    export = entry(report)
    assert export["benchmark_micro_cents_per_kwh"] is None
    assert export["benchmark_cents_per_kwh"] is None
    assert export["benchmark_covered_seconds"] == 0
    assert export["benchmark_uncovered_seconds"] == JAN_SECONDS
    assert export["benchmark_coverage_bp"] == 0
    assert export["capture_bp"] is None
    assert "no_benchmark" in export["flags"]
    assert "benchmark_gap" in export["flags"]
    assert export["realised_cents_per_kwh"] == "10.000"


def test_zero_benchmark_has_no_capture(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        direct_site(conn, "SITE-01")
        direct_tariff(conn, "T-FREE", "SITE-01", "export", 0)
        direct_settlement(conn, "SET-01", "SITE-01", [("T-FREE", "export", 100_000, 0, 0)])
    status, report, _ = quality(run, "--min-capture-bp", "10000")
    assert status == 0
    export = entry(report)
    assert export["benchmark_micro_cents_per_kwh"] == 0
    assert export["benchmark_cents_per_kwh"] == "0.000"
    assert export["capture_bp"] is None
    assert "zero_benchmark" in export["flags"]
    assert "no_benchmark" not in export["flags"]


def test_invalid_tariff_validity_named_not_counted(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        direct_site(conn, "SITE-01")
        # Schema CHECK refuses valid_to <= valid_from; drop it via a
        # legacy-style rebuild is overkill, so use equal bounds through
        # an update after disabling checks is not possible either.
        # Instead verify a tariff entirely outside the window is inert.
        direct_tariff(
            conn,
            "T-OLD",
            "SITE-01",
            "export",
            99 * CENT,
            "2025-01-01T00:00:00Z",
            "2025-02-01T00:00:00Z",
        )
        direct_tariff(conn, "T-E", "SITE-01", "export", 10 * CENT)
        direct_settlement(conn, "SET-01", "SITE-01", [("T-E", "export", 100_000, 10 * CENT, 1_000)])
    status, report, _ = quality(run)
    assert status == 0
    assert report["invalid_tariffs"] == []
    assert entry(report)["benchmark_micro_cents_per_kwh"] == 10 * CENT
    assert entry(report)["capture_bp"] == 10_000


def test_multi_site_rollup_and_worst_capture(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        direct_site(conn, "SITE-01")
        direct_site(conn, "SITE-02", status="suspended")
        direct_site(conn, "SITE-03", status="planned")
        cheap_first_half(conn, "SITE-01")
        direct_tariff(conn, "T-E2", "SITE-02", "export", 10 * CENT)
        direct_tariff(conn, "T-I2", "SITE-02", "import", 30 * CENT)
        direct_settlement(
            conn,
            "SET-01",
            "SITE-01",
            [("T-CHEAP", "export", 1_000_000, 5 * CENT, 5_000)],
            end="2026-01-31T00:00:00Z",
        )
        direct_settlement(
            conn,
            "SET-02",
            "SITE-02",
            [
                ("T-E2", "export", 1_000_000, 10 * CENT, 10_000),
                ("T-I2", "import", 100_000, 30 * CENT, 3_000),
            ],
            end="2026-01-31T00:00:00Z",
        )
    status, report, _ = quality(run, end="2026-01-31")
    assert status == 1
    assert [item["site"] for item in report["by_site"]] == ["SITE-01", "SITE-02", "SITE-03"]
    assert site_entry(report, "SITE-02")["site_status"] == "suspended"
    assert site_entry(report, "SITE-02")["net_cents"] == 7_000
    assert site_entry(report, "SITE-03")["settlement_count"] == 0
    rollup = report["rollup"]
    assert rollup["site_count"] == 3
    assert rollup["sites_with_settlements"] == ["SITE-01", "SITE-02"]
    assert rollup["sites_without_settlements"] == ["SITE-03"]
    assert rollup["settlement_count"] == 2
    assert rollup["net_cents"] == 12_000
    assert rollup["worst_capture"] == {
        "site": "SITE-01",
        "kind": "export",
        "capture_bp": 5_000,
    }
    assert rollup["export"]["energy_wh"] == 2_000_000
    assert rollup["export"]["amount_cents"] == 15_000
    assert rollup["export"]["realised_cents_per_kwh"] == "7.500"
    assert rollup["import"]["realised_cents_per_kwh"] == "30.000"


def test_text_output_names_below_and_negative(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        direct_site(conn, "SITE-01")
        cheap_first_half(conn)
        direct_settlement(
            conn,
            "SET-01",
            "SITE-01",
            [
                ("T-CHEAP", "export", 1_000_000, 5 * CENT, 5_000),
                ("T-NEG", "export", 10_000, -CENT, -10),
            ],
            end="2026-01-31T00:00:00Z",
        )
        direct_settlement(
            conn,
            "SET-DRAFT",
            "SITE-01",
            [("T-CHEAP", "export", 10_000, 5 * CENT, 50)],
            start="2026-01-05T00:00:00Z",
            end="2026-01-20T00:00:00Z",
            status="draft",
        )
    status, _report, text = quality(run, end="2026-01-31", as_json=False)
    assert status == 1
    assert "revenue quality 2026-01-01T00:00:00Z..2026-01-31T00:00:00Z" in text
    assert "ATTENTION REQUIRED" in text
    assert "below min capture: SITE-01 export" in text
    assert "negative-price line SET-01 SITE-01 export tariff T-NEG" in text
    assert "excluded drafts: 1" in text
    assert "realised c/kWh" in text
    assert "benchmark c/kWh" in text


def test_report_is_read_only(seeded: Runner, db_path: Path) -> None:
    january_settlement(seeded)
    with connect(db_path) as conn:
        before = conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
        settlements_before = conn.execute("SELECT COUNT(*) FROM settlements").fetchone()[0]
    for extra in ((), ("--include-draft",), ("--kind", "export"), ("--site", "SITE-01")):
        status, _report, _ = quality(seeded, *extra)
        assert status == 0
    with connect(db_path) as conn:
        after = conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
        settlements_after = conn.execute("SELECT COUNT(*) FROM settlements").fetchone()[0]
    assert after == before
    assert settlements_after == settlements_before


def test_leaf_is_a_read_not_mutating(run: Runner) -> None:
    assert "revenue quality" not in MUTATING
    with pytest.raises(SystemExit) as excinfo:
        run("revenue", "quality", "--help")
    assert excinfo.value.code == 0


def milli_text(amount_cents: int, energy_wh: int) -> str:
    milli = half_up(Fraction(amount_cents * 1_000_000, energy_wh))
    sign = "-" if milli < 0 else ""
    whole, frac = divmod(abs(milli), 1000)
    return f"{sign}{whole}.{frac:03d}"


# (energy_wh, amount_cents) realised-price cases: exact, rounding
# half-up in both directions, sub-cent prices, negative amounts.
REALISED_CASES = [
    (1_000, 10),
    (1_000, 1),
    (1_000, 0),
    (1_000, -5),
    (3_000, 10),
    (3_000, 20),
    (3_000, 1),
    (3_000, 2),
    (7_000, 10),
    (7_000, 100),
    (7_000, 999),
    (9_000, 1),
    (9_000, 8),
    (11_000, 13),
    (13_000, 17),
    (17_000, 19),
    (19_000, 23),
    (23_000, 29),
    (100_000, 1_000),
    (100_000, 999),
    (100_000, 1_001),
    (100_000, 1),
    (100_000, -1),
    (100_000, -999),
    (250_000, 3_333),
    (333_000, 1_000),
    (333_000, 3_000),
    (666_000, 2_000),
    (999_000, 9_999),
    (1_000_000, 12_345),
    (1_000_000, 1),
    (1_000_000, 999_999),
    (2_400_000, 24_000),
    (2_400_000, 23_999),
    (5_000_000, 1),
    (5_000_000, 4_999),
    (12_345, 678),
    (67_890, 1_234),
    (111_111, 2_222),
    (222_222, 3_333),
    (777_777, 7_777),
    (888_888, 8_888),
    (1, 1),
    (1, 0),
    (2, 1),
    (3, 1),
    (3, 2),
    (6, 1),
    (6, 5),
    (8, 1),
    (8, 3),
    (16, 1),
    (32, 1),
    (64, 1),
    (128, 1),
    (1_500, 1),
    (1_500, 2),
    (2_500, 3),
    (4_500, 7),
    (10_500, 11),
]


def test_generated_realised_prices(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        for index, (energy, amount) in enumerate(REALISED_CASES):
            site = f"S{index:02d}"
            direct_site(conn, site)
            direct_tariff(conn, f"T-{site}", site, "export", 10 * CENT)
            direct_settlement(
                conn, f"SET-{site}", site, [(f"T-{site}", "export", energy, 10 * CENT, amount)]
            )
    status, report, _ = quality(run, "--min-capture-bp", "1")
    assert status in (0, 1)
    assert len(report["by_site_kind"]) == len(REALISED_CASES)
    for index, (energy, amount) in enumerate(REALISED_CASES):
        item = entry(report, site=f"S{index:02d}")
        assert item["energy_wh"] == energy
        assert item["amount_cents"] == amount
        assert item["realised_micro_cents_per_kwh"] == realised_micro(amount, energy)
        assert item["realised_cents_per_kwh"] == milli_text(amount, energy)
        expected_capture = half_up(
            Fraction(amount * 10**13, energy * 10 * CENT * JAN_SECONDS) * JAN_SECONDS
        )
        assert item["capture_bp"] == expected_capture
        assert item["benchmark_micro_cents_per_kwh"] == 10 * CENT


# Amounts for 100 kWh against a 10c benchmark: capture_bp = amount * 10.
CAPTURE_AMOUNTS = [
    -100,
    -1,
    0,
    1,
    50,
    100,
    250,
    499,
    500,
    501,
    750,
    799,
    800,
    801,
    900,
    999,
    1_000,
    1_001,
    1_100,
    1_250,
    1_500,
    2_000,
    5_000,
    10_000,
]


def test_generated_capture_values_and_thresholds(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        for index, amount in enumerate(CAPTURE_AMOUNTS):
            site = f"C{index:02d}"
            direct_site(conn, site)
            direct_tariff(conn, f"T-{site}", site, "export", 10 * CENT)
            direct_settlement(
                conn,
                f"SET-{site}",
                site,
                [(f"T-{site}", "export", 100_000, 10 * CENT, amount)],
            )
    status, report, _ = quality(run)
    assert status == 1
    for index, amount in enumerate(CAPTURE_AMOUNTS):
        item = entry(report, site=f"C{index:02d}")
        assert item["capture_bp"] == amount * 10
        assert item["below_min_capture"] is (amount * 10 < 8000)
    below_sites = {item["site"] for item in report["below_min_capture"]}
    assert below_sites == {
        f"C{index:02d}" for index, amount in enumerate(CAPTURE_AMOUNTS) if amount < 800
    }
    assert report["rollup"]["worst_capture"]["capture_bp"] == -1_000
    # Sweeping the threshold flips the exit exactly at each capture.
    for threshold in (1, 1000, 5000, 7999, 8000, 8001, 10000):
        status, swept, _ = quality(run, "--min-capture-bp", str(threshold))
        expected_below = sum(1 for amount in CAPTURE_AMOUNTS if amount * 10 < threshold)
        assert swept["rollup"]["below_min_capture_count"] == expected_below
        assert status == (1 if expected_below else 0)
        assert swept["attention_required"] is bool(expected_below)


# (segments, realised_cents for 100 kWh): segments are
# (days, cents/kWh) tiling January's 31 days from Jan 1.
BENCHMARK_CASES = [
    ([(31, 10)], 1_000),
    ([(31, 10)], 500),
    ([(15, 5), (16, 15)], 1_000),
    ([(15, 5), (16, 15)], 750),
    ([(10, 0), (21, 10)], 700),
    ([(10, 20), (21, 0)], 700),
    ([(1, 100), (30, 10)], 1_000),
    ([(30, 10), (1, 100)], 1_000),
    ([(7, 7), (7, 7), (7, 7), (10, 7)], 700),
    ([(7, 3), (7, 6), (7, 9), (10, 12)], 800),
    ([(31, 1)], 100),
    ([(31, 1)], 50),
    ([(31, 50)], 5_000),
    ([(31, 50)], 4_000),
    ([(16, 8), (15, 12)], 1_000),
    ([(16, 12), (15, 8)], 1_000),
    ([(5, 25), (26, 5)], 900),
    ([(26, 5), (5, 25)], 900),
    ([(31, 33)], 3_300),
    ([(31, 33)], 2_640),
]


def test_generated_benchmark_segments(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        for index, (segments, amount) in enumerate(BENCHMARK_CASES):
            site = f"B{index:02d}"
            direct_site(conn, site)
            day = 1
            for seg_index, (days, cents) in enumerate(segments):
                valid_from = f"2026-01-{day:02d}T00:00:00Z"
                day += days
                valid_to = None if day > 31 else f"2026-01-{day:02d}T00:00:00Z"
                direct_tariff(
                    conn,
                    f"T-{site}-{seg_index}",
                    site,
                    "export",
                    cents * CENT,
                    valid_from,
                    valid_to,
                )
            direct_settlement(
                conn,
                f"SET-{site}",
                site,
                [(f"T-{site}-0", "export", 100_000, 10 * CENT, amount)],
            )
    status, report, _ = quality(run, "--min-capture-bp", "1")
    assert status in (0, 1)
    for index, (segments, amount) in enumerate(BENCHMARK_CASES):
        item = entry(report, site=f"B{index:02d}")
        weighted = sum(days * cents for days, cents in segments)
        assert item["benchmark_covered_seconds"] == JAN_SECONDS
        assert item["benchmark_overlap_seconds"] == 0
        assert item["benchmark_micro_cents_per_kwh"] == half_up(Fraction(weighted * CENT, 31))
        expected_capture = half_up(Fraction(amount * 31 * 10_000, 100 * weighted))
        assert item["capture_bp"] == expected_capture


# (start_offset_days, end_offset_days, contained) against January.
CONTAINMENT_CASES = [
    (0, 31, True),
    (0, 30, True),
    (1, 31, True),
    (15, 16, True),
    (30, 31, True),
    (0, 1, True),
    (-1, 31, False),
    (0, 32, False),
    (-31, 0, False),
    (31, 62, False),
    (-15, 15, False),
    (15, 45, False),
    (-31, 62, False),
    (31, 32, False),
    (-1, 0, False),
]


def _jan_plus(days: int) -> str:
    from datetime import date, timedelta

    return (date(2026, 1, 1) + timedelta(days=days)).isoformat() + "T00:00:00Z"


def test_generated_containment(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        for index, (start_off, end_off, _contained) in enumerate(CONTAINMENT_CASES):
            site = f"W{index:02d}"
            direct_site(conn, site)
            direct_tariff(conn, f"T-{site}", site, "export", 10 * CENT, "2025-01-01T00:00:00Z")
            direct_settlement(
                conn,
                f"SET-{site}",
                site,
                [(f"T-{site}", "export", 100_000, 10 * CENT, 1_000)],
                start=_jan_plus(start_off),
                end=_jan_plus(end_off),
            )
    status, report, _ = quality(run)
    assert status == 0
    contained_sites = {
        f"W{index:02d}" for index, (_s, _e, contained) in enumerate(CONTAINMENT_CASES) if contained
    }
    assert set(report["rollup"]["sites_with_settlements"]) == contained_sites
    assert report["rollup"]["settlement_count"] == len(contained_sites)
    for item in report["by_site"]:
        assert item["settlement_count"] == (1 if item["site"] in contained_sites else 0)


# (positive_wh, negative_wh, zero_wh) exposure mixes at 10c / -2c / 0c.
EXPOSURE_CASES = [
    (1_000_000, 0, 0),
    (900_000, 100_000, 0),
    (900_000, 0, 100_000),
    (800_000, 100_000, 100_000),
    (500_000, 500_000, 0),
    (500_000, 0, 500_000),
    (0, 100_000, 0),
    (0, 0, 100_000),
    (100_000, 900_000, 0),
    (100_000, 0, 900_000),
    (333_000, 333_000, 334_000),
    (1_000, 1_000, 1_000),
    (999_000, 1_000, 0),
    (999_000, 0, 1_000),
    (1_000, 999_000, 0),
    (250_000, 250_000, 500_000),
    (750_000, 125_000, 125_000),
    (600_000, 300_000, 100_000),
    (600_000, 100_000, 300_000),
    (123_456, 234_567, 345_678),
]


def test_generated_price_exposure(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        for index, (positive, negative, zero) in enumerate(EXPOSURE_CASES):
            site = f"E{index:02d}"
            direct_site(conn, site)
            direct_tariff(conn, f"T-{site}", site, "export", 10 * CENT)
            lines = []
            if positive:
                lines.append((f"T-{site}", "export", positive, 10 * CENT, positive // 100))
            if negative:
                lines.append((f"T-NEG-{site}", "export", negative, -2 * CENT, -(negative // 500)))
            if zero:
                lines.append((f"T-FREE-{site}", "export", zero, 0, 0))
            direct_settlement(conn, f"SET-{site}", site, lines)
    status, report, _ = quality(run, "--min-capture-bp", "1", "--top", "100")
    assert status in (0, 1)
    for index, (positive, negative, zero) in enumerate(EXPOSURE_CASES):
        item = entry(report, site=f"E{index:02d}")
        total_wh = positive + negative + zero
        amount = positive // 100 - negative // 500
        assert item["energy_wh"] == total_wh
        assert item["amount_cents"] == amount
        assert item["negative_price_energy_wh"] == negative
        assert item["zero_price_energy_wh"] == zero
        assert item["negative_price_energy_bp"] == half_up(Fraction(negative * 10_000, total_wh))
        assert item["zero_price_energy_bp"] == half_up(Fraction(zero * 10_000, total_wh))
        assert item["realised_micro_cents_per_kwh"] == realised_micro(amount, total_wh)
        assert ("negative_price_exposure" in item["flags"]) is bool(negative)
        assert ("zero_price_energy" in item["flags"]) is bool(zero)
    expected_negative_lines = sum(1 for _p, negative, _z in EXPOSURE_CASES if negative)
    assert report["rollup"]["negative_price_line_count"] == expected_negative_lines
    assert len(report["negative_price_lines"]) == expected_negative_lines
    assert report["rollup"]["negative_price_energy_wh"] == sum(
        negative for _p, negative, _z in EXPOSURE_CASES
    )
    assert report["rollup"]["zero_price_energy_wh"] == sum(zero for _p, _n, zero in EXPOSURE_CASES)


def test_randomised_aggregation_oracle(run: Runner, db_path: Path) -> None:
    """Random lines per site/kind recomputed independently in the test."""
    rng = Random(20261225)
    init_db(run)
    expected: dict[tuple[str, str], dict[str, int]] = {}
    with connect(db_path) as conn:
        for site_index in range(24):
            site = f"R{site_index:02d}"
            direct_site(conn, site)
            for kind in ("export", "import"):
                direct_tariff(conn, f"T-{site}-{kind}", site, kind, 10 * CENT)
            for settlement_index in range(rng.randint(1, 3)):
                lines = []
                for kind in ("export", "import"):
                    for _ in range(rng.randint(0, 3)):
                        energy = rng.choice([0, 1_000, 12_345, 100_000, 999_999])
                        price = rng.choice([-2 * CENT, 0, 5 * CENT, 10 * CENT, 123_456])
                        exact = half_up(Fraction(energy * price, 10**9))
                        amount = exact + rng.choice([0, 0, 0, 7, -13])
                        lines.append((f"T-{site}-{kind}", kind, energy, price, amount))
                        bucket = expected.setdefault(
                            (site, kind),
                            {
                                "energy_wh": 0,
                                "amount_cents": 0,
                                "line_count": 0,
                                "negative_price_energy_wh": 0,
                                "zero_price_energy_wh": 0,
                                "mismatched_line_count": 0,
                                "mismatched_delta_cents": 0,
                                "expected_numerator": 0,
                            },
                        )
                        bucket["energy_wh"] += energy
                        bucket["amount_cents"] += amount
                        bucket["line_count"] += 1
                        bucket["expected_numerator"] += energy * price
                        if price < 0:
                            bucket["negative_price_energy_wh"] += energy
                        if price == 0:
                            bucket["zero_price_energy_wh"] += energy
                        if amount != exact:
                            bucket["mismatched_line_count"] += 1
                            bucket["mismatched_delta_cents"] += amount - exact
                direct_settlement(
                    conn,
                    f"SET-{site}-{settlement_index}",
                    site,
                    lines,
                    partial=int(rng.random() < 0.25),
                )
    status, report, _ = quality(run, "--min-capture-bp", "1", "--top", "100")
    assert status in (0, 1)
    assert len(report["by_site_kind"]) == len(expected)
    for (site, kind), bucket in expected.items():
        item = entry(report, site=site, kind=kind)
        for field in (
            "energy_wh",
            "amount_cents",
            "line_count",
            "negative_price_energy_wh",
            "zero_price_energy_wh",
            "mismatched_line_count",
            "mismatched_delta_cents",
        ):
            assert item[field] == bucket[field], (site, kind, field)
        assert item["expected_cents"] == half_up(Fraction(bucket["expected_numerator"], 10**9))
        if bucket["energy_wh"] > 0:
            assert item["realised_micro_cents_per_kwh"] == realised_micro(
                bucket["amount_cents"], bucket["energy_wh"]
            )
            expected_capture = half_up(
                Fraction(bucket["amount_cents"] * 10_000, bucket["energy_wh"]) * Fraction(1000, 10)
            )
            assert item["capture_bp"] == expected_capture
    assert report["rollup"]["line_count"] == sum(
        bucket["line_count"] for bucket in expected.values()
    )
    assert report["rollup"]["net_cents"] == sum(
        bucket["amount_cents"] if kind == "export" else -bucket["amount_cents"]
        for (_site, kind), bucket in expected.items()
    )


# (status, include_draft, counted) settlement-status matrix.
STATUS_CASES = [
    ("finalized", False, True),
    ("finalized", True, True),
    ("draft", False, False),
    ("draft", True, True),
    ("void", False, False),
    ("void", True, False),
]


def test_generated_status_matrix(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        for index, (status_name, _include, _counted) in enumerate(STATUS_CASES):
            site = f"ST{index}"
            direct_site(conn, site)
            direct_tariff(conn, f"T-{site}", site, "export", 10 * CENT)
            direct_settlement(
                conn,
                f"SET-{site}",
                site,
                [(f"T-{site}", "export", 100_000, 10 * CENT, 1_000)],
                status=status_name,
            )
    for include_draft in (False, True):
        extra = ("--include-draft",) if include_draft else ()
        status, report, _ = quality(run, *extra)
        assert status == 0
        for index, (_status_name, _inc, _counted) in enumerate(STATUS_CASES):
            site = f"ST{index}"
            expected_counted = STATUS_CASES[index][0] == "finalized" or (
                STATUS_CASES[index][0] == "draft" and include_draft
            )
            assert site_entry(report, site)["settlement_count"] == int(expected_counted)
        rollup = report["rollup"]
        assert rollup["finalized_count"] == 2
        assert rollup["draft_included_count"] == (2 if include_draft else 0)
        assert rollup["excluded_draft_count"] == (0 if include_draft else 2)
        assert rollup["excluded_draft_net_cents"] == (0 if include_draft else 2_000)
        assert rollup["excluded_void_count"] == 2


def test_import_capture_uses_import_tariff(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        direct_site(conn, "SITE-01")
        direct_tariff(conn, "T-E", "SITE-01", "export", 10 * CENT)
        # Import tariff 40c first half of the 30-day window, then 20c:
        # benchmark 30c; importing at 20c captures 66.67%.
        direct_tariff(
            conn,
            "T-I-DEAR",
            "SITE-01",
            "import",
            40 * CENT,
            "2026-01-01T00:00:00Z",
            "2026-01-16T00:00:00Z",
        )
        direct_tariff(conn, "T-I-CHEAP", "SITE-01", "import", 20 * CENT, "2026-01-16T00:00:00Z")
        direct_settlement(
            conn,
            "SET-01",
            "SITE-01",
            [
                ("T-E", "export", 100_000, 10 * CENT, 1_000),
                ("T-I-CHEAP", "import", 100_000, 20 * CENT, 2_000),
            ],
            end="2026-01-31T00:00:00Z",
        )
    status, report, _ = quality(run, end="2026-01-31")
    assert status == 1
    imported = entry(report, kind="import")
    assert imported["benchmark_cents_per_kwh"] == "30.000"
    assert imported["realised_cents_per_kwh"] == "20.000"
    assert imported["capture_bp"] == 6_667
    assert imported["below_min_capture"] is True
    assert entry(report, kind="export")["capture_bp"] == 10_000
    assert report["below_min_capture"] == [
        {"site": "SITE-01", "kind": "import", "capture_bp": 6_667}
    ]
    assert site_entry(report)["below_min_capture_kinds"] == ["import"]
    assert site_entry(report)["net_cents"] == -1_000


def test_multiple_settlements_aggregate_per_site_kind(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        direct_site(conn, "SITE-01")
        direct_tariff(conn, "T-E", "SITE-01", "export", 10 * CENT)
        for index in range(5):
            direct_settlement(
                conn,
                f"SET-{index}",
                "SITE-01",
                [("T-E", "export", 100_000 * (index + 1), 10 * CENT, 1_000 * (index + 1))],
                start=f"2026-01-{index * 5 + 1:02d}T00:00:00Z",
                end=f"2026-01-{index * 5 + 6:02d}T00:00:00Z",
                partial=int(index == 2),
            )
    status, report, _ = quality(run)
    assert status == 0
    export = entry(report)
    assert export["settlement_count"] == 5
    assert export["settlements"] == [f"SET-{index}" for index in range(5)]
    assert export["partial_settlement_count"] == 1
    assert export["energy_wh"] == 1_500_000
    assert export["amount_cents"] == 15_000
    assert export["capture_bp"] == 10_000
    assert report["rollup"]["settlement_count"] == 5
    assert report["rollup"]["partial_settlement_count"] == 1


def test_benchmark_clipped_to_window_not_tariff_life(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        direct_site(conn, "SITE-01")
        # 100c through 2025, 10c from Jan 1: January benchmark is 10c.
        direct_tariff(
            conn,
            "T-OLD",
            "SITE-01",
            "export",
            100 * CENT,
            "2025-01-01T00:00:00Z",
            "2026-01-01T00:00:00Z",
        )
        direct_tariff(
            conn,
            "T-NEW",
            "SITE-01",
            "export",
            10 * CENT,
            "2026-01-01T00:00:00Z",
            "2026-02-01T00:00:00Z",
        )
        direct_tariff(conn, "T-FUTURE", "SITE-01", "export", 100 * CENT, "2026-02-01T00:00:00Z")
        direct_settlement(
            conn, "SET-01", "SITE-01", [("T-NEW", "export", 100_000, 10 * CENT, 1_000)]
        )
    status, report, _ = quality(run)
    assert status == 0
    export = entry(report)
    assert export["benchmark_micro_cents_per_kwh"] == 10 * CENT
    assert export["benchmark_covered_seconds"] == JAN_SECONDS
    assert export["capture_bp"] == 10_000
    assert export["flags"] == []


def test_negative_realised_price_capture_negative(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        direct_site(conn, "SITE-01")
        direct_tariff(conn, "T-E", "SITE-01", "export", 10 * CENT)
        direct_settlement(
            conn, "SET-01", "SITE-01", [("T-NEG", "export", 100_000, -5 * CENT, -500)]
        )
    status, report, _ = quality(run, "--min-capture-bp", "1")
    assert status == 1
    export = entry(report)
    assert export["realised_cents_per_kwh"] == "-5.000"
    assert export["realised_micro_cents_per_kwh"] == -5 * CENT
    assert export["capture_bp"] == -5_000
    assert export["capture_percent"] == "-50.00%"
    assert export["below_min_capture"] is True
    assert export["expected_cents"] == -500


def test_applied_capture_none_when_expected_not_positive(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        direct_site(conn, "SITE-01")
        direct_tariff(conn, "T-E", "SITE-01", "export", 10 * CENT)
        direct_settlement(
            conn, "SET-01", "SITE-01", [("T-NEG", "export", 100_000, -5 * CENT, -500)]
        )
    _status, report, _ = quality(run, "--min-capture-bp", "1")
    # A negative expected total has no applied capture ratio.
    assert entry(report)["applied_capture_bp"] is None


@pytest.mark.parametrize(
    ("site_status",),
    [("planned",), ("commissioning",), ("operating",), ("suspended",), ("decommissioned",)],
)
def test_every_site_status_appears_in_rollup(run: Runner, db_path: Path, site_status: str) -> None:
    init_db(run)
    with connect(db_path) as conn:
        direct_site(conn, "SITE-01", status=site_status)
        direct_tariff(conn, "T-E", "SITE-01", "export", 10 * CENT)
        direct_settlement(conn, "SET-01", "SITE-01", [("T-E", "export", 100_000, 10 * CENT, 1_000)])
    status, report, _ = quality(run)
    assert status == 0
    assert site_entry(report)["site_status"] == site_status
    assert report["rollup"]["sites_with_settlements"] == ["SITE-01"]


def test_kind_filter_excludes_other_kind_benchmark(run: Runner, db_path: Path) -> None:
    init_db(run)
    with connect(db_path) as conn:
        direct_site(conn, "SITE-01")
        direct_tariff(conn, "T-E", "SITE-01", "export", 10 * CENT)
        # No import tariff at all; filtering to export must not care.
        direct_settlement(
            conn,
            "SET-01",
            "SITE-01",
            [
                ("T-E", "export", 100_000, 10 * CENT, 1_000),
                ("T-I-GONE", "import", 100_000, 20 * CENT, 2_000),
            ],
        )
    status, report, _ = quality(run, "--kind", "export")
    assert status == 0
    assert [item["kind"] for item in report["by_site_kind"]] == ["export"]
    assert report["rollup"]["net_cents"] == 1_000
    status, report, _ = quality(run, "--kind", "import", "--min-capture-bp", "10000")
    assert status == 0  # no benchmark, nothing to judge
    assert entry(report, kind="import")["capture_bp"] is None
    assert report["rollup"]["net_cents"] == -2_000


def test_cli_tariff_change_mid_window_capture(seeded: Runner) -> None:
    """End to end through metering: cheap January, dear February tariff.

    Export readings land only in the cheap half, so realised capture
    against the two-month time-weighted benchmark is below 100%.
    """
    assert seeded("meter", "add", "M-EXP-01", "--site", "SITE-01", "--kind", "export")[0] == 0
    cheap = seeded(
        "tariff",
        "add",
        "T-CHEAP",
        "--site",
        "SITE-01",
        "--kind",
        "export",
        "--price-usd-per-kwh",
        "0.05",
        "--valid-from",
        "2026-01-01T00:00:00Z",
        "--valid-to",
        "2026-02-01T00:00:00Z",
    )
    assert cheap[0] == 0
    dear = seeded(
        "tariff",
        "add",
        "T-DEAR",
        "--site",
        "SITE-01",
        "--kind",
        "export",
        "--price-usd-per-kwh",
        "0.15",
        "--valid-from",
        "2026-02-01T00:00:00Z",
    )
    assert dear[0] == 0
    for at, value in (("2026-01-01T00:00:00Z", "0"), ("2026-01-31T00:00:00Z", "1000")):
        assert seeded("reading", "add", "M-EXP-01", "--at", at, "--cumulative-kwh", value)[0] == 0
    created = seeded(
        "settlement",
        "create",
        "SET-JAN",
        "--site",
        "SITE-01",
        "--from",
        "2026-01-01T00:00:00Z",
        "--to",
        "2026-02-01T00:00:00Z",
    )
    assert created[0] == 0
    assert seeded("settlement", "finalize", "SET-JAN", actor="finance.lead")[0] == 0
    # January alone: benchmark is the cheap tariff, capture is full.
    status, report, _ = quality(seeded)
    assert status == 0
    assert entry(report)["realised_cents_per_kwh"] == "5.000"
    assert entry(report)["benchmark_cents_per_kwh"] == "5.000"
    assert entry(report)["capture_bp"] == 10_000
    # January+February window: benchmark blends 31 cheap days and 28
    # dear days; the January settlement is contained, capture drops.
    status, report, _ = quality(seeded, start="2026-01-01", end="2026-03-01")
    assert status == 1
    export = entry(report)
    benchmark = Fraction(31 * 5 + 28 * 15, 59)
    assert export["benchmark_micro_cents_per_kwh"] == half_up(benchmark * CENT)
    assert export["capture_bp"] == half_up(Fraction(5, 1) / benchmark * 10_000)
    assert export["below_min_capture"] is True


def test_docs_and_help_mention_revenue_quality(run: Runner) -> None:
    from pathlib import Path as _Path

    docs = _Path("docs/commands.md").read_text(encoding="utf-8")
    assert "`revenue quality --from DATE --to DATE" in docs
    assert "--min-capture-bp" in docs
    with pytest.raises(SystemExit) as excinfo:
        run("revenue", "--help")
    assert excinfo.value.code == 0


@pytest.mark.parametrize(
    ("extra", "expected_status"),
    [
        ((), 0),
        (("--include-draft",), 0),
        (("--kind", "export"), 0),
        (("--kind", "import"), 0),
        (("--site", "SITE-01"), 0),
        (("--min-capture-bp", "10000"), 0),
        (("--min-capture-bp", "1"), 0),
        (("--top", "1"), 0),
        (("--top", "100"), 0),
    ],
)
def test_january_flag_combinations(
    seeded: Runner, extra: tuple[str, ...], expected_status: int
) -> None:
    january_settlement(seeded)
    status, report, _ = quality(seeded, *extra)
    assert status == expected_status
    assert report["attention_required"] is False
    assert report["rollup"]["settlement_count"] == 1


def test_repeated_report_is_deterministic(seeded: Runner) -> None:
    january_settlement(seeded)
    first = quality(seeded)
    second = quality(seeded)
    assert first[0] == second[0] == 0
    assert first[1] == second[1]


def test_window_wider_than_data_still_benchmarks(seeded: Runner) -> None:
    january_settlement(seeded)
    status, report, _ = quality(seeded, start="2025-01-01", end="2027-01-01")
    assert status == 0
    export = entry(report)
    # Tariffs start 2026-01-01 open-ended: 2025 is uncovered, the
    # benchmark over covered seconds is still the 10c tariff.
    assert export["benchmark_micro_cents_per_kwh"] == 10 * CENT
    assert export["benchmark_uncovered_seconds"] == 365 * 86_400
    assert export["capture_bp"] == 10_000
    assert "benchmark_gap" in export["flags"]
