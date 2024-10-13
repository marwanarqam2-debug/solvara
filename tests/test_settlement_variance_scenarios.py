"""Generated and edge scenarios for settlement variance.

Rows are inserted directly (import/hand-edit shapes the report exists
to catch) and every assertion goes through the CLI entry point.
"""

import random
import sqlite3
from pathlib import Path

from tests.conftest import Runner

STAMP = "2026-01-01T00:00:00Z"


class Db:
    def __init__(self, run: Runner, db_path: Path) -> None:
        assert run("site", "list")[0] == 0  # create schema
        self.run = run
        self.conn = sqlite3.connect(db_path)
        self.ids: dict[str, int] = {}

    def site(self, code: str) -> int:
        cur = self.conn.execute(
            "INSERT INTO sites(code, name, kind, status, grid_limit_w, created_at,"
            " updated_at) VALUES (?, ?, 'hybrid', 'operating', 1000000, ?, ?)",
            (code, code, STAMP, STAMP),
        )
        self.ids[code] = int(cur.lastrowid or 0)
        return self.ids[code]

    def meter(self, code: str, site: str, kind: str, multiplier: int = 1) -> int:
        cur = self.conn.execute(
            "INSERT INTO meters(code, site_id, kind, status, multiplier, created_at,"
            " updated_at) VALUES (?, ?, ?, 'active', ?, ?, ?)",
            (code, self.ids[site], kind, multiplier, STAMP, STAMP),
        )
        self.ids[code] = int(cur.lastrowid or 0)
        return self.ids[code]

    def tariff(
        self,
        code: str,
        site: str,
        kind: str,
        micro_cents: int,
        valid_from: str = STAMP,
        valid_to: str | None = None,
    ) -> None:
        self.conn.execute(
            "INSERT INTO tariffs(code, site_id, kind, price_micro_cents_per_kwh,"
            " valid_from, valid_to, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (code, self.ids[site], kind, micro_cents, valid_from, valid_to, STAMP),
        )

    def reading(
        self,
        meter: str,
        at: str,
        cumulative_wh: int,
        quality: str = "actual",
        is_reset: int = 0,
    ) -> None:
        self.conn.execute(
            "INSERT INTO readings(meter_id, at, cumulative_wh, quality, is_reset,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (self.ids[meter], at, cumulative_wh, quality, is_reset, STAMP),
        )

    def settlement(
        self,
        code: str,
        site: str,
        start: str,
        end: str,
        *,
        export_wh: int = 0,
        import_wh: int = 0,
        export_cents: int = 0,
        import_cents: int = 0,
        status: str = "finalized",
        partial: int = 0,
        lines: list[tuple[str, str, int, int, int]] | None = None,
    ) -> None:
        cur = self.conn.execute(
            "INSERT INTO settlements(code, site_id, period_start, period_end,"
            " export_wh, import_wh, export_cents, import_cents, net_cents, partial,"
            " status, created_by, finalized_by, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'creator', 'finisher', ?)",
            (
                code,
                self.ids[site],
                start,
                end,
                export_wh,
                import_wh,
                export_cents,
                import_cents,
                export_cents - import_cents,
                partial,
                status,
                STAMP,
            ),
        )
        for tariff_code, kind, wh, price, cents in lines or []:
            self.conn.execute(
                "INSERT INTO settlement_lines(settlement_id, tariff_code, kind,"
                " energy_wh, price_micro_cents_per_kwh, amount_cents)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (cur.lastrowid, tariff_code, kind, wh, price, cents),
            )

    def billing(
        self,
        code: str,
        site: str,
        start: str,
        end: str,
        *,
        fixed: int = 0,
        settlement_cents: int = 0,
        status: str = "invoiced",
        paid: int = 0,
        partial: int = 0,
    ) -> None:
        cur = self.conn.execute(
            "INSERT INTO contracts(code, site_id, counterparty, kind, status,"
            " starts_on, ends_on, billing_cycle, created_at, updated_at)"
            " VALUES (?, ?, 'Buyer', 'ppa', 'active', ?, ?, 'monthly', ?, ?)",
            (f"CON-{code}", self.ids[site], start, end, STAMP, STAMP),
        )
        self.conn.execute(
            "INSERT INTO billing_periods(code, contract_id, period_start, period_end,"
            " due_on, status, fixed_fee_cents, settlement_cents, amount_cents,"
            " paid_cents, partial, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                cur.lastrowid,
                start,
                end,
                end,
                status,
                fixed,
                settlement_cents,
                fixed + settlement_cents,
                paid,
                partial,
                STAMP,
                STAMP,
            ),
        )

    def report(self, *extra: str) -> tuple[int, dict]:  # type: ignore[type-arg]
        self.conn.commit()
        status, payload, _ = self.run(
            "settlement", "variance", "--from", "2026-01-01", "--to", "2026-04-01", *extra
        )
        return status, payload["settlement_variance"]  # type: ignore[index,return-value]


