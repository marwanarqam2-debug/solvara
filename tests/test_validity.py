"""Unit tests for shared date-window arithmetic and bulk CSV parsing.

These pin the exact integer/date semantics the lease, permit and
insurance registers rely on: compound escalation rounded once,
anniversaries anchored on the start day (including leap years),
half-open window membership and expiry classification boundaries.
"""

from datetime import date
from pathlib import Path

import pytest

from solvara import validity
from solvara.bulk import parse_csv
from solvara.errors import ValidationError


@pytest.mark.parametrize(
    ("base", "bp", "years", "expected"),
    [
        (1_200_000, 250, 0, 1_200_000),
        (1_200_000, 250, 1, 1_230_000),
        (1_200_000, 250, 2, 1_260_750),
        (1_200_000, 250, 3, 1_292_269),  # 1200000 * 1.025^3 = 1292268.75
        (1_200_000, 0, 10, 1_200_000),
        (100_000, 1000, 1, 110_000),
        (100_000, 1000, 2, 121_000),
        (100_000, 1000, 3, 133_100),
        (99_999, 333, 1, 103_329),  # 99999 * 1.0333 = 103328.9667
        (50_001, 1, 1, 50_006),  # half-up on the exact fraction
        (1, 10_000, 1, 2),
        (1, 10_000, 5, 32),
        (0, 500, 7, 0),
    ],
)
def test_escalated_annual_cents_exact(base: int, bp: int, years: int, expected: int) -> None:
    assert validity.escalated_annual_cents(base, bp, years) == expected


@pytest.mark.parametrize(
    ("start", "as_of", "expected"),
    [
        (date(2026, 1, 1), date(2025, 12, 31), 0),
        (date(2026, 1, 1), date(2026, 1, 1), 0),
        (date(2026, 1, 1), date(2026, 12, 31), 0),
        (date(2026, 1, 1), date(2027, 1, 1), 1),
        (date(2026, 6, 15), date(2027, 6, 14), 0),
        (date(2026, 6, 15), date(2027, 6, 15), 1),
        (date(2024, 2, 29), date(2025, 2, 28), 1),  # clamped anniversary
        (date(2024, 2, 29), date(2025, 2, 27), 0),
        (date(2024, 2, 29), date(2028, 2, 29), 4),
        (date(2026, 1, 31), date(2027, 1, 30), 0),
        (date(2026, 1, 31), date(2027, 1, 31), 1),
        (date(2020, 3, 1), date(2026, 3, 1), 6),
    ],
)
def test_completed_years_anniversaries(start: date, as_of: date, expected: int) -> None:
    assert validity.completed_years(start, as_of) == expected


@pytest.mark.parametrize(
    ("end", "as_of", "within", "expected"),
    [
        (None, date(2026, 6, 1), 90, "open_ended"),
        (date(2026, 6, 1), date(2026, 6, 1), 90, "lapsed"),
        (date(2026, 5, 31), date(2026, 6, 1), 90, "lapsed"),
        (date(2026, 6, 2), date(2026, 6, 1), 90, "expiring"),
        (date(2026, 8, 30), date(2026, 6, 1), 90, "expiring"),
        (date(2026, 8, 31), date(2026, 6, 1), 90, "current"),
        (date(2026, 6, 2), date(2026, 6, 1), 0, "current"),
        (date(2027, 1, 1), date(2026, 6, 1), 365, "expiring"),
    ],
)
def test_expiry_class_boundaries(end: date | None, as_of: date, within: int, expected: str) -> None:
    assert validity.expiry_class(end, as_of, within) == expected


def test_in_window_half_open() -> None:
    start, end = date(2026, 1, 1), date(2027, 1, 1)
    assert validity.in_window(start, end, date(2025, 12, 31)) is False
    assert validity.in_window(start, end, start) is True
    assert validity.in_window(start, end, date(2026, 12, 31)) is True
    assert validity.in_window(start, end, end) is False
    assert validity.in_window(start, None, date(2099, 1, 1)) is True


def test_notice_deadline_and_days_until() -> None:
    assert validity.notice_deadline(date(2029, 1, 1), 180) == date(2028, 7, 5)
    assert validity.notice_deadline(date(2027, 1, 1), 90) == date(2026, 10, 3)
    assert validity.notice_deadline(date(2026, 3, 1), 0) == date(2026, 3, 1)
    assert validity.days_until(date(2026, 6, 15), date(2026, 6, 1)) == 14
    assert validity.days_until(date(2026, 5, 1), date(2026, 6, 1)) == -31
    assert validity.days_until(None, date(2026, 6, 1)) is None


