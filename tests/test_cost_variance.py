"""Estimated-versus-actual cost variance report (``cost variance``).

The report deepens ``cost report`` (period totals, actuals only in
the splits) and ``budget variance`` (allocations versus actuals):
estimated and actual money side by side by kind, contractor and
site, work-order overruns ranked, and exit 1 when variance breaches
a threshold -- including a group breach masked by an underrun
elsewhere, and spend with no estimate at all.

Most tests share one register built through the CLI (the report is
read-only, so sharing is safe): a hand-designed February dataset
plus a generated April/May dataset. An oracle recomputes the whole
payload from the entry tables, so window/site/threshold/top sweeps
assert full-payload equality, while focused tests pin literal
values, exit codes, error codes and text rendering. Mutation flows
(actualize/approve/void changing the report) use fresh seeded
registers.
"""

from __future__ import annotations

import contextlib
import io
import json
import random
from collections.abc import Iterator
from pathlib import Path

import pytest

from solvara.cli import main
from solvara.store import Store
from tests.conftest import Runner, err_status, ok

KINDS = ("labour", "parts", "equipment", "travel", "other")

# (work_order, site, kind, contractor, status, cents, incurred_on)
Entry = tuple[str, str, str, str | None, str, int, str]

WORKS = {
    "WO-01": ("PV-01", "SITE-01"),
    "WO-02": ("BAT-01", "SITE-01"),
    "WO-03": ("PV-02", "SITE-02"),
    "WO-04": ("WTG-01", "SITE-02"),
    "WO-05": ("PV-03", "SITE-03"),
    "WO-06": ("BAT-02", "SITE-03"),
}

# Hand-designed February dataset. Deliberate shapes:
# - WO-01 labour overruns 20% (CON-01), parts underruns;
# - WO-02 equipment overruns while its labour underruns (masked);
# - WO-03 has unestimated parts spend; WO-04 mostly estimate-only;
# - WO-05 mixes approved/unapproved and a voided overrun;
# - WO-06 is internal-only; January/March rows sit outside February.
ENTRIES: list[Entry] = [
    ("WO-01", "SITE-01", "labour", "CON-01", "estimated", 50_000, "2026-02-01"),
    ("WO-01", "SITE-01", "labour", "CON-01", "actual", 60_000, "2026-02-10"),
    ("WO-01", "SITE-01", "parts", "CON-01", "estimated", 20_000, "2026-02-02"),
    ("WO-01", "SITE-01", "parts", None, "actual", 15_000, "2026-02-11"),
    ("WO-01", "SITE-01", "travel", "CON-02", "estimated", 10_000, "2026-02-03"),
    ("WO-01", "SITE-01", "travel", "CON-02", "approved", 11_000, "2026-02-12"),
    ("WO-02", "SITE-01", "equipment", "CON-02", "estimated", 40_000, "2026-02-04"),
    ("WO-02", "SITE-01", "equipment", "CON-02", "actual", 52_000, "2026-02-14"),
    ("WO-02", "SITE-01", "labour", None, "estimated", 30_000, "2026-02-04"),
    ("WO-02", "SITE-01", "labour", None, "actual", 18_000, "2026-02-15"),
    ("WO-03", "SITE-02", "parts", "CON-03", "actual", 25_000, "2026-02-16"),
    ("WO-03", "SITE-02", "labour", "CON-03", "estimated", 10_000, "2026-02-05"),
    ("WO-03", "SITE-02", "labour", "CON-03", "actual", 10_000, "2026-02-17"),
    ("WO-04", "SITE-02", "equipment", "CON-01", "estimated", 80_000, "2026-02-06"),
    ("WO-04", "SITE-02", "other", None, "estimated", 5_000, "2026-02-06"),
    ("WO-05", "SITE-03", "labour", "CON-03", "estimated", 60_000, "2026-02-07"),
    ("WO-05", "SITE-03", "labour", "CON-03", "approved", 45_000, "2026-02-18"),
    ("WO-05", "SITE-03", "labour", "CON-03", "actual", 21_000, "2026-02-19"),
    ("WO-05", "SITE-03", "parts", "CON-03", "estimated", 12_000, "2026-02-08"),
    ("WO-05", "SITE-03", "parts", "CON-03", "void", 99_000, "2026-02-20"),
    ("WO-05", "SITE-03", "travel", None, "void", 7_500, "2026-02-20"),
    ("WO-06", "SITE-03", "other", None, "estimated", 8_000, "2026-02-09"),
    ("WO-06", "SITE-03", "other", None, "actual", 8_800, "2026-02-21"),
    ("WO-06", "SITE-03", "equipment", None, "estimated", 15_000, "2026-02-09"),
    ("WO-06", "SITE-03", "equipment", None, "approved", 13_500, "2026-02-22"),
    # Outside February: one day before, one day after, and March.
    ("WO-01", "SITE-01", "labour", "CON-01", "estimated", 70_000, "2026-01-31"),
    ("WO-01", "SITE-01", "labour", "CON-01", "actual", 70_000, "2026-01-31"),
    ("WO-03", "SITE-02", "parts", "CON-03", "estimated", 30_000, "2026-03-01"),
    ("WO-03", "SITE-02", "parts", "CON-03", "actual", 45_000, "2026-03-01"),
    ("WO-05", "SITE-03", "other", "CON-03", "actual", 3_333, "2026-03-15"),
    # Boundary and rounding rows inside February.
    ("WO-02", "SITE-01", "other", "CON-02", "estimated", 333, "2026-02-28"),
    ("WO-02", "SITE-01", "other", "CON-02", "actual", 444, "2026-02-28"),
    ("WO-04", "SITE-02", "travel", "CON-01", "estimated", 1001, "2026-02-01"),
    ("WO-04", "SITE-02", "travel", "CON-01", "actual", 999, "2026-02-28"),
    ("WO-06", "SITE-03", "parts", None, "estimated", 0, "2026-02-23"),
    ("WO-06", "SITE-03", "parts", None, "actual", 1, "2026-02-23"),
]


def _generated() -> list[Entry]:
    """Deterministic April/May entries across every dimension."""
    rng = random.Random(20260214)
    works = sorted(WORKS)
    entries: list[Entry] = []
    for _ in range(72):
        work = rng.choice(works)
        month = rng.choice((4, 4, 5))
        day = rng.randint(1, 28)
        cents = rng.randint(0, 900) * 100 + rng.choice((0, 1, 25, 50, 75, 99))
        status = rng.choice(("estimated", "estimated", "actual", "actual", "approved", "void"))
        entries.append(
            (
                work,
                WORKS[work][1],
                rng.choice(KINDS),
                rng.choice((None, "CON-01", "CON-02", "CON-03")),
                status,
                cents,
                f"2026-{month:02d}-{day:02d}",
            )
        )
    return entries


GENERATED = _generated()
ALL_ENTRIES = ENTRIES + GENERATED


def _ratio_bp(numerator: int, denominator: int) -> int | None:
    if denominator == 0:
        return None
    quotient, remainder = divmod(abs(numerator) * 10_000, denominator)
    if remainder * 2 >= denominator:
        quotient += 1
    return quotient if numerator >= 0 else -quotient


def _bucket() -> dict[str, int]:
    return {
        "estimated_cents": 0,
        "actual_cents": 0,
        "approved_cents": 0,
        "estimated_entries": 0,
        "actual_entries": 0,
        "approved_entries": 0,
    }


def _add(bucket: dict[str, int], status: str, cents: int) -> None:
    if status == "estimated":
        bucket["estimated_cents"] += cents
        bucket["estimated_entries"] += 1
    else:
        bucket["actual_cents"] += cents
        bucket["actual_entries"] += 1
        if status == "approved":
            bucket["approved_cents"] += cents
            bucket["approved_entries"] += 1


def _breaches(bucket: dict[str, int], threshold_bp: int) -> bool:
    variance = bucket["actual_cents"] - bucket["estimated_cents"]
    if variance <= 0:
        return False
    if bucket["estimated_cents"] == 0:
        return True
    bp = _ratio_bp(variance, bucket["estimated_cents"])
    return bp is not None and bp > threshold_bp


def _present(
    key_name: str,
    key: str | None,
    bucket: dict[str, int],
    totals: dict[str, int],
    threshold_bp: int,
) -> dict:  # type: ignore[type-arg]
    variance = bucket["actual_cents"] - bucket["estimated_cents"]
    return {
        key_name: key,
        **bucket,
        "unapproved_cents": bucket["actual_cents"] - bucket["approved_cents"],
        "variance_cents": variance,
        "variance_bp": _ratio_bp(variance, bucket["estimated_cents"]),
        "estimated_share_bp": _ratio_bp(bucket["estimated_cents"], totals["estimated_cents"]),
        "actual_share_bp": _ratio_bp(bucket["actual_cents"], totals["actual_cents"]),
        "approved_share_bp": _ratio_bp(bucket["approved_cents"], bucket["actual_cents"]),
        "over_threshold": _breaches(bucket, threshold_bp),
    }