def test_tariff_change_mid_period(run: Runner, db_path: Path) -> None:
    db = Db(run, db_path)
    db.site("S1")
    db.meter("M1", "S1", "export")
    db.tariff("TA", "S1", "export", 10_000_000, valid_to="2026-01-15T00:00:00Z")
    db.tariff("TB", "S1", "export", 20_000_000, valid_from="2026-01-15T00:00:00Z")
    db.reading("M1", STAMP, 0)
    db.reading("M1", "2026-01-10T00:00:00Z", 100_000)
    db.reading("M1", "2026-01-20T00:00:00Z", 300_000)
    db.settlement(
        "SET1",
        "S1",
        STAMP,
        "2026-02-01T00:00:00Z",
        export_wh=300_000,
        export_cents=5000,
        lines=[
            ("TA", "export", 100_000, 10_000_000, 1000),
            ("TB", "export", 200_000, 20_000_000, 4000),
        ],
    )
    status, report = db.report()
    assert status == 0
    period = report["periods"][0]
    assert period["metered_export_cents"] == 5000
    assert period["tariffs"] == ["TA", "TB"]
    assert period["metered_intervals"] == 2
    by_tariff = {row["tariff"]: row for row in report["by_tariff"]}
    assert by_tariff["TA"]["metered_cents"] == 1000
    assert by_tariff["TB"]["metered_wh"] == 200_000
    assert by_tariff["TB"]["variance_cents"] == 0


def test_multiplier_estimated_and_reset(run: Runner, db_path: Path) -> None:
    db = Db(run, db_path)
    db.site("S1")
    db.meter("M1", "S1", "export", multiplier=10)
    db.tariff("TA", "S1", "export", 10_000_000)
    db.reading("M1", STAMP, 0)
    db.reading("M1", "2026-01-10T00:00:00Z", 10_000, quality="estimated")
    db.reading("M1", "2026-01-20T00:00:00Z", 5_000, is_reset=1)
    # Deltas x10: 100 kWh estimated + 50 kWh reset = 150 kWh at 10c.
    db.settlement(
        "SET1",
        "S1",
        STAMP,
        "2026-02-01T00:00:00Z",
        export_wh=150_000,
        export_cents=1500,
        partial=1,
        lines=[("TA", "export", 150_000, 10_000_000, 1500)],
    )
    status, report = db.report()
    assert status == 0
    period = report["periods"][0]
    assert period["metered_export_wh"] == 150_000
    assert period["metered_partial_intervals"] == 2
    assert period["metered_reset_intervals"] == 1
    assert period["metered_partial_wh"] == 150_000
    assert "partial" in period["flags"]


def test_unpriced_no_tariff_and_overlapping(run: Runner, db_path: Path) -> None:
    db = Db(run, db_path)
    db.site("S1")
    db.site("S2")
    db.meter("M1", "S1", "export")
    db.meter("M2", "S2", "export")
    db.tariff("TA", "S2", "export", 10_000_000)
    db.tariff("TB", "S2", "export", 12_000_000)
    for meter in ("M1", "M2"):
        db.reading(meter, STAMP, 0)
        db.reading(meter, "2026-01-31T00:00:00Z", 100_000)
    db.settlement("SET1", "S1", STAMP, "2026-02-01T00:00:00Z", export_wh=100_000, export_cents=1000)
    db.settlement("SET2", "S2", STAMP, "2026-02-01T00:00:00Z", export_wh=100_000, export_cents=1000)
    status, report = db.report()
    assert status == 1  # settled money with zero priced gross base
    periods = {p["settlement"]: p for p in report["periods"]}
    assert periods["SET1"]["metered_unpriced_wh"] == 100_000
    assert periods["SET1"]["metered_no_tariff_wh"] == 100_000
    assert periods["SET1"]["unexplained_bp"] is None
    assert "unpriced" in periods["SET1"]["flags"]
    assert periods["SET2"]["metered_overlapping_tariff_wh"] == 100_000
    assert report["overlapping_tariffs"] == ["TA", "TB"]
    meters = {row["meter"]: row for row in report["by_meter"]}
    assert meters["M1"]["unpriced_wh"] == 100_000