@pytest.mark.parametrize(
    ("age", "bucket"),
    [
        (0, "0-30"),
        (30, "0-30"),
        (31, "31-60"),
        (60, "31-60"),
        (61, "61-90"),
        (90, "61-90"),
        (91, "91+"),
        (400, "91+"),
    ],
)
def test_age_bucket_boundaries(age: int, bucket: str) -> None:
    assert validity.age_bucket(age) == bucket


def test_require_window_and_within_days() -> None:
    validity.require_window(date(2026, 1, 1), date(2026, 1, 2), "lease")
    with pytest.raises(ValidationError) as caught:
        validity.require_window(date(2026, 1, 2), date(2026, 1, 2), "lease")
    assert caught.value.code == "bad_period"
    assert validity.require_within_days(0) == 0
    with pytest.raises(ValidationError) as negative:
        validity.require_within_days(-1)
    assert negative.value.code == "negative_value"


def test_bulk_parse_csv_register_kinds() -> None:
    rows = parse_csv(
        "code,site,landlord,parcel,area_m2,starts_on,ends_on,annual_rent_usd\n"
        "LSE-1,SITE-01,Acme,P-1,1000,2026-01-01,2027-01-01,5000\n"
        "LSE-2,SITE-01,Beta,P-2,2000,2026-01-01,2027-01-01,6000\n",
        "leases",
    )
    assert [number for number, _ in rows] == [2, 3]
    assert rows[0][1]["landlord"] == "Acme"
    assert rows[1][1]["parcel"] == "P-2"
    permits = parse_csv(
        "code,site,kind,authority,reference\nSP-1,SITE-01,operating,Council,OP-1\n",
        "sitepermits",
    )
    assert permits[0][1]["reference"] == "OP-1"
    policies = parse_csv(
        "code,insurer,kind,starts_on,ends_on,premium_usd,cover_limit_usd\n"
        "POL-1,Shield,property,2026-01-01,2027-01-01,100,1000\n",
        "policies",
    )
    assert policies[0][1]["insurer"] == "Shield"


def test_bulk_parse_csv_rejects_bad_headers() -> None:
    with pytest.raises(ValidationError) as missing:
        parse_csv("code,site\nLSE-1,SITE-01\n", "leases")
    assert missing.value.code == "bad_csv"
    with pytest.raises(ValidationError) as unknown:
        parse_csv("a,b\n1,2\n", "widgets")
    assert unknown.value.code == "bad_kind"
    with pytest.raises(ValidationError) as empty:
        parse_csv("", "policies")
    assert empty.value.code == "bad_csv"


def _lease_row(**over: object) -> dict:  # type: ignore[type-arg]
    row = {
        "code": "LSE-U",
        "site_code": "SITE-01",
        "starts_on": "2026-01-01",
        "ends_on": "2027-01-01",
        "annual_rent_cents": 1_200_000,
        "rent_escalation_bp": 0,
        "payment_frequency": "monthly",
    }
    row.update(over)
    return row


def test_rent_schedule_leap_year_monthly() -> None:
    from solvara.leases import rent_schedule

    schedule = rent_schedule(_lease_row(starts_on="2028-01-31", ends_on="2028-05-31"))
    assert [item["due_on"] for item in schedule] == [
        "2028-01-31",
        "2028-02-29",
        "2028-03-31",
        "2028-04-30",
    ]
    assert [item["period_end"] for item in schedule] == [
        "2028-02-29",
        "2028-03-31",
        "2028-04-30",
        "2028-05-31",
    ]
    assert {item["amount_cents"] for item in schedule} == {100_000}


def test_rent_schedule_quarterly_escalation_boundary() -> None:
    from solvara.leases import rent_schedule

    schedule = rent_schedule(
        _lease_row(
            ends_on="2027-07-01",
            payment_frequency="quarterly",
            rent_escalation_bp=1000,
        )
    )
    assert [item["amount_cents"] for item in schedule] == [
        300_000,
        300_000,
        300_000,
        300_000,
        330_000,
        330_000,
    ]
    assert [item["lease_year"] for item in schedule] == [1, 1, 1, 1, 2, 2]
    assert schedule[4]["due_on"] == "2027-01-01"
    assert schedule[4]["annual_rent_cents"] == 1_320_000