def oracle(
    from_on: str,
    to_on: str,
    site: str | None = None,
    threshold_bp: int = 1000,
    top: int = 5,
) -> dict:  # type: ignore[type-arg]
    """Recompute the expected payload from the entry tables."""
    rows = [
        entry
        for entry in ALL_ENTRIES
        if from_on <= entry[6] <= to_on and (site is None or entry[1] == site)
    ]
    totals = _bucket()
    by_kind: dict[str | None, dict[str, int]] = {kind: _bucket() for kind in KINDS}
    by_contractor: dict[str | None, dict[str, int]] = {}
    by_site: dict[str | None, dict[str, int]] = {}
    by_work: dict[str, tuple[str, dict[str, int]]] = {}
    void_cents = void_entries = 0
    for work, entry_site, kind, contractor, status, cents, _day in rows:
        if status == "void":
            void_cents += cents
            void_entries += 1
            continue
        _add(totals, status, cents)
        _add(by_kind[kind], status, cents)
        _add(by_contractor.setdefault(contractor, _bucket()), status, cents)
        _add(by_site.setdefault(entry_site, _bucket()), status, cents)
        _add(by_work.setdefault(work, (entry_site, _bucket()))[1], status, cents)

    def groups(key_name: str, grouped: dict[str | None, dict[str, int]]) -> list[dict]:  # type: ignore[type-arg]
        presented = [
            _present(key_name, key, bucket, totals, threshold_bp) for key, bucket in grouped.items()
        ]
        return sorted(
            presented,
            key=lambda item: (
                -item["variance_cents"],
                item[key_name] is None,
                item[key_name] or "",
            ),
        )

    kind_rows = [_present("kind", kind, by_kind[kind], totals, threshold_bp) for kind in KINDS]
    contractor_rows = groups("contractor", by_contractor)
    site_rows = groups("site", by_site)
    breaches = [
        {
            "dimension": dimension,
            "key": item[key_name] if item[key_name] is not None else "internal",
            "estimated_cents": item["estimated_cents"],
            "actual_cents": item["actual_cents"],
            "variance_cents": item["variance_cents"],
            "variance_bp": item["variance_bp"],
        }
        for dimension, key_name, group in (
            ("kind", "kind", kind_rows),
            ("contractor", "contractor", contractor_rows),
            ("site", "site", site_rows),
        )
        for item in group
        if item["over_threshold"]
    ]
    breaches.sort(key=lambda b: (-b["variance_cents"], b["dimension"], b["key"]))
    work_rows = [
        {**_present("work_order", code, bucket, totals, threshold_bp), "site": work_site}
        for code, (work_site, bucket) in by_work.items()
    ]
    overruns = sorted(
        (item for item in work_rows if item["variance_cents"] > 0),
        key=lambda item: (-item["variance_cents"], item["work_order"]),
    )
    variance = totals["actual_cents"] - totals["estimated_cents"]
    overall = _breaches(totals, threshold_bp)
    internal = by_contractor.get(None, _bucket())
    return {
        "from": from_on,
        "to": to_on,
        "site": site,
        "threshold_bp": threshold_bp,
        "top": top,
        "entries": totals["estimated_entries"] + totals["actual_entries"],
        "void_entries": void_entries,
        "void_cents": void_cents,
        **totals,
        "unapproved_cents": totals["actual_cents"] - totals["approved_cents"],
        "variance_cents": variance,
        "variance_bp": _ratio_bp(variance, totals["estimated_cents"]),
        "approved_share_bp": _ratio_bp(totals["approved_cents"], totals["actual_cents"]),
        "internal_estimated_cents": internal["estimated_cents"],
        "internal_actual_cents": internal["actual_cents"],
        "work_orders": len(work_rows),
        "overrun_work_orders": len(overruns),
        "underrun_work_orders": sum(1 for i in work_rows if i["variance_cents"] < 0),
        "on_estimate_work_orders": sum(1 for i in work_rows if i["variance_cents"] == 0),
        "unestimated_work_orders": sum(
            1 for i in work_rows if i["estimated_cents"] == 0 and i["actual_cents"] > 0
        ),
        "estimate_only_work_orders": sum(
            1 for i in work_rows if i["estimated_cents"] > 0 and i["actual_cents"] == 0
        ),
        "overall_over_threshold": overall,
        "over_threshold": overall or bool(breaches),
        "breach_count": len(breaches),
        "breaches": breaches,
        "by_kind": kind_rows,
        "by_contractor": contractor_rows,
        "by_site": site_rows,
        "top_overruns": overruns[:top],
    }