def test_invalid_tariff_validity_named(run: Runner, db_path: Path) -> None:
    db = Db(run, db_path)
    db.site("S1")
    db.meter("M1", "S1", "export")
    db.tariff("TA", "S1", "export", 10_000_000)
    # Direct edit: validity ends before it starts (CHECK bypassed by
    # inserting valid then updating with checks off is not possible;
    # use a tariff whose window is empty via equal bounds update).
    db.conn.execute("PRAGMA ignore_check_constraints = ON")
    db.tariff(
        "TBAD",
        "S1",
        "export",
        99_000_000,
        valid_from="2026-02-01T00:00:00Z",
        valid_to="2026-01-01T00:00:00Z",
    )
    db.conn.execute("PRAGMA ignore_check_constraints = OFF")
    db.reading("M1", STAMP, 0)
    db.reading("M1", "2026-01-31T00:00:00Z", 100_000)
    db.settlement(
        "SET1",
        "S1",
        STAMP,
        "2026-02-01T00:00:00Z",
        export_wh=100_000,
        export_cents=1000,
        lines=[("TA", "export", 100_000, 10_000_000, 1000)],
    )
    status, report = db.report()
    assert status == 0
    assert report["invalid_tariffs"] == ["TBAD"]
    assert report["periods"][0]["metered_export_cents"] == 1000


def test_double_billed_and_bridge(run: Runner, db_path: Path) -> None:
    db = Db(run, db_path)
    db.site("S1")
    db.meter("M1", "S1", "export")
    db.tariff("TA", "S1", "export", 10_000_000)
    db.reading("M1", STAMP, 0)
    db.reading("M1", "2026-01-31T00:00:00Z", 100_000)
    db.settlement(
        "SET1",
        "S1",
        STAMP,
        "2026-02-01T00:00:00Z",
        export_wh=100_000,
        export_cents=1000,
        lines=[("TA", "export", 100_000, 10_000_000, 1000)],
    )
    db.billing("B1", "S1", "2026-01-01", "2026-02-01", settlement_cents=1000)
    db.billing("B2", "S1", "2026-01-01", "2026-02-01", settlement_cents=1000)
    status, report = db.report("--max-variance-bp", "0")
    period = report["periods"][0]
    assert period["double_billed"] is True
    assert period["billing_periods"] == ["B1", "B2"]
    assert "double_billed" in period["flags"]
    row = report["by_site"][0]
    assert row["invoiced_settlement_cents"] == 2000
    assert row["billed_attributed_cents"] == 1000
    assert row["double_billed_extra_cents"] == 1000
    assert row["invoiced_bridge_residual_cents"] == 0
    assert row["unexplained_cents"] == 0
    assert status == 0  # double billing is attributed, not residual


def test_overlapping_settlements_and_negative_interval(run: Runner, db_path: Path) -> None:
    db = Db(run, db_path)
    db.site("S1")
    db.meter("M1", "S1", "export")
    db.tariff("TA", "S1", "export", 10_000_000)
    db.reading("M1", STAMP, 100_000)
    db.reading("M1", "2026-01-15T00:00:00Z", 50_000)  # backwards, no reset
    db.reading("M1", "2026-01-31T00:00:00Z", 150_000)
    db.settlement("SET1", "S1", STAMP, "2026-02-01T00:00:00Z", export_cents=0)
    db.settlement("SET2", "S1", "2026-01-15T00:00:00Z", "2026-02-15T00:00:00Z", export_cents=0)
    status, report = db.report("--max-variance-bp", "10000")
    assert report["by_site"][0]["overlapping_settlement_count"] == 1
    period = next(p for p in report["periods"] if p["settlement"] == "SET1")
    assert period["metered_negative_intervals"] == 1
    assert period["metered_negative_wh"] == -50_000
    assert period["metered_export_wh"] == 50_000
    assert "negative_intervals" in period["flags"]
    assert status in (0, 1)