def test_rent_schedule_truncated_final_month() -> None:
    from solvara.leases import rent_schedule

    # Final period 2026-03-01..2026-03-16 is 15 of 31 days at
    # 100000 cents for a full month: 48387.09 -> 48387.
    schedule = rent_schedule(_lease_row(ends_on="2026-03-16"))
    assert [item["amount_cents"] for item in schedule] == [100_000, 100_000, 48_387]
    assert schedule[-1]["period_end"] == "2026-03-16"
    assert schedule[-1]["amount_usd"] == "483.87"


def test_insert_coded_row_guards(tmp_path: Path) -> None:
    from solvara import entity
    from solvara.store import Store

    with Store(tmp_path / "guard.db") as store:
        store.migrate()
        with store.transaction():
            with pytest.raises(ValidationError) as unknown_table:
                entity.insert_coded_row(
                    store,
                    "ops",
                    table="widgets",
                    values={"code": "W-1"},
                    audit_action="widget.add",
                    entity="widget",
                )
            assert unknown_table.value.code == "unknown_table"
            with pytest.raises(ValidationError) as unknown_column:
                entity.insert_coded_row(
                    store,
                    "ops",
                    table="land_leases",
                    values={"code": "LSE-1", "bad;column": 1},
                    audit_action="lease.add",
                    entity="land_lease",
                )
            assert unknown_column.value.code == "unknown_column"


@pytest.mark.parametrize(
    ("base", "bp", "years", "expected"),
    [
        (2_400_000, 150, 1, 2_436_000),
        (2_400_000, 150, 2, 2_472_540),
        (2_400_000, 150, 4, 2_547_273),
        (750_000, 425, 1, 781_875),
        (750_000, 425, 2, 815_105),
        (750_000, 425, 3, 849_747),
        (3_600_000, 75, 5, 3_737_040),
        (125_000, 2000, 1, 150_000),
        (125_000, 2000, 2, 180_000),
        (125_000, 2000, 3, 216_000),
        (999_999, 1, 1, 1_000_099),
        (999_999, 1, 10, 1_000_999),
        (40_000, 9999, 1, 79_996),
        (40_000, 9999, 2, 159_984),
        (17_500, 640, 2, 19_812),
        (17_500, 640, 3, 21_080),
        (8_250_000, 320, 2, 8_786_448),
        (8_250_000, 320, 3, 9_067_614),
        (610_000, 0, 25, 610_000),
        (610_000, 100, 25, 782_284),
    ],
)
def test_escalation_compound_table(base: int, bp: int, years: int, expected: int) -> None:
    assert validity.escalated_annual_cents(base, bp, years) == expected


@pytest.mark.parametrize(
    ("start", "as_of", "expected"),
    [
        (date(2023, 4, 30), date(2026, 4, 29), 2),
        (date(2023, 4, 30), date(2026, 4, 30), 3),
        (date(2023, 10, 31), date(2026, 10, 30), 2),
        (date(2023, 10, 31), date(2026, 10, 31), 3),
        (date(2025, 12, 31), date(2026, 1, 1), 0),
        (date(2025, 12, 31), date(2026, 12, 31), 1),
        (date(2024, 2, 29), date(2026, 2, 28), 2),
        (date(2024, 2, 29), date(2027, 2, 28), 3),
        (date(2024, 2, 29), date(2027, 2, 27), 2),
        (date(2016, 7, 4), date(2026, 7, 3), 9),
        (date(2016, 7, 4), date(2026, 7, 4), 10),
        (date(2026, 5, 5), date(2026, 5, 5), 0),
    ],
)
def test_completed_years_table(start: date, as_of: date, expected: int) -> None:
    assert validity.completed_years(start, as_of) == expected


