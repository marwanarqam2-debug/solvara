"""Asset valuations: exact depreciation, impairment, residual floor."""

from __future__ import annotations

from tests.conftest import Runner, err_status, ok
from solvara.valuations import impairment_cents, schedule_charges


def add_pv(run: Runner, code: str = "PV-02", installed: str = "2024-01-15") -> None:
    ok(
        run,
        f"asset add {code} --site SITE-01 --kind solar_array --name Array2"
        f" --rated-kw 400 --installed-on {installed}",
    )
    ok(run, f"asset status {code} installed")
    ok(run, f"asset status {code} operating")


def value(run: Runner, code: str = "VAL-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "--asset": "PV-02",
        "--as-of": "2026-01-15",
        "--method": "straight_line",
        "--cost-usd": "1200",
        "--residual-usd": "200",
        "--useful-life-months": "100",
    }
    fields.update(over)
    argv = ["valuation", "add", code]
    for flag, val in fields.items():
        if val:
            argv += [flag, val]
    status, payload, _ = run(*argv)
    assert status == 0, payload
    return payload["valuation"]  # type: ignore[index,return-value]


def test_schedule_charges_exact_cents() -> None:
    # Straight line: remainder cents land in the earliest months.
    assert schedule_charges("straight_line", 100, 0, 3) == [34, 33, 33]
    assert schedule_charges("replacement_cost", 101, 1, 4) == [25, 25, 25, 25]
    # Declining balance: weights 4,3,2,1 over 1000 depreciable.
    assert schedule_charges("declining_balance", 1100, 100, 4) == [400, 300, 200, 100]
    # Largest remainder: depreciable 100, weights 3,2,1 (total 6):
    # floors 50/33/16, remainders 0/2/4, leftover cent to month 3.
    assert schedule_charges("declining_balance", 101, 1, 3) == [50, 33, 17]
    for method in ("straight_line", "declining_balance", "replacement_cost"):
        charges = schedule_charges(method, 123_456, 7_890, 37)
        assert sum(charges) == 123_456 - 7_890
        assert len(charges) == 37


def test_impairment_rule_boundaries() -> None:
    assert impairment_cents(100_000, 10_000, 89) == 0
    assert impairment_cents(100_000, 10_000, 90) == 10_000  # 10% of book
    assert impairment_cents(15_000, 10_000, 365) == 1_500
    assert impairment_cents(10_100, 10_000, 365) == 100  # floored at residual


def test_straight_line_valuation_and_schedule(seeded: Runner) -> None:
    add_pv(seeded)
    # Age 24 months, depreciable 100000 over 100 months = 1000/month.
    valuation = value(seeded)
    assert valuation["age_months"] == 24
    assert valuation["accumulated_depreciation_cents"] == 24_000
    assert valuation["impairment_cents"] == 0
    assert valuation["book_value_cents"] == 96_000
    assert valuation["book_value_usd"] == "960.00"
    schedule = ok(seeded, "valuation schedule VAL-01")["schedule"]
    assert len(schedule["months"]) == 100
    assert schedule["months"][0] == {
        "month": 1,
        "charge_cents": 1000,
        "accumulated_cents": 1000,
        "book_value_cents": 119_000,
    }
    assert schedule["months"][-1]["book_value_cents"] == 20_000  # residual
    assert schedule["total_charge_cents"] == 100_000


def test_declining_balance_and_replacement_cost(seeded: Runner) -> None:
    add_pv(seeded, installed="2025-09-15")
    # Age 4 months of a 4-month life: fully depreciated to residual.
    valuation = value(
        seeded,
        **{
            "--method": "declining_balance",
            "--cost-usd": "11",
            "--residual-usd": "1",
            "--useful-life-months": "4",
        },
    )
    assert valuation["accumulated_depreciation_cents"] == 1000
    assert valuation["book_value_cents"] == 100
    schedule = ok(seeded, "valuation schedule VAL-01")["schedule"]
    assert [m["charge_cents"] for m in schedule["months"]] == [400, 300, 200, 100]
    # Replacement-cost basis depreciates straight-line by age.
    other = value(
        seeded,
        "VAL-02",
        **{"--method": "replacement_cost", "--cost-usd": "2400", "--useful-life-months": "48"},
    )
    # Age 4, depreciable 220000 over 48: 4583.33 -> first 16 months 4584.
    assert other["accumulated_depreciation_cents"] == 4 * 4584
    assert other["book_value_cents"] == 240_000 - 4 * 4584