def test_rounding_grouped_vs_interval(run: Runner, db_path: Path) -> None:
    db = Db(run, db_path)
    db.site("S1")
    db.meter("M1", "S1", "export")
    # 1.5 cents per kWh; three 1-kWh intervals: grouped 4.5 -> 5 cents,
    # per-interval 2+2+2 = 6, rounding difference +1.
    db.tariff("TA", "S1", "export", 1_500_000)
    for day, wh in ((1, 0), (2, 1000), (3, 2000), (4, 3000)):
        db.reading("M1", f"2026-01-0{day}T00:00:00Z", wh)
    db.settlement(
        "SET1",
        "S1",
        STAMP,
        "2026-02-01T00:00:00Z",
        export_wh=3000,
        export_cents=5,
        lines=[("TA", "export", 3000, 1_500_000, 5)],
    )
    status, report = db.report()
    assert status == 0
    period = report["periods"][0]
    assert period["metered_export_cents"] == 5
    assert period["metered_rounding_cents"] == 1
    assert period["unexplained_cents"] == 0


def test_import_heavy_negative_net_bp_uses_gross(run: Runner, db_path: Path) -> None:
    db = Db(run, db_path)
    db.site("S1")
    db.meter("ME", "S1", "export")
    db.meter("MI", "S1", "import")
    db.tariff("TA", "S1", "export", 10_000_000)
    db.tariff("TI", "S1", "import", 10_000_000)
    db.reading("ME", STAMP, 0)
    db.reading("ME", "2026-01-31T00:00:00Z", 100_000)
    db.reading("MI", STAMP, 0)
    db.reading("MI", "2026-01-31T00:00:00Z", 300_000)
    db.settlement(
        "SET1",
        "S1",
        STAMP,
        "2026-02-01T00:00:00Z",
        export_wh=100_000,
        import_wh=300_000,
        export_cents=1000,
        import_cents=3100,
        lines=[
            ("TA", "export", 100_000, 10_000_000, 1000),
            ("TI", "import", 300_000, 10_000_000, 3100),
        ],
    )
    status, report = db.report()
    period = report["periods"][0]
    assert period["metered_net_cents"] == -2000
    assert period["metered_gross_cents"] == 4000
    assert period["unexplained_cents"] == -100
    assert period["unexplained_bp"] == -250
    assert status == 1


def test_no_metering_settlement(run: Runner, db_path: Path) -> None:
    db = Db(run, db_path)
    db.site("S1")
    db.settlement("SET1", "S1", STAMP, "2026-02-01T00:00:00Z", export_cents=500)
    status, report = db.report()
    assert status == 1
    period = report["periods"][0]
    assert period["metered_intervals"] == 0
    assert "no_metering" in period["flags"]
    assert period["unexplained_cents"] == 500
    assert period["unexplained_bp"] is None


def test_billing_scope_residual(run: Runner, db_path: Path) -> None:
    db = Db(run, db_path)
    db.site("S1")
    db.meter("M1", "S1", "export")
    db.tariff("TA", "S1", "export", 10_000_000)
    db.reading("M1", "2025-12-01T00:00:00Z", 0)
    db.reading("M1", "2025-12-31T00:00:00Z", 100_000)
    # December settlement, outside the report window, contained in a
    # billing period that overlaps the window.
    db.settlement(
        "SETDEC",
        "S1",
        "2025-12-01T00:00:00Z",
        "2026-01-01T00:00:00Z",
        export_wh=100_000,
        export_cents=1000,
        lines=[("TA", "export", 100_000, 10_000_000, 1000)],
    )
    db.billing("B1", "S1", "2025-12-01", "2026-02-01", settlement_cents=1000)
    status, report = db.report("--max-variance-bp", "0")
    assert status == 0
    assert report["periods"] == []
    billing = report["billing_periods"][0]
    assert billing["settlements"] == ["SETDEC"]
    assert billing["discrepancy_cents"] == 0
    row = report["by_site"][0]
    assert row["invoiced_settlement_cents"] == 1000
    assert row["billed_attributed_cents"] == 0
    assert row["invoiced_bridge_residual_cents"] == 1000