@pytest.mark.parametrize(
    ("frequency", "ends_on", "amounts"),
    [
        ("annual", "2029-01-01", [1_200_000, 1_200_000, 1_200_000]),
        ("quarterly", "2026-10-01", [300_000, 300_000, 300_000]),
        ("monthly", "2026-04-01", [100_000, 100_000, 100_000]),
        ("annual", "2026-07-01", [595_068]),
        ("quarterly", "2026-05-01", [300_000, 98_901]),
        ("monthly", "2026-02-15", [100_000, 50_000]),
    ],
)
def test_rent_schedule_frequency_table(frequency: str, ends_on: str, amounts: list[int]) -> None:
    from solvara.leases import rent_schedule

    schedule = rent_schedule(_lease_row(payment_frequency=frequency, ends_on=ends_on))
    assert [item["amount_cents"] for item in schedule] == amounts


def test_rent_schedule_zero_rent_and_single_day() -> None:
    from solvara.leases import rent_schedule

    free = rent_schedule(_lease_row(annual_rent_cents=0, ends_on="2026-03-01"))
    assert [item["amount_cents"] for item in free] == [0, 0]
    single = rent_schedule(
        _lease_row(
            starts_on="2026-01-01",
            ends_on="2026-01-02",
            payment_frequency="annual",
            annual_rent_cents=365_000,
        )
    )
    assert single[0]["amount_cents"] == 1_000
    assert single[0]["due_on"] == "2026-01-01"
    assert single[0]["period_end"] == "2026-01-02"


@pytest.mark.parametrize(
    ("ends_on", "notice_days", "deadline"),
    [
        ("2030-06-30", 365, date(2029, 6, 30)),
        ("2030-06-30", 30, date(2030, 5, 31)),
        ("2028-02-29", 29, date(2028, 1, 31)),
        ("2028-02-29", 1, date(2028, 2, 28)),
        ("2026-12-31", 31, date(2026, 11, 30)),
        ("2026-01-31", 31, date(2025, 12, 31)),
    ],
)
def test_notice_deadline_table(ends_on: str, notice_days: int, deadline: date) -> None:
    from solvara.timeutil import parse_day

    assert validity.notice_deadline(parse_day(ends_on), notice_days) == deadline


@pytest.mark.parametrize(
    ("end", "within", "expected"),
    [
        (date(2026, 6, 15), 14, "expiring"),
        (date(2026, 6, 15), 13, "current"),
        (date(2026, 7, 1), 30, "expiring"),
        (date(2026, 7, 2), 30, "current"),
        (date(2026, 12, 31), 213, "expiring"),
        (date(2026, 12, 31), 212, "current"),
        (date(2027, 6, 1), 365, "expiring"),
        (date(2027, 6, 2), 365, "current"),
        (date(2026, 6, 1), 0, "lapsed"),
        (date(2026, 5, 1), 365, "lapsed"),
        (date(2036, 6, 1), 3653, "expiring"),
        (date(2036, 6, 1), 3652, "current"),
    ],
)
def test_expiry_class_horizon_table(end: date, within: int, expected: str) -> None:
    assert validity.expiry_class(end, date(2026, 6, 1), within) == expected


@pytest.mark.parametrize(
    ("age", "bucket"),
    [
        (1, "0-30"),
        (7, "0-30"),
        (14, "0-30"),
        (21, "0-30"),
        (35, "31-60"),
        (42, "31-60"),
        (49, "31-60"),
        (56, "31-60"),
        (63, "61-90"),
        (70, "61-90"),
        (77, "61-90"),
        (84, "61-90"),
        (98, "91+"),
        (120, "91+"),
        (180, "91+"),
        (365, "91+"),
    ],
)
def test_age_bucket_table(age: int, bucket: str) -> None:
    assert validity.age_bucket(age) == bucket


def test_bulk_parse_csv_whitespace_and_extra_columns() -> None:
    rows = parse_csv(
        "code, site, kind, authority, reference, internal_note\n"
        "SP-9, SITE-01, building, Council, BLD-9, checked\n",
        "sitepermits",
    )
    assert rows[0][1]["site"] == "SITE-01"
    assert rows[0][1]["kind"] == "building"
    assert rows[0][1]["internal_note"] == "checked"
    policies = parse_csv(
        "code,insurer,kind,starts_on,ends_on,premium_usd,cover_limit_usd,site\n"
        "POL-9,Shield,liability,2026-01-01,2027-01-01,250,75000,SITE-01\n",
        "policies",
    )
    assert policies[0][1]["site"] == "SITE-01"
    assert policies[0][1]["cover_limit_usd"] == "75000"