def test_age_caps_at_useful_life_and_month_end_anchor(seeded: Runner) -> None:
    add_pv(seeded, installed="2020-01-31")
    valuation = value(seeded, **{"--as-of": "2020-02-29", "--useful-life-months": "1"})
    assert valuation["age_months"] == 1  # clamped anniversary reached
    assert valuation["book_value_cents"] == 20_000
    old = value(seeded, "VAL-02", **{"--as-of": "2026-01-15", "--useful-life-months": "12"})
    assert old["age_months"] == 71
    assert old["accumulated_depreciation_cents"] == 100_000
    assert old["book_value_cents"] == 20_000


def test_long_open_fault_impairs_book_value(seeded: Runner) -> None:
    add_pv(seeded)
    # Fault detected 2025-10-17: exactly 90 days before 2026-01-15.
    ok(
        seeded,
        "fault add FLT-01 --asset PV-02 --detected-at 2025-10-17T00:00:00Z"
        " --severity major --description InverterFault",
    )
    valuation = value(seeded)
    assert valuation["longest_open_fault_days"] == 90
    # Pre-impairment book 96000, write-down 10% = 9600.
    assert valuation["impairment_cents"] == 9_600
    assert valuation["book_value_cents"] == 86_400
    # Resolving the fault removes the impairment on a later valuation.
    ok(seeded, "fault status FLT-01 acknowledged")
    ok(seeded, "fault status FLT-01 resolved --resolution Fixed")
    later = value(seeded, "VAL-02", **{"--as-of": "2026-02-15"})
    assert later["longest_open_fault_days"] == 0
    assert later["impairment_cents"] == 0
    assert later["book_value_cents"] == 95_000


def test_valuation_validation_and_conflicts(seeded: Runner) -> None:
    add_pv(seeded)
    value(seeded)
    # Same asset/date/method again is a conflict, not a second row.
    status, payload, _ = seeded(
        "valuation",
        "add",
        "VAL-02",
        "--asset",
        "PV-02",
        "--as-of",
        "2026-01-15",
        "--method",
        "straight_line",
        "--cost-usd",
        "1200",
        "--useful-life-months",
        "100",
    )
    assert (status, payload["error"]) == (1, "duplicate_valuation")  # type: ignore[index]
    # Duplicate code.
    status, payload, _ = seeded(
        "valuation",
        "add",
        "VAL-01",
        "--asset",
        "PV-02",
        "--as-of",
        "2026-02-15",
        "--method",
        "straight_line",
        "--cost-usd",
        "1200",
        "--useful-life-months",
        "100",
    )
    assert (status, payload["error"]) == (1, "duplicate_code")  # type: ignore[index]
    # Residual above cost, bad life, as-of before installation: exit 2.
    for over, code in (
        ({"--residual-usd": "1300"}, "residual_above_cost"),
        ({"--useful-life-months": "0"}, "non_positive_value"),
        ({"--useful-life-months": "601"}, "out_of_range"),
        ({"--cost-usd": "0"}, "non_positive_value"),
        ({"--as-of": "2024-01-14"}, "bad_period"),
    ):
        fields = {
            "--asset": "PV-02",
            "--as-of": "2026-03-15",
            "--method": "straight_line",
            "--cost-usd": "1200",
            "--useful-life-months": "100",
        }
        fields.update(over)
        argv = ["valuation", "add", "VAL-09"]
        for flag, val in fields.items():
            argv += [flag, val]
        status, payload, _ = seeded(*argv)
        assert (status, payload["error"]) == (2, code), over  # type: ignore[index]
    # Seeded PV-01 has no installed_on: conflict exit 1.
    assert err_status(
        seeded,
        "valuation add VAL-10 --asset PV-01 --as-of 2026-01-15 --method straight_line"
        " --cost-usd 100 --useful-life-months 12",
    ) == (1, "not_installed")
    assert err_status(seeded, "valuation show VAL-99") == (1, "valuation_not_found")
    assert (
        err_status(
            seeded,
            "valuation add VAL-11 --asset PV-99 --as-of 2026-01-15 --method straight_line"
            " --cost-usd 100 --useful-life-months 12",
        )[0]
        == 1
    )


def test_valuation_list_filters(seeded: Runner) -> None:
    add_pv(seeded)
    value(seeded)
    value(seeded, "VAL-02", **{"--method": "declining_balance"})
    listing = ok(seeded, "valuation list --asset PV-02")
    assert listing["count"] == 2
    filtered = ok(seeded, "valuation list --method declining_balance --site SITE-01")
    assert [row["code"] for row in filtered["valuations"]] == ["VAL-02"]
    assert ok(seeded, "valuation list --site SITE-99")["count"] == 0
    shown = ok(seeded, "valuation show VAL-01")["valuation"]
    assert shown["asset"] == "PV-02" and shown["site"] == "SITE-01"