def test_top_limits_largest_variances(run: Runner, db_path: Path) -> None:
    db = Db(run, db_path)
    db.site("S1")
    db.meter("M1", "S1", "export")
    db.tariff("TA", "S1", "export", 10_000_000)
    db.reading("M1", STAMP, 0)
    months = [
        ("2026-01-01", "2026-02-01"),
        ("2026-02-01", "2026-03-01"),
        ("2026-03-01", "2026-04-01"),
    ]
    reading_days = ["2026-01-31", "2026-02-28", "2026-03-31"]
    cumulative = 0
    for index, (start, end) in enumerate(months):
        cumulative += 100_000
        db.reading("M1", f"{reading_days[index]}T00:00:00Z", cumulative)
        db.settlement(
            f"SET{index}",
            "S1",
            f"{start}T00:00:00Z",
            f"{end}T00:00:00Z",
            export_wh=100_000,
            export_cents=1000 + (index + 1) * 100,
            lines=[("TA", "export", 100_000, 10_000_000, 1000 + (index + 1) * 100)],
        )
    status, report = db.report("--top", "2", "--max-variance-bp", "10000")
    assert status == 0
    assert [row["settlement"] for row in report["largest_variances"]] == ["SET2", "SET1"]
    assert report["largest_variances"][0]["unexplained_cents"] == 300


def test_generated_multi_site_bridge_invariants(run: Runner, db_path: Path) -> None:
    rng = random.Random(20261225)
    db = Db(run, db_path)
    expected_unexplained = 0
    expected_settled = 0
    expected_metered = 0
    expected_invoiced = 0
    months = [
        ("2026-01-01", "2026-02-01"),
        ("2026-02-01", "2026-03-01"),
        ("2026-03-01", "2026-04-01"),
    ]
    reading_days = ["2026-01-31", "2026-02-28", "2026-03-31"]
    for site_index in range(6):
        site = f"S{site_index}"
        db.site(site)
        db.meter(f"ME{site_index}", site, "export")
        db.meter(f"MI{site_index}", site, "import")
        export_price = rng.choice([8, 10, 12])  # cents per kWh
        import_price = rng.choice([15, 20, 25])
        db.tariff(f"TE{site_index}", site, "export", export_price * 1_000_000)
        db.tariff(f"TI{site_index}", site, "import", import_price * 1_000_000)
        export_cum = import_cum = 0
        db.reading(f"ME{site_index}", STAMP, 0)
        db.reading(f"MI{site_index}", STAMP, 0)
        for month_index, (start, end) in enumerate(months):
            export_kwh = rng.randrange(50, 500)
            import_kwh = rng.randrange(10, 200)
            export_cum += export_kwh * 1000
            import_cum += import_kwh * 1000
            db.reading(f"ME{site_index}", f"{reading_days[month_index]}T00:00:00Z", export_cum)
            db.reading(f"MI{site_index}", f"{reading_days[month_index]}T00:00:00Z", import_cum)
            metered = export_kwh * export_price - import_kwh * import_price
            tamper = rng.choice([0, 0, 0, 137, -251])
            status_kind = rng.choice(["finalized", "finalized", "draft"])
            db.settlement(
                f"SET{site_index}-{month_index}",
                site,
                f"{start}T00:00:00Z",
                f"{end}T00:00:00Z",
                export_wh=export_kwh * 1000,
                import_wh=import_kwh * 1000,
                export_cents=export_kwh * export_price + tamper,
                import_cents=import_kwh * import_price,
                status=status_kind,
                lines=[
                    (
                        f"TE{site_index}",
                        "export",
                        export_kwh * 1000,
                        export_price * 1_000_000,
                        export_kwh * export_price + tamper,
                    ),
                    (
                        f"TI{site_index}",
                        "import",
                        import_kwh * 1000,
                        import_price * 1_000_000,
                        import_kwh * import_price,
                    ),
                ],
            )
            expected_unexplained += tamper
            expected_metered += metered
            if status_kind == "finalized":
                expected_settled += metered + tamper
                billing_tamper = rng.choice([0, 0, -97])
                db.billing(
                    f"B{site_index}-{month_index}",
                    site,
                    start,
                    end,
                    fixed=1000,
                    settlement_cents=metered + tamper + billing_tamper,
                )
                expected_unexplained += billing_tamper
                expected_invoiced += metered + tamper + billing_tamper
    status, report = db.report("--max-variance-bp", "10000", "--top", "5")
    assert status == 0
    rollup = report["rollup"]
    assert rollup["site_count"] == 6
    assert rollup["settlement_count"] == 18
    assert rollup["metered_cents"] == expected_metered
    assert rollup["settled_cents"] == expected_settled
    assert rollup["invoiced_settlement_cents"] == expected_invoiced
    assert rollup["unexplained_cents"] == expected_unexplained
    assert rollup["uncovered_net_cents"] == 0
    # Site rows sum to the rollup on every additive field checked.
    for field in (
        "metered_cents",
        "settled_cents",
        "draft_cents",
        "invoiced_settlement_cents",
        "unexplained_cents",
        "metering_variance_cents",
        "billing_variance_cents",
        "unbilled_finalized_cents",
    ):
        assert sum(row[field] for row in report["by_site"]) == rollup[field], field
    # Bridge: metered - uncovered + metering variance - draft = settled.
    assert (
        rollup["metered_cents"]
        - rollup["uncovered_net_cents"]
        + rollup["metering_variance_cents"]
        - rollup["draft_cents"]
        == rollup["settled_cents"]
    )
    # Period unexplained sums to metering variance.
    assert (
        sum(p["unexplained_cents"] for p in report["periods"]) == rollup["metering_variance_cents"]
    )
    assert len(report["largest_variances"]) == 5
    magnitudes = [abs(row["unexplained_cents"]) for row in report["largest_variances"]]
    assert magnitudes == sorted(magnitudes, reverse=True)
    # Site filter isolates one site.
    status, filtered = db.report("--site", "S3", "--max-variance-bp", "10000")
    assert status == 0
    assert [row["site"] for row in filtered["by_site"]] == ["S3"]
    assert all(p["site"] == "S3" for p in filtered["periods"])
    assert filtered["rollup"]["settlement_count"] == 3


