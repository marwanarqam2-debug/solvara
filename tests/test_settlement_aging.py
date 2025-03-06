"""Settlement aging: unsettled/disputed money by age band.

Seeding is through the CLI entry point throughout. Export is priced
at 10c/kWh and import at 20c/kWh, so a settlement seeded with N
export kWh nets exactly ``10 * N`` cents. Dispute ages are measured
from the raise date (the real UTC today), so dispute scenarios pick
``--as-of`` relative to today instead of backdating rows.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from solvara.cli import build_parser, leaf_commands
from solvara.cli_mutating import MUTATING
from tests.conftest import Runner, january_contract, january_settlement

AS_OF = date(2026, 6, 1)


def _stamp(day: date) -> str:
    return f"{day.isoformat()}T00:00:00Z"


def _today() -> date:
    return datetime.now(timezone.utc).date()


def _site(run: Runner, code: str) -> None:
    """A site with export/import tariffs valid from 2025."""
    assert (
        run("site", "add", code, "--name", code, "--kind", "solar", "--grid-limit-kw", "100")[0]
        == 0
    )
    for kind, price in (("export", "0.10"), ("import", "0.20")):
        status, _, _ = run(
            "tariff",
            "add",
            f"T-{kind[:3].upper()}-{code}",
            "--site",
            code,
            "--kind",
            kind,
            "--price-usd-per-kwh",
            price,
            "--valid-from",
            "2025-01-01T00:00:00Z",
        )
        assert status == 0, (code, kind)


def _settlement(
    run: Runner,
    *,
    site: str,
    code: str,
    period_end: date,
    export_kwh: int = 100,
    import_kwh: int = 0,
    finalize: bool = False,
    estimated: bool = False,
) -> None:
    """Seed one settlement ending ``period_end`` with exact net cents.

    Readings sit at the window start (cumulative 0) and the day
    before period end, so the single interval lands inside the
    settlement window. Net is ``10*export_kwh - 20*import_kwh``.
    """
    start = period_end - timedelta(days=31)
    for kind, kwh in (("export", export_kwh), ("import", import_kwh)):
        if not kwh:
            continue
        meter = f"M-{kind[:3].upper()}-{code}"
        assert run("meter", "add", meter, "--site", site, "--kind", kind)[0] == 0
        assert run("reading", "add", meter, "--at", _stamp(start), "--cumulative-kwh", "0")[0] == 0
        argv = (
            "reading",
            "add",
            meter,
            "--at",
            _stamp(period_end - timedelta(days=1)),
            "--cumulative-kwh",
            str(kwh),
        )
        if estimated:
            argv = (*argv, "--quality", "estimated")
        assert run(*argv)[0] == 0
    status, payload, _ = run(
        "settlement",
        "create",
        code,
        "--site",
        site,
        "--from",
        _stamp(start),
        "--to",
        _stamp(period_end),
    )
    assert status == (1 if estimated else 0), payload
    assert payload["settlement"]["net_cents"] == 10 * export_kwh - 20 * import_kwh  # type: ignore[index]
    if finalize:
        assert run("settlement", "finalize", code, actor="finance.lead")[0] == 0


def _aging(run: Runner, as_of: date = AS_OF, *extra: str) -> tuple[int, dict]:  # type: ignore[type-arg]
    status, payload, _ = run("settlement", "aging", "--as-of", as_of.isoformat(), *extra)
    return status, payload["settlement_aging"]  # type: ignore[index,return-value]


def _bands(report: dict) -> dict:  # type: ignore[type-arg]
    return {entry["band"]: entry for entry in report["buckets"]}


def test_empty_fleet(run: Runner) -> None:
    status, report = _aging(run)
    assert status == 0
    assert report["as_of"] == "2026-06-01"
    assert report["site"] is None
    assert report["disputed_threshold_days"] == 30
    assert report["item_count"] == 0
    assert report["settlement_count"] == 0
    assert report["dispute_item_count"] == 0
    assert report["total_cents"] == 0
    assert report["total_usd"] == "0.00"
    assert report["unresolved_dispute_count"] == 0
    assert report["unresolved_disputed_cents"] == 0
    assert [entry["band"] for entry in report["buckets"]] == ["0_30", "31_60", "61_90", "over_90"]
    assert all(entry["count"] == 0 and entry["total_cents"] == 0 for entry in report["buckets"])
    assert report["by_kind"] == {
        "draft": {"count": 0, "cents": 0},
        "finalized_unbilled": {"count": 0, "cents": 0},
        "dispute": {"count": 0, "cents": 0},
    }
    assert report["disputes_by_status"] == {
        "open": {"count": 0, "disputed_cents": 0},
        "under_review": {"count": 0, "disputed_cents": 0},
        "accepted": {"count": 0, "disputed_cents": 0},
    }
    assert report["by_site"] == []
    assert report["oldest_item"] is None
    assert report["over_90_count"] == 0
    assert report["disputed_beyond_threshold"] == []
    assert report["attention_required"] is False
    assert report["items"] == []


def test_bands_and_boundary_days(run: Runner) -> None:
    # One draft per boundary age, each on its own site so the
    # settlement windows cannot overlap. Amounts are distinct so a
    # mis-bucketed item changes its band total.
    seeded = [(0, 10), (30, 20), (31, 30), (60, 40), (61, 50), (90, 60), (91, 70), (120, 80)]
    for age, kwh in seeded:
        site = f"SITE-A{age}"
        _site(run, site)
        _settlement(
            run,
            site=site,
            code=f"SET-A{age}",
            period_end=AS_OF - timedelta(days=age),
            export_kwh=kwh,
        )
    status, report = _aging(run)
    assert status == 1  # nonzero money over 90 days
    bands = _bands(report)
    assert bands["0_30"] == {
        "band": "0_30",
        "count": 2,
        "settlement_count": 2,
        "dispute_count": 0,
        "settlements_cents": 300,
        "disputed_cents": 0,
        "total_cents": 300,
    }
    assert bands["31_60"]["count"] == 2 and bands["31_60"]["total_cents"] == 700
    assert bands["61_90"]["count"] == 2 and bands["61_90"]["total_cents"] == 1100
    assert bands["over_90"]["count"] == 2 and bands["over_90"]["total_cents"] == 1500
    assert report["item_count"] == 8
    assert report["total_cents"] == 3600
    assert report["total_usd"] == "36.00"
    assert report["by_kind"]["draft"] == {"count": 8, "cents": 3600}
    assert report["over_90_count"] == 2 and report["over_90_cents"] == 1500
    assert report["attention_required"] is True
    ages = {item["code"]: (item["age_days"], item["band"]) for item in report["items"]}
    assert ages["SET-A30"] == (30, "0_30")
    assert ages["SET-A31"] == (31, "31_60")
    assert ages["SET-A90"] == (90, "61_90")
    assert ages["SET-A91"] == (91, "over_90")
    # Items are oldest first; the oldest item is named in full.
    assert [item["age_days"] for item in report["items"]] == [120, 91, 90, 61, 60, 31, 30, 0]
    assert report["oldest_item"] == {
        "kind": "draft",
        "code": "SET-A120",
        "settlement": "SET-A120",
        "site": "SITE-A120",
        "age_days": 120,
        "band": "over_90",
        "amount_cents": 800,
    }
    assert len(report["by_site"]) == 8
    assert report["by_site"][0]["site"] == "SITE-A120"
    assert report["by_site"][0]["over_90_cents"] == 800


def test_day_90_is_calm_day_91_exits_1(run: Runner) -> None:
    _site(run, "SITE-01")
    _settlement(run, site="SITE-01", code="SET-EDGE", period_end=AS_OF - timedelta(days=90))
    status, report = _aging(run)
    assert status == 0
    assert _bands(report)["61_90"]["total_cents"] == 1000
    assert report["attention_required"] is False
    status, report = _aging(run, AS_OF + timedelta(days=1))
    assert status == 1
    assert _bands(report)["over_90"]["total_cents"] == 1000
    assert report["over_90_count"] == 1


def test_draft_and_finalized_unbilled_kinds(seeded: Runner) -> None:
    january_settlement(seeded, finalize=False)
    status, report = _aging(seeded, date(2026, 2, 15))
    assert status == 0
    item = report["items"][0]
    assert item["kind"] == "draft" and item["status"] == "draft"
    assert item["age_days"] == 14 and item["band"] == "0_30"
    assert item["amount_cents"] == 20000 and item["amount_usd"] == "200.00"
    assert item["partial"] is False
    assert seeded("settlement", "finalize", "SET-01", actor="finance.lead")[0] == 0
    status, report = _aging(seeded, date(2026, 2, 15))
    assert status == 0
    assert report["items"][0]["kind"] == "finalized_unbilled"
    assert report["by_kind"]["finalized_unbilled"] == {"count": 1, "cents": 20000}
    assert report["by_kind"]["draft"] == {"count": 0, "cents": 0}
    # 2026-05-03 is 91 days after the 2026-02-01 period end.
    status, report = _aging(seeded, date(2026, 5, 3))
    assert status == 1
    assert report["items"][0]["age_days"] == 91


def test_billed_settlement_moves_to_receivables_aging(seeded: Runner) -> None:
    january_settlement(seeded)
    january_contract(seeded)
    status, report = _aging(seeded, date(2027, 1, 1))
    assert status == 0
    assert report["item_count"] == 0 and report["total_cents"] == 0
    # The same money is visible exactly once: in billing aging.
    status, payload, _ = seeded("billing", "aging", "--as-of", "2026-05-15")
    assert status == 1
    assert payload["aging"]["outstanding_cents"] == 25000  # type: ignore[index]


def test_void_settlement_excluded(run: Runner) -> None:
    _site(run, "SITE-01")
    _settlement(run, site="SITE-01", code="SET-VOID", period_end=AS_OF - timedelta(days=200))
    status, report = _aging(run)
    assert status == 1 and report["item_count"] == 1
    assert run("settlement", "void", "SET-VOID", "--reason", "wrong meter")[0] == 0
    status, report = _aging(run)
    assert status == 0 and report["item_count"] == 0 and report["total_cents"] == 0


def test_site_filter_unknown_and_bad_code(run: Runner) -> None:
    _site(run, "SITE-01")
    _site(run, "SITE-02")
    _settlement(
        run, site="SITE-01", code="SET-ONE", period_end=AS_OF - timedelta(days=10), export_kwh=10
    )
    _settlement(
        run, site="SITE-02", code="SET-TWO", period_end=AS_OF - timedelta(days=100), export_kwh=20
    )
    status, report = _aging(run, AS_OF, "--site", "SITE-01")
    assert status == 0
    assert report["site"] == "SITE-01"
    assert report["item_count"] == 1 and report["total_cents"] == 100
    assert [entry["site"] for entry in report["by_site"]] == ["SITE-01"]
    status, report = _aging(run, AS_OF, "--site", "SITE-02")
    assert status == 1 and report["total_cents"] == 200
    # Unknown but well-formed site: empty report, like list filters.
    status, report = _aging(run, AS_OF, "--site", "SITE-NOPE")
    assert status == 0 and report["item_count"] == 0 and report["site"] == "SITE-NOPE"
    status, payload, _ = run("settlement", "aging", "--as-of", "2026-06-01", "--site", "bad site!")
    assert status == 2 and payload["error"] == "bad_code"  # type: ignore[index]


def test_per_site_rollup_same_site(run: Runner) -> None:
    _site(run, "SITE-01")
    _site(run, "SITE-02")
    _settlement(
        run, site="SITE-01", code="SET-OLD", period_end=AS_OF - timedelta(days=92), export_kwh=100
    )
    _settlement(
        run, site="SITE-01", code="SET-NEW", period_end=AS_OF - timedelta(days=12), export_kwh=50
    )
    _settlement(
        run, site="SITE-02", code="SET-MID", period_end=AS_OF - timedelta(days=40), export_kwh=30
    )
    status, report = _aging(run)
    assert status == 1
    by_site = {entry["site"]: entry for entry in report["by_site"]}
    assert by_site["SITE-01"]["count"] == 2
    assert by_site["SITE-01"]["settlement_count"] == 2
    assert by_site["SITE-01"]["total_cents"] == 1500
    assert by_site["SITE-01"]["over_90_count"] == 1
    assert by_site["SITE-01"]["over_90_cents"] == 1000
    assert by_site["SITE-01"]["oldest_age_days"] == 92
    assert by_site["SITE-01"]["oldest_code"] == "SET-OLD"
    assert by_site["SITE-02"]["total_cents"] == 300
    # Rollup is ordered by oldest item first.
    assert [entry["site"] for entry in report["by_site"]] == ["SITE-01", "SITE-02"]
    assert sum(entry["total_cents"] for entry in report["by_site"]) == report["total_cents"]


def test_negative_net_credit_keeps_sign(run: Runner) -> None:
    _site(run, "SITE-01")
    _site(run, "SITE-02")
    _settlement(
        run,
        site="SITE-01",
        code="SET-CREDIT",
        period_end=AS_OF - timedelta(days=100),
        export_kwh=0,
        import_kwh=100,
    )
    _settlement(
        run, site="SITE-02", code="SET-DEBIT", period_end=AS_OF - timedelta(days=100), export_kwh=50
    )
    status, report = _aging(run)
    assert status == 1  # nonzero money over 90 days, credit included
    band = _bands(report)["over_90"]
    assert band["count"] == 2
    assert band["settlements_cents"] == -1500
    assert report["total_cents"] == -1500
    assert report["total_usd"] == "-15.00"
    amounts = {item["code"]: item["amount_cents"] for item in report["items"]}
    assert amounts == {"SET-CREDIT": -2000, "SET-DEBIT": 500}


def test_zero_net_old_draft_is_not_attention(run: Runner) -> None:
    _site(run, "SITE-01")
    # No meters/readings: a zero-net draft, however old, is no money.
    _settlement(
        run, site="SITE-01", code="SET-ZERO", period_end=AS_OF - timedelta(days=200), export_kwh=0
    )
    status, report = _aging(run)
    assert status == 0
    assert report["item_count"] == 1
    assert report["over_90_count"] == 1 and report["over_90_cents"] == 0
    assert report["attention_required"] is False
    assert report["oldest_item"]["age_days"] == 200


def test_future_period_end_clamps_age(run: Runner) -> None:
    _site(run, "SITE-01")
    _settlement(run, site="SITE-01", code="SET-FUTURE", period_end=AS_OF + timedelta(days=10))
    status, report = _aging(run)
    assert status == 0
    assert report["items"][0]["age_days"] == 0
    assert report["items"][0]["band"] == "0_30"


def test_partial_draft_flagged(run: Runner) -> None:
    _site(run, "SITE-01")
    _settlement(
        run, site="SITE-01", code="SET-PART", period_end=AS_OF - timedelta(days=5), estimated=True
    )
    status, report = _aging(run)
    assert status == 0
    assert report["items"][0]["partial"] is True
    assert report["items"][0]["amount_cents"] == 1000


def test_oldest_tie_breaks_by_code(run: Runner) -> None:
    for site, code in (("SITE-01", "SET-BBB"), ("SITE-02", "SET-AAA")):
        _site(run, site)
        _settlement(run, site=site, code=code, period_end=AS_OF - timedelta(days=45))
    status, report = _aging(run)
    assert status == 0
    assert [item["code"] for item in report["items"]] == ["SET-AAA", "SET-BBB"]
    assert report["oldest_item"]["code"] == "SET-AAA"


def _billed_dispute(seeded: Runner) -> None:
    january_settlement(seeded)
    january_contract(seeded)
    argv = ("dispute", "raise", "DSP-01", "--settlement", "SET-01", "--reason", "meter-reading")
    assert seeded(*argv, "--disputed-usd", "50")[0] == 0


def test_billed_dispute_standalone_and_threshold_boundary(seeded: Runner) -> None:
    _billed_dispute(seeded)
    today = _today()
    # Age exactly at the default 30-day threshold: not beyond it.
    status, report = _aging(seeded, today + timedelta(days=30))
    assert status == 0
    assert report["settlement_count"] == 0
    assert report["dispute_item_count"] == 1
    assert report["total_cents"] == 5000
    assert report["disputed_item_cents"] == 5000
    assert report["unresolved_disputed_cents"] == 5000
    assert _bands(report)["0_30"]["disputed_cents"] == 5000
    assert _bands(report)["0_30"]["dispute_count"] == 1
    item = report["items"][0]
    assert item["kind"] == "dispute" and item["code"] == "DSP-01"
    assert item["settlement"] == "SET-01" and item["site"] == "SITE-01"
    assert item["age_days"] == 30 and item["amount_usd"] == "50.00"
    assert report["disputed_beyond_threshold_count"] == 0
    # One day past the threshold flips the exit code.
    status, report = _aging(seeded, today + timedelta(days=31))
    assert status == 1
    assert _bands(report)["31_60"]["disputed_cents"] == 5000
    assert report["disputed_beyond_threshold_count"] == 1
    assert report["disputed_beyond_threshold_cents"] == 5000
    assert report["disputed_beyond_threshold"] == ["DSP-01"]
    assert report["attention_required"] is True
    # A wider threshold makes the same age calm again.
    status, report = _aging(seeded, today + timedelta(days=31), "--disputed-threshold-days", "60")
    assert status == 0 and report["disputed_threshold_days"] == 60
    # A zero threshold flags any dispute older than the raise day.
    status, _ = _aging(seeded, today, "--disputed-threshold-days", "0")
    assert status == 0
    status, _ = _aging(seeded, today + timedelta(days=1), "--disputed-threshold-days", "0")
    assert status == 1


def test_dispute_before_raise_date_clamps(seeded: Runner) -> None:
    _billed_dispute(seeded)
    status, report = _aging(seeded, _today() - timedelta(days=5))
    assert status == 0
    assert report["items"][0]["age_days"] == 0
    assert report["disputed_beyond_threshold_count"] == 0


def test_unbilled_dispute_annotates_without_double_count(seeded: Runner) -> None:
    january_settlement(seeded)  # finalized, not billed
    argv = ("dispute", "raise", "DSP-01", "--settlement", "SET-01", "--reason", "meter-reading")
    assert seeded(*argv, "--disputed-usd", "50")[0] == 0
    status, report = _aging(seeded, _today())
    # The settlement itself is over 90 days old, so exit 1 -- but
    # the dispute, raised today, is not beyond its threshold.
    assert status == 1
    assert report["item_count"] == 1
    assert report["dispute_item_count"] == 0
    assert report["total_cents"] == 20000  # not 20000 + 5000
    assert report["disputed_item_cents"] == 0
    assert report["unresolved_dispute_count"] == 1
    assert report["unresolved_disputed_cents"] == 5000
    assert report["unresolved_disputed_usd"] == "50.00"
    assert report["by_kind"]["dispute"] == {"count": 0, "cents": 0}
    assert report["disputes_by_status"]["open"] == {"count": 1, "disputed_cents": 5000}
    item = report["items"][0]
    assert item["kind"] == "finalized_unbilled"
    assert item["disputed_cents"] == 5000
    assert item["disputes"] == ["DSP-01"]
    assert report["disputed_beyond_threshold_count"] == 0


def test_dispute_status_lifecycle(seeded: Runner) -> None:
    _billed_dispute(seeded)
    as_of = _today() + timedelta(days=10)
    _, report = _aging(seeded, as_of)
    assert report["disputes_by_status"]["open"]["count"] == 1
    assert seeded("dispute", "review", "DSP-01", actor="finance.lead")[0] == 0
    _, report = _aging(seeded, as_of)
    assert report["disputes_by_status"]["under_review"] == {"count": 1, "disputed_cents": 5000}
    assert report["unresolved_disputed_cents"] == 5000
    assert seeded("dispute", "accept", "DSP-01", "--resolution", "reading-was-estimated")[0] == 0
    _, report = _aging(seeded, as_of)
    assert report["disputes_by_status"]["accepted"] == {"count": 1, "disputed_cents": 5000}
    assert report["dispute_item_count"] == 1
    assert seeded("dispute", "resolve", "DSP-01", "--adjustment-usd", "30")[0] == 0
    status, report = _aging(seeded, as_of)
    assert status == 0
    assert report["item_count"] == 0 and report["unresolved_dispute_count"] == 0
    # A rejected dispute leaves the report before resolution too.
    argv = ("dispute", "raise", "DSP-02", "--settlement", "SET-01", "--reason", "again")
    assert seeded(*argv, "--disputed-usd", "10")[0] == 0
    assert seeded("dispute", "review", "DSP-02", actor="finance.lead")[0] == 0
    assert seeded("dispute", "reject", "DSP-02", "--resolution", "reading-was-right")[0] == 0
    status, report = _aging(seeded, as_of)
    assert status == 0
    assert report["item_count"] == 0 and report["unresolved_disputed_cents"] == 0


def test_dispute_on_void_settlement_excluded(seeded: Runner) -> None:
    january_settlement(seeded)
    argv = ("dispute", "raise", "DSP-01", "--settlement", "SET-01", "--reason", "meter-reading")
    assert seeded(*argv, "--disputed-usd", "50")[0] == 0
    assert seeded("settlement", "void", "SET-01", "--reason", "superseded")[0] == 0
    status, report = _aging(seeded, _today() + timedelta(days=100))
    assert status == 0
    assert report["item_count"] == 0
    assert report["unresolved_dispute_count"] == 0


def test_multiple_embedded_disputes_beyond_threshold(run: Runner) -> None:
    today = _today()
    for site, code, dispute, usd in (
        ("SITE-01", "SET-ONE", "DSP-01", "30"),
        ("SITE-02", "SET-TWO", "DSP-02", "70"),
    ):
        _site(run, site)
        _settlement(
            run,
            site=site,
            code=code,
            period_end=today - timedelta(days=10),
            export_kwh=1000,
            finalize=True,
        )
        argv = ("dispute", "raise", dispute, "--settlement", code, "--reason", "check")
        assert run(*argv, "--disputed-usd", usd)[0] == 0
    status, report = _aging(run, today + timedelta(days=31))
    assert status == 1
    assert report["disputed_beyond_threshold"] == ["DSP-01", "DSP-02"]
    assert report["disputed_beyond_threshold_count"] == 2
    assert report["disputed_beyond_threshold_cents"] == 10000
    assert report["unresolved_disputed_cents"] == 10000
    # Settlement money counted once: 2 x 10000 cents, disputes inside.
    assert report["total_cents"] == 20000
    assert report["dispute_item_count"] == 0
    assert _bands(report)["31_60"]["count"] == 2  # settlements aged 41 days
    by_site = {entry["site"]: entry for entry in report["by_site"]}
    assert by_site["SITE-01"]["total_cents"] == 10000
    assert by_site["SITE-02"]["total_cents"] == 10000


def test_bad_inputs_refused(seeded: Runner) -> None:
    for bad in ("2026-13-01", "not-a-date", "2026/06/01", ""):
        status, payload, _ = seeded("settlement", "aging", "--as-of", bad)
        assert status == 2, bad
        assert payload["error"] == "bad_date"  # type: ignore[index]
    status, payload, _ = seeded(
        "settlement", "aging", "--as-of", "2026-06-01", "--disputed-threshold-days=-1"
    )
    assert status == 2 and payload["error"] == "negative_value"  # type: ignore[index]
    with pytest.raises(SystemExit):
        seeded("settlement", "aging")  # --as-of is required
    with pytest.raises(SystemExit):
        seeded("settlement", "aging", "--as-of", "2026-06-01", "--disputed-threshold-days", "soon")


def test_text_output(seeded: Runner) -> None:
    _billed_dispute(seeded)
    as_of = (_today() + timedelta(days=100)).isoformat()
    status, _, text = seeded("settlement", "aging", "--as-of", as_of, as_json=False)
    assert status == 1
    assert "settlement aging as of" in text
    assert "5000 cents" in text
    assert "over_90" in text
    assert "SITE-01" in text
    assert "oldest dispute DSP-01 at SITE-01: 100 days, 5000 cents" in text
    assert "disputed beyond 30 days: 1 disputes, 5000 cents (DSP-01)" in text


def test_json_shape_keys(seeded: Runner) -> None:
    january_settlement(seeded, finalize=False)
    _, report = _aging(seeded, date(2026, 2, 15))
    assert set(report) == {
        "as_of",
        "site",
        "disputed_threshold_days",
        "item_count",
        "settlement_count",
        "dispute_item_count",
        "settlements_cents",
        "disputed_item_cents",
        "total_cents",
        "total_usd",
        "unresolved_dispute_count",
        "unresolved_disputed_cents",
        "unresolved_disputed_usd",
        "buckets",
        "by_kind",
        "disputes_by_status",
        "by_site",
        "oldest_item",
        "over_90_count",
        "over_90_cents",
        "disputed_beyond_threshold_count",
        "disputed_beyond_threshold_cents",
        "disputed_beyond_threshold",
        "attention_required",
        "items",
    }
    assert set(report["items"][0]) >= {"kind", "code", "site", "age_days", "band", "amount_cents"}


def test_report_is_read_only(seeded: Runner) -> None:
    _billed_dispute(seeded)
    as_of = _today() + timedelta(days=100)
    first_status, first = _aging(seeded, as_of)
    second_status, second = _aging(seeded, as_of)
    assert first_status == second_status == 1
    assert first == second
    status, payload, _ = seeded("settlement", "show", "SET-01")
    assert status == 0 and payload["settlement"]["status"] == "finalized"  # type: ignore[index]
    status, payload, _ = seeded("dispute", "summary")
    assert status == 0 and payload["summary"]["open_disputed_cents"] == 5000  # type: ignore[index]


def test_leaf_is_classified_read_only() -> None:
    leaves = leaf_commands(build_parser())
    assert "settlement aging" in leaves
    assert "settlement aging" not in MUTATING


def test_open_billing_period_does_not_bill(seeded: Runner) -> None:
    january_settlement(seeded)
    # Contract + generated (still open) period containing SET-01:
    # nothing has been invoiced, so the money is still unbilled.
    argv = (
        "contract",
        "add",
        "CON-01",
        "--site",
        "SITE-01",
        "--counterparty",
        "Grid Buyer",
        "--kind",
        "ppa",
        "--starts-on",
        "2026-01-01",
        "--ends-on",
        "2026-04-01",
        "--fixed-fee-usd",
        "50",
    )
    assert seeded(*argv)[0] == 0
    assert seeded("contract", "status", "CON-01", "active")[0] == 0
    assert seeded("billing", "generate", "CON-01")[0] == 0
    status, report = _aging(seeded, date(2026, 2, 15))
    assert status == 0
    assert report["items"][0]["kind"] == "finalized_unbilled"
    assert report["total_cents"] == 20000
    # Invoicing moves it out; paying in full keeps it out, and a
    # dispute raised afterwards still stands alone.
    assert seeded("billing", "invoice", "CON-01-260101")[0] == 0
    assert seeded("billing", "pay", "CON-01-260101", "--amount-usd", "250")[0] == 0
    argv = ("dispute", "raise", "DSP-01", "--settlement", "SET-01", "--reason", "late-check")
    assert seeded(*argv, "--disputed-usd", "25")[0] == 0
    status, report = _aging(seeded, _today() + timedelta(days=10))
    assert status == 0
    assert report["settlement_count"] == 0
    assert report["dispute_item_count"] == 1
    assert report["total_cents"] == 2500


def test_partially_overlapping_billing_period_does_not_bill(run: Runner) -> None:
    # Settlement Jan 15 - Feb 15 is not contained in a monthly
    # billing period, so invoicing February cannot pick it up and
    # it remains finalized-but-unbilled in this report.
    _site(run, "SITE-01")
    _settlement(
        run,
        site="SITE-01",
        code="SET-SPAN",
        period_end=date(2026, 2, 15),
        export_kwh=100,
        finalize=True,
    )
    argv = (
        "contract",
        "add",
        "CON-01",
        "--site",
        "SITE-01",
        "--counterparty",
        "Grid Buyer",
        "--kind",
        "ppa",
        "--starts-on",
        "2026-01-01",
        "--ends-on",
        "2026-04-01",
        "--fixed-fee-usd",
        "50",
    )
    assert run(*argv)[0] == 0
    assert run("contract", "status", "CON-01", "active")[0] == 0
    assert run("billing", "generate", "CON-01")[0] == 0
    assert run("billing", "invoice", "CON-01-260201", "--accept-partial")[0] == 0
    status, report = _aging(run, date(2026, 3, 1))
    assert status == 0
    assert report["item_count"] == 1
    assert report["items"][0]["kind"] == "finalized_unbilled"
    assert report["items"][0]["age_days"] == 14
    assert report["total_cents"] == 1000


def test_accepted_plus_new_dispute_both_unresolved(seeded: Runner) -> None:
    january_settlement(seeded)  # finalized, unbilled
    argv = ("dispute", "raise", "DSP-01", "--settlement", "SET-01", "--reason", "first")
    assert seeded(*argv, "--disputed-usd", "40")[0] == 0
    assert seeded("dispute", "review", "DSP-01", actor="finance.lead")[0] == 0
    assert seeded("dispute", "accept", "DSP-01", "--resolution", "agreed")[0] == 0
    # An accepted dispute no longer blocks a fresh one; both are
    # unresolved exposure annotating the same settlement item.
    argv = ("dispute", "raise", "DSP-02", "--settlement", "SET-01", "--reason", "second")
    assert seeded(*argv, "--disputed-usd", "15")[0] == 0
    status, report = _aging(seeded, _today() + timedelta(days=45))
    assert status == 1
    assert report["item_count"] == 1
    assert report["total_cents"] == 20000
    assert report["unresolved_dispute_count"] == 2
    assert report["unresolved_disputed_cents"] == 5500
    assert report["disputes_by_status"]["accepted"] == {"count": 1, "disputed_cents": 4000}
    assert report["disputes_by_status"]["open"] == {"count": 1, "disputed_cents": 1500}
    assert report["items"][0]["disputed_cents"] == 5500
    assert report["items"][0]["disputes"] == ["DSP-01", "DSP-02"]
    assert report["disputed_beyond_threshold"] == ["DSP-01", "DSP-02"]


def test_site_filter_applies_to_disputes(run: Runner) -> None:
    today = _today()
    for site, code, dispute in (("SITE-01", "SET-ONE", "DSP-01"), ("SITE-02", "SET-TWO", "DSP-02")):
        _site(run, site)
        _settlement(
            run,
            site=site,
            code=code,
            period_end=today - timedelta(days=5),
            export_kwh=1000,
            finalize=True,
        )
        argv = ("dispute", "raise", dispute, "--settlement", code, "--reason", "check")
        assert run(*argv, "--disputed-usd", "10")[0] == 0
    status, report = _aging(run, today + timedelta(days=40), "--site", "SITE-02")
    assert status == 1
    assert report["item_count"] == 1
    assert report["unresolved_dispute_count"] == 1
    assert report["disputed_beyond_threshold"] == ["DSP-02"]
    assert [entry["site"] for entry in report["by_site"]] == ["SITE-02"]


def test_mixed_export_import_exact_cents(run: Runner) -> None:
    _site(run, "SITE-01")
    _settlement(
        run,
        site="SITE-01",
        code="SET-MIX",
        period_end=AS_OF - timedelta(days=45),
        export_kwh=333,
        import_kwh=111,
    )
    status, report = _aging(run)
    assert status == 0
    # 333*10 - 111*20 = 3330 - 2220 = 1110 exact cents.
    assert report["total_cents"] == 1110
    assert _bands(report)["31_60"]["settlements_cents"] == 1110
    assert report["items"][0]["amount_usd"] == "11.10"


def test_bucket_site_and_item_sums_agree(run: Runner) -> None:
    ages = [3, 17, 29, 44, 58, 73, 89, 95, 130, 200]
    for index, age in enumerate(ages):
        site = f"SITE-{index:02d}"
        _site(run, site)
        _settlement(
            run,
            site=site,
            code=f"SET-{index:02d}",
            period_end=AS_OF - timedelta(days=age),
            export_kwh=10 * (index + 1),
            finalize=index % 3 == 0,
        )
    status, report = _aging(run)
    assert status == 1
    assert report["item_count"] == len(ages)
    assert sum(entry["total_cents"] for entry in report["buckets"]) == report["total_cents"]
    assert sum(entry["count"] for entry in report["buckets"]) == report["item_count"]
    assert sum(entry["total_cents"] for entry in report["by_site"]) == report["total_cents"]
    assert sum(item["amount_cents"] for item in report["items"]) == report["total_cents"]
    assert sum(entry["cents"] for entry in report["by_kind"].values()) == report["total_cents"]
    assert report["total_cents"] == sum(100 * (i + 1) for i in range(len(ages)))
    assert report["by_kind"]["finalized_unbilled"]["count"] == 4
    assert report["by_kind"]["draft"]["count"] == 6
    assert report["oldest_item"]["age_days"] == 200


def test_as_of_exactly_period_end(run: Runner) -> None:
    _site(run, "SITE-01")
    _settlement(run, site="SITE-01", code="SET-TODAY", period_end=AS_OF)
    status, report = _aging(run)
    assert status == 0
    assert report["items"][0]["age_days"] == 0
    assert report["items"][0]["band"] == "0_30"
    assert report["oldest_item"]["code"] == "SET-TODAY"


def test_partial_finalized_unbilled(run: Runner) -> None:
    _site(run, "SITE-01")
    _settlement(
        run,
        site="SITE-01",
        code="SET-PART",
        period_end=AS_OF - timedelta(days=20),
        estimated=True,
    )
    assert (
        run("settlement", "finalize", "SET-PART", "--accept-partial", actor="finance.lead")[0] == 0
    )
    status, report = _aging(run)
    assert status == 0
    item = report["items"][0]
    assert item["kind"] == "finalized_unbilled"
    assert item["partial"] is True
    assert item["age_days"] == 20


def test_accepted_dispute_beyond_threshold(seeded: Runner) -> None:
    _billed_dispute(seeded)
    assert seeded("dispute", "review", "DSP-01", actor="finance.lead")[0] == 0
    assert seeded("dispute", "accept", "DSP-01", "--resolution", "agreed")[0] == 0
    # dispute summary counts only open/under_review as open; aging
    # keeps accepted-but-unresolved money visible until resolved.
    status, payload, _ = seeded("dispute", "summary")
    assert status == 0 and payload["summary"]["open_disputed_cents"] == 0  # type: ignore[index]
    status, report = _aging(seeded, _today() + timedelta(days=31))
    assert status == 1
    assert report["unresolved_disputed_cents"] == 5000
    assert report["disputes_by_status"]["accepted"]["count"] == 1
    assert report["disputed_beyond_threshold"] == ["DSP-01"]
    assert report["items"][0]["status"] == "accepted"


def test_text_output_lists_items_oldest_first(run: Runner) -> None:
    _site(run, "SITE-01")
    _site(run, "SITE-02")
    _settlement(run, site="SITE-01", code="SET-YOUNG", period_end=AS_OF - timedelta(days=5))
    _settlement(run, site="SITE-02", code="SET-OLD", period_end=AS_OF - timedelta(days=100))
    status, _, text = run("settlement", "aging", "--as-of", AS_OF.isoformat(), as_json=False)
    assert status == 1
    assert text.index("SET-OLD") < text.index("SET-YOUNG")
    assert "oldest draft SET-OLD at SITE-02: 100 days, 1000 cents" in text


def test_custom_threshold_echoed_when_empty(run: Runner) -> None:
    status, report = _aging(run, AS_OF, "--site", "SITE-01", "--disputed-threshold-days", "7")
    assert status == 0
    assert report["site"] == "SITE-01"
    assert report["disputed_threshold_days"] == 7
    assert report["item_count"] == 0