class Shared:
    """One CLI-built register; variance calls against it are reads."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    def __call__(
        self, *argv: str, actor: str = "ops.lead", as_json: bool = True
    ) -> tuple[int, object, str]:
        args = ["--db", str(self.db_path), "--actor", actor]
        if as_json:
            args.append("--json")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = main([*args, *argv])
        text = out.getvalue() if status == 0 or out.getvalue() else err.getvalue()
        payload: object = json.loads(text) if as_json and text.strip() else None
        return status, payload, out.getvalue() + err.getvalue()

    def must(self, *argv: str, actor: str = "ops.lead") -> dict:  # type: ignore[type-arg]
        status, payload, text = self(*argv, actor=actor)
        assert status == 0, (argv, text)
        return payload  # type: ignore[return-value]


def _usd(cents: int) -> str:
    return f"{cents // 100}.{cents % 100:02d}"


def _add_entry(shared: Shared, code: str, entry: Entry) -> None:
    work, _site, kind, contractor, status, cents, day = entry
    argv = [
        "cost",
        "add",
        code,
        "--work-order",
        work,
        "--kind",
        kind,
        "--description",
        "VarianceRow",
        "--quantity",
        "1",
        "--unit-rate-usd",
        _usd(cents),
        "--incurred-on",
        day,
    ]
    if contractor:
        argv += ["--contractor", contractor]
    if status in ("actual", "approved", "void"):
        argv += ["--status", "actual"]
    shared.must(*argv)
    if status == "approved":
        shared.must("cost", "approve", code, actor="finance.lead")
    elif status == "void":
        shared.must("cost", "void", code)


@pytest.fixture(scope="module")
def shared(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Shared]:
    register = Shared(tmp_path_factory.mktemp("cost-variance") / "fleet.db")
    for code, kind in (("SITE-01", "hybrid"), ("SITE-02", "hybrid"), ("SITE-03", "hybrid")):
        register.must(
            "site", "add", code, "--name", code, "--kind", kind, "--grid-limit-kw", "1000"
        )
    assets = (
        ("PV-01", "SITE-01", "solar_array"),
        ("BAT-01", "SITE-01", "battery"),
        ("PV-02", "SITE-02", "solar_array"),
        ("WTG-01", "SITE-02", "wind_turbine"),
        ("PV-03", "SITE-03", "solar_array"),
        ("BAT-02", "SITE-03", "battery"),
    )
    for code, site, kind in assets:
        argv = [
            "asset",
            "add",
            code,
            "--site",
            site,
            "--kind",
            kind,
            "--name",
            code,
            "--rated-kw",
            "500",
        ]
        if kind == "battery":
            argv += ["--capacity-kwh", "1000"]
        register.must(*argv)
    for code, (asset, _site) in WORKS.items():
        register.must("work", "add", code, "--asset", asset, "--title", f"Job{code}")
    for code in ("CON-01", "CON-02", "CON-03"):
        register.must("contractor", "add", code, "--name", code, "--kind", "om_provider")
    for index, entry in enumerate(ALL_ENTRIES, start=1):
        _add_entry(register, f"CST-{index:03d}", entry)
    yield register


def variance(
    shared: Shared,
    from_on: str = "2026-02-01",
    to_on: str = "2026-02-28",
    *,
    site: str | None = None,
    threshold: str | None = None,
    top: int | None = None,
) -> tuple[int, dict, str]:  # type: ignore[type-arg]
    argv = ["cost", "variance", "--from", from_on, "--to", to_on]
    if site:
        argv += ["--site", site]
    if threshold is not None:
        argv += ["--threshold-percent", threshold]
    if top is not None:
        argv += ["--top", str(top)]
    status, payload, text = shared(*argv)
    assert isinstance(payload, dict), text
    return status, payload["variance"], text


def feb(shared: Shared, **kwargs: object) -> tuple[int, dict]:  # type: ignore[type-arg]
    status, report, _text = variance(shared, **kwargs)  # type: ignore[arg-type]
    return status, report


def row(report: dict, group: str, key_name: str, key: object) -> dict:  # type: ignore[type-arg]
    matches = [item for item in report[group] if item[key_name] == key]
    assert len(matches) == 1, (group, key, report[group])
    return matches[0]


def test_february_fleet_totals_and_masked_breach_exit(shared: Shared) -> None:
    status, report = feb(shared)
    # Overall under estimate, yet groups breach: exit 1 (masked).
    assert status == 1
    assert report["from"] == "2026-02-01"
    assert report["to"] == "2026-02-28"
    assert report["site"] is None
    assert report["threshold_bp"] == 1000
    assert report["top"] == 5
    assert report["entries"] == 29
    assert report["estimated_entries"] == 15
    assert report["actual_entries"] == 14
    assert report["approved_entries"] == 3
    assert report["void_entries"] == 2
    assert report["void_cents"] == 106_500
    assert report["estimated_cents"] == 341_334
    assert report["actual_cents"] == 280_744
    assert report["approved_cents"] == 69_500
    assert report["unapproved_cents"] == 211_244
    assert report["variance_cents"] == -60_590
    assert report["variance_bp"] == -1775
    assert report["approved_share_bp"] == 2476
    assert report["internal_estimated_cents"] == 58_000
    assert report["internal_actual_cents"] == 55_301
    assert report["overall_over_threshold"] is False
    assert report["over_threshold"] is True
    assert report["breach_count"] == 3
    assert report == oracle("2026-02-01", "2026-02-28")


def test_february_breaches_named_and_ordered(shared: Shared) -> None:
    _status, report = feb(shared)
    assert report["breaches"] == [
        {
            "dimension": "contractor",
            "key": "CON-03",
            "estimated_cents": 82_000,
            "actual_cents": 101_000,
            "variance_cents": 19_000,
            "variance_bp": 2317,
        },
        {
            "dimension": "contractor",
            "key": "CON-02",
            "estimated_cents": 50_333,
            "actual_cents": 63_444,
            "variance_cents": 13_111,
            "variance_bp": 2605,
        },
        {
            "dimension": "kind",
            "key": "parts",
            "estimated_cents": 32_000,
            "actual_cents": 40_001,
            "variance_cents": 8_001,
            "variance_bp": 2500,
        },
    ]
    # No site row breaches in February: the fleet breach is masked
    # at site level too, which is exactly why groups are checked.
    assert all(not item["over_threshold"] for item in report["by_site"])


def test_by_kind_all_five_in_kind_order(shared: Shared) -> None:
    _status, report = feb(shared)
    assert [item["kind"] for item in report["by_kind"]] == list(KINDS)
    labour = row(report, "by_kind", "kind", "labour")
    assert labour["estimated_cents"] == 150_000
    assert labour["actual_cents"] == 154_000
    assert labour["approved_cents"] == 45_000
    assert labour["unapproved_cents"] == 109_000
    assert labour["variance_cents"] == 4_000
    assert labour["variance_bp"] == 267
    assert labour["over_threshold"] is False
    parts = row(report, "by_kind", "kind", "parts")
    assert parts["estimated_cents"] == 32_000
    assert parts["actual_cents"] == 40_001
    assert parts["variance_cents"] == 8_001
    assert parts["variance_bp"] == 2500
    assert parts["over_threshold"] is True
    equipment = row(report, "by_kind", "kind", "equipment")
    assert equipment["estimated_cents"] == 135_000
    assert equipment["actual_cents"] == 65_500
    assert equipment["variance_bp"] == -5148
    travel = row(report, "by_kind", "kind", "travel")
    assert travel["estimated_cents"] == 11_001
    assert travel["actual_cents"] == 11_999
    assert travel["variance_bp"] == 907
    assert travel["over_threshold"] is False
    other = row(report, "by_kind", "kind", "other")
    assert other["estimated_cents"] == 13_333
    assert other["actual_cents"] == 9_244
    assert other["variance_cents"] == -4_089
    # Kind splits reconcile with the totals.
    for field in ("estimated_cents", "actual_cents", "approved_cents"):
        assert sum(item[field] for item in report["by_kind"]) == report[field]
    assert sum(item["estimated_entries"] for item in report["by_kind"]) == 15
    assert sum(item["actual_entries"] for item in report["by_kind"]) == 14


def test_by_contractor_order_internal_and_shares(shared: Shared) -> None:
    _status, report = feb(shared)
    assert [item["contractor"] for item in report["by_contractor"]] == [
        "CON-03",
        "CON-02",
        None,
        "CON-01",
    ]
    internal = row(report, "by_contractor", "contractor", None)
    assert internal["estimated_cents"] == report["internal_estimated_cents"]
    assert internal["actual_cents"] == report["internal_actual_cents"]
    assert internal["variance_cents"] == -2_699
    assert internal["variance_bp"] == -465
    con01 = row(report, "by_contractor", "contractor", "CON-01")
    assert con01["estimated_cents"] == 151_001
    assert con01["actual_cents"] == 60_999
    assert con01["variance_bp"] == -5960
    for field in ("estimated_cents", "actual_cents", "approved_cents"):
        assert sum(item[field] for item in report["by_contractor"]) == report[field]
    # Shares are basis points of the fleet totals and near-sum to 100%.
    assert abs(sum(item["actual_share_bp"] for item in report["by_contractor"]) - 10_000) <= 2
    assert abs(sum(item["estimated_share_bp"] for item in report["by_contractor"]) - 10_000) <= 2


def test_by_site_order_and_reconciliation(shared: Shared) -> None:
    _status, report = feb(shared)
    assert [item["site"] for item in report["by_site"]] == ["SITE-01", "SITE-03", "SITE-02"]
    site01 = row(report, "by_site", "site", "SITE-01")
    assert site01["estimated_cents"] == 150_333
    assert site01["actual_cents"] == 156_444
    assert site01["variance_cents"] == 6_111
    assert site01["variance_bp"] == 406
    site02 = row(report, "by_site", "site", "SITE-02")
    assert site02["variance_cents"] == -60_002
    assert site02["variance_bp"] == -6250
    site03 = row(report, "by_site", "site", "SITE-03")
    assert site03["approved_cents"] == 58_500
    assert site03["approved_share_bp"] == 6625
    for field in ("estimated_cents", "actual_cents", "approved_cents"):
        assert sum(item[field] for item in report["by_site"]) == report[field]


def test_top_overruns_ranked_work_orders(shared: Shared) -> None:
    _status, report = feb(shared)
    assert report["work_orders"] == 6
    assert report["overrun_work_orders"] == 3
    assert report["underrun_work_orders"] == 3
    assert report["on_estimate_work_orders"] == 0
    assert report["unestimated_work_orders"] == 0
    assert report["estimate_only_work_orders"] == 0
    assert [(i["work_order"], i["variance_cents"]) for i in report["top_overruns"]] == [
        ("WO-03", 25_000),
        ("WO-01", 6_000),
        ("WO-02", 111),
    ]
    wo03 = report["top_overruns"][0]
    assert wo03["site"] == "SITE-02"
    assert wo03["estimated_cents"] == 10_000
    assert wo03["actual_cents"] == 35_000
    assert wo03["variance_bp"] == 25_000
    assert wo03["over_threshold"] is True
    # --top truncates the list, never the counts.
    _s, top1 = feb(shared, top=1)
    assert [i["work_order"] for i in top1["top_overruns"]] == ["WO-03"]
    assert top1["overrun_work_orders"] == 3
    _s, top2 = feb(shared, top=2)
    assert [i["work_order"] for i in top2["top_overruns"]] == ["WO-03", "WO-01"]
    _s, top100 = feb(shared, top=100)
    assert len(top100["top_overruns"]) == 3


def test_site_filter_scopes_every_split(shared: Shared) -> None:
    status, report = feb(shared, site="SITE-01")
    assert status == 1
    assert report["site"] == "SITE-01"
    assert report["entries"] == 12
    assert report["estimated_cents"] == 150_333
    assert report["actual_cents"] == 156_444
    assert report["variance_bp"] == 406
    assert [item["site"] for item in report["by_site"]] == ["SITE-01"]
    assert report["work_orders"] == 2
    assert report == oracle("2026-02-01", "2026-02-28", "SITE-01")
    # Equipment overrun at SITE-01 breaches although labour underruns.
    equipment = row(report, "by_kind", "kind", "equipment")
    assert equipment["variance_bp"] == 3000
    assert equipment["over_threshold"] is True
    # Travel and internal sit exactly on the 10% threshold: no breach.
    travel = row(report, "by_kind", "kind", "travel")
    assert travel["variance_bp"] == 1000
    assert travel["over_threshold"] is False
    internal = row(report, "by_contractor", "contractor", None)
    assert internal["variance_bp"] == 1000
    assert internal["over_threshold"] is False


def test_site_with_exact_threshold_rows_exits_zero(shared: Shared) -> None:
    status, report = feb(shared, site="SITE-03")
    assert status == 0
    assert report["over_threshold"] is False
    assert report["overall_over_threshold"] is False
    assert report["breaches"] == []
    assert report["breach_count"] == 0
    assert report["top_overruns"] == []
    # Labour and other are exactly +10%: the boundary passes.
    for kind in ("labour", "other"):
        item = row(report, "by_kind", "kind", kind)
        assert item["variance_bp"] == 1000
        assert item["over_threshold"] is False
    # Travel has only a void entry here: present as a zero kind row,
    # absent from contractor/site money, counted in void totals.
    travel = row(report, "by_kind", "kind", "travel")
    assert travel["estimated_cents"] == travel["actual_cents"] == 0
    assert travel["variance_bp"] is None
    assert travel["approved_share_bp"] is None
    assert report["void_cents"] == 106_500
    assert report["void_entries"] == 2
    assert report == oracle("2026-02-01", "2026-02-28", "SITE-03")


def test_unestimated_spend_breaches_with_null_bp(shared: Shared) -> None:
    status, report = feb(shared, site="SITE-02")
    assert status == 1
    parts = row(report, "by_kind", "kind", "parts")
    assert parts["estimated_cents"] == 0
    assert parts["actual_cents"] == 25_000
    assert parts["variance_cents"] == 25_000
    assert parts["variance_bp"] is None
    assert parts["estimated_share_bp"] == 0
    assert parts["over_threshold"] is True
    assert {
        "dimension": "kind",
        "key": "parts",
        "estimated_cents": 0,
        "actual_cents": 25_000,
        "variance_cents": 25_000,
        "variance_bp": None,
    } in report["breaches"]
    # Even a huge threshold cannot excuse unestimated spend.
    status, report = feb(shared, site="SITE-02", threshold="100000")
    assert status == 1
    assert report["threshold_bp"] == 10_000_000
    assert row(report, "by_kind", "kind", "parts")["over_threshold"] is True
    # CON-03's estimated labour makes its bp finite but still huge.
    con03 = row(report, "by_contractor", "contractor", "CON-03")
    assert con03["variance_bp"] == 25_000
    assert con03["over_threshold"] is False  # under the huge threshold


def test_threshold_sweep_changes_exit_not_money(shared: Shared) -> None:
    # February's worst finite group bp is CON-02 at 2605.
    for threshold, expected_status in (
        ("0", 1),
        ("0.01", 1),
        ("10", 1),
        ("23.17", 1),  # CON-03 exactly at, CON-02 still over
        ("26.05", 0),  # worst group exactly at the threshold
        ("26.06", 0),
        ("100", 0),
    ):
        status, report = feb(shared, threshold=threshold)
        assert status == expected_status, threshold
        assert report["estimated_cents"] == 341_334
        assert report["actual_cents"] == 280_744
        assert report["variance_cents"] == -60_590
    _s, at = feb(shared, threshold="26.05")
    assert at["threshold_bp"] == 2605
    assert at["breaches"] == []
    assert row(at, "by_contractor", "contractor", "CON-02")["over_threshold"] is False
    _s, below = feb(shared, threshold="26.04")
    assert below["breach_count"] == 1
    assert below["breaches"][0]["key"] == "CON-02"


def test_zero_threshold_flags_any_positive_variance(shared: Shared) -> None:
    status, report = feb(shared, site="SITE-03", threshold="0")
    assert status == 1
    assert report["threshold_bp"] == 0
    keys = {(b["dimension"], b["key"]) for b in report["breaches"]}
    assert ("kind", "labour") in keys
    assert ("kind", "other") in keys
    assert ("site", "SITE-03") not in keys  # site overall underruns
    assert report == oracle("2026-02-01", "2026-02-28", "SITE-03", threshold_bp=0)


def test_window_boundaries_inclusive_outside_excluded(shared: Shared) -> None:
    # Single first day: only the two 2026-02-01 estimates.
    status, report, _ = variance(shared, "2026-02-01", "2026-02-01")
    assert status == 0
    assert report["entries"] == 2
    assert report["estimated_cents"] == 51_001
    assert report["actual_cents"] == 0
    assert report["variance_bp"] == -10_000
    assert report["estimate_only_work_orders"] == 2
    # Single last day: the 2026-02-28 rows only.
    status, report, _ = variance(shared, "2026-02-28", "2026-02-28")
    assert report["entries"] == 3
    assert report["estimated_cents"] == 333
    assert report["actual_cents"] == 1_443
    assert report == oracle("2026-02-28", "2026-02-28")
    # January rows join when the window opens a day earlier.
    _s, report, _ = variance(shared, "2026-01-31", "2026-02-28")
    assert report["estimated_cents"] == 341_334 + 70_000
    assert report["actual_cents"] == 280_744 + 70_000
    # March rows join when the window closes later.
    _s, report, _ = variance(shared, "2026-02-01", "2026-03-31")
    assert report["estimated_cents"] == 341_334 + 30_000
    assert report["actual_cents"] == 280_744 + 45_000 + 3_333
    assert report == oracle("2026-02-01", "2026-03-31")


def test_empty_window_shape_and_exit(shared: Shared) -> None:
    status, report, _ = variance(shared, "2027-01-01", "2027-01-31")
    assert status == 0
    assert report["entries"] == 0
    assert report["estimated_cents"] == report["actual_cents"] == 0
    assert report["variance_cents"] == 0
    assert report["variance_bp"] is None
    assert report["approved_share_bp"] is None
    assert report["by_contractor"] == []
    assert report["by_site"] == []
    assert report["top_overruns"] == []
    assert report["breaches"] == []
    assert report["work_orders"] == 0
    assert [item["kind"] for item in report["by_kind"]] == list(KINDS)
    assert all(item["variance_bp"] is None for item in report["by_kind"])
    assert all(item["estimated_share_bp"] is None for item in report["by_kind"])
    assert report == oracle("2027-01-01", "2027-01-31")
    # A known site with no entries in window is still a clean report.
    status, report = feb(shared, site="SITE-01", threshold="0")
    assert status == 1  # February SITE-01 has positive group variance
    status, report, _ = variance(shared, "2027-01-01", "2027-01-31", site="SITE-01")
    assert status == 0
    assert report["site"] == "SITE-01"
    assert report["by_site"] == []


def test_error_paths(shared: Shared) -> None:
    def error(*argv: str) -> tuple[int, str]:
        status, payload, _text = shared(*argv)
        assert isinstance(payload, dict)
        return status, payload["error"]

    base = ("cost", "variance")
    assert error(*base, "--from", "2026-03-01", "--to", "2026-02-01") == (2, "bad_period")
    assert error(*base, "--from", "2026-02-30", "--to", "2026-03-01")[0] == 2
    assert error(*base, "--from", "Feb", "--to", "2026-03-01")[0] == 2
    assert error(*base, "--from", "2026-02-01", "--to", "2026-02-28", "--site", "SITE-99") == (
        1,
        "site_not_found",
    )
    assert error(*base, "--from", "2026-02-01", "--to", "2026-02-28", "--site", "bad site!")[0] in (
        1,
        2,
    )
    assert error(*base, "--from", "2026-02-01", "--to", "2026-02-28", "--threshold-percent=-1") == (
        2,
        "negative_value",
    )
    assert (
        error(*base, "--from", "2026-02-01", "--to", "2026-02-28", "--threshold-percent", "ten")[0]
        == 2
    )
    assert (
        error(*base, "--from", "2026-02-01", "--to", "2026-02-28", "--threshold-percent", "10.001")[
            0
        ]
        == 2
    )  # fractional bp
    assert error(*base, "--from", "2026-02-01", "--to", "2026-02-28", "--top", "0") == (
        2,
        "cost_top_out_of_range",
    )
    assert error(*base, "--from", "2026-02-01", "--to", "2026-02-28", "--top", "101") == (
        2,
        "cost_top_out_of_range",
    )
    assert error(*base, "--from", "2026-02-01", "--to", "2026-02-28", "--top=-3") == (
        2,
        "cost_top_out_of_range",
    )
    # Errors do not poison the register: a good call still works.
    status, _report = feb(shared, site="SITE-03")
    assert status == 0


def test_missing_and_bad_arguments_exit_two(shared: Shared) -> None:
    for argv in (
        ("cost", "variance"),
        ("cost", "variance", "--from", "2026-02-01"),
        ("cost", "variance", "--to", "2026-02-28"),
        ("cost", "variance", "--from", "2026-02-01", "--to", "2026-02-28", "--top", "many"),
        ("cost", "variance", "--from", "2026-02-01", "--to", "2026-02-28", "--bogus"),
    ):
        with pytest.raises(SystemExit) as excinfo:
            shared(*argv)
        assert excinfo.value.code == 2, argv


def test_text_rendering(shared: Shared) -> None:
    status, _payload, text = shared(
        "cost", "variance", "--from", "2026-02-01", "--to", "2026-02-28", as_json=False
    )
    assert status == 1
    assert "variance_cents" in text
    assert "-60590" in text
    assert "over_threshold" in text
    assert "breach_count" in text
    status, _payload, text = shared(
        "cost",
        "variance",
        "--from",
        "2026-02-01",
        "--to",
        "2026-02-28",
        "--site",
        "SITE-03",
        as_json=False,
    )
    assert status == 0
    assert "SITE-03" in text


def test_report_is_read_only(shared: Shared) -> None:
    def counts() -> tuple[int, int]:
        with Store(shared.db_path) as store:
            entries = store.fetch_one("SELECT COUNT(*) AS n FROM cost_entries")
            audit = store.fetch_one("SELECT COUNT(*) AS n FROM audit_log")
        return int(entries["n"]), int(audit["n"])  # type: ignore[index]

    before = counts()
    assert before[0] == len(ALL_ENTRIES)
    for _ in range(3):
        feb(shared)
        feb(shared, site="SITE-01", threshold="0", top=100)
        variance(shared, "2026-04-01", "2026-05-31")
    assert counts() == before


def test_generated_april_may_full_payload(shared: Shared) -> None:
    status, report, _ = variance(shared, "2026-04-01", "2026-05-31")
    assert status == 1
    assert report["entries"] == 62
    assert report["void_entries"] == 10
    assert report["estimated_cents"] == 979_176
    assert report["actual_cents"] == 1_957_668
    assert report["variance_cents"] == 978_492
    assert report["variance_bp"] == 9993
    assert report["overall_over_threshold"] is True
    assert report["breach_count"] == 9
    # Internal spend is the largest breach and is named as such.
    assert report["breaches"][0]["dimension"] == "contractor"
    assert report["breaches"][0]["key"] == "internal"
    assert report["breaches"][0]["variance_cents"] == 640_197
    assert [i["work_order"] for i in report["top_overruns"]] == [
        "WO-01",
        "WO-06",
        "WO-05",
        "WO-04",
        "WO-03",
    ]
    assert report == oracle("2026-04-01", "2026-05-31")


def test_generated_dataset_covers_dimensions() -> None:
    assert len(GENERATED) == 72
    assert {entry[2] for entry in GENERATED} == set(KINDS)
    assert {entry[3] for entry in GENERATED} == {None, "CON-01", "CON-02", "CON-03"}
    assert {entry[4] for entry in GENERATED} == {
        "estimated",
        "actual",
        "approved",
        "void",
    }
    assert {entry[1] for entry in GENERATED} == {"SITE-01", "SITE-02", "SITE-03"}
    assert {entry[0] for entry in GENERATED} == set(WORKS)
    assert all("2026-04-01" <= entry[6] <= "2026-05-31" for entry in GENERATED)
    # Every generated work order's site matches its asset's site.
    assert all(WORKS[entry[0]][1] == entry[1] for entry in GENERATED)


def test_full_year_reconciles_with_cost_report(shared: Shared) -> None:
    status, report, _ = variance(shared, "2026-01-01", "2026-12-31", top=100)
    assert status == 1
    assert report == oracle("2026-01-01", "2026-12-31", top=100)
    # The older period report must agree on the shared totals.
    _s, payload, _t = shared("cost", "report", "--from", "2026-01-01", "--to", "2026-12-31")
    period = payload["report"]  # type: ignore[index]
    assert period["estimated_cents"] == report["estimated_cents"]
    assert period["actual_cents"] == report["actual_cents"]
    assert period["approved_cents"] == report["approved_cents"]
    assert period["void_cents"] == report["void_cents"]
    assert period["internal_cents"] == report["internal_actual_cents"]
    # Per-kind actuals agree too; variance adds the estimated side.
    period_kinds = {item["kind"]: item["actual_cents"] for item in period["by_kind"]}
    for item in report["by_kind"]:
        assert period_kinds[item["kind"]] == item["actual_cents"]


WINDOW_CASES = [
    {
        "from_on": "2026-01-01",
        "to_on": "2026-01-31",
        "site": None,
        "threshold": "10.00",
        "top": 5,
        "status": 0,
        "variance_cents": 0,
        "breach_count": 0,
        "top_overruns": [],
    },
    {
        "from_on": "2026-01-31",
        "to_on": "2026-01-31",
        "site": None,
        "threshold": "10.00",
        "top": 5,
        "status": 0,
        "variance_cents": 0,
        "breach_count": 0,
        "top_overruns": [],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-07",
        "site": None,
        "threshold": "10.00",
        "top": 5,
        "status": 0,
        "variance_cents": -306001,
        "breach_count": 0,
        "top_overruns": [],
    },
    {
        "from_on": "2026-02-08",
        "to_on": "2026-02-14",
        "site": None,
        "threshold": "10.00",
        "top": 5,
        "status": 1,
        "variance_cents": 103000,
        "breach_count": 7,
        "top_overruns": ["WO-01", "WO-02"],
    },
    {
        "from_on": "2026-02-15",
        "to_on": "2026-02-21",
        "site": None,
        "threshold": "10.00",
        "top": 5,
        "status": 1,
        "variance_cents": 127800,
        "breach_count": 8,
        "top_overruns": ["WO-05", "WO-03", "WO-02", "WO-06"],
    },
    {
        "from_on": "2026-02-22",
        "to_on": "2026-02-28",
        "site": None,
        "threshold": "10.00",
        "top": 5,
        "status": 1,
        "variance_cents": 14611,
        "breach_count": 10,
        "top_overruns": ["WO-06", "WO-04", "WO-02"],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-14",
        "site": "SITE-01",
        "threshold": "5.00",
        "top": 3,
        "status": 1,
        "variance_cents": -12000,
        "breach_count": 3,
        "top_overruns": ["WO-01"],
    },
    {
        "from_on": "2026-02-15",
        "to_on": "2026-02-28",
        "site": "SITE-01",
        "threshold": "5.00",
        "top": 3,
        "status": 1,
        "variance_cents": 18111,
        "breach_count": 5,
        "top_overruns": ["WO-02"],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-14",
        "site": "SITE-02",
        "threshold": "0.00",
        "top": 2,
        "status": 0,
        "variance_cents": -96001,
        "breach_count": 0,
        "top_overruns": [],
    },
    {
        "from_on": "2026-02-15",
        "to_on": "2026-02-28",
        "site": "SITE-02",
        "threshold": "25.00",
        "top": 2,
        "status": 1,
        "variance_cents": 35999,
        "breach_count": 6,
        "top_overruns": ["WO-03", "WO-04"],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-14",
        "site": "SITE-03",
        "threshold": "10.00",
        "top": 5,
        "status": 0,
        "variance_cents": -95000,
        "breach_count": 0,
        "top_overruns": [],
    },
    {
        "from_on": "2026-02-15",
        "to_on": "2026-02-28",
        "site": "SITE-03",
        "threshold": "10.00",
        "top": 5,
        "status": 1,
        "variance_cents": 88301,
        "breach_count": 7,
        "top_overruns": ["WO-05", "WO-06"],
    },
    {
        "from_on": "2026-03-01",
        "to_on": "2026-03-31",
        "site": None,
        "threshold": "10.00",
        "top": 5,
        "status": 1,
        "variance_cents": 18333,
        "breach_count": 5,
        "top_overruns": ["WO-03", "WO-05"],
    },
    {
        "from_on": "2026-03-01",
        "to_on": "2026-03-01",
        "site": "SITE-02",
        "threshold": "10.00",
        "top": 5,
        "status": 1,
        "variance_cents": 15000,
        "breach_count": 3,
        "top_overruns": ["WO-03"],
    },
    {
        "from_on": "2026-01-01",
        "to_on": "2026-03-31",
        "site": None,
        "threshold": "20.00",
        "top": 10,
        "status": 1,
        "variance_cents": -42257,
        "breach_count": 3,
        "top_overruns": ["WO-03", "WO-01", "WO-02"],
    },
    {
        "from_on": "2026-02-10",
        "to_on": "2026-02-20",
        "site": None,
        "threshold": "7.50",
        "top": 4,
        "status": 1,
        "variance_cents": 257000,
        "breach_count": 11,
        "top_overruns": ["WO-01", "WO-02", "WO-05", "WO-03"],
    },
    {
        "from_on": "2026-02-10",
        "to_on": "2026-02-20",
        "site": "SITE-01",
        "threshold": "7.50",
        "top": 4,
        "status": 1,
        "variance_cents": 156000,
        "breach_count": 8,
        "top_overruns": ["WO-01", "WO-02"],
    },
    {
        "from_on": "2026-02-10",
        "to_on": "2026-02-20",
        "site": "SITE-03",
        "threshold": "7.50",
        "top": 4,
        "status": 1,
        "variance_cents": 66000,
        "breach_count": 3,
        "top_overruns": ["WO-05"],
    },
    {
        "from_on": "2025-12-01",
        "to_on": "2025-12-31",
        "site": None,
        "threshold": "10.00",
        "top": 5,
        "status": 0,
        "variance_cents": 0,
        "breach_count": 0,
        "top_overruns": [],
    },
    {
        "from_on": "2026-06-01",
        "to_on": "2026-06-30",
        "site": None,
        "threshold": "0.00",
        "top": 5,
        "status": 0,
        "variance_cents": 0,
        "breach_count": 0,
        "top_overruns": [],
    },
    {
        "from_on": "2026-02-23",
        "to_on": "2026-02-23",
        "site": "SITE-03",
        "threshold": "10.00",
        "top": 5,
        "status": 1,
        "variance_cents": 1,
        "breach_count": 3,
        "top_overruns": ["WO-06"],
    },
    {
        "from_on": "2026-02-20",
        "to_on": "2026-02-20",
        "site": "SITE-03",
        "threshold": "10.00",
        "top": 5,
        "status": 0,
        "variance_cents": 0,
        "breach_count": 0,
        "top_overruns": [],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": None,
        "threshold": "10.00",
        "top": 1,
        "status": 1,
        "variance_cents": -60590,
        "breach_count": 3,
        "top_overruns": ["WO-03"],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": None,
        "threshold": "10.00",
        "top": 100,
        "status": 1,
        "variance_cents": -60590,
        "breach_count": 3,
        "top_overruns": ["WO-03", "WO-01", "WO-02"],
    },
    {
        "from_on": "2026-01-31",
        "to_on": "2026-03-01",
        "site": None,
        "threshold": "15.00",
        "top": 6,
        "status": 1,
        "variance_cents": -45590,
        "breach_count": 3,
        "top_overruns": ["WO-03", "WO-01", "WO-02"],
    },
    {
        "from_on": "2026-02-04",
        "to_on": "2026-02-04",
        "site": None,
        "threshold": "10.00",
        "top": 5,
        "status": 0,
        "variance_cents": -70000,
        "breach_count": 0,
        "top_overruns": [],
    },
]


THRESHOLD_CASES = [
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": None,
        "threshold": "0.00",
        "top": 5,
        "status": 1,
        "variance_cents": -60590,
        "breach_count": 6,
        "top_overruns": ["WO-03", "WO-01", "WO-02"],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": None,
        "threshold": "0.01",
        "top": 5,
        "status": 1,
        "variance_cents": -60590,
        "breach_count": 6,
        "top_overruns": ["WO-03", "WO-01", "WO-02"],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": None,
        "threshold": "1.00",
        "top": 5,
        "status": 1,
        "variance_cents": -60590,
        "breach_count": 6,
        "top_overruns": ["WO-03", "WO-01", "WO-02"],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": None,
        "threshold": "4.06",
        "top": 5,
        "status": 1,
        "variance_cents": -60590,
        "breach_count": 4,
        "top_overruns": ["WO-03", "WO-01", "WO-02"],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": None,
        "threshold": "10.00",
        "top": 5,
        "status": 1,
        "variance_cents": -60590,
        "breach_count": 3,
        "top_overruns": ["WO-03", "WO-01", "WO-02"],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": None,
        "threshold": "23.17",
        "top": 5,
        "status": 1,
        "variance_cents": -60590,
        "breach_count": 2,
        "top_overruns": ["WO-03", "WO-01", "WO-02"],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": None,
        "threshold": "26.05",
        "top": 5,
        "status": 0,
        "variance_cents": -60590,
        "breach_count": 0,
        "top_overruns": ["WO-03", "WO-01", "WO-02"],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": None,
        "threshold": "100.00",
        "top": 5,
        "status": 0,
        "variance_cents": -60590,
        "breach_count": 0,
        "top_overruns": ["WO-03", "WO-01", "WO-02"],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": "SITE-01",
        "threshold": "0.00",
        "top": 5,
        "status": 1,
        "variance_cents": 6111,
        "breach_count": 6,
        "top_overruns": ["WO-01", "WO-02"],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": "SITE-01",
        "threshold": "0.01",
        "top": 5,
        "status": 1,
        "variance_cents": 6111,
        "breach_count": 6,
        "top_overruns": ["WO-01", "WO-02"],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": "SITE-01",
        "threshold": "1.00",
        "top": 5,
        "status": 1,
        "variance_cents": 6111,
        "breach_count": 6,
        "top_overruns": ["WO-01", "WO-02"],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": "SITE-01",
        "threshold": "4.06",
        "top": 5,
        "status": 1,
        "variance_cents": 6111,
        "breach_count": 5,
        "top_overruns": ["WO-01", "WO-02"],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": "SITE-01",
        "threshold": "10.00",
        "top": 5,
        "status": 1,
        "variance_cents": 6111,
        "breach_count": 3,
        "top_overruns": ["WO-01", "WO-02"],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": "SITE-01",
        "threshold": "23.17",
        "top": 5,
        "status": 1,
        "variance_cents": 6111,
        "breach_count": 3,
        "top_overruns": ["WO-01", "WO-02"],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": "SITE-01",
        "threshold": "26.05",
        "top": 5,
        "status": 1,
        "variance_cents": 6111,
        "breach_count": 2,
        "top_overruns": ["WO-01", "WO-02"],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": "SITE-01",
        "threshold": "100.00",
        "top": 5,
        "status": 0,
        "variance_cents": 6111,
        "breach_count": 0,
        "top_overruns": ["WO-01", "WO-02"],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": "SITE-02",
        "threshold": "0.00",
        "top": 5,
        "status": 1,
        "variance_cents": -60002,
        "breach_count": 2,
        "top_overruns": ["WO-03"],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": "SITE-02",
        "threshold": "0.01",
        "top": 5,
        "status": 1,
        "variance_cents": -60002,
        "breach_count": 2,
        "top_overruns": ["WO-03"],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": "SITE-02",
        "threshold": "1.00",
        "top": 5,
        "status": 1,
        "variance_cents": -60002,
        "breach_count": 2,
        "top_overruns": ["WO-03"],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": "SITE-02",
        "threshold": "4.06",
        "top": 5,
        "status": 1,
        "variance_cents": -60002,
        "breach_count": 2,
        "top_overruns": ["WO-03"],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": "SITE-02",
        "threshold": "10.00",
        "top": 5,
        "status": 1,
        "variance_cents": -60002,
        "breach_count": 2,
        "top_overruns": ["WO-03"],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": "SITE-02",
        "threshold": "23.17",
        "top": 5,
        "status": 1,
        "variance_cents": -60002,
        "breach_count": 2,
        "top_overruns": ["WO-03"],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": "SITE-02",
        "threshold": "26.05",
        "top": 5,
        "status": 1,
        "variance_cents": -60002,
        "breach_count": 2,
        "top_overruns": ["WO-03"],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": "SITE-02",
        "threshold": "100.00",
        "top": 5,
        "status": 1,
        "variance_cents": -60002,
        "breach_count": 2,
        "top_overruns": ["WO-03"],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": "SITE-03",
        "threshold": "0.00",
        "top": 5,
        "status": 1,
        "variance_cents": -6699,
        "breach_count": 2,
        "top_overruns": [],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": "SITE-03",
        "threshold": "0.01",
        "top": 5,
        "status": 1,
        "variance_cents": -6699,
        "breach_count": 2,
        "top_overruns": [],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": "SITE-03",
        "threshold": "1.00",
        "top": 5,
        "status": 1,
        "variance_cents": -6699,
        "breach_count": 2,
        "top_overruns": [],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": "SITE-03",
        "threshold": "4.06",
        "top": 5,
        "status": 1,
        "variance_cents": -6699,
        "breach_count": 2,
        "top_overruns": [],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": "SITE-03",
        "threshold": "10.00",
        "top": 5,
        "status": 0,
        "variance_cents": -6699,
        "breach_count": 0,
        "top_overruns": [],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": "SITE-03",
        "threshold": "23.17",
        "top": 5,
        "status": 0,
        "variance_cents": -6699,
        "breach_count": 0,
        "top_overruns": [],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": "SITE-03",
        "threshold": "26.05",
        "top": 5,
        "status": 0,
        "variance_cents": -6699,
        "breach_count": 0,
        "top_overruns": [],
    },
    {
        "from_on": "2026-02-01",
        "to_on": "2026-02-28",
        "site": "SITE-03",
        "threshold": "100.00",
        "top": 5,
        "status": 0,
        "variance_cents": -6699,
        "breach_count": 0,
        "top_overruns": [],
    },
]


GENERATED_CASES = [
    {
        "from_on": "2026-04-01",
        "to_on": "2026-04-30",
        "site": None,
        "threshold": "10.00",
        "top": 5,
        "status": 1,
        "variance_cents": 379544,
        "breach_count": 7,
        "top_overruns": ["WO-01", "WO-06", "WO-03", "WO-02", "WO-05"],
    },
    {
        "from_on": "2026-05-01",
        "to_on": "2026-05-31",
        "site": None,
        "threshold": "10.00",
        "top": 5,
        "status": 1,
        "variance_cents": 598948,
        "breach_count": 9,
        "top_overruns": ["WO-04", "WO-01", "WO-06", "WO-05", "WO-02"],
    },
    {
        "from_on": "2026-04-01",
        "to_on": "2026-04-15",
        "site": None,
        "threshold": "5.00",
        "top": 3,
        "status": 1,
        "variance_cents": 200119,
        "breach_count": 8,
        "top_overruns": ["WO-06", "WO-01", "WO-03"],
    },
    {
        "from_on": "2026-04-16",
        "to_on": "2026-04-30",
        "site": None,
        "threshold": "5.00",
        "top": 3,
        "status": 1,
        "variance_cents": 179425,
        "breach_count": 8,
        "top_overruns": ["WO-02", "WO-01", "WO-03"],
    },
    {
        "from_on": "2026-05-01",
        "to_on": "2026-05-15",
        "site": None,
        "threshold": "20.00",
        "top": 4,
        "status": 1,
        "variance_cents": 275473,
        "breach_count": 9,
        "top_overruns": ["WO-06", "WO-04", "WO-05", "WO-01"],
    },
    {
        "from_on": "2026-05-16",
        "to_on": "2026-05-31",
        "site": None,
        "threshold": "20.00",
        "top": 4,
        "status": 1,
        "variance_cents": 323475,
        "breach_count": 9,
        "top_overruns": ["WO-01", "WO-04", "WO-05", "WO-03"],
    },
    {
        "from_on": "2026-04-01",
        "to_on": "2026-05-31",
        "site": "SITE-01",
        "threshold": "10.00",
        "top": 5,
        "status": 1,
        "variance_cents": 440994,
        "breach_count": 8,
        "top_overruns": ["WO-01", "WO-02"],
    },
    {
        "from_on": "2026-04-01",
        "to_on": "2026-05-31",
        "site": "SITE-02",
        "threshold": "10.00",
        "top": 5,
        "status": 1,
        "variance_cents": 172676,
        "breach_count": 6,
        "top_overruns": ["WO-04", "WO-03"],
    },
    {
        "from_on": "2026-04-01",
        "to_on": "2026-05-31",
        "site": "SITE-03",
        "threshold": "10.00",
        "top": 5,
        "status": 1,
        "variance_cents": 364822,
        "breach_count": 7,
        "top_overruns": ["WO-06", "WO-05"],
    },
    {
        "from_on": "2026-04-01",
        "to_on": "2026-04-30",
        "site": "SITE-01",
        "threshold": "0.00",
        "top": 10,
        "status": 1,
        "variance_cents": 247971,
        "breach_count": 8,
        "top_overruns": ["WO-01", "WO-02"],
    },
    {
        "from_on": "2026-04-01",
        "to_on": "2026-04-30",
        "site": "SITE-02",
        "threshold": "0.00",
        "top": 10,
        "status": 1,
        "variance_cents": -14000,
        "breach_count": 4,
        "top_overruns": ["WO-03"],
    },
    {
        "from_on": "2026-04-01",
        "to_on": "2026-04-30",
        "site": "SITE-03",
        "threshold": "0.00",
        "top": 10,
        "status": 1,
        "variance_cents": 145573,
        "breach_count": 5,
        "top_overruns": ["WO-06", "WO-05"],
    },
    {
        "from_on": "2026-05-01",
        "to_on": "2026-05-31",
        "site": "SITE-01",
        "threshold": "50.00",
        "top": 2,
        "status": 1,
        "variance_cents": 193023,
        "breach_count": 6,
        "top_overruns": ["WO-01", "WO-02"],
    },
    {
        "from_on": "2026-05-01",
        "to_on": "2026-05-31",
        "site": "SITE-02",
        "threshold": "50.00",
        "top": 2,
        "status": 1,
        "variance_cents": 186676,
        "breach_count": 6,
        "top_overruns": ["WO-04"],
    },
    {
        "from_on": "2026-05-01",
        "to_on": "2026-05-31",
        "site": "SITE-03",
        "threshold": "50.00",
        "top": 2,
        "status": 1,
        "variance_cents": 219249,
        "breach_count": 5,
        "top_overruns": ["WO-06", "WO-05"],
    },
    {
        "from_on": "2026-04-10",
        "to_on": "2026-05-10",
        "site": None,
        "threshold": "12.34",
        "top": 6,
        "status": 1,
        "variance_cents": 487396,
        "breach_count": 8,
        "top_overruns": ["WO-05", "WO-01", "WO-02", "WO-06"],
    },
    {
        "from_on": "2026-04-10",
        "to_on": "2026-05-10",
        "site": "SITE-01",
        "threshold": "12.34",
        "top": 6,
        "status": 1,
        "variance_cents": 250047,
        "breach_count": 7,
        "top_overruns": ["WO-01", "WO-02"],
    },
    {
        "from_on": "2026-04-10",
        "to_on": "2026-05-10",
        "site": "SITE-02",
        "threshold": "12.34",
        "top": 6,
        "status": 1,
        "variance_cents": -80324,
        "breach_count": 2,
        "top_overruns": [],
    },
    {
        "from_on": "2026-04-10",
        "to_on": "2026-05-10",
        "site": "SITE-03",
        "threshold": "12.34",
        "top": 6,
        "status": 1,
        "variance_cents": 317673,
        "breach_count": 8,
        "top_overruns": ["WO-05", "WO-06"],
    },
    {
        "from_on": "2026-04-01",
        "to_on": "2026-05-31",
        "site": None,
        "threshold": "99.93",
        "top": 5,
        "status": 1,
        "variance_cents": 978492,
        "breach_count": 5,
        "top_overruns": ["WO-01", "WO-06", "WO-05", "WO-04", "WO-03"],
    },
    {
        "from_on": "2026-04-01",
        "to_on": "2026-05-31",
        "site": None,
        "threshold": "99.94",
        "top": 5,
        "status": 1,
        "variance_cents": 978492,
        "breach_count": 5,
        "top_overruns": ["WO-01", "WO-06", "WO-05", "WO-04", "WO-03"],
    },
    {
        "from_on": "2026-04-01",
        "to_on": "2026-05-31",
        "site": None,
        "threshold": "1000.00",
        "top": 100,
        "status": 1,
        "variance_cents": 978492,
        "breach_count": 1,
        "top_overruns": ["WO-01", "WO-06", "WO-05", "WO-04", "WO-03", "WO-02"],
    },
    {
        "from_on": "2026-04-01",
        "to_on": "2026-05-31",
        "site": None,
        "threshold": "10.00",
        "top": 1,
        "status": 1,
        "variance_cents": 978492,
        "breach_count": 9,
        "top_overruns": ["WO-01"],
    },
    {
        "from_on": "2026-04-01",
        "to_on": "2026-05-31",
        "site": None,
        "threshold": "10.00",
        "top": 6,
        "status": 1,
        "variance_cents": 978492,
        "breach_count": 9,
        "top_overruns": ["WO-01", "WO-06", "WO-05", "WO-04", "WO-03", "WO-02"],
    },
]


def _run_case(shared: Shared, case: dict) -> None:  # type: ignore[type-arg]
    status, report, _text = variance(
        shared,
        case["from_on"],
        case["to_on"],
        site=case["site"],
        threshold=case["threshold"],
        top=case["top"],
    )
    assert status == case["status"], case
    assert report["variance_cents"] == case["variance_cents"], case
    assert report["breach_count"] == case["breach_count"], case
    assert [i["work_order"] for i in report["top_overruns"]] == case["top_overruns"], case
    assert report["over_threshold"] is (case["status"] == 1), case
    # Full-payload equality with the oracle, not just the spot values.
    threshold_bp = round(float(case["threshold"]) * 100)
    assert report == oracle(
        case["from_on"],
        case["to_on"],
        case["site"],
        threshold_bp=threshold_bp,
        top=case["top"],
    ), case
    # Splits always reconcile with totals, whatever the window.
    for group in ("by_kind", "by_contractor", "by_site"):
        for field in ("estimated_cents", "actual_cents", "approved_cents"):
            assert sum(item[field] for item in report[group]) == report[field], case
    assert report["entries"] == report["estimated_entries"] + report["actual_entries"]
    assert report["unapproved_cents"] == report["actual_cents"] - report["approved_cents"]
    assert len(report["top_overruns"]) <= case["top"]


@pytest.mark.parametrize("case", WINDOW_CASES)
def test_window_sweep(shared: Shared, case: dict) -> None:  # type: ignore[type-arg]
    _run_case(shared, case)


@pytest.mark.parametrize("case", THRESHOLD_CASES)
def test_threshold_sweep(shared: Shared, case: dict) -> None:  # type: ignore[type-arg]
    _run_case(shared, case)


@pytest.mark.parametrize("case", GENERATED_CASES)
def test_generated_sweep(shared: Shared, case: dict) -> None:  # type: ignore[type-arg]
    _run_case(shared, case)


# --- Fresh-register flows: mutations move the report -----------------


def _seed_work(run: Runner) -> None:
    ok(run, "work add WO-01 --asset PV-01 --title InspectArray")
    ok(run, "contractor add CON-01 --name AcmeEnergy --kind om_provider")


def _entry(
    run: Runner,
    code: str,
    *,
    kind: str = "labour",
    rate: str = "50",
    quantity: str = "1",
    on: str = "2026-02-10",
    extra: str = "",
) -> dict:  # type: ignore[type-arg]
    return ok(
        run,
        f"cost add {code} --work-order WO-01 --kind {kind} --description Row"
        f" --quantity {quantity} --unit-rate-usd {rate} --incurred-on {on} {extra}".strip(),
    )["cost_entry"]


def _report(run: Runner, extra: str = "") -> tuple[int, dict]:  # type: ignore[type-arg]
    status, payload, _text = run(
        *["cost", "variance", "--from", "2026-02-01", "--to", "2026-02-28"],
        *extra.split(),
    )
    assert isinstance(payload, dict)
    return status, payload["variance"]


def test_actualize_moves_estimate_to_actual(seeded: Runner) -> None:
    _seed_work(seeded)
    _entry(seeded, "CST-01", quantity="10", on="2026-02-01", extra="--contractor CON-01")
    status, report = _report(seeded)
    assert status == 0
    assert report["estimated_cents"] == 50_000
    assert report["actual_cents"] == 0
    assert report["estimate_only_work_orders"] == 1
    assert report["variance_bp"] == -10_000
    # Actualizing reprices the same entry: estimate vanishes, the
    # actual appears, and with no estimate left it breaches.
    ok(seeded, "cost actualize CST-01 --quantity 12")
    status, report = _report(seeded)
    assert status == 1
    assert report["estimated_cents"] == 0
    assert report["actual_cents"] == 60_000
    assert report["variance_bp"] is None
    assert report["unestimated_work_orders"] == 1
    assert report["top_overruns"][0]["work_order"] == "WO-01"


def test_approve_moves_unapproved_to_approved(seeded: Runner) -> None:
    _seed_work(seeded)
    _entry(seeded, "CST-01", quantity="10", extra="--contractor CON-01")
    _entry(seeded, "CST-02", quantity="11", extra="--contractor CON-01 --status actual")
    status, report = _report(seeded)
    assert status == 0  # exactly +10% does not breach
    assert report["variance_bp"] == 1000
    assert report["approved_cents"] == 0
    assert report["unapproved_cents"] == 55_000
    assert report["approved_share_bp"] == 0
    ok(seeded, "cost approve CST-02", actor="finance.lead")
    status, report = _report(seeded)
    assert status == 0
    assert report["actual_cents"] == 55_000  # approval is not new money
    assert report["approved_cents"] == 55_000
    assert report["unapproved_cents"] == 0
    assert report["approved_share_bp"] == 10_000
    labour = row(report, "by_kind", "kind", "labour")
    assert labour["approved_entries"] == 1
    assert labour["approved_share_bp"] == 10_000


def test_void_removes_overrun_but_keeps_void_totals(seeded: Runner) -> None:
    _seed_work(seeded)
    _entry(seeded, "CST-01", quantity="10")
    _entry(seeded, "CST-02", quantity="20", extra="--status actual")
    status, report = _report(seeded)
    assert status == 1
    assert report["variance_bp"] == 10_000
    ok(seeded, "cost void CST-02")
    status, report = _report(seeded)
    assert status == 0
    assert report["actual_cents"] == 0
    assert report["entries"] == 1
    assert report["void_entries"] == 1
    assert report["void_cents"] == 100_000
    assert report["top_overruns"] == []
    assert report["by_contractor"][0]["contractor"] is None


def test_on_estimate_and_zero_amount_entries(seeded: Runner) -> None:
    _seed_work(seeded)
    _entry(seeded, "CST-01", rate="25")
    _entry(seeded, "CST-02", rate="25", extra="--status actual")
    _entry(seeded, "CST-03", kind="parts", rate="0")
    _entry(seeded, "CST-04", kind="parts", rate="0", extra="--status actual")
    status, report = _report(seeded, "--threshold-percent 0")
    assert status == 0
    assert report["variance_cents"] == 0
    assert report["variance_bp"] == 0
    assert report["on_estimate_work_orders"] == 1
    assert report["overrun_work_orders"] == 0
    parts = row(report, "by_kind", "kind", "parts")
    assert parts["estimated_entries"] == 1
    assert parts["actual_entries"] == 1
    assert parts["variance_bp"] is None  # zero estimate, zero spend
    assert parts["over_threshold"] is False


def test_fractional_quantity_and_cent_exactness(seeded: Runner) -> None:
    _seed_work(seeded)
    _entry(seeded, "CST-01", quantity="2.500", rate="40")
    _entry(seeded, "CST-02", quantity="2.750", rate="40", extra="--status actual")
    status, report = _report(seeded)
    assert report["estimated_cents"] == 10_000
    assert report["actual_cents"] == 11_000
    assert report["variance_bp"] == 1000
    assert status == 0
    # One more cent of actual spend tips it over the threshold.
    _entry(seeded, "CST-03", kind="other", rate="0.01", extra="--status actual")
    status, report = _report(seeded)
    assert report["actual_cents"] == 11_001
    assert report["variance_bp"] == 1001
    assert status == 1


def test_top_overrun_ties_break_by_work_order_code(seeded: Runner) -> None:
    ok(seeded, "work add WO-02 --asset BAT-01 --title BatteryJob")
    ok(seeded, "work add WO-01 --asset PV-01 --title ArrayJob")
    # Both work orders overrun by exactly the same cents.
    for code, work in (("CST-01", "WO-02"), ("CST-02", "WO-01")):
        ok(
            seeded,
            f"cost add {code} --work-order {work} --kind labour"
            " --description Row --quantity 1 --unit-rate-usd 100"
            " --incurred-on 2026-02-10 --status actual",
        )
    status, report = _report(seeded)
    assert status == 1
    assert [i["work_order"] for i in report["top_overruns"]] == ["WO-01", "WO-02"]
    assert report["unestimated_work_orders"] == 2
    status, report = _report(seeded, "--top 1")
    assert [i["work_order"] for i in report["top_overruns"]] == ["WO-01"]


def test_contractor_sort_ties_and_internal_last(seeded: Runner) -> None:
    _seed_work(seeded)
    ok(seeded, "contractor add CON-02 --name BetaEnergy --kind general")
    # CON-01, CON-02 and internal all overrun by the same cents.
    _entry(seeded, "CST-01", rate="10", extra="--contractor CON-02 --status actual")
    _entry(seeded, "CST-02", rate="10", extra="--contractor CON-01 --status actual")
    _entry(seeded, "CST-03", rate="10", extra="--status actual")
    status, report = _report(seeded)
    assert status == 1
    assert [i["contractor"] for i in report["by_contractor"]] == ["CON-01", "CON-02", None]
    breach_keys = [b["key"] for b in report["breaches"] if b["dimension"] == "contractor"]
    assert breach_keys == ["CON-01", "CON-02", "internal"]


def test_seeded_error_and_empty_paths(seeded: Runner) -> None:
    _seed_work(seeded)
    status, report = _report(seeded)
    assert status == 0
    assert report["entries"] == 0
    assert report["by_site"] == []
    assert err_status(seeded, "cost variance --from 2026-02-28 --to 2026-02-01") == (
        2,
        "bad_period",
    )
    assert err_status(seeded, "cost variance --from 2026-02-01 --to 2026-02-28 --site SITE-99") == (
        1,
        "site_not_found",
    )
    assert err_status(seeded, "cost variance --from 2026-02-01 --to 2026-02-28 --top 0") == (
        2,
        "cost_top_out_of_range",
    )