def test_generated_threshold_boundary(run: Runner, db_path: Path) -> None:
    # Gross metered 10000 cents; tamper k cents => bp = k exactly.
    for tamper, maximum, expected_status in (
        (100, 100, 0),
        (101, 100, 1),
        (-100, 100, 0),
        (-101, 100, 1),
        (1, 0, 1),
        (0, 0, 0),
    ):
        db = Db(run, db_path)
        # Fresh codes per iteration would collide; use one site and
        # clear tables between scenarios.
        db.conn.executescript(
            "DELETE FROM settlement_lines; DELETE FROM settlements;"
            " DELETE FROM readings; DELETE FROM tariffs; DELETE FROM meters;"
            " DELETE FROM billing_periods; DELETE FROM contracts;"
            " DELETE FROM sites;"
        )
        db.ids.clear()
        db.site("S1")
        db.meter("M1", "S1", "export")
        db.tariff("TA", "S1", "export", 10_000_000)
        db.reading("M1", STAMP, 0)
        db.reading("M1", "2026-01-31T00:00:00Z", 1_000_000)
        db.settlement(
            "SET1",
            "S1",
            STAMP,
            "2026-02-01T00:00:00Z",
            export_wh=1_000_000,
            export_cents=10000 + tamper,
            lines=[("TA", "export", 1_000_000, 10_000_000, 10000 + tamper)],
        )
        status, report = db.report("--max-variance-bp", str(maximum))
        assert report["periods"][0]["unexplained_bp"] == tamper
        assert status == expected_status, (tamper, maximum)
        db.conn.close()


def test_interval_end_boundaries(run: Runner, db_path: Path) -> None:
    db = Db(run, db_path)
    db.site("S1")
    db.meter("M1", "S1", "export")
    db.tariff("TA", "S1", "export", 10_000_000)
    # Interval ending exactly at period start belongs to the period
    # (creation semantics); ending exactly at period end does not.
    db.reading("M1", "2025-12-15T00:00:00Z", 0)
    db.reading("M1", STAMP, 100_000)
    db.reading("M1", "2026-02-01T00:00:00Z", 300_000)
    db.settlement(
        "SET1",
        "S1",
        STAMP,
        "2026-02-01T00:00:00Z",
        export_wh=100_000,
        export_cents=1000,
        lines=[("TA", "export", 100_000, 10_000_000, 1000)],
    )
    status, report = db.report()
    assert status == 0
    period = report["periods"][0]
    assert period["metered_export_wh"] == 100_000
    assert period["metered_partial_intervals"] == 1  # straddles period start
    # The February-ending interval is uncovered February metering, but
    # the report window runs to April so it is explained coverage.
    assert report["rollup"]["uncovered_export_wh"] == 200_000
    assert report["rollup"]["uncovered_net_cents"] == 2000


def test_tariff_valid_to_boundary(run: Runner, db_path: Path) -> None:
    db = Db(run, db_path)
    db.site("S1")
    db.meter("M1", "S1", "export")
    db.tariff("TA", "S1", "export", 10_000_000, valid_to="2026-01-15T00:00:00Z")
    db.reading("M1", STAMP, 0)
    db.reading("M1", "2026-01-15T00:00:00Z", 100_000)
    db.settlement("SET1", "S1", STAMP, "2026-02-01T00:00:00Z", export_wh=100_000, export_cents=1000)
    status, report = db.report()
    period = report["periods"][0]
    # Interval end at valid_to is no longer covered by TA.
    assert period["metered_unpriced_wh"] == 100_000
    assert period["metered_no_tariff_wh"] == 100_000
    assert status == 1


def test_open_and_void_billing_excluded(run: Runner, db_path: Path) -> None:
    db = Db(run, db_path)
    db.site("S1")
    db.meter("M1", "S1", "export")
    db.tariff("TA", "S1", "export", 10_000_000)
    db.reading("M1", STAMP, 0)
    db.reading("M1", "2026-01-31T00:00:00Z", 100_000)
    db.settlement(
        "SET1",
        "S1",
        STAMP,
        "2026-02-01T00:00:00Z",
        export_wh=100_000,
        export_cents=1000,
        lines=[("TA", "export", 100_000, 10_000_000, 1000)],
    )
    db.billing("BOPEN", "S1", "2026-01-01", "2026-02-01", status="open")
    db.billing("BVOID", "S1", "2026-01-01", "2026-02-01", status="void")
    status, report = db.report("--max-variance-bp", "0")
    assert status == 0
    assert report["billing_periods"] == []
    assert report["periods"][0]["billed"] is False
    assert report["rollup"]["unbilled_finalized_cents"] == 1000


def test_partial_billing_flag_and_outstanding(run: Runner, db_path: Path) -> None:
    db = Db(run, db_path)
    db.site("S1")
    db.billing(
        "B1",
        "S1",
        "2026-01-01",
        "2026-02-01",
        fixed=5000,
        settlement_cents=0,
        paid=2000,
        partial=1,
    )
    status, report = db.report("--max-variance-bp", "0")
    assert status == 0
    billing = report["billing_periods"][0]
    assert billing["partial"] is True
    assert "partial" in billing["flags"]
    assert billing["outstanding_cents"] == 3000
    assert report["rollup"]["outstanding_cents"] == 3000
    assert report["rollup"]["paid_cents"] == 2000


def test_resolved_dispute_and_unapplied_adjustments_excluded(run: Runner, db_path: Path) -> None:
    db = Db(run, db_path)
    db.site("S1")
    db.meter("M1", "S1", "export")
    db.tariff("TA", "S1", "export", 10_000_000)
    db.reading("M1", STAMP, 0)
    db.reading("M1", "2026-01-31T00:00:00Z", 100_000)
    db.settlement(
        "SET1",
        "S1",
        STAMP,
        "2026-02-01T00:00:00Z",
        export_wh=100_000,
        export_cents=1000,
        lines=[("TA", "export", 100_000, 10_000_000, 1000)],
    )
    db.billing("B1", "S1", "2026-01-01", "2026-02-01", settlement_cents=1000)
    settlement_id = db.conn.execute("SELECT id FROM settlements WHERE code = 'SET1'").fetchone()[0]
    billing_id = db.conn.execute("SELECT id FROM billing_periods WHERE code = 'B1'").fetchone()[0]
    for code, dispute_status in (("D1", "resolved"), ("D2", "rejected")):
        db.conn.execute(
            "INSERT INTO settlement_disputes(code, settlement_id, status, reason,"
            " disputed_cents, raised_by, created_at, updated_at)"
            " VALUES (?, ?, ?, 'x', 400, 'a', ?, ?)",
            (code, settlement_id, dispute_status, STAMP, STAMP),
        )
    for code, adj_status, kind in (
        ("A1", "draft", "credit"),
        ("A2", "rejected", "debit"),
        ("A3", "approved", "credit"),
        ("A4", "applied", "debit"),
    ):
        db.conn.execute(
            "INSERT INTO billing_adjustments(code, billing_period_id, kind,"
            " amount_cents, reason, status, created_by, created_at, updated_at)"
            " VALUES (?, ?, ?, 250, 'x', ?, 'a', ?, ?)",
            (code, billing_id, kind, adj_status, STAMP, STAMP),
        )
    status, report = db.report("--max-variance-bp", "0")
    assert status == 0
    assert report["periods"][0]["disputed_unresolved_cents"] == 0
    assert "disputed" not in report["periods"][0]["flags"]
    billing = report["billing_periods"][0]
    assert billing["adjustments_applied_count"] == 1
    assert billing["adjustments_applied_cents"] == 250  # debit is positive


def test_retired_meter_and_generation_meter(run: Runner, db_path: Path) -> None:
    db = Db(run, db_path)
    db.site("S1")
    db.meter("M1", "S1", "export")
    db.conn.execute("UPDATE meters SET status = 'retired' WHERE code = 'M1'")
    db.tariff("TA", "S1", "export", 10_000_000)
    db.reading("M1", STAMP, 0)
    db.reading("M1", "2026-01-31T00:00:00Z", 100_000)
    db.settlement(
        "SET1",
        "S1",
        STAMP,
        "2026-02-01T00:00:00Z",
        export_wh=100_000,
        export_cents=1000,
        lines=[("TA", "export", 100_000, 10_000_000, 1000)],
    )
    status, report = db.report()
    assert status == 0
    # Retired export meters still explain historical settlement energy.
    assert report["periods"][0]["metered_export_wh"] == 100_000
    assert report["by_meter"][0]["status"] == "retired"


def test_empty_site_appears_and_sites_sorted(run: Runner, db_path: Path) -> None:
    db = Db(run, db_path)
    db.site("ZZZ")
    db.site("AAA")
    db.site("MMM")
    status, report = db.report()
    assert status == 0
    assert [row["site"] for row in report["by_site"]] == ["AAA", "MMM", "ZZZ"]
    assert report["rollup"]["site_count"] == 3
    assert all(row["unexplained_cents"] == 0 for row in report["by_site"])
    assert all(row["unexplained_bp"] == 0 for row in report["by_site"])


def test_zero_base_residual_attention_at_max_threshold(run: Runner, db_path: Path) -> None:
    db = Db(run, db_path)
    db.site("S1")
    db.settlement("SET1", "S1", STAMP, "2026-02-01T00:00:00Z", export_cents=1)
    status, report = db.report("--max-variance-bp", "10000")
    assert status == 1
    assert report["attention_required"] is True
    assert report["rollup"]["unexplained_bp"] is None
    assert report["rollup"]["unexplained_percent"] == "n/a"
    assert report["sites_over_max_variance"] == ["S1"]


def test_settlement_outside_window_excluded(run: Runner, db_path: Path) -> None:
    db = Db(run, db_path)
    db.site("S1")
    db.settlement(
        "SETOLD",
        "S1",
        "2025-01-01T00:00:00Z",
        "2025-02-01T00:00:00Z",
        export_cents=9999,
    )
    db.settlement(
        "SETFUTURE",
        "S1",
        "2027-01-01T00:00:00Z",
        "2027-02-01T00:00:00Z",
        export_cents=9999,
    )
    status, report = db.report("--max-variance-bp", "0")
    assert status == 0
    assert report["periods"] == []
    assert report["rollup"]["settled_cents"] == 0


def test_text_attention_output(run: Runner, db_path: Path) -> None:
    db = Db(run, db_path)
    db.site("S1")
    db.settlement("SET1", "S1", STAMP, "2026-02-01T00:00:00Z", export_cents=500)
    db.conn.commit()
    status, _, text = run(
        "settlement",
        "variance",
        "--from",
        "2026-01-01",
        "--to",
        "2026-02-01",
        as_json=False,
    )
    assert status == 1
    assert "ATTENTION REQUIRED" in text
    assert "periods over max variance: SET1" in text
    assert "sites over max variance: S1" in text
